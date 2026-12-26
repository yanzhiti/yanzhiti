"""Inject a System.AppUserModel.ID property into a .lnk (byte-level, idempotent).

Why byte-level instead of COM:
  IShellLink COM (the MSDN sample) works, but it can only create a NEW link:
  IPersistFile::Load makes the IPropertyStore READ-ONLY, so SetValue/Commit on
  an existing shortcut fails with STG_E_ACCESSDENIED (0x80030005). Writing a
  fresh link loses the original IDList / relative path / arguments / icon --
  our YANZHITI.lnk shrank from 1891 to 1428 bytes. Byte injection preserves
  every original byte and needs no COM / PowerShell / child process.

.lnk ExtraData layout (MS-SHLLINK), little-endian:
  ... StringData ...
  [BlockSize:4][BlockSignature:4 = 0xA0000009 PropertyStoreDataBlock]
      [SerializedPropertyStorage ...]        <- one or more, concatenated
          [StorageSize:4][Version:4 = 0x53505331 'SPS1'][FMTID:16]
              [Value entry...]
      [SPS terminator:4 = 0]
  [ChainTerminal:4 = 0]

CRITICAL: Windows reads only the FIRST PropertyStoreDataBlock in the chain.
Appending a second 0xA0000009 block is silently ignored. A shortcut created by
Explorer/NSIS usually ALREADY has one (holding the SID property), so the AUMID
SPS must be inserted INSIDE that block, before its 4-byte terminator.

Serialized Property Value for VT_LPWSTR:
  [ValueSize:4][Id:4 = 5][Reserved:1 = 0][VT:1 = 0x1F][pad:3][cb:4][UTF-16LE][pad:2]
For VT_BSTR (what TRAE CN.lnk uses) cb is BYTES, for VT_LPWSTR (what COM
writes) cb is WCHARs -- we emit VT_LPWSTR and verified our SPS is BYTE-IDENTICAL
to the one produced by Windows' own COM IPropertyStore.

Usage:
  python inject-lnk-aumid.py check  <lnk> <aumid>
  python inject-lnk-aumid.py inject <lnk> <aumid> [--out <path>]
"""
from __future__ import annotations

import struct
import sys

BLOCK_SIG = 0xA0000009  # PropertyStoreDataBlock (0xA000000B is KnownFolder)
SPS_VERSION = 0x53505331
# PKEY_AppUserModel_ID fmtid {9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}
FMTID = bytes.fromhex("55284c9f799f394ba8d0e1d42de1d5f3")
PID = 5
VT_LPWSTR = 0x1F
VT_BSTR = 0x08
TERMINAL = b"\x00\x00\x00\x00"


def u16(b: bytes, o: int) -> int:
    return struct.unpack_from("<H", b, o)[0]


def u32(b: bytes, o: int) -> int:
    return struct.unpack_from("<I", b, o)[0]


def extra_data_start(b: bytes) -> int:
    """Walk the fixed part of a ShellLink and return the ExtraData offset."""
    flags = u32(b, 0x14)
    off = 0x4C
    if flags & 0x00000001:  # HasLinkTargetIDList
        off += 2 + u16(b, off)
    if flags & 0x00000002:  # HasLinkInfo (size includes the size field)
        off += u32(b, off)
    for bit in (0x00000004, 0x00000008, 0x00000010, 0x00000020, 0x00000040):
        if flags & bit:  # StringData: CountCharacters + UTF-16 chars
            off += 2 + u16(b, off) * 2
    return off


def blocks(b: bytes):
    """Yield (offset, size, signature) for each ExtraData block."""
    p = extra_data_start(b)
    while p + 4 <= len(b):
        size = u32(b, p)
        if size < 4 or p + size > len(b):
            return
        sig = u32(b, p + 4) if size >= 8 else 0
        yield p, size, sig
        p += size


def find_terminal(b: bytes) -> int | None:
    for p, size, _ in blocks(b):
        if size < 4:
            return p
    return None


def build_sps(aumid: str) -> bytes:
    """One SerializedPropertyStorage holding PKEY_AppUserModel_ID."""
    text = (aumid + "\0").encode("utf-16-le")
    cb = len(aumid) + 1  # WCHARs including the NUL, for VT_LPWSTR
    entry = bytearray()
    entry += struct.pack("<I", 0)  # ValueSize, patched below
    entry += struct.pack("<I", PID)
    entry += bytes([0x00, VT_LPWSTR, 0x00, 0x00, 0x00])
    entry += struct.pack("<I", cb)
    entry += text
    entry += b"\x00\x00"
    struct.pack_into("<I", entry, 0, len(entry))

    sps = bytearray()
    sps += struct.pack("<I", 24 + len(entry) + 4)  # StorageSize
    sps += struct.pack("<I", SPS_VERSION)
    sps += FMTID
    sps += entry
    sps += TERMINAL  # per-storage terminator
    return bytes(sps)


def build_block(aumid: str) -> bytes:
    """A standalone PropertyStoreDataBlock (only used when the link has none)."""
    sps = build_sps(aumid)
    return struct.pack("<I", 8 + len(sps)) + struct.pack("<I", BLOCK_SIG) + sps


def read_aumid(b: bytes) -> str | None:
    """Return the AUMID stored in a real PKEY_AppUserModel_ID property, if any.

    Structural match only (FMTID + pid + string VT), so a random occurrence of
    the same text inside a path cannot false-positive.
    """
    for p, size, sig in blocks(b):
        if sig != BLOCK_SIG:
            continue
        q, end = p + 8, p + size
        while q + 24 <= end:
            ssize = u32(b, q)
            if ssize < 24 or q + ssize > end:
                break
            if u32(b, q + 4) == SPS_VERSION and b[q + 8 : q + 24] == FMTID:
                e = q + 24
                while e + 16 <= q + ssize:
                    vsize = u32(b, e)
                    if vsize < 16 or e + vsize > q + ssize:
                        break
                    if u32(b, e + 4) == PID and b[e + 9] in (VT_LPWSTR, VT_BSTR):
                        # cb means WCHARs for VT_LPWSTR, BYTES for VT_BSTR;
                        # don't trust it -- scan UTF-16 units to the first NUL.
                        raw = b[e + 17 : e + vsize]
                        units = []
                        for i in range(0, len(raw) - 1, 2):
                            ch = raw[i] | (raw[i + 1] << 8)
                            if ch == 0:
                                break
                            units.append(ch)
                        return "".join(chr(c) for c in units)
                    e += vsize
            q += ssize
    return None


def inject(data: bytes, aumid: str) -> bytes:
    """Insert/replace the AUMID SPS inside the FIRST PropertyStoreDataBlock."""
    sps = build_sps(aumid)
    for p, size, sig in blocks(data):
        if sig != BLOCK_SIG:
            continue
        payload = data[p + 8 : p + size]

        # Walk the SPS segments inside this block. The last 4 zero bytes are
        # the terminator; a wrong/stale AUMID segment is replaced in place.
        segs = []
        q = 0
        while q + 24 <= len(payload):
            ssize = u32(payload, q)
            if ssize < 24 or q + ssize > len(payload):
                break
            segs.append((q, q + ssize))
            q += ssize
        tail = payload[q:]  # normally b'\x00\x00\x00\x00'

        keep = []
        replaced = False
        for a, z in segs:
            seg = payload[a:z]
            is_ours = (
                u32(seg, 4) == SPS_VERSION
                and seg[8:24] == FMTID
                and b"\x05\x00\x00\x00" in seg[:32]  # pid 5
            )
            if is_ours:
                if not replaced:
                    keep.append(sps)
                    replaced = True
                # drop any duplicate AUMID segments
            else:
                keep.append(seg)
        if not replaced:
            keep.append(sps)

        new_payload = b"".join(keep) + tail
        new_block = struct.pack("<I", 8 + len(new_payload)) + struct.pack("<I", BLOCK_SIG) + new_payload
        return data[:p] + new_block + data[p + size :]

    # No PropertyStoreDataBlock at all: append one before the chain terminal.
    t = find_terminal(data)
    if t is None:
        raise ValueError("no ExtraData chain terminal found; refusing to write")
    return data[:t] + build_block(aumid) + data[t:]


def main() -> int:
    if len(sys.argv) < 4:
        print(__doc__)
        return 2
    mode, path, aumid = sys.argv[1:4]
    out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else path
    data = open(path, "rb").read()

    if mode == "check":
        found = read_aumid(data)
        print(f"{path}: size={len(data)} AUMID={found!r}")
        print(f"  matches {aumid!r}: {found == aumid}")
        return 0 if found == aumid else 1

    if mode != "inject":
        print(f"unknown mode: {mode}")
        return 2

    if read_aumid(data) == aumid:
        print(f"already has {aumid!r}; nothing to do")
        return 0
    result = inject(data, aumid)
    assert read_aumid(result) == aumid, "self-check failed"
    open(out, "wb").write(result)
    print(f"injected: {len(data)} -> {len(result)} bytes -> {out}")
    print(f"  AUMID now: {read_aumid(result)!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

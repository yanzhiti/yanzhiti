"""Parse .lnk binary structure down to the ExtraData block chain.

Pure forensics (read-only). The AUMID lives in a Serialized Property Storage
block ("SPS1") inside ExtraData. Once we know the exact block framing we can
inject it with plain TypeScript bytes in the main process -- no COM, no
PowerShell subprocess.

Usage: python parse-lnk-extradata.py <a.lnk> [b.lnk ...]
"""
from __future__ import annotations

import struct
import sys

# ShellLinkHeader LinkFlags bits
FLAGS = [
    (0x00000001, "HasLinkTargetIDList"),
    (0x00000002, "HasLinkInfo"),
    (0x00000004, "HasName"),
    (0x00000008, "HasRelativePath"),
    (0x00000010, "HasWorkingDir"),
    (0x00000020, "HasArguments"),
    (0x00000040, "HasIconLocation"),
    (0x00000080, "IsUnicode"),
]

BLOCK_SIGS = {
    0xA0000001: "EnvironmentVariableDataBlock",
    0xA0000002: "DarwinDataBlock",
    0xA0000003: "IconEnvironmentDataBlock",
    0xA0000004: "ShimDataBlock",
    0xA0000005: "PropertyStoreDataBlock",
    0xA0000006: "VistaAndAboveIDListDataBlock",
    0xA0000007: "VistaAndAboveIDListDataBlock2",
    0xA0000008: "VistaAndAboveIDListDataBlock3",
    0xA0000009: "KnownFolderDataBlock",
    0xA000000B: "PropertyStoreDataBlock2",
    0xA000000C: "SpecialFolderDataBlock",
}


def u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def parse(path):
    b = open(path, "rb").read()
    print(f"\n=== {path}  ({len(b)} bytes) ===")
    flags = u32(b, 0x14)
    print(f"HeaderSize=0x{u32(b,0):X} LinkFlags=0x{flags:08X}")
    print("  " + " ".join(n for bit, n in FLAGS if flags & bit))

    off = 0x4C
    if flags & 0x1:
        n = u16(b, off)
        print(f"LinkTargetIDList: size={n} @0x{off:X}")
        off += 2 + n
    if flags & 0x2:
        n = u32(b, off)
        print(f"LinkInfo: size={n} @0x{off:X}")
        off += n
    for bit, label in FLAGS[2:7]:
        if flags & bit:
            n = u16(b, off)
            s = b[off + 2 : off + 2 + n * 2].decode("utf-16-le", "replace")
            print(f"StringData[{label}]: {n} WCHAR @0x{off:X} = {s!r}")
            off += 2 + n * 2

    print(f"ExtraData starts @0x{off:X}, {len(b)-off} bytes remaining")
    print("  first 64 bytes: " + b[off : off + 64].hex(" "))

    # Block chain: [BlockSize:4][BlockSignature:4][payload...]
    # MS-SHLLINK: BlockSize includes the BlockSize field itself.
    p = off
    idx = 0
    while p + 4 <= len(b):
        size = u32(b, p)
        if size < 4:
            print(f"  [{idx}] TerminalBlock size={size} @0x{p:X}")
            p += 4
            break
        if p + size > len(b):
            print(f"  [{idx}] OVERRUN size={size} @0x{p:X} (only {len(b)-p} left)")
            break
        sig = u32(b, p + 4) if size >= 8 else 0
        print(
            f"  [{idx}] @0x{p:X} size={size} sig=0x{sig:08X}"
            f" {BLOCK_SIGS.get(sig, '')}"
        )
        payload = b[p + 8 : p + size]
        print(f"        payload ({len(payload)}B): {payload[:56].hex(' ')}")
        if sig in (0xA0000005, 0xA000000B):
            parse_property_store(payload, p + 8)
        p += size
        idx += 1
    print(f"  end @0x{p:X}; trailing {len(b)-p} bytes: {b[p:p+16].hex(' ')}")


def parse_property_store(payload, base):
    """Serialized Property Storage: [StorageSize:4][Version:4='SPS1'][FMTID:16][entries]"""
    o = 0
    while o + 24 <= len(payload):
        ssize = u32(payload, o)
        ver = u32(payload, o + 4)
        print(f"        SPS @0x{base+o:X}: size={ssize} version=0x{ver:08X}")
        if ver != 0x53505331 or ssize < 24 or o + ssize > len(payload):
            print("        (not SPS1 / bad size, stop)")
            break
        fmt = payload[o + 8 : o + 24]
        g = struct.unpack("<IHH", fmt[:8])
        fmtid = f"{{{g[0]:08X}-{g[1]:04X}-{g[2]:04X}-{fmt[8:10].hex().upper()}-{fmt[10:16].hex().upper()}}}"
        print(f"          FMTID={fmtid}")
        e = o + 24
        end = o + ssize
        while e + 4 <= end:
            vsize = u32(payload, e)
            if vsize == 0 or e + vsize > end:
                print(f"          entry @0x{base+e:X}: terminator/odd size={vsize}")
                break
            pid = u32(payload, e + 4) if e + 8 <= end else 0
            # entry: [ValueSize:4][Pid:4][Reserved:1][Type:1][Padding:2][value]
            typ = u8(payload, e + 9) if e + 10 <= end else 0
            print(
                f"          entry @0x{base+e:X}: size={vsize} pid={pid} type={typ}"
                f" raw={payload[e:e+min(vsize,32)].hex(' ')}"
            )
            if typ == 0x1F:  # VT_LPWSTR
                # [cb:4][UTF-16LE bytes]
                cb = u32(payload, e + 12) if e + 16 <= end else 0
                s = payload[e + 16 : e + 16 + cb].decode("utf-16-le", "replace")
                print(f"            VT_LPWSTR cb={cb} text={s!r}")
            e += vsize
        o += ssize


def u8(b, o):
    return b[o]


if __name__ == "__main__":
    for p in sys.argv[1:]:
        try:
            parse(p)
        except Exception as exc:  # noqa: BLE001
            print(f"{p}: ERROR {exc}")

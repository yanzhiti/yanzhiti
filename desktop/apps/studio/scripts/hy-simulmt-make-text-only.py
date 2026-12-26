"""
手动写 GGUF 二进制文件，从原始 GGUF 提取 LLM 张量（766 个），
移除音频编码器（a.* + mm.a.*）和 clip.* 元数据。
用分块 write 代替 tofile 避免 Windows memmap tofile 问题。
"""
import os, struct, time
import numpy as np
import gguf

HOME = os.path.expanduser("~")
SRC = os.path.normpath(os.path.join(
    HOME, ".lmstudio", "models", "tencent", "Hy-SimulMT-30B-A3B-Interleave-GGUF",
    "Hy-SimulMT-30B-A3B-Interleave-Q4_K_M.gguf",
))
DST = os.path.normpath(os.path.join(
    HOME, ".lmstudio", "models", "tencent", "Hy-SimulMT-30B-A3B-Interleave-GGUF",
    "Hy-SimulMT-30B-A3B-Interleave-Q4_K_M-text-only.gguf",
))

VT = gguf.GGUFValueType
ALIGNMENT = gguf.GGUF_DEFAULT_ALIGNMENT
CHUNK = 64 * 1024 * 1024


def extract_scalar(vtype, part):
    if vtype == VT.STRING:
        return bytes(part).decode("utf-8")
    if vtype == VT.BOOL:
        return bool(np.asarray(part).item())
    if vtype in (VT.FLOAT32, VT.FLOAT64):
        return float(np.asarray(part).item())
    return int(np.asarray(part).item())


def extract_value(field):
    types = field.types
    if len(types) == 1:
        return extract_scalar(types[0], field.parts[field.data[0]])
    elem_type = types[1]
    return [extract_scalar(elem_type, field.parts[idx]) for idx in field.data]


def write_string(buf, s):
    if isinstance(s, str):
        s = s.encode("utf-8")
    buf += struct.pack("<Q", len(s))
    buf += s


def write_value(buf, vtype, val):
    if vtype == VT.UINT8:
        buf += struct.pack("<B", val)
    elif vtype == VT.INT8:
        buf += struct.pack("<b", val)
    elif vtype == VT.UINT16:
        buf += struct.pack("<H", val)
    elif vtype == VT.INT16:
        buf += struct.pack("<h", val)
    elif vtype == VT.UINT32:
        buf += struct.pack("<I", val)
    elif vtype == VT.INT32:
        buf += struct.pack("<i", val)
    elif vtype == VT.UINT64:
        buf += struct.pack("<Q", val)
    elif vtype == VT.INT64:
        buf += struct.pack("<q", val)
    elif vtype == VT.FLOAT32:
        buf += struct.pack("<f", val)
    elif vtype == VT.FLOAT64:
        buf += struct.pack("<d", val)
    elif vtype == VT.BOOL:
        buf += struct.pack("<B", 1 if val else 0)
    elif vtype == VT.STRING:
        write_string(buf, val)


def main():
    print(f"1. 读取原始 GGUF: {os.path.basename(SRC)}")
    t0 = time.time()
    r = gguf.GGUFReader(SRC, mode="r")
    print(f"   {len(r.tensors)} tensors, {len(r.fields)} fields ({time.time()-t0:.1f}s)")

    llm_tensors = []
    for t in r.tensors:
        nm = t.name.decode() if isinstance(t.name, bytes) else t.name
        if not (nm.startswith("a.") or nm.startswith("mm.a.")):
            llm_tensors.append(t)
    print(f"   LLM tensors: {len(llm_tensors)}")

    non_clip = {k: v for k, v in r.fields.items()
                if not k.startswith("clip.") and not k.startswith("GGUF.")}
    print(f"   non-clip fields: {len(non_clip)}")

    print(f"\n2. 构建并写入 text-only GGUF: {os.path.basename(DST)}")
    t0 = time.time()

    kv_buf = bytearray()
    for key in sorted(non_clip.keys()):
        field = non_clip[key]
        types = field.types
        val = extract_value(field)
        write_string(kv_buf, key)
        if len(types) == 1:
            kv_buf += struct.pack("<I", types[0].value)
            write_value(kv_buf, types[0], val)
        else:
            elem_type = types[1]
            kv_buf += struct.pack("<I", VT.ARRAY.value)
            kv_buf += struct.pack("<I", elem_type.value)
            kv_buf += struct.pack("<Q", len(val))
            for v in val:
                write_value(kv_buf, elem_type, v)

    tensor_infos = []
    cur_offset = 0
    for t in llm_tensors:
        nm = t.name.decode() if isinstance(t.name, bytes) else t.name
        shape = list(t.shape)
        nbytes = t.data.nbytes
        info_buf = bytearray()
        write_string(info_buf, nm)
        info_buf += struct.pack("<I", len(shape))
        for d in shape:
            info_buf += struct.pack("<Q", d)
        info_buf += struct.pack("<I", t.tensor_type.value)
        info_buf += struct.pack("<Q", cur_offset)
        tensor_infos.append(info_buf)
        cur_offset += nbytes
        pad = (ALIGNMENT - (cur_offset % ALIGNMENT)) % ALIGNMENT
        cur_offset += pad

    with open(DST, "wb") as fout:
        fout.write(b"GGUF")
        fout.write(struct.pack("<I", 3))
        fout.write(struct.pack("<Q", len(llm_tensors)))
        fout.write(struct.pack("<Q", len(non_clip)))
        fout.write(kv_buf)
        for info in tensor_infos:
            fout.write(info)
        data_start = fout.tell()
        pad = (ALIGNMENT - (data_start % ALIGNMENT)) % ALIGNMENT
        if pad:
            fout.write(b"\x00" * pad)
        for i, t in enumerate(llm_tensors):
            data = t.data
            for start in range(0, len(data), CHUNK):
                fout.write(bytes(data[start:start + CHUNK]))
            nbytes = t.data.nbytes
            pad = (ALIGNMENT - (fout.tell() % ALIGNMENT)) % ALIGNMENT
            if pad:
                fout.write(b"\x00" * pad)
            if (i + 1) % 100 == 0:
                print(f"     {i+1}/{len(llm_tensors)}...")

    total = os.path.getsize(DST)
    print(f"   完成 ({time.time()-t0:.1f}s), 大小: {total/1e9:.2f} GB")


if __name__ == "__main__":
    main()
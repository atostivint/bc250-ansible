#!/usr/bin/env python3
"""Build the filtered SelfForge-35B gen-3.2 LoRA GGUF without torch.

Reproduces the output of upstream llama.cpp convert_lora_to_gguf.py at commit
e985837fb173 (Qwen4ExpTextModel LoRA path) followed by filtering to the base
Qwen4-35B-A3B IQ1_S tensor names. Pure Python standard library: safetensors
F32 -> GGUF F16, GGUF header parsing/writing; no torch/transformers/gguf/numpy.

Usage:
  selfforge_lora_build.py --adapter adapter.safetensors \
      --base-shard shard1.gguf --base-shard shard2.gguf \
      --output out.gguf --expected-sha256 <sha> \
      [--expected-tensors 668] [--expected-size 197546528]
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import os
import re
import struct
import sys
import tempfile

GGUF_MAGIC = b"GGUF"
GGUF_VERSION = 3
ALIGNMENT = 32
GGML_TYPE_F16 = 1

GGUF_VALUE_STRING = 8
GGUF_VALUE_UINT32 = 4
GGUF_VALUE_FLOAT32 = 6

# Qwen4-35B-A3B linear-attention layout, used by the upstream
# _LinearAttentionVReorderBase reorder on linear_attn.out_proj.
LINEAR_KEY_HEADS = 16
LINEAR_VALUE_HEADS = 32
LINEAR_VALUE_HEAD_DIM = 128
INDEXER_Q_ROWS = 4 * 128  # indexer_n_heads * indexer_head_dim

PREFIX = "base_model.model.model.language_model."

# HF submodule after `layers.N.` -> GGUF root name without `.weight`.
LAYER_MAP = {
    "attn_hyper_connection.block_inject_weight": "hc_attn_inject",
    "attn_hyper_connection.input_mix_weight_down": "hc_attn_down",
    "attn_hyper_connection.input_mix_weight_up": "hc_attn_up",
    "linear_attn.in_proj_qkv": "attn_qkv",
    "linear_attn.in_proj_z": "attn_gate",
    "linear_attn.in_proj_a": "ssm_alpha",
    "linear_attn.in_proj_b": "ssm_beta",
    "linear_attn.out_proj": "ssm_out",
    "mlp.shared_expert.down_proj": "ffn_down_shexp",
    "mlp.shared_expert.gate_proj": "ffn_gate_shexp",
    "mlp.shared_expert.up_proj": "ffn_up_shexp",
    "mlp.shared_expert_gate": "ffn_gate_inp_shexp",
    "mlp_hyper_connection.block_inject_weight": "hc_ffn_inject",
    "mlp_hyper_connection.input_mix_weight_down": "hc_ffn_down",
    "mlp_hyper_connection.input_mix_weight_up": "hc_ffn_up",
    "ple.key_proj": "ple_key",
    "ple.value_proj": "ple_value",
    "self_attn.q_proj": "attn_q",
    "self_attn.k_proj": "attn_k",
    "self_attn.v_proj": "attn_v",
    "self_attn.o_proj": "attn_output",
}
TOP_MAP = {
    "hyper_connection_mixer.input_mix_weight_down": "output_hc_down.weight",
    "hyper_connection_mixer.input_mix_weight_up": "output_hc_up.weight",
}
INDEXER = "self_attn.indexer.index_qk_proj"


def read_file_prefix(path: str, nbytes: int) -> bytes:
    with open(path, "rb") as fh:
        return fh.read(nbytes)


def read_str(buf: bytes, off: int) -> tuple[str, int]:
    (ln,) = struct.unpack_from("<Q", buf, off)
    off += 8
    return buf[off : off + ln].decode("utf-8"), off + ln


def skip_value(buf: bytes, off: int, vtype: int) -> int:
    if vtype == GGUF_VALUE_STRING:
        _, off = read_str(buf, off)
        return off
    if vtype == 9:  # ARRAY
        (atype,) = struct.unpack_from("<I", buf, off)
        off += 4
        (n,) = struct.unpack_from("<Q", buf, off)
        off += 8
        if atype in (0, 1, 7):
            return off + n
        if atype in (2, 3):
            return off + 2 * n
        if atype in (4, 5, 6):
            return off + 4 * n
        if atype in (10, 11, 12):
            return off + 8 * n
        for _ in range(n):
            off = skip_value(buf, off, atype)
        return off
    sizes = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
    return off + sizes[vtype]


def base_tensor_names(path: str) -> set[str]:
    """Read tensor names from a local GGUF shard header (first 64 MiB)."""
    buf = read_file_prefix(path, 64 << 20)
    if buf[:4] != GGUF_MAGIC:
        raise ValueError(f"{path}: not a GGUF file")
    n_tensors, n_kv = struct.unpack_from("<QQ", buf, 8)
    off = 24
    for _ in range(n_kv):
        _, off = read_str(buf, off)
        (vtype,) = struct.unpack_from("<I", buf, off)
        off += 4
        off = skip_value(buf, off, vtype)
    names: set[str] = set()
    for _ in range(n_tensors):
        name, off = read_str(buf, off)
        (nd,) = struct.unpack_from("<I", buf, off)
        off += 4 + 8 * nd + 4 + 8
        names.add(name)
    return names


def pack_gguf_string(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def f32_to_f16_bytes(values: array.array) -> bytes:
    out = bytearray()
    chunk = 1 << 18
    for start in range(0, len(values), chunk):
        part = values[start : start + chunk]
        out += struct.pack(f"<{len(part)}e", *part)
    return bytes(out)


def reorder_v_index(n: int) -> list[int]:
    if n != LINEAR_VALUE_HEADS * LINEAR_VALUE_HEAD_DIM:
        raise ValueError(f"unexpected linear out_proj input dim {n}")
    vpk = LINEAR_VALUE_HEADS // LINEAR_KEY_HEADS
    arr = array.array("I", range(n))
    # arange(n).reshape(k, vpk, hd).permute(1, 0, 2).reshape(n)
    out: list[int] = []
    for vi in range(vpk):
        for ki in range(LINEAR_KEY_HEADS):
            start = ki * vpk * LINEAR_VALUE_HEAD_DIM + vi * LINEAR_VALUE_HEAD_DIM
            out.extend(arr[start : start + LINEAR_VALUE_HEAD_DIM])
    return out


def transform(matrix: array.array, rows: int, cols: int, reorder: bool) -> array.array:
    if not reorder:
        return matrix
    idx = reorder_v_index(cols)
    out = array.array("f")
    for r in range(rows):
        row = matrix[r * cols : (r + 1) * cols]
        out.extend(row[i] for i in idx)
    return out


class Safetensors:
    def __init__(self, path: str):
        self.path = path
        with open(path, "rb") as fh:
            (n,) = struct.unpack("<Q", fh.read(8))
            header = json.loads(fh.read(n))
        self.data_start = 8 + n
        self.header = header
        self.order: list[str] = []
        self.pairs: dict[str, dict[str, str]] = {}
        for key in header:
            if key == "__metadata__":
                continue
            m = re.match(r"^(.*)\.lora_([AB])\.weight$", key)
            if not m:
                raise ValueError(f"unexpected safetensors tensor {key!r}")
            root, which = m.groups()
            if root not in self.pairs:
                self.order.append(root)
                self.pairs[root] = {}
            self.pairs[root][which] = key

    def tensor(self, key: str, fh=None) -> tuple[array.array, int, int]:
        meta = self.header[key]
        if meta["dtype"] != "F32":
            raise ValueError(f"{key}: expected F32, got {meta['dtype']}")
        shape = meta["shape"]
        if len(shape) != 2:
            raise ValueError(f"{key}: expected 2-D tensor, got {shape}")
        s0, s1 = meta["data_offsets"]
        own = fh is None
        if own:
            fh = open(self.path, "rb")
        try:
            fh.seek(self.data_start + s0)
            raw = fh.read(s1 - s0)
        finally:
            if own:
                fh.close()
        arr = array.array("f")
        arr.frombytes(raw)
        if sys.byteorder != "little":
            arr.byteswap()
        if len(arr) != shape[0] * shape[1]:
            raise ValueError(f"{key}: truncated data")
        return arr, shape[0], shape[1]


def gguf_root_targets(root: str, shard_names: set[str]):
    """Yield (gguf_root, spec) in HF order; spec says how to slice data."""
    if not root.startswith(PREFIX):
        raise ValueError(f"unexpected tensor root {root!r}")
    tail = root[len(PREFIX) :]
    if tail in TOP_MAP:
        target = TOP_MAP[tail]
        if target in shard_names:
            yield target, {"kind": "pair"}
        return
    m = re.match(r"^layers\.(\d+)\.(.+)$", tail)
    if not m:
        raise ValueError(f"unmapped tensor root {root!r}")
    layer, sub = m.group(1), m.group(2)
    if sub == INDEXER:
        nq = INDEXER_Q_ROWS
        q_target = f"blk.{layer}.indexer.q_proj.weight"
        k_target = f"blk.{layer}.indexer.k_proj.weight"
        if q_target in shard_names:
            yield q_target, {"kind": "indexer_q", "nq": nq}
        if k_target in shard_names:
            yield k_target, {"kind": "indexer_k", "nq": nq}
        return
    if sub not in LAYER_MAP:
        raise ValueError(f"unmapped tensor root {root!r}")
    target = f"blk.{layer}.{LAYER_MAP[sub]}.weight"
    if target in shard_names:
        yield target, {"kind": "pair", "reorder": sub == "linear_attn.out_proj"}


def convert(adapter_path: str, base_names: set[str], out_path: str):
    st = Safetensors(adapter_path)
    tensors: list[tuple[str, tuple[int, ...], bytes]] = []
    with open(adapter_path, "rb") as fh:
        for root in st.order:
            pair = st.pairs[root]
            if set(pair) != {"A", "B"}:
                raise ValueError(f"{root}: incomplete LoRA pair {sorted(pair)}")
            targets = list(gguf_root_targets(root, base_names))
            if not targets:
                continue
            a, ar, ac = st.tensor(pair["A"], fh)
            b, br, bc = st.tensor(pair["B"], fh)
            for target, spec in targets:
                a_part = a
                if spec.get("reorder"):
                    a_part = transform(a, ar, ac, True)
                b_part = b
                b_rows = br
                if spec["kind"] == "indexer_q":
                    n = spec["nq"] * bc
                    b_part = b[:n]
                    b_rows = spec["nq"]
                elif spec["kind"] == "indexer_k":
                    n = spec["nq"] * bc
                    b_part = b[n:]
                    b_rows = br - spec["nq"]
                # GGUF stores dims reversed (ne0 = last HF dim).
                tensors.append((target + ".lora_a", (ac, ar), f32_to_f16_bytes(a_part)))
                tensors.append((target + ".lora_b", (bc, b_rows), f32_to_f16_bytes(b_part)))
    write_gguf(out_path, tensors)
    return tensors


def write_gguf(path: str, tensors: list[tuple[str, tuple[int, ...], bytes]]) -> None:
    kvs = [
        ("general.architecture", GGUF_VALUE_STRING, "qwen4exp"),
        ("general.type", GGUF_VALUE_STRING, "adapter"),
        ("adapter.type", GGUF_VALUE_STRING, "lora"),
        ("general.name", GGUF_VALUE_STRING, "SelfForge-35B-gen3.2-LoRA"),
        ("adapter.lora.alpha", GGUF_VALUE_FLOAT32, 128.0),
        ("general.quantization_version", GGUF_VALUE_UINT32, 2),
    ]
    head = bytearray()
    head += GGUF_MAGIC
    head += struct.pack("<IQQ", GGUF_VERSION, len(tensors), len(kvs))
    for key, vtype, value in kvs:
        head += pack_gguf_string(key)
        head += struct.pack("<I", vtype)
        if vtype == GGUF_VALUE_STRING:
            head += pack_gguf_string(value)
        elif vtype == GGUF_VALUE_FLOAT32:
            head += struct.pack("<f", value)
        elif vtype == GGUF_VALUE_UINT32:
            head += struct.pack("<I", value)
        else:
            raise ValueError(vtype)
    offsets = []
    cur = 0
    for name, dims, data in tensors:
        offsets.append(cur)
        head += pack_gguf_string(name)
        head += struct.pack("<I", len(dims))
        head += struct.pack("<" + "Q" * len(dims), *dims)
        head += struct.pack("<IQ", GGML_TYPE_F16, cur)
        cur += len(data)
        if cur % ALIGNMENT:
            cur += ALIGNMENT - (cur % ALIGNMENT)
    head += b"\x00" * ((-len(head)) % ALIGNMENT)
    tmp_fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(tmp_fd, "wb") as out:
            out.write(head)
            for offset, (_, _, data) in zip(offsets, tensors):
                target = len(head) + offset
                if out.tell() != target:
                    out.write(b"\x00" * (target - out.tell()))
                out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(8 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--adapter", required=True)
    ap.add_argument("--base-shard", action="append", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--expected-sha256", required=True)
    ap.add_argument("--expected-tensors", type=int, default=668)
    ap.add_argument("--expected-size", type=int, default=197546528)
    args = ap.parse_args()

    base_names: set[str] = set()
    for shard in args.base_shard:
        base_names |= base_tensor_names(shard)
    if not base_names:
        raise SystemExit("no base tensor names read")
    os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
    tensors = convert(args.adapter, base_names, args.output)
    if len(tensors) != args.expected_tensors:
        raise SystemExit(f"expected {args.expected_tensors} tensors, got {len(tensors)}")
    size = os.path.getsize(args.output)
    if args.expected_size and size != args.expected_size:
        raise SystemExit(f"expected {args.expected_size} bytes, got {size}")
    digest = sha256_file(args.output)
    if digest != args.expected_sha256:
        raise SystemExit(f"sha256 mismatch: {digest} != {args.expected_sha256}")
    print(f"built {args.output}: {len(tensors)} tensors, {size} bytes, sha256 {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

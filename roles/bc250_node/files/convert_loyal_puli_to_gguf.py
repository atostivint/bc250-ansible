#!/usr/bin/env python3
"""Convert LoyalAI/Loyal-Puli-30B (glimmer-ternary-v2) directly to Hadamard-Q2_K GGUF.

Preserves the rotated Hadamard-512 ternary weights without unfolding or double
quantization by packing each pair of 128-weight ternary blocks (with 16-weight
gain sub-blocks) directly into GGML_TYPE_Q2_K (2.625 bpw, ~9.5 GiB total) and
attaching each weight's exact per-channel `<name>.hadamard_d` vector for
llama.cpp's Vulkan FWHT (`prism.hadamard.sign_mode = "per_weight"`).

Usage (requires numpy, safetensors, gguf):
    python convert_loyal_puli_to_gguf.py \\
        --input-dir /path/to/Loyal-Puli-30B \\
        --output /var/lib/bc250/models/Loyal-Puli-30B-Hadamard-Q2_K.gguf
"""

from __future__ import annotations

import argparse
import json
import math
import struct
from pathlib import Path

GAIN_LUT = (0.62, 0.86, 1.12, 1.48)
QK_K = 256
BLOCK_Q2_K_BYTES = 84  # 16 scales + 64 qs + 2 d (f16) + 2 dmin (f16)

TERNARY_PROJECTIONS = (
    ("self_attn.q_proj.weight", "attn_q.weight"),
    ("self_attn.gate_proj.weight", "attn_gate.weight"),
    ("self_attn.o_proj.weight", "attn_output.weight"),
    ("mlp.gate_proj.weight", "ffn_gate.weight"),
    ("mlp.up_proj.weight", "ffn_up.weight"),
    ("mlp.down_proj.weight", "ffn_down.weight"),
)


def unpack_base3_trits(packed_bytes: bytes, n_weights: int) -> list[int]:
    """Decode base-3 packed bytes (5 trits/byte) into {-1, 0, +1}."""
    out: list[int] = []
    for b in packed_bytes:
        v = b
        for _ in range(5):
            out.append((v % 3) - 1)
            v //= 3
            if len(out) == n_weights:
                return out
    return out[:n_weights]


def pack_ternary_block256_to_q2_k(
    trits256: list[int],
    sb_scales16: list[float],
) -> bytes:
    """Pack 256 trits in {-1, 0, +1} with 16 sub-block scales into one 84-byte block_q2_K.

    Each sub-block j (16 weights) has effective weight:
        w = sb_scales16[j] * trit = sb_scales16[j] * (q - 1) = sc_eff * q - sc_eff
    where q = trit + 1 in {0, 1, 2}. Setting d = dmin = max(sb_scales16) / 15 and
    sc = m = round(sb_scales16[j] / d) in 0..15 maps directly to Q2_K's
    `d * sc * q - dmin * m`.
    """
    if len(trits256) != QK_K or len(sb_scales16) != 16:
        raise ValueError("expected 256 trits and 16 sub-block scales")

    max_s = max((abs(s) for s in sb_scales16), default=0.0)
    d = max_s / 15.0 if max_s > 0.0 else 0.0
    scales = bytearray(16)
    for sb, s in enumerate(sb_scales16):
        q_sc = min(15, max(0, int(round(s / d)))) if d > 0.0 else 0
        scales[sb] = q_sc | (q_sc << 4)  # sc in low nibble, m == sc in high nibble

    qs = bytearray(64)
    for grp in range(2):  # 2 groups of 128 weights (32 bytes each)
        base_q = grp * 32
        base_w = grp * 128
        for shift_idx in range(4):  # 4 shifts (0, 2, 4, 6), 32 weights per shift
            shift = shift_idx * 2
            w_off = base_w + shift_idx * 32
            for l_idx in range(32):
                q_val = trits256[w_off + l_idx] + 1  # -1->0, 0->1, +1->2
                qs[base_q + l_idx] |= (q_val & 3) << shift

    return bytes(scales) + bytes(qs) + struct.pack("<ee", d, d)


def dequant_q2_k_block256(block: bytes) -> list[float]:
    """Reference dequantizer matching ggml's dequantize_row_q2_K."""
    if len(block) != BLOCK_Q2_K_BYTES:
        raise ValueError(f"expected {BLOCK_Q2_K_BYTES} bytes, got {len(block)}")
    scales = block[:16]
    qs = block[16:80]
    d, dmin = struct.unpack_from("<ee", block, 80)

    out = [0.0] * QK_K
    is_idx = 0
    for grp in range(2):
        base_q = grp * 32
        base_w = grp * 128
        for shift_idx in range(4):
            shift = shift_idx * 2
            w_off = base_w + shift_idx * 32
            for half in range(2):  # 2 sub-blocks of 16 weights
                sc_byte = scales[is_idx]
                is_idx += 1
                dl = d * (sc_byte & 0xF)
                ml = dmin * (sc_byte >> 4)
                for l_idx in range(16):
                    q_val = (qs[base_q + half * 16 + l_idx] >> shift) & 3
                    out[w_off + half * 16 + l_idx] = dl * q_val - ml
    return out


def pack_ternary_matrix_to_q2_k_np(code_u8, scale_u8, gain_u8, row_f16):
    """Vectorized NumPy packer for a full [n_out, n_in] Loyal-Puli ternary matrix."""
    import numpy as np

    n_out, n_blk128 = scale_u8.shape
    n_in = n_blk128 * 128
    if n_in % QK_K != 0:
        raise ValueError(f"n_in={n_in} must be divisible by {QK_K}")
    n_blk256 = n_in // QK_K

    # Decode base-3 trits -> q in {0, 1, 2}
    divs = np.array([1, 3, 9, 27, 81], dtype=np.uint16)
    q_all = ((code_u8.astype(np.uint16)[:, None] // divs[None, :]) % 3).reshape(-1)[: n_out * n_in]
    q_all = q_all.astype(np.uint8).reshape(n_out, n_blk256, 2, 4, 32)

    # Pack 2-bit quants into qs [n_out, n_blk256, 64]
    qs = (
        q_all[:, :, :, 0, :]
        | (q_all[:, :, :, 1, :] << 2)
        | (q_all[:, :, :, 2, :] << 4)
        | (q_all[:, :, :, 3, :] << 6)
    ).reshape(n_out, n_blk256, 64)

    # Decode 16-weight gain indices and block-128 log-scales
    lut = np.array(GAIN_LUT, dtype=np.float32)
    gi = np.stack([(gain_u8 >> (2 * i)) & 3 for i in range(4)], axis=-1).reshape(n_out, n_blk128, 8)
    gains = lut[gi]  # [n_out, n_blk128, 8]
    sc128 = np.exp2((scale_u8.astype(np.float32) - 128.0) / 24.0) * row_f16.astype(np.float32)
    sb_scales = (sc128[:, :, None] * gains).reshape(n_out, n_blk256, 16)

    max_s = np.max(sb_scales, axis=-1, keepdims=True)
    d = np.where(max_s > 0.0, max_s / 15.0, 0.0).astype(np.float16)
    d_f32 = d.astype(np.float32)
    q_sc = np.where(d_f32 > 0.0, np.clip(np.rint(sb_scales / np.where(d_f32 > 0.0, d_f32, 1.0)), 0, 15), 0).astype(
        np.uint8
    )
    scales_packed = q_sc | (q_sc << 4)  # [n_out, n_blk256, 16]

    d_bytes = np.repeat(d, 2, axis=-1).view(np.uint8).reshape(n_out, n_blk256, 4)
    blocks = np.concatenate([scales_packed, qs, d_bytes], axis=-1)
    return np.ascontiguousarray(blocks).reshape(n_out, n_blk256 * BLOCK_Q2_K_BYTES)


def _hadamard_512_np():
    import numpy as np

    h = np.ones((1, 1), dtype=np.float32)
    for _ in range(9):
        h = np.block([[h, h], [h, -h]])
    return h / math.sqrt(512.0)


def _unpack_non_ternary_np(q, s, d_vec, is_embed: bool, h512):
    import numpy as np

    if q.dtype == np.int8:
        w = (q.astype(np.float32).reshape(*s.shape, -1) * s.astype(np.float32)[..., None]).reshape(q.shape[0], -1)
    elif is_embed:
        a = q.reshape(q.shape[0], -1, 3).astype(np.int32)
        y = a[:, :, 0] | (a[:, :, 1] << 8) | (a[:, :, 2] << 16)
        unpacked = np.stack([(y >> (3 * i)) & 7 for i in range(8)], axis=-1).reshape(q.shape[0], -1).astype(np.float32)
        w = ((unpacked - 3.5).reshape(*s.shape, -1) * s.astype(np.float32)[..., None]).reshape(q.shape[0], -1)
    else:
        unpacked = np.stack([q & 15, q >> 4], axis=-1).reshape(q.shape[0], -1).astype(np.float32)
        w = ((unpacked - 7.5).reshape(*s.shape, -1) * s.astype(np.float32)[..., None]).reshape(q.shape[0], -1)

    if d_vec is not None:
        w = (w.reshape(-1, 512) @ h512).reshape(w.shape) * d_vec.astype(np.float32)
    return w


def convert_checkpoint(input_dir: Path, output_path: Path) -> None:
    """Convert a local LoyalAI/Loyal-Puli-30B directory into a Hadamard-Q2_K GGUF."""
    import gguf
    import numpy as np
    from safetensors import safe_open

    cfg = json.loads((input_dir / "config.json").read_text(encoding="utf-8"))
    tc = cfg["text_config"]
    n_layer = int(tc["num_hidden_layers"])
    n_embd = int(tc["hidden_size"])
    n_ff = int(tc["intermediate_size"])
    n_head = int(tc["num_attention_heads"])
    n_head_kv = int(tc["num_key_value_heads"])
    head_dim = int(tc["head_dim"])
    qk_scale = float(tc["qk_scale_factor"])

    writer = gguf.GGUFWriter(str(output_path), arch="muse_glimmer")
    writer.add_name("Loyal-Puli-30B-Hadamard-Q2_K")
    writer.add_context_length(int(tc["max_position_embeddings"]))
    writer.add_embedding_length(n_embd)
    writer.add_feed_forward_length(n_ff)
    writer.add_block_count(n_layer)
    writer.add_head_count(n_head)
    writer.add_head_count_kv(n_head_kv)
    writer.add_key_length(head_dim)
    writer.add_value_length(head_dim)
    writer.add_layer_norm_rms_eps(float(tc["rms_norm_eps"]))
    writer.add_rope_freq_base(float(tc["rope_parameters"]["rope_theta"]))
    writer.add_uint32("muse_glimmer.attention.sliding_window", int(tc["sliding_window"]))
    writer.add_float32("muse_glimmer.final_logit_softcapping", float(tc["final_logit_softcapping"]))
    writer.add_float32("muse_glimmer.logit_scale", float(tc["output_multiplier"]))
    writer.add_uint32("general.file_type", gguf.LlamaFileType.MOSTLY_Q2_K)

    folded_names = [f"blk.{i}.{gguf_name}" for i in range(n_layer) for _, gguf_name in TERNARY_PROJECTIONS]
    writer.add_uint32("prism.hadamard.version", 1)
    writer.add_uint32("prism.hadamard.block_size", 512)
    writer.add_string("prism.hadamard.transform", "normalized-sylvester-walsh-hadamard")
    writer.add_string("prism.hadamard.axis", "input-last-dimension")
    writer.add_string("prism.hadamard.sign_mode", "per_weight")
    writer.add_array("prism.hadamard.weight_names", folded_names)

    # Tokenizer (HuggingFace tokenizer.json)
    tok_json = json.loads((input_dir / "tokenizer.json").read_text(encoding="utf-8"))
    vocab = tok_json["model"]["vocab"]
    tokens = [""] * len(vocab)
    for tok, idx in vocab.items():
        tokens[idx] = tok
    writer.add_tokenizer_model("gpt2")
    writer.add_token_list(tokens)
    writer.add_token_merges(tok_json["model"].get("merges", []))
    writer.add_bos_token_id(int(tc["bos_token_id"]))
    writer.add_eos_token_id(int(tc["eos_token_id"]))
    chat_tpl = input_dir / "chat_template.jinja"
    if chat_tpl.is_file():
        writer.add_chat_template(chat_tpl.read_text(encoding="utf-8"))

    h512 = _hadamard_512_np()

    # Embeddings & LM head (unfolded into Q4_K)
    with safe_open(str(input_dir / "embedding.st"), framework="numpy") as f:
        emb = _unpack_non_ternary_np(
            f.get_tensor("model.language_model.embed_tokens.weight.q"),
            f.get_tensor("model.language_model.embed_tokens.weight.s"),
            f.get_tensor("model.language_model.embed_tokens.weight.d"),
            is_embed=True,
            h512=h512,
        )
    writer.add_tensor("token_embd.weight", gguf.quants.quantize(emb, gguf.GGMLQuantizationType.Q4_K))

    with safe_open(str(input_dir / "head.st"), framework="numpy") as f:
        norm = f.get_tensor("model.language_model.norm.weight").astype(np.float32) + 1.0
        writer.add_tensor("output_norm.weight", norm)
        head = _unpack_non_ternary_np(
            f.get_tensor("lm_head.weight.q"),
            f.get_tensor("lm_head.weight.s"),
            f.get_tensor("lm_head.weight.d"),
            is_embed=False,
            h512=h512,
        )
    writer.add_tensor("output.weight", gguf.quants.quantize(head, gguf.GGMLQuantizationType.Q4_K))

    scales_f = safe_open(str(input_dir / "scales.st"), framework="numpy")
    q_norm_vec = np.full((head_dim,), qk_scale, dtype=np.float32)
    k_norm_vec = np.ones((head_dim,), dtype=np.float32)

    for i in range(n_layer):
        layer_f = safe_open(str(input_dir / f"layer-{i:02d}.st"), framework="numpy")
        writer.add_tensor(f"blk.{i}.attn_norm.weight", scales_f.get_tensor(f"{i}.input_layernorm.weight").astype(np.float32) + 1.0)
        writer.add_tensor(f"blk.{i}.attn_post_norm.weight", scales_f.get_tensor(f"{i}.post_attention_layernorm.weight").astype(np.float32) + 1.0)
        writer.add_tensor(f"blk.{i}.ffn_norm.weight", scales_f.get_tensor(f"{i}.pre_feedforward_layernorm.weight").astype(np.float32) + 1.0)
        writer.add_tensor(f"blk.{i}.ffn_post_norm.weight", scales_f.get_tensor(f"{i}.post_feedforward_layernorm.weight").astype(np.float32) + 1.0)
        writer.add_tensor(f"blk.{i}.attn_q_norm.weight", q_norm_vec)
        writer.add_tensor(f"blk.{i}.attn_k_norm.weight", k_norm_vec)

        for src_name, gguf_name in (("self_attn.k_proj.weight", "attn_k.weight"), ("self_attn.v_proj.weight", "attn_v.weight")):
            w = _unpack_non_ternary_np(
                layer_f.get_tensor(f"{src_name}.q"),
                scales_f.get_tensor(f"{i}.{src_name}.s"),
                scales_f.get_tensor(f"{i}.{src_name}.d"),
                is_embed=False,
                h512=h512,
            )
            writer.add_tensor(f"blk.{i}.{gguf_name}", gguf.quants.quantize(w, gguf.GGMLQuantizationType.Q8_0))

        for src_name, gguf_name in TERNARY_PROJECTIONS:
            q2k = pack_ternary_matrix_to_q2_k_np(
                layer_f.get_tensor(f"{src_name}.q"),
                scales_f.get_tensor(f"{i}.{src_name}.s"),
                layer_f.get_tensor(f"{src_name}.g"),
                layer_f.get_tensor(f"{src_name}.r"),
            )
            writer.add_tensor(
                f"blk.{i}.{gguf_name}",
                q2k,
                raw_shape=(q2k.shape[0], (q2k.shape[1] // BLOCK_Q2_K_BYTES) * QK_K),
                raw_dtype=gguf.GGMLQuantizationType.Q2_K,
            )
            d_vec = scales_f.get_tensor(f"{i}.{src_name}.d").astype(np.float32)
            writer.add_tensor(f"blk.{i}.{gguf_name}.hadamard_d", d_vec)

    writer.write_header_to_file()
    writer.write_kv_data_to_file()
    writer.write_tensors_to_file()
    writer.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert Loyal-Puli-30B to Hadamard-Q2_K GGUF for Vulkan llama.cpp")
    parser.add_argument("--input-dir", type=Path, required=True, help="Local LoyalAI/Loyal-Puli-30B directory")
    parser.add_argument("--output", type=Path, required=True, help="Output .gguf path")
    args = parser.parse_args()
    convert_checkpoint(args.input_dir, args.output)


if __name__ == "__main__":
    main()

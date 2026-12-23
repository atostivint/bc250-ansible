"""Tests pour le support Vulkan ternaire Loyal-Puli-30B (Hadamard per_weight + Q2_K).

Stdlib uniquement (la CI ne charge ni numpy ni safetensors).
"""

from __future__ import annotations

import math
import random
import unittest

from roles.bc250_node.files.convert_loyal_puli_to_gguf import (
    BLOCK_Q2_K_BYTES,
    GAIN_LUT,
    dequant_q2_k_block256,
    pack_ternary_block256_to_q2_k,
    unpack_base3_trits,
)
from tests._helpers import RACINE, _lire

PATCH_PATH = RACINE / "roles/bc250_node/files/patches/loyal-puli-hadamard.patch"


class PatchLoyalPuliHadamard(unittest.TestCase):
    """Vérifie le patch C++ `loyal-puli-hadamard.patch` pour llama.cpp ca717f3."""

    def test_patch_present_et_couvre_les_cinq_fichiers(self):
        self.assertTrue(PATCH_PATH.is_file(), f"{PATCH_PATH} absent")
        texte = _lire(PATCH_PATH)
        for fichier in (
            "a/src/llama-model.h",
            "a/src/llama-model.cpp",
            "a/src/llama-graph.h",
            "a/src/llama-graph.cpp",
            "a/src/models/muse-glimmer.cpp",
        ):
            self.assertIn(fichier, texte)
        self.assertIn("LLM_ARCH_MUSE_GLIMMER", texte)
        self.assertIn('"per_weight"', texte)
        self.assertIn(".hadamard_d", texte)
        self.assertIn("std::tuple<const ggml_tensor *, const ggml_tensor *, const ggml_tensor *>", texte)


class ConvertisseurLoyalPuliQ2K(unittest.TestCase):
    """Parité numérique du packing ternaire -> Q2_K contre la formule codec.py."""

    def test_unpack_base3_trits_roundtrip(self):
        trits = [-1, 0, 1, 1, -1, 0, -1, 1]
        # 5 trits par octet : (t0+1) + 3*(t1+1) + 9*(t2+1) + 27*(t3+1) + 81*(t4+1)
        b0 = 0 + 3 * 1 + 9 * 2 + 27 * 2 + 81 * 0
        b1 = 1 + 3 * 0 + 9 * 2
        self.assertEqual(unpack_base3_trits(bytes([b0, b1]), len(trits)), trits)

    def test_parite_packing_q2_k_sur_blocs_aleatoires(self):
        rng = random.Random(42)
        for _ in range(16):
            # Deux blocs de 128 poids adjacents (log-scales proches comme dans un tenseur réel)
            s0 = 2.0 ** ((rng.randint(120, 136) - 128) / 24.0) * 0.05
            s1 = s0 * rng.uniform(0.7, 1.3)
            sb_scales = [
                (s0 if sb < 8 else s1) * GAIN_LUT[rng.randint(0, 3)]
                for sb in range(16)
            ]
            trits = [rng.choice((-1, 0, 1)) for _ in range(256)]
            expected = [sb_scales[i // 16] * trits[i] for i in range(256)]

            block = pack_ternary_block256_to_q2_k(trits, sb_scales)
            self.assertEqual(len(block), BLOCK_Q2_K_BYTES)
            got = dequant_q2_k_block256(block)

            err_sq = sum((a - b) ** 2 for a, b in zip(expected, got, strict=True))
            ref_sq = sum(a * a for a in expected)
            rel_rmse = math.sqrt(err_sq / ref_sq)
            self.assertLess(rel_rmse, 0.05, f"RMSE relatif trop élevé: {rel_rmse:.4f}")

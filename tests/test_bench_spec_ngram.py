"""Contrat du banc `scripts/bench_spec_ngram.py`.

Le piège couvert ici est celui qui a produit un faux gain de +230 % le
2026-12-10 : avec `--cache-reuse 256`, rejouer le même prompt fait tomber
`prompt_n` à 1 et l'acceptation des drafts grimpe à chaque répétition. Le banc
doit donc (a) forcer `--cache-reuse 0`, (b) varier les prompts, (c) jouer
OFF / ON / OFF pour détecter la dérive, (d) vérifier la parité octet pour octet.
"""

from __future__ import annotations

import importlib.util
import pathlib
import unittest

RACINE = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = RACINE / "scripts/bench_spec_ngram.py"


def _charger():
    spec = importlib.util.spec_from_file_location("bench_spec_ngram_sous_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bench = _charger()


class BenchSpecNgram(unittest.TestCase):
    def test_cache_reuse_force_a_zero(self):
        # C'est LA garde : le gain apparent du cache n'est pas celui du drafter.
        source = SCRIPT.read_text()
        self.assertIn('"--cache-reuse", "0"', source)

    def test_bras_off_on_off(self):
        source = SCRIPT.read_text()
        self.assertIn('[("OFF", []), (args.spec_type, ["--spec-type", args.spec_type]), ("OFF2", [])]', source)

    def test_parite_octet_pour_octet(self):
        source = SCRIPT.read_text()
        self.assertIn("sha256", source)
        self.assertIn("parity_mismatch", source)

    def test_prompts_uniques_par_repetition(self):
        for k in range(3):
            prompts = bench.make_prompts(k)
            self.assertEqual(set(prompts), {"fresh", "repeat"})
            self.assertNotIn(
                bench.make_prompts(k + 1)["fresh"][0]["content"],
                prompts["fresh"][0]["content"],
            )

    def test_sortie_jsonl(self):
        source = SCRIPT.read_text()
        self.assertIn(".jsonl", source)
        self.assertIn("json.dumps(row, sort_keys=True)", source)


if __name__ == "__main__":
    unittest.main()

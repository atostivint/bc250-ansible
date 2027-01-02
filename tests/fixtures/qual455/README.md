# Fixtures #455 — sorties qualitatives réelles (provenance)

Copies **lecture seule** récupérées de la carte BC-250 le 2027-01-02 (SSH
`scp`, aucune écriture sur la carte), pour le rejeu hors carte du notateur
`scripts/grade_qualitatif.py` et ses tests. Ce sont des sorties de modèles
et des scripts de campagne publics du dépôt : aucun secret, aucun log
serveur (les `server-*.log` n'ont pas été copiés).

| Fichier local | Origine carte |
|---|---|
| `raw/grade_b.py` | `/var/tmp/bench-loyal-217/grade_b.py` (notateur historique #217) |
| `raw/bench_loyal.py` | `/var/tmp/bench-loyal-217/bench_loyal.py` (prompts T1-T5) |
| `raw/bench-loyal-results-217.json` | `/var/tmp/bench-loyal-217/bench-loyal-results.json` |
| `raw/issue-372/qual-*.json`, `grade-*.txt` | `/var/tmp/bc250-opt-audit/issue-372/qual/` |
| `raw/issue-372/bench_qual.py` | `/var/tmp/bc250-opt-audit/issue-372/bench_qual.py` |
| `raw/issue-405/batt-*.json` | `/var/tmp/bc250-opt-audit/issue-405/qual/` |
| `raw/issue-405/battery405.py` | `/var/tmp/bc250-opt-audit/issue-405/battery405.py` (prompts + graders R/C/J/TL2) |

Non récupéré : les sorties brutes #240. `/var/tmp/bench-dory2/` n'existe
plus sur la carte (nettoyage `/var/tmp`) ; seuls les faits du rapport
`docs/bc250/issue-240-dory2.md` §4.3 subsistent. Les cas « Dory2 » des tests
(faux verrou T4, puces T3 nominales) sont donc des **reconstructions
libellées comme telles** dans `tests/test_grade_qualitatif.py`, pas des
copies.
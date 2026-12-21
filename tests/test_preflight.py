"""Pré-vol BC-250 : le budget disque ne compte que les poids ABSENTS (TASK-027).

`roles/bc250_node/tasks/preflight.yml` exigeait `bc250_required_free_gib` —
catalogue complet + marge, soit 325 Gio (49 entrées pour 284,59 Gio + 40 Gio
de marge) — dès que le tag `models` est dans le périmètre, même quand la carte
a déjà les poids : `get_url` (tasks/models.yml) les skippe pourtant via SHA256.
La carte n'a que ~52,6 Gio libres sur /var → `--tags models` bloqué alors que
rien ne serait téléchargé.

Correctif : stat par nom dans `bc250_models_dir`, puis budget requis = somme
des `size_gib` des modèles absents + marge.

Lecture TEXTE uniquement : la CI n'installe ni pyyaml ni ansible
(voir `.orchestrator/decisions.md`, décision 4).
"""

from __future__ import annotations

import math
import re
import unittest

from tests._helpers import ROLE, _lire, _lire_defauts

PREFLIGHT = ROLE / "tasks/preflight.yml"
CATALOGUE = ROLE / "defaults/main/10_models_catalog.yml"
EXTENSIONS = ROLE / "defaults/main/60_extensions.yml"
MODELS = ROLE / "tasks/models.yml"

#: Espace réellement libre sur /var de la carte (constat du 2026-12-07).
LIBRES_CARTE_GIB = 52.6


def _catalogue() -> list[tuple[str, float]]:
    """Entrées de `bc250_models` (name, size_gib), par lecture TEXTE."""
    corps = _lire(CATALOGUE).split("\nbc250_models:\n", 1)[1]
    entrees: list[tuple[str, float]] = []
    nom: str | None = None
    for ligne in corps.splitlines():
        if ligne and not ligne.startswith(" "):
            break  # variable suivante du fichier de defaults
        m = re.match(r'^  - name: "(.+)"$', ligne)
        if m:
            nom = m.group(1)
            continue
        m = re.match(r"^    size_gib: ([0-9.]+)", ligne)
        if m and nom is not None:
            entrees.append((nom, float(m.group(1))))
            nom = None
    return entrees


def _bloc_tache(texte: str, titre: str) -> str:
    """Le bloc d'une tâche, de son `- name:` jusqu'à la tâche suivante."""
    debut = texte.index(f"- name: {titre}")
    suite = texte[debut + 1 :]
    m = re.search(r"\n- name: ", suite)
    return texte[debut : debut + 1 + m.start()] if m else texte[debut:]


def _marge_gib(defauts: str) -> int:
    return int(re.search(r"bc250_free_headroom_gib:\s*(\d+)", defauts).group(1))


class BudgetDisquePreflight(unittest.TestCase):
    """TASK-027 : budget requis = poids absents + marge, pas catalogue complet.

    Tests fail-first : sans la déduction (stat par nom + set_fact sur les
    absents), aucun des blocs exigés ci-dessous n'existe dans preflight.yml
    et ces tests échouent.
    """

    def setUp(self) -> None:
        self.pre = _lire(PREFLIGHT)
        self.defauts = _lire_defauts()
        self.catalogue = _catalogue()

    def test_stat_par_nom_dans_models_dir_quand_tag_models(self):
        # La déduction repose sur un stat par NOM dans bc250_models_dir, bouclé
        # sur le catalogue, et ne tourne que si le tag models est dans le
        # périmètre (même when que l'assert : preflight est importé `always`).
        bloc = _bloc_tache(self.pre, "Poids déjà présents sur la carte")
        self.assertIn('path: "{{ bc250_models_dir }}/{{ item.name }}"', bloc)
        self.assertIn('loop: "{{ bc250_models_active }}"', bloc)
        self.assertIn("register:", bloc)
        self.assertIn("'models' not in ansible_skip_tags", bloc)

    def test_poids_absents_construits_depuis_le_stat(self):
        # La liste des absents vient des résultats du stat (stat.exists faux),
        # pas d'une hypothèse : un fichier présent par son nom est déduit.
        bloc_stat = _bloc_tache(self.pre, "Poids déjà présents sur la carte")
        registre = re.search(r"register:\s*(\w+)", bloc_stat).group(1)
        bloc = _bloc_tache(self.pre, "Poids absents")
        self.assertIn("rejectattr('stat.exists')", bloc)
        self.assertIn(registre, bloc)
        self.assertIn("'models' not in ansible_skip_tags", bloc)

    def test_budget_requis_deduit_des_poids_absents(self):
        # Le set_fact qui fixe `bc250_required_free_gib` dans le pré-vol somme
        # les size_gib des ABSENTS + la marge — aucune référence au total du
        # catalogue, sinon n'importe quel poids présent serait compté double.
        bloc = _bloc_tache(self.pre, "Budget disque requis")
        self.assertIn("bc250_required_free_gib:", bloc)
        self.assertIn("bc250_models_missing", bloc)
        self.assertIn("bc250_free_headroom_gib", bloc)
        self.assertNotIn("bc250_models_total_gib", bloc)
        self.assertIn("'models' not in ansible_skip_tags", bloc)

    def test_budget_requis_calcule_avant_l_assert(self):
        self.assertLess(
            self.pre.index("- name: Budget disque requis"),
            self.pre.index("- name: Espace disque pour les modèles"),
            "le set_fact du budget effectif doit précéder l'assert qui l'utilise",
        )

    def test_assert_compare_en_gib_au_budget_effectif(self):
        bloc = _bloc_tache(self.pre, "Espace disque pour les modèles")
        # Comparaison en Gio des DEUX côtés (jamais `seuil * 1073741824`, qui
        # en Jinja répète la chaîne au lieu de multiplier).
        self.assertIn("1073741824", bloc)
        self.assertIn("bc250_required_free_gib | float", bloc)
        # Le when sur le tag models est conservé (preflight est `always`).
        self.assertIn("'models' not in ansible_skip_tags", bloc)
        # Le fail_msg dit ce qui manque réellement + la marge, pas le catalogue.
        self.assertIn("bc250_models_missing_gib", bloc)
        self.assertIn("bc250_free_headroom_gib", bloc)
        self.assertNotIn("bc250_models_total_gib }} Gio de poids déclarés", bloc)

    def test_calcul_du_budget_sur_la_carte(self):
        # État courant : 45 entrées, 207,07 Gio déclarés (SenseNova et son
        # drafter ajoutés, ancien Inkling Q3_K_XL, 4 doublons directs du lot 1
        # puis 5 modèles redondants du lot 2 retirés, lot 3 du 21/12 :
        # Qwen2.5-VL et son mmproj retirés, GLM-4.7-Flash, Qwen3VL et son mmproj,
        # Devstral ajoutés, puis 11 GGUF dominés ou cassés retirés au ménage du
        # lot 3), plafond + marge = 248 Gio, bien au-delà des ~52,6 Gio libres
        # de /var.
        total = sum(t for _, t in self.catalogue)
        marge = _marge_gib(self.defauts)
        self.assertEqual(len(self.catalogue), 45)
        self.assertAlmostEqual(total, 207.07, places=2)
        self.assertEqual(math.ceil(total + marge), 248)
        self.assertGreater(math.ceil(total + marge), LIBRES_CARTE_GIB)
        # Correctif : tous les poids déjà présents → il ne reste que la marge,
        # et 40 Gio passent dans les 52,6 Gio libres → `--tags models` débloqué.
        self.assertLessEqual(marge, LIBRES_CARTE_GIB)
        # Cas mixte : seuls les absents comptent. Les trois plus gros poids
        # absents (12,02 + 12,02 + 11,58 Gio : GLM-4.7-Flash, gemma-4-26B et
        # Muse Glimmer) + marge doivent seuls décider.
        gros = sorted(self.catalogue, key=lambda e: -e[1])[:3]
        requis = math.ceil(sum(t for _, t in gros) + marge)
        self.assertEqual(requis, math.ceil(12.02 + 12.02 + 11.58 + marge))
        self.assertLess(requis, 322)

    def test_defaults_documentent_le_plafond_et_la_marge(self):
        # `60_extensions.yml` garde la marge et le plafond (catalogue complet),
        # en documentant que le pré-vol recalcule le budget sur les absents.
        ext = _lire(EXTENSIONS)
        self.assertRegex(ext, r"bc250_free_headroom_gib:\s*\d+")
        bloc = ext.split("bc250_storage_mount:")[1].split("bc250_kernel_forbidden:")[0]
        self.assertIn("bc250_models_total_gib:", bloc)
        self.assertIn("bc250_required_free_gib:", bloc)
        self.assertIn("absents", bloc)
        self.assertIn("preflight", bloc)

    def test_get_url_skippe_deja_par_sha256(self):
        # La déduction est sûre parce que le téléchargement skippe un fichier
        # dont le SHA256 correspond déjà : la logique de models.yml est
        # inchangée (hors périmètre de la TASK-027) et le checksum reste exigé.
        models = _lire(MODELS)
        self.assertIn('checksum: "sha256:{{ item.sha256 }}"', models)
        self.assertIn('dest: "{{ bc250_models_dir }}/{{ item.name }}"', models)


if __name__ == "__main__":
    unittest.main()

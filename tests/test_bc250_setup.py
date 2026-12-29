"""Le playbook de configuration BC-250 reste sûr sur une image atomique.

`test_bc250_node.py` verrouille le playbook de MESURE (lecture seule). Ici, ce
sont les invariants du playbook qui ÉCRIT (`bc250-setup.yml`) qu'on tient :

1. **Aucun `dnf`/`package`.** Bazzite est une image atomique : `ansible_pkg_mgr`
   remonte `dnf5`, un `dnf: name=…` sort en succès et ne persiste rien. Un rôle
   qui « installe » par dnf sur cet hôte ment sur son propre résultat.
2. **Tout artefact téléchargé est épinglé par SHA256.** Le rôle installe des
   binaires en root sur une carte sans Secure Boot : une URL sans condensat est
   une porte ouverte, et une version « latest » rend l'hôte non reproductible.
3. **Les gabarits référencés existent.** Un renommage de fichier ne se voit pas
   au lint ; il se voit au run, sur la cible, une fois le reste appliqué.
4. **Les étapes non automatisées restent écrites.** Gouverneur GPU, 40 CU,
   réglages par jeu : si le rapport cesse de les nommer, elles disparaissent du
   seul endroit qui les rappelle à l'opérateur.

Les tests lisent les fichiers en TEXTE : le job de CI n'installe ni
pyyaml ni ansible.

Depuis le découpage par domaine, ce module n'est plus qu'un point d'entrée :

- `test_atomic_and_pins.py` — image atomique, épinglage SHA256, gabarits ;
- `test_inference_and_presets.py` — llama-swap, routeur, presets, catalogue ;
- `test_llama_swap_groups.py` — groupes `pack`/`heavy` et indentation routing ;
- `test_model_selection.py` — alignement catalogue/poids et sélection par le déployeur ;
- `test_audio_and_s2s.py` — pack audio étendu (STT/TTS) ;
- `test_telemetry.py` — télémétrie MQTT ;
- `test_power_and_cooling.py` — veille, refroidissement, gouverneur ;
- `test_headless.py` — nettoyage headless (#205) : services masqués et services vitaux préservés ;
- `test_playbook.py` — invariants de `playbooks/bc250-setup.yml` ;
- `test_uma_converge.py` - coupe-circuit anti-boucle de la convergence VRAM ;
- `test_fastboot.py` - leviers fast-boot opt-in (#415, audit #363).

Deux façons de tout jouer, équivalentes :

    python3 -m unittest discover -s tests -v     # collecte directe (CI)
    python3 -m unittest -v tests.test_bc250_setup  # entrée historique (agrégat)
"""

from __future__ import annotations

import inspect
import sys
import unittest

from tests import (
    test_atomic_and_pins,
    test_audio_and_s2s,
    test_fastboot,
    test_headless,
    test_inference_and_presets,
    test_llama_swap_groups,
    test_model_selection,
    test_playbook,
    test_power_and_cooling,
    test_telemetry,
    test_uma_converge,
)

MODULES_DE_DOMAINE = (
    test_atomic_and_pins,
    test_inference_and_presets,
    test_llama_swap_groups,
    test_model_selection,
    test_audio_and_s2s,
    test_headless,
    test_telemetry,
    test_power_and_cooling,
    test_playbook,
    test_uma_converge,
    test_fastboot,
)


def _collecte_par_discover() -> bool:
    """Vrai quand `unittest discover` parcourt `tests/` (CLI ou programmatique).

    Dans ce cas chaque module de domaine est collecté pour son propre compte :
    l'agrégat ci-dessous ne doit rien ré-ajouter, sinon chaque test compterait
    deux fois (`discover` ne déduplique pas les classes importées).

    `sys.argv` couvre l'appel en ligne de commande ; la pile couvre un
    `loader.discover(...)` appelé depuis Python (harnais de revue).
    """
    if "discover" in sys.argv:
        return True
    cadre = inspect.currentframe()
    while cadre is not None:
        if cadre.f_globals.get("__name__") == "unittest.loader" and cadre.f_code.co_name in {
            "discover",
            "_find_tests",
            "_find_test_path",
        }:
            return True
        cadre = cadre.f_back
    return False


def load_tests(
    loader: unittest.TestLoader,
    standard_tests: unittest.TestSuite,
    pattern: str | None = None,
) -> unittest.TestSuite:
    """Agrège les modules de domaine pour l'entrée historique."""
    if _collecte_par_discover():
        return standard_tests
    suite = unittest.TestSuite()
    for module in MODULES_DE_DOMAINE:
        suite.addTests(loader.loadTestsFromModule(module))
    return suite

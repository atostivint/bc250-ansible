"""Image atomique, épinglage SHA256 et gabarits du rôle BC-250.

Bazzite est une image atomique : `ansible_pkg_mgr` remonte `dnf5`, un
`dnf: name=…` sort en succès et ne persiste rien. Un rôle qui « installe » par
dnf sur cet hôte ment sur son propre résultat. Tout binaire installé en root
doit donc venir d'une URL épinglée par SHA256, et tout gabarit référencé doit
exister : un renommage de fichier ne se voit pas au lint, il se voit au run.
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import (
    MODULES_INTERDITS,
    ROLE,
    _fichiers_taches,
    _lire,
    _lire_defauts,
)


class ImageAtomique(unittest.TestCase):
    """Sur Bazzite, un gestionnaire de paquets qui « réussit » ne persiste rien."""

    def setUp(self) -> None:
        self.taches = _fichiers_taches()

    def test_aucun_module_de_paquet(self):
        coupables = {
            nom: [m for m in MODULES_INTERDITS if m in texte]
            for nom, texte in self.taches.items()
        }
        coupables = {k: v for k, v in coupables.items() if v}
        self.assertEqual(
            coupables,
            {},
            f"module de paquet sur une image atomique (il ne persiste rien) : {coupables}",
        )

    def test_aucune_mise_a_jour_implicite(self):
        # `state: latest` sur une cible non reproductible = dérive silencieuse.
        for nom, texte in self.taches.items():
            self.assertNotIn(
                "state: latest",
                texte,
                f"{nom} : `state: latest` rend l'hôte non reproductible",
            )


class ApprovisionnementEpingle(unittest.TestCase):
    """Tout binaire installé en root doit être vérifié par condensat."""

    def setUp(self) -> None:
        self.texte = "\n".join(_fichiers_taches().values())

    def test_chaque_get_url_a_un_checksum(self):
        blocs = re.split(r"\n\s*- name:", self.texte)
        fautifs = []
        for bloc in blocs:
            if "ansible.builtin.get_url" not in bloc:
                continue
            if "checksum:" not in bloc:
                fautifs.append(bloc.strip().splitlines()[0][:80])
        self.assertEqual(fautifs, [], f"get_url sans checksum : {fautifs}")

    def test_les_checksums_sont_des_sha256(self):
        # Les tâches référencent une variable (`sha256:{{ bc250_..._sha256 }}`) :
        # le condensat vit dans defaults/main.yml. Ce test relie les deux bouts —
        # une variable renommée côté tâche, ou un condensat tronqué côté defaults,
        # échoue ici au lieu de faire télécharger sans vérifier sur la cible.
        defauts = _lire_defauts()
        variables = re.findall(r"checksum:\s*\"sha256:\{\{\s*([a-z0-9_]+)\s*\}\}\"", self.texte)
        self.assertTrue(variables, "aucun checksum sha256 référencé par les tâches")
        for variable in variables:
            correspondance = re.search(rf'^{variable}:\s*"([^"]+)"', defauts, re.MULTILINE)
            self.assertIsNotNone(
                correspondance, f"{variable} utilisé comme checksum mais absent des defaults"
            )
            condensat = correspondance.group(1)
            self.assertRegex(
                condensat,
                r"^[0-9a-f]{64}$",
                f"{variable} n'est pas un sha256 complet : {condensat}",
            )

    def test_url_de_llama_cpp_porte_la_version_epinglee(self):
        defauts = _lire_defauts()
        self.assertRegex(defauts, r'bc250_llama_version:\s*"b[0-9]+"')
        self.assertRegex(defauts, r'bc250_llama_sha256:\s*"[0-9a-f]{64}"')
        # L'URL doit se construire À PARTIR de la variable, jamais d'un « latest »
        # qui ferait changer le binaire sous les pieds d'un run à l'autre.
        self.assertIn("{{ bc250_llama_version }}", self.texte)
        self.assertNotIn("/releases/latest/download/", self.texte)


class GabaritsEtService(unittest.TestCase):
    def setUp(self) -> None:
        self.taches = "\n".join(_fichiers_taches().values())

    def test_les_gabarits_references_existent(self):
        references = set(re.findall(r"src:\s*([a-zA-Z0-9_.-]+\.j2)", self.taches))
        self.assertTrue(references, "aucun gabarit .j2 référencé par les tâches")
        presents = {p.name for p in (ROLE / "templates").glob("*.j2")}
        manquants = references - presents
        self.assertEqual(manquants, set(), f"gabarits référencés mais absents : {manquants}")

    def test_unite_systemd_solide(self):
        unite = _lire(ROLE / "templates/llama-server.service.j2")
        for fragment in (
            "Restart=on-failure",
            "TimeoutStopSec=",
            "NoNewPrivileges=true",
            "WantedBy=default.target",
        ):
            self.assertIn(fragment, unite)
        # L'unité tourne en scope UTILISATEUR : une directive `User` ou
        # `Group` la ferait tourner en init_t (unités système), où le routeur
        # intégré ne peut pas joindre les ports éphémères de ses enfants
        # (HTTP 500 sur toute génération, vérifié le 31/10/2026).
        self.assertIsNone(re.search(r"^User\s*=", unite, re.MULTILINE))
        self.assertIsNone(re.search(r"^Group\s*=", unite, re.MULTILINE))
        self.assertIsNone(re.search(r"^SupplementaryGroups\s*=", unite, re.MULTILINE))
        self.assertNotIn("WantedBy=multi-user.target", unite)
        # La cible (modèle unique ou répertoire du routeur) vient d'une liste
        # calculée : une ligne `--model` en dur figerait le service sur un seul
        # fichier et casserait le mode routeur.
        self.assertIn("{{ bc250_llama_target_args | join(' ') }}", unite)
        self.assertIn("--port {{ bc250_llama_port }}", unite)

    def test_unite_installee_cote_utilisateur_et_linger(self):
        inf = _lire(ROLE / "tasks/inference.yml")
        # L'unité va dans le home du compte de service, pas dans /etc.
        self.assertIn("dest: \"{{ bc250_llama_unit_dir }}/llama-server.service\"", inf)
        self.assertNotIn("dest: /etc/systemd/system/llama-server.service", inf)
        # Sans linger, une unité utilisateur ne démarre pas au boot.
        self.assertIn("enable-linger", inf)
        self.assertIn("Linger=yes", inf)
        # L'ancienne unité système doit être retirée, sinon elle reprend le port.
        self.assertIn("Ancien fichier d'unité système retiré", inf)
        # Les handlers doivent viser le bus de l'utilisateur, pas celui de root.
        handlers = _lire(ROLE / "handlers/main.yml")
        self.assertIn("--user", handlers)
        self.assertIn("XDG_RUNTIME_DIR", handlers)
        self.assertIn("runuser", handlers)

    def test_memoire_reglee_avant_les_modeles(self):
        # Les 14B ne chargent pas (HTTP 500 sur le KV cache) sans le paramètre
        # ttm : l'ordre des imports n'est pas cosmétique.
        principal = _lire(ROLE / "tasks/main.yml")
        self.assertLess(
            principal.index("memory.yml"),
            principal.index("inference.yml"),
            "la mémoire doit être configurée avant la pile d'inférence",
        )

    def test_le_rapport_nomme_les_etapes_manuelles(self):
        rapport = _lire(ROLE / "tasks/report.yml")
        for fragment in ("Gouverneur GPU", "40 CU", "Redémarrer"):
            self.assertIn(fragment, rapport)
        self.assertIn("Redémarrer", rapport)


class LeconsDeLaCarte(unittest.TestCase):
    """Deux pièges que seule l'exécution réelle a révélés (29/10/2026).

    Les réintroduire ne casserait aucun lint : le playbook « réussirait » et la
    carte resterait avec 3,7 Gio de GTT, ou un service en boucle sur 203/EXEC.
    """

    def test_ttm_passe_par_la_ligne_de_commande_noyau(self):
        # L'initramfs de Bazzite est préconstruit : un fichier dans
        # /etc/modprobe.d n'y est jamais recopié, donc `options ttm …` est
        # ignoré au boot. Le réglage doit passer par `rpm-ostree kargs`.
        taches = "\n".join(_fichiers_taches().values())
        self.assertIn("rpm-ostree kargs", taches)
        self.assertNotIn("/etc/modprobe.d/bc250-ttm.conf", taches)
        self.assertFalse((ROLE / "templates/bc250-ttm.conf.j2").exists())

    def test_binaires_hors_de_var_lib(self):
        # SELinux : /var/lib est étiqueté var_lib_t, non exécutable par un
        # service systemd (status=203/EXEC). /usr/local est usr_t et persistant.
        defauts = _lire_defauts()
        self.assertIn('bc250_llama_root: "/usr/local/lib/bc250/llama.cpp"', defauts)
        self.assertNotIn('bc250_llama_root: "{{ bc250_base_dir }}/llama.cpp"', defauts)

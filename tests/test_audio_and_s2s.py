"""Audio (STT/TTS) : pack audio.cpp derrière llama-swap, kokoro, aliases.

Les modèles étendus sont épinglés un par un ; un identifiant renommé côté
`defaults` sans l'être dans le routeur donne un alias qui pointe sur un
répertoire vide.
"""

from __future__ import annotations

import re
import unittest

from tests._helpers import ROLE, _lire, _lire_defauts


def _bloc_tache(texte: str, nom: str) -> str:
    """Texte de la tâche `nom` jusqu'à la prochaine tâche de même niveau.

    Depuis TASK-021, la copie du marqueur et les installs vivent dans un
    `block:` imbriqué (un cran plus profond) : chercher seulement
    `\\n    - name: ` (4 espaces) avalerait tout le bloc interne, `rescue`
    compris. On s'arrête à la première tâche dont l'indentation est
    inférieure ou égale à celle de la tâche cherchée.
    """
    debut = texte.index(f"- name: {nom}")
    debut_ligne = texte.rfind("\n", 0, debut) + 1
    indent = debut - debut_ligne
    lignes = texte[debut:].splitlines(keepends=True)
    fin = len(texte)
    cumul = debut + (len(lignes[0]) if lignes else 0)
    for ligne in lignes[1:]:
        m = re.match(r"^(\s*)- name: ", ligne)
        if m and len(m.group(1)) <= indent:
            fin = cumul
            break
        cumul += len(ligne)
    return texte[debut:fin]


def _dans_block(texte: str, nom: str) -> bool:
    """La tâche `nom` est-elle dans un `block:` imbriqué (indenté de 6) ?"""
    debut = texte.index(f"- name: {nom}")
    avant = texte[:debut]
    pos = avant.rfind("\n    - name: ")
    extrait = avant[pos + 1 :] if pos > -1 else avant
    return re.search(r"^ {6}block:\s*$", extrait, re.MULTILINE) is not None


def _rescue(texte: str, nom: str) -> str:
    """Texte du `rescue:` (6 espaces) qui suit la tâche `nom`, jusqu'à la
    prochaine tâche du bloc externe (4 espaces)."""
    debut = texte.index(f"- name: {nom}")
    pos = texte.index("\n      rescue:", debut)
    fin = texte.find("\n    - name: ", pos)
    return texte[pos : fin if fin > -1 else len(texte)]


class PackAudioEtendu(unittest.TestCase):
    """Pack STT + TTS étendu sur audio.cpp v0.9.7 (Vulkan) derrière llama-swap."""

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.audio = _lire(ROLE / "tasks/audio.yml")
        self.kokoro = _lire(ROLE / "templates/kokoro-server.json.j2")
        self.swap = _lire(ROLE / "templates/llama-swap.yaml.j2")

    def test_audio_cpp_v0_9_7_et_repertoire_versionne(self):
        self.assertIn('bc250_audio_cpp_version: "v0.9.7"', self.defauts)
        self.assertIn("bc250_audio_cpp_dir:", self.defauts)
        self.assertIn("dest: \"{{ bc250_audio_cpp_dir }}\"", self.audio)
        self.assertIn("{{ bc250_audio_cpp_dir }}/audiocpp_server", self.swap)

    def test_sept_modeles_etendus_epingles(self):
        for model_id in (
            "parakeet-tdt-v3",
            "voxtral-asr",
            "qwen3-asr",
            "pocket-tts-fr",
            "voxtral-tts",
            "qwen3-tts",
            "chatterbox-tts",
        ):
            self.assertIn(f'id: "{model_id}"', self.defauts)
        bloc = self.defauts.split("bc250_audio_extra_models:")[1].split("bc250_s2s_enabled:")[0]
        sha_count = len(re.findall(r'sha256:\s*"[0-9a-f]{64}"', bloc))
        self.assertEqual(sha_count, 10)  # 7 modèles + 3 embeddings PocketTTS FR

    def test_aliases_llama_swap_et_config_audiocpp(self):
        self.assertIn("bc250_audio_extra_models", self.kokoro)
        self.assertIn("aliases:", self.swap)
        self.assertIn("{% for m in bc250_audio_extra_models %}", self.swap)


class ClipstralServeurDurci(unittest.TestCase):
    """Serveur d'embeddings Clipstral : inférence sérialisée, install idempotente.

    Deux requêtes concurrentes entraient en même temps dans PyTorch : chaque
    inférence lançait ses propres threads intra-op par-dessus le pool de threads
    de FastAPI (`--threads` largement dépassé). Le verrou et l'idempotence de
    l'install sont donc des invariants structurels, vérifiés ici en TEXTE.

    Depuis TASK-018, l'idempotence ne repose plus sur « marqueur + venv
    existent » (qui sautait aussi la réinstallation quand un pin changeait,
    laissant le venv sur l'ancienne version) : le `copy` du marqueur est
    inconditionnel et enregistré, et ce sont son `changed` + l'absence
    d'interpréteur qui conditionnent l'install.

    Depuis TASK-021, la copie du marqueur et l'install sont dans un
    `block:` avec `rescue` : si `uv pip install` échoue, l'ancien contenu du
    marqueur est restauré (ou le marqueur supprimé s'il n'existait pas), puis
    l'échec est repropagé — sinon le marqueur porterait déjà les nouveaux
    pins et un run suivant sauterait la réinstallation.
    """

    TACHE_COPIE = "Écrire le marqueur d'installation Clipstral"
    TACHE_INSTALL = "Dépendances CPU Clipstral"
    TACHE_SLURP = "Lire l'ancien marqueur Clipstral (rollback en cas d'échec)"

    def setUp(self) -> None:
        self.serveur = _lire(ROLE / "files/clipstral_server.py")
        self.tache = _lire(ROLE / "tasks/clipstral.yml")

    def test_verrou_autour_de_l_inference(self):
        self.assertIn("import threading", self.serveur)
        self.assertIn("threading.Lock()", self.serveur)
        # Le verrou doit englober l'inférence, pas seulement être déclaré.
        self.assertIn("with _INFERENCE_LOCK, torch.inference_mode():", self.serveur)
        # Une seule section critique, et elle est dans le handler.
        self.assertEqual(self.serveur.count("threading.Lock()"), 1)
        self.assertEqual(self.serveur.count("_INFERENCE_LOCK"), 2)

    def test_tokenizer_tronque_les_entrees(self):
        self.assertIn("truncation=True", self.serveur)
        bloc = self.serveur.split("toks = tokenizer(")[1].split(")")[0]
        self.assertIn("truncation=True", bloc)

    def _paquets_argv(self) -> dict[str, str]:
        bloc = self.tache.split("- pip\n")[1].split("changed_when:")[0]
        paquets = {}
        for spec in re.findall(r'- "([A-Za-z0-9_.\-]+==[^"]+)"', bloc):
            nom, _, version = spec.partition("==")
            paquets[nom] = version
        return paquets

    def _paquets_marqueur(self) -> dict[str, str]:
        bloc = self.tache.split("content: |")[1].split("owner: root")[0]
        paquets = {}
        for spec in re.findall(r"^\s*([A-Za-z0-9_.\-]+==\S+)\s*$", bloc, re.MULTILINE):
            nom, _, version = spec.partition("==")
            paquets[nom] = version
        return paquets

    def _bloc(self, nom: str) -> str:
        """Texte de la tâche `nom`, jusqu'à la tâche suivante de même niveau."""
        return _bloc_tache(self.tache, nom)

    def test_toutes_les_dependances_sont_epinglees(self):
        paquets = self._paquets_argv()
        for nom in (
            "torch",
            "torchvision",
            "transformers",
            "gguf",
            "pillow",
            "numpy",
            "opencv-python-headless",
            "fastapi",
            "uvicorn",
            "pydantic",
        ):
            self.assertIn(nom, paquets, f"{nom} doit figurer dans l'install uv")
            self.assertRegex(paquets[nom], r"^\d+\.\d+", f"{nom} doit être épinglé")
        # Plus aucun paquet nu ni contrainte flottante dans uv pip install.
        bloc = self.tache.split("- pip\n")[1].split("changed_when:")[0]
        self.assertNotRegex(bloc, r"(?m)^\s+- (fastapi|uvicorn|pydantic)\s*$")
        self.assertNotIn(">=", bloc)
        self.assertNotIn("<2", bloc)

    def test_install_idempotente_via_marqueur(self):
        self.assertIn(".bc250-clipstral-installed", self.tache)
        self.assertIn("register: bc250_clipstral_marker_copy", self.tache)
        self.assertIn("register: bc250_clipstral_venv_python", self.tache)

        # Ordre imposé : la copie du marqueur passe AVANT l'install. Sinon son
        # `changed` n'existe pas encore quand l'install doit décider.
        rang_copie = self.tache.index(f"- name: {self.TACHE_COPIE}")
        rang_install = self.tache.index(f"- name: {self.TACHE_INSTALL}")
        self.assertLess(rang_copie, rang_install)

        copie = self._bloc(self.TACHE_COPIE)
        self.assertIn("ansible.builtin.copy", copie)
        self.assertIn(
            'dest: "{{ bc250_clipstral_root }}/.bc250-clipstral-installed"', copie
        )
        # Copie INCONDITIONNELLE (hors check mode) : aucune garde sur un `stat`,
        # donc un pin modifié est toujours vu comme `changed`.
        self.assertIn("when: not ansible_check_mode", copie)
        self.assertNotIn(".stat", copie)
        self.assertNotIn("marker", copie.split("register:")[0])

        install = self._bloc(self.TACHE_INSTALL)
        self.assertIn("when:", install)
        self.assertIn("- bc250_clipstral_marker_copy.changed", install)
        self.assertIn("or not bc250_clipstral_venv_python.stat.exists", install)

        # Dette TASK-007 corrigée : l'ancien verrou « marqueur + venv existent
        # => on saute tout » ne doit plus exister nulle part.
        self.assertNotIn("bc250_clipstral_marker.stat.exists", self.tache)
        self.assertNotIn("register: bc250_clipstral_marker\n", self.tache)

    def test_changement_de_pin_rend_le_marqueur_changed(self):
        # Le marqueur écrit exactement les pins installés : toucher une version
        # de l'`argv` change le contenu du `copy`, donc `bc250_clipstral_marker_copy`
        # devient `changed` et l'install repart — venv présent ou non.
        self.assertEqual(self._paquets_argv(), self._paquets_marqueur())
        copie = self._bloc(self.TACHE_COPIE)
        for nom, version in self._paquets_argv().items():
            with self.subTest(paquet=nom):
                self.assertIn(f"{nom}=={version}", copie)

    def test_marqueur_reflete_exactement_les_versions_installees(self):
        self.assertEqual(self._paquets_argv(), self._paquets_marqueur())

    def test_rollback_du_marqueur_si_l_install_echoue(self):
        """TASK-021 : si `uv pip install` échoue après la copie du marqueur,
        le `rescue` restaure l'ancien contenu du marqueur (ou supprime le
        marqueur s'il n'existait pas) puis propage l'échec — sinon le marqueur
        porterait déjà les nouveaux pins et un run suivant sauterait la
        réinstallation (marqueur inchangé + venv présent)."""
        tache = self.tache
        # Ordre imposé : slurp ancien marqueur -> copy marqueur (register)
        # -> install -> rescue.
        rang_slurp = tache.index(f"- name: {self.TACHE_SLURP}")
        rang_copie = tache.index(f"- name: {self.TACHE_COPIE}")
        rang_install = tache.index(f"- name: {self.TACHE_INSTALL}")
        self.assertLess(rang_slurp, rang_copie)
        self.assertLess(rang_copie, rang_install)

        # La copie et l'install sont dans un `block:` imbriqué (un cran plus
        # profond que les tâches du bloc externe).
        self.assertTrue(_dans_block(tache, self.TACHE_COPIE))
        self.assertTrue(_dans_block(tache, self.TACHE_INSTALL))

        # Le contenu ancien est lu (slurp) avant d'être écrasé, et son
        # existence est gardée par un stat.
        slurp = self._bloc(self.TACHE_SLURP)
        self.assertIn("ansible.builtin.slurp", slurp)
        self.assertIn(
            'src: "{{ bc250_clipstral_root }}/.bc250-clipstral-installed"', slurp
        )
        self.assertIn("register: bc250_clipstral_marker_old", slurp)
        self.assertIn("when: bc250_clipstral_marker_old_stat.stat.exists", slurp)

        rescue = _rescue(tache, self.TACHE_INSTALL)
        # (a) ancien marqueur présent -> on réécrit son ANCIEN contenu vers
        # la même destination que la copie.
        restaure = _bloc_tache(rescue, "Restaurer l'ancien marqueur Clipstral")
        self.assertIn("ansible.builtin.copy", restaure)
        dest_copie = re.search(r'dest: "([^"]+)"', self._bloc(self.TACHE_COPIE)).group(1)
        dest_restaure = re.search(r'dest: "([^"]+)"', restaure).group(1)
        self.assertEqual(dest_copie, dest_restaure)
        self.assertIn("bc250_clipstral_marker_old.content | b64decode", restaure)
        self.assertIn("when: bc250_clipstral_marker_old_stat.stat.exists", restaure)

        # (b) aucun ancien marqueur -> on supprime le nouveau : jamais de
        # nouveaux pins sans install réussie.
        supprime = _bloc_tache(rescue, "Supprimer le marqueur Clipstral")
        self.assertIn("ansible.builtin.file", supprime)
        self.assertIn("state: absent", supprime)
        self.assertIn('path: "{{ bc250_clipstral_root }}/.bc250-clipstral-installed"', supprime)
        self.assertIn("when: not bc250_clipstral_marker_old_stat.stat.exists", supprime)

        # (c) l'échec est repropagé : le play reste bruyant, le run suivant
        # retente l'installation au lieu de la sauter.
        propage = _bloc_tache(rescue, "Propage l'échec de l'installation Clipstral")
        self.assertIn("ansible.builtin.fail", propage)
        self.assertIn("ansible_failed_result", propage)


class ServeurVocalPortEtIdempotence(unittest.TestCase):
    """Unité speech-to-speech : port du routeur paramétré, install idempotente.

    Deux régressions distinctes, visibles en lecture de TEXTE :

    - l'attente du routeur LLM en ``ExecStartPre`` codait ``8080`` en dur alors
      que le port vit dans ``bc250_llama_port`` : changer le port laissait
      l'unité boucler 180 s puis refuser de démarrer ;
    - ``uv pip install --reinstall`` du wheel qwentts repeignait le venv à
      chaque run, et les trois appels ``uv pip install`` coûtaient plusieurs
      minutes même quand tout était déjà satisfait. D'où le marqueur de
      versions, sur le même patron que ``tasks/clipstral.yml`` (TASK-007).

    Depuis TASK-018, ce marqueur ne sert plus de verrou « marqueur + venv
    existent => on saute tout » (il masquait une montée de pin, le venv
    gardant l'ancienne version) : son ``copy`` est inconditionnel et
    enregistré, et chaque install dépend de ``marker_copy.changed`` ou de
    l'absence de l'interpréteur du venv.

    Depuis TASK-021, la copie du marqueur et les trois installs sont dans un
    ``block:`` avec ``rescue`` : si un ``uv pip install`` échoue, l'ancien
    contenu du marqueur est restauré (ou le marqueur supprimé s'il
    n'existait pas), puis l'échec est repropagé — sinon le marqueur porterait
    déjà les nouveaux pins et un run suivant sauterait la réinstallation.
    """

    TACHE_ECRITURE = "Écrire le marqueur d'installation du serveur vocal"
    TACHE_SLURP = "Lire l'ancien marqueur du serveur vocal (rollback en cas d'échec)"
    INSTALLS = (
        "Torch CPU (évite ~3 Go de wheels CUDA inutiles sur gfx1013)",
        "Wheel CPU installé avant le paquet (le wheel PyPI est CUDA-only)",
        "Paquet speech-to-speech et backends épinglés",
    )

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.unite = _lire(ROLE / "templates/speech-to-speech.service.j2")
        self.taches = _lire(ROLE / "tasks/speech_to_speech.yml")

    # -- helpers ---------------------------------------------------------

    def _bloc(self, nom: str) -> str:
        """Texte de la tâche `nom`, jusqu'à la tâche suivante de même niveau."""
        return _bloc_tache(self.taches, nom)

    def _version_defaut(self, variable: str) -> str:
        trouve = re.search(
            rf'^{variable}: "?([^"\s]+)"?\s*$', self.defauts, re.MULTILINE
        )
        self.assertIsNotNone(trouve, f"{variable} doit être défini dans les defaults")
        return trouve.group(1)

    def _pins(self, bloc: str) -> dict[str, str]:
        """Paquets épinglés d'un bloc : nom -> variable de version des defaults.

        Deux écritures cohabitent : les specs ``argv`` (entre guillemets, après
        ``- ``) et les lignes nues du contenu du marqueur.
        """
        motif = r'^\s*(?:- )?"?([A-Za-z0-9_.\-]+)==\{\{ (bc250_s2s_[a-z_]+) \}\}"?\s*$'
        return dict(re.findall(motif, bloc, re.MULTILINE))

    # -- port paramétré --------------------------------------------------

    def test_health_du_routeur_utilise_le_port_des_defaults(self):
        self.assertIn(
            "curl -fsS http://127.0.0.1:{{ bc250_llama_port }}/health", self.unite
        )
        self.assertEqual(self._version_defaut("bc250_llama_port"), "8080")
        # Plus aucun port du routeur recopié en dur dans une DIRECTIVE de
        # l'unité ; les commentaires peuvent, eux, citer la valeur par défaut.
        directives = "\n".join(
            ligne
            for ligne in self.unite.splitlines()
            if ligne.strip() and not ligne.lstrip().startswith("#")
        )
        self.assertNotIn("8080", directives)

    def test_port_realtime_toujours_parametre(self):
        self.assertIn(
            "--host {{ bc250_s2s_host }} --port {{ bc250_s2s_port }}", self.unite
        )
        self.assertEqual(self._version_defaut("bc250_s2s_port"), "8765")

    # -- installation idempotente ----------------------------------------

    def test_plus_de_reinstall_inconditionnel(self):
        self.assertNotIn("--reinstall", self.taches)
        # Le wheel qwentts reste épinglé par SHA256 (décision 2) : c'est le
        # `get_url` qui garantit le contenu, pas une réinstallation forcée.
        self.assertIn("checksum: \"sha256:{{ bc250_s2s_qwentts_sha256 }}\"", self.taches)

    def test_install_idempotente_via_marqueur(self):
        self.assertIn(".bc250-s2s-installed", self.taches)
        self.assertIn("register: bc250_s2s_marker_copy", self.taches)
        self.assertIn("register: bc250_s2s_venv_python", self.taches)
        interpréteur = self._bloc("Interpréteur du venv du serveur vocal")
        self.assertIn('path: "{{ bc250_s2s_venv }}/bin/python"', interpréteur)

        for install in self.INSTALLS:
            bloc = self._bloc(install)
            with self.subTest(install=install):
                self.assertIn("when:", bloc)
                # La copie du marqueur ET l'interpréteur conditionnent chaque
                # install : dérive de version, ou venv à (re)construire.
                self.assertIn("- bc250_s2s_marker_copy.changed", bloc)
                self.assertIn("or not bc250_s2s_venv_python.stat.exists", bloc)
                self.assertIn("not ansible_check_mode", bloc)

    def test_marqueur_ecrit_avant_les_installs(self):
        # Ordre : copie du marqueur (register) < installs. C'est le `changed`
        # de cette copie qui sert de détection de dérive, donc elle doit être
        # passée avant les tâches qu'elle conditionne.
        rang_copie = self.taches.index(f"- name: {self.TACHE_ECRITURE}")
        rangs_installs = [self.taches.index(f"- name: {n}") for n in self.INSTALLS]
        self.assertLess(rang_copie, min(rangs_installs))

        copie = self._bloc(self.TACHE_ECRITURE)
        self.assertIn("ansible.builtin.copy", copie)
        self.assertIn('dest: "{{ bc250_s2s_root }}/.bc250-s2s-installed"', copie)
        self.assertIn("register: bc250_s2s_marker_copy", copie)
        # Copie INCONDITIONNELLE hors check mode : aucun `stat` en garde, sinon
        # un pin modifié reste invisible quand marqueur + venv existent.
        self.assertIn("when: not ansible_check_mode", copie)
        self.assertNotIn(".stat", copie)

        # Dette TASK-013 corrigée : plus aucun verrou « marqueur + venv
        # existent => tout est sauté ».
        self.assertNotIn("bc250_s2s_marker.stat.exists", self.taches)
        self.assertNotIn("register: bc250_s2s_marker\n", self.taches)

    def test_changement_de_version_rend_le_marqueur_changed(self):
        # Le marqueur porte les variables de version des defaults : changer un
        # pin change le contenu écrit, donc le `copy` est `changed`, donc les
        # installs repartent — même quand le marqueur et l'interpréteur du venv
        # existent déjà (c'était le trou de TASK-013).
        copie = self._bloc(self.TACHE_ECRITURE)
        marqueur = self._pins(copie)
        self.assertTrue(marqueur, "le marqueur doit lister les pins")
        for paquet, variable in marqueur.items():
            with self.subTest(paquet=paquet):
                self.assertIn(f"{{{{ {variable} }}}}", copie)
                self.assertRegex(self._version_defaut(variable), r"^\d+\.\d+")

    def test_toutes_les_dependances_sont_epinglees_par_egale(self):
        for install in self.INSTALLS + (self.TACHE_ECRITURE,):
            bloc = self._bloc(install)
            with self.subTest(install=install):
                self.assertNotIn(">=", bloc)
                self.assertNotIn("<", bloc)
                self.assertNotIn("*", bloc)
        # Aucun paquet nu dans les argv d'install : chaque nom porte `==`.
        # (`uv`, `pip`, `install` et `--python` sont la mécanique de la
        # commande, pas des paquets.) Depuis TASK-021, la tâche est dans un
        # `block:` imbriqué : argv et `when:` partagent la même indentation,
        # donc on ne scanne que le texte AVANT `changed_when:` (l'argv), à
        # n'importe quelle indentation.
        mecanique = {"pip", "install", "uv"}
        for install in self.INSTALLS:
            argv = self._bloc(install).split("changed_when:")[0]
            nus = [
                nom
                for nom in re.findall(r"(?m)^\s+- ([a-z][a-z0-9_.\-]*)\s*$", argv)
                if nom not in mecanique
            ]
            self.assertEqual(nus, [], f"paquets non épinglés dans {install}: {nus}")

    def test_marqueur_reflete_les_versions_reellement_installees(self):
        argv: dict[str, str] = {}
        for install in self.INSTALLS:
            argv.update(self._pins(self._bloc(install)))
        marqueur = self._pins(self._bloc(self.TACHE_ECRITURE))

        for paquet, variable in argv.items():
            with self.subTest(paquet=paquet):
                self.assertIn(paquet, marqueur, "le marqueur doit lister chaque pin")
                self.assertEqual(marqueur[paquet], variable)
        # Le wheel qwentts n'est pas dans un argv (`==`), il vient du fichier
        # SHA256 ; il doit tout de même figurer au marqueur.
        self.assertEqual(
            marqueur.get("qwentts_cpp_python"), "bc250_s2s_qwentts_version"
        )
        self.assertEqual(set(marqueur), set(argv) | {"qwentts_cpp_python"})

        for variable in marqueur.values():
            with self.subTest(variable=variable):
                self.assertRegex(self._version_defaut(variable), r"^\d+\.\d+")

    def test_rollback_du_marqueur_si_un_install_echoue(self):
        """TASK-021 : si l'un des trois `uv pip install` échoue après la
        copie du marqueur, le `rescue` restaure l'ancien contenu du marqueur
        (ou supprime le marqueur s'il n'existait pas) puis propage l'échec —
        sinon le marqueur porterait déjà les nouveaux pins et un run suivant
        sauterait la réinstallation (marqueur inchangé + venv présent)."""
        taches = self.taches
        # Ordre imposé : slurp ancien marqueur -> copy marqueur (register)
        # -> les trois installs -> rescue, tous dans le même `block:`.
        rang_slurp = taches.index(f"- name: {self.TACHE_SLURP}")
        rang_copie = taches.index(f"- name: {self.TACHE_ECRITURE}")
        self.assertLess(rang_slurp, rang_copie)
        self.assertTrue(_dans_block(taches, self.TACHE_ECRITURE))
        self.assertTrue(_dans_block(taches, self.TACHE_SLURP))
        rangs_installs = []
        for install in self.INSTALLS:
            with self.subTest(install=install):
                rang = taches.index(f"- name: {install}")
                self.assertLess(rang_copie, rang)
                self.assertTrue(_dans_block(taches, install))
                rangs_installs.append(rang)

        # Le `rescue` suit le DERNIER install et reste dans le bloc interne
        # (avant la prochaine tâche du bloc externe, l'unité systemd).
        pos_rescue = taches.index("\n      rescue:", rangs_installs[-1])
        self.assertLess(rangs_installs[-1], pos_rescue)
        self.assertLess(pos_rescue, taches.index("- name: Unité systemd du serveur vocal"))

        # Le contenu ancien est lu (slurp) avant d'être écrasé.
        slurp = self._bloc(self.TACHE_SLURP)
        self.assertIn("ansible.builtin.slurp", slurp)
        self.assertIn('src: "{{ bc250_s2s_root }}/.bc250-s2s-installed"', slurp)
        self.assertIn("register: bc250_s2s_marker_old", slurp)
        self.assertIn("when: bc250_s2s_marker_old_stat.stat.exists", slurp)

        rescue = _rescue(taches, self.INSTALLS[-1])
        # (a) ancien marqueur présent -> on réécrit son ANCIEN contenu vers
        # la même destination que la copie.
        restaure = _bloc_tache(rescue, "Restaurer l'ancien marqueur du serveur vocal")
        self.assertIn("ansible.builtin.copy", restaure)
        dest_copie = re.search(r'dest: "([^"]+)"', self._bloc(self.TACHE_ECRITURE)).group(1)
        dest_restaure = re.search(r'dest: "([^"]+)"', restaure).group(1)
        self.assertEqual(dest_copie, dest_restaure)
        self.assertIn("bc250_s2s_marker_old.content | b64decode", restaure)
        self.assertIn("when: bc250_s2s_marker_old_stat.stat.exists", restaure)

        # (b) aucun ancien marqueur -> on supprime le nouveau.
        supprime = _bloc_tache(rescue, "Supprimer le marqueur du serveur vocal")
        self.assertIn("ansible.builtin.file", supprime)
        self.assertIn("state: absent", supprime)
        self.assertIn('path: "{{ bc250_s2s_root }}/.bc250-s2s-installed"', supprime)
        self.assertIn("when: not bc250_s2s_marker_old_stat.stat.exists", supprime)

        # (c) l'échec est repropagé : le play reste bruyant, le run suivant
        # retente l'installation au lieu de la sauter.
        propage = _bloc_tache(rescue, "Propage l'échec de l'installation du serveur vocal")
        self.assertIn("ansible.builtin.fail", propage)
        self.assertIn("ansible_failed_result", propage)


class UniteLlamaSwapResilienteOOM(unittest.TestCase):
    """Le routeur doit survivre à un OOM sur un moteur enfant.

    Incident du 20/12/2026 : un pic mémoire a abattu llama-swap.service (~73 Mo
    RSS) et son user manager, laissant le port 8080 hors ligne jusqu'au
    redémarrage manuel. Deux gardes structurelles, vérifiées en TEXTE :
    `OOMPolicy=continue` empêche l'OOM-killer de stopper tout le cgroup de
    l'unité quand un enfant est tué (défaut `stop`), et `Restart=always`
    garantit le redémarrage même après une sortie propre.

    Unité UTILISATEUR : aucune directive nécessitant des privilèges root —
    `OOMScoreAdjust=-…` est refusé ici, tout comme `User=`/`Group=` qui
    feraient tourner l'unité en init_t (vérifié le 31/10/2026).
    """

    UNITE = ROLE / "templates/llama-swap.service.j2"
    GARDES = (
        "EnvironmentFile=/etc/bc250/llama-server.env",
        "NoNewPrivileges=true",
        "PrivateTmp=true",
        "LimitNOFILE=65535",
        "TimeoutStopSec=60",
    )

    def setUp(self) -> None:
        self.unite = _lire(self.UNITE)
        self.service = (
            self.unite.split("[Service]", 1)[1].split("[Install]", 1)[0]
            if "[Service]" in self.unite
            else ""
        )

    def _actives(self, texte: str | None = None) -> str:
        """Lignes actives (hors commentaires) du `[Service]` ou de `texte`."""
        source = self.service if texte is None else texte
        return "\n".join(
            ligne
            for ligne in source.splitlines()
            if not ligne.lstrip().startswith(("#", ";"))
        )

    def test_section_service_presente(self):
        self.assertRegex(self._actives(self.unite), r"(?m)^\[Service\]\s*$")
        self.assertIn("[Service]", self.unite)

    def test_oom_policy_continue_dans_service(self):
        actifs = self._actives()
        # Seule une directive ACTIVE, non commentée, compte : le commentaire
        # qui explique le défaut `stop` ne doit pas être pris pour une config.
        self.assertRegex(
            actifs,
            r"(?m)^OOMPolicy=continue\s*$",
            "OOMPolicy=continue doit être une directive active du [Service]",
        )
        self.assertIsNone(
            re.search(r"(?m)^\s*OOMPolicy\s*=\s*stop\s*$", actifs),
            "OOMPolicy=stop stopperait tout le cgroup de l'unité sur un OOM enfant",
        )

    def test_restart_always_avec_secours(self):
        actifs = self._actives()
        self.assertRegex(
            actifs,
            r"(?m)^Restart=always\s*$",
            "Restart=always doit être une directive active du [Service]",
        )
        self.assertRegex(
            actifs,
            r"(?m)^RestartSec=5\s*$",
            "RestartSec=5 doit être une directive active du [Service]",
        )
        self.assertIsNone(
            re.search(r"(?m)^\s*Restart\s*=\s*on-failure\s*$", actifs)
        )
        self.assertLess(
            re.search(r"(?m)^Restart=always\s*$", actifs).start(),
            re.search(r"(?m)^RestartSec=5\s*$", actifs).start(),
        )

    def test_aucune_directive_privillegiee(self):
        for directive in (
            r"OOMScoreAdjust\b",
            r"User\s*=",
            r"Group\s*=",
            r"SupplementaryGroups\s*=",
        ):
            with self.subTest(directive=directive):
                self.assertIsNone(
                    re.search(rf"(?m)^\s*{directive}", self.service),
                    f"directive incompatible avec une unité utilisateur : {directive}",
                )

    def test_directives_existantes_conservees(self):
        actifs = self._actives()
        for fragment in self.GARDES:
            with self.subTest(fragment=fragment):
                self.assertRegex(
                    actifs,
                    rf"(?m)^{re.escape(fragment)}\s*$",
                    f"{fragment} doit être une directive active du [Service]",
                )


class CoResidenceAudioCpp(unittest.TestCase):
    """Ticket #283 : max_loaded_models paramétrable, défaut 2 mesuré sur la carte.

    Avec max_loaded_models=1, chaque bascule STT↔TTS recharge le modèle évincé
    (Kokoro 13,9–14,2 s, Parakeet-TDT 1,3–1,9 s mesurés le 26/12/2026). À 2,
    parakeet-tdt-v3 + kokoro (ou pocket-tts-fr) restent résidents : bascule
    sans rechargement, GTT combinée mesurée 2,95 Gio au pic (m2) et 3,38 Gio
    en m3, RSS process max 1 406 Mio (m2) / 1 412 Mio (m3), MemAvailable
    ≥ 8 594 Mio (m2).
    """

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.kokoro = _lire(ROLE / "templates/kokoro-server.json.j2")

    def test_defaut_deux_modeles_residents(self):
        trouve = re.search(
            r"^bc250_audio_max_loaded_models:\s*(\d+)\s*$", self.defauts, re.MULTILINE
        )
        self.assertIsNotNone(trouve, "bc250_audio_max_loaded_models absent des defaults")
        self.assertEqual(trouve.group(1), "2")

    def test_gabarit_utilise_la_variable_et_plus_le_un_en_dur(self):
        self.assertIn(
            '"max_loaded_models": {{ bc250_audio_max_loaded_models | int }},', self.kokoro
        )
        self.assertNotIn('"max_loaded_models": 1,', self.kokoro)


class STTLiveParakeetEtTTSCoResident(unittest.TestCase):
    """Ticket #357 : STT Live HTTP Parakeet-TDT-v3 + TTS PocketTTS-FR alba.

    Mesures carte du 27/12/2026 (docs/bc250/issue-357-s2s-subsecond.md) :
    faster-whisper-small CPU 2,69-2,85 s/clip contre 0,11-0,16 s/clip pour
    Parakeet via `--stt openai` (WER 1,85 %) ; PocketTTS alba WAV bufferisé
    0,11-0,20 s contre LFM3 flux 0,08-0,16 s mais chargement à froid 7,4 s.
    Les deux modèles vivent dans le même processus audiocpp `tts-fr` et restent
    co-résidents grâce à `max_loaded_models: 2`.
    """

    def setUp(self) -> None:
        self.defauts = _lire_defauts()
        self.unite = _lire(ROLE / "templates/speech-to-speech.service.j2")
        self.taches = _lire(ROLE / "tasks/speech_to_speech.yml")

    def _valeur(self, variable: str) -> str:
        trouve = re.search(
            rf'^{variable}: "?([^"\s]+)"?\s*$', self.defauts, re.MULTILINE
        )
        self.assertIsNotNone(trouve, f"{variable} doit être défini dans les defaults")
        return trouve.group(1)

    def test_stt_live_appelle_parakeet_par_http_openai(self):
        self.assertEqual(self._valeur("bc250_s2s_stt_backend"), "openai")
        self.assertEqual(self._valeur("bc250_s2s_stt_model"), "parakeet-tdt-v3")
        self.assertEqual(self._valeur("bc250_s2s_stt_language"), "fr")
        self.assertEqual(self._valeur("bc250_s2s_stt_response_format"), "json")
        self.assertIn(
            'bc250_s2s_stt_base_url: "http://127.0.0.1:{{ bc250_llama_port }}/v1"',
            self.defauts,
        )
        # Plus de faster-whisper comme backend par défaut (le paquet reste
        # installé pour rollback, mais l'unité ne le charge plus).
        self.assertNotIn("Systran/faster-whisper-small", self.defauts)
        for fragment in (
            "--stt {{ bc250_s2s_stt_backend }}",
            "--openai_stt_base_url {{ bc250_s2s_stt_base_url }}",
            "--openai_stt_model {{ bc250_s2s_stt_model }}",
            "--openai_stt_language {{ bc250_s2s_stt_language }}",
            "--openai_stt_response_format {{ bc250_s2s_stt_response_format }}",
            "--openai_stt_timeout {{ bc250_s2s_stt_timeout }}",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, self.unite)
        self.assertNotIn("--stt faster-whisper", self.unite)
        self.assertNotIn("faster_whisper_stt", self.unite)

    def test_tts_live_pockettts_coresident_en_wav(self):
        self.assertEqual(self._valeur("bc250_s2s_tts_backend"), "openai")
        self.assertEqual(self._valeur("bc250_s2s_openai_tts_model"), "pocket-tts-fr")
        self.assertEqual(self._valeur("bc250_s2s_openai_tts_voice"), "alba")
        # audio.cpp renvoie toujours audio/wav : le handler speech-to-speech
        # refuse WAV quand on demande pcm, d'où response_format=wav.
        self.assertEqual(self._valeur("bc250_s2s_openai_tts_response_format"), "wav")
        self.assertIn(
            'bc250_s2s_openai_tts_base_url: "http://127.0.0.1:{{ bc250_llama_port }}/v1"',
            self.defauts,
        )
        self.assertNotIn('bc250_s2s_openai_tts_model: "LFM3-Audio-2B-Q4_K_M"', self.defauts)
        for fragment in (
            "--tts {{ bc250_s2s_tts_backend }}",
            "--openai_tts_base_url {{ bc250_s2s_openai_tts_base_url }}",
            "--openai_tts_model {{ bc250_s2s_openai_tts_model }}",
            '--openai_tts_voice "{{ bc250_s2s_openai_tts_voice }}"',
            "--openai_tts_response_format {{ bc250_s2s_openai_tts_response_format }}",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, self.unite)
        self.assertNotIn("LFM3-Audio-2B-Q4_K_M", self.unite)

    def test_activation_suit_le_pack_audio_sans_lfm3(self):
        # LFM3 n'est plus requis : le Live dépend d'audio.cpp (`tts-fr`) et du
        # pack étendu qui porte les alias parakeet-tdt-v3 et pocket-tts-fr.
        self.assertNotIn("LFM3-Audio-2B-Q4_K_M", self.taches)
        self.assertIn(
            "when: bc250_s2s_enabled | bool and bc250_tts_active | bool "
            "and bc250_audio_extra_models_enabled | bool",
            self.taches,
        )

    def test_alias_audio_cpp_presents_dans_le_pack_etendu(self):
        # Les modèles configurés pour le Live doivent être des alias du pack
        # audio.cpp (`tts-fr`) : un renommage d'alias côté pack ou un modèle
        # hors `bc250_audio_extra_models` doit faire échouer ce test.
        bloc = self.defauts.split("bc250_audio_extra_models:")[1].split(
            "bc250_pocket_tts_fr_embeddings:"
        )[0]
        ids_pack = set(re.findall(r'^\s*- id: "([^"]+)"', bloc, re.MULTILINE))
        for model_id in ("parakeet-tdt-v3", "pocket-tts-fr"):
            with self.subTest(model_id=model_id):
                self.assertIn(model_id, ids_pack)
        self.assertEqual(self._valeur("bc250_s2s_stt_backend"), "openai")
        self.assertEqual(self._valeur("bc250_s2s_tts_backend"), "openai")
        self.assertIn(self._valeur("bc250_s2s_stt_model"), ids_pack)
        self.assertIn(self._valeur("bc250_s2s_openai_tts_model"), ids_pack)
        # max_loaded_models=2 est la condition de co-résidence Parakeet+Pocket.
        self.assertRegex(self.defauts, r"(?m)^bc250_audio_max_loaded_models: 2\s*$")

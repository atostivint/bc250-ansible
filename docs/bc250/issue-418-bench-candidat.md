# #418 — Harness de bench sandboxé pour GGUF candidats

**Statut de l'exécution carte : DIFFÉRÉE — aucun candidat téléchargé, aucun serveur lancé, aucune mesure réelle dans cette note.** La BC-250 reste sous suspension de mesure GPU (stabilité #359, resets `0xCF9` non élucidés, pas de réveil automatique). Ce ticket livre le **code**, les **tests hors-ligne** et le **protocole prêt à exécuter**. Aucune valeur de débit, de TTFT, de température ou de qualité n'est inventée.

## 1. Livraison

| Élément | Emplacement | Rôle |
|---|---|---|
| Harness CLI | `scripts/bench_candidat.py` | téléchargement gardé, serveur éphémère, bancs standard + agent-code, verdict JSONL, SHA256 et extraits YAML à valider |
| Tests hors-ligne | `tests/test_bench_candidat.py` | gardes disque/mémoire, matrice de presets, verdicts, nettoyage `finally`, protection du catalogue de production, téléchargement atomique, dry-run |
| Note | `docs/bc250/issue-418-bench-candidat.md` | ce document |
| README | section « Banc d'un GGUF candidat (#418) » | commandes et renvoi vers cette note |

Le script reste **stdlib uniquement** et réutilise les scripts du dépôt (`bench_modele.py`, `bench_catalogue.py`) sans modifier leur API ni leurs sorties par défaut. Aucun résultat réel de candidat n'est produit ici.

## 2. Design

### 2.1 Bac temporaire et garde disque

- Répertoire de travail : `/var/tmp/bc250-bench/` par défaut, surchargeable par `--work-dir` (nécessaire en dev/test).
- **Catalogue de production protégé** : `/var/lib/bc250/models` (constante `PROD_MODELS_DIR`, surchargeable uniquement par injection d'API pour les tests). Tout répertoire de travail, sortie JSONL ou YAML situé dedans est refusé avant toute écriture (`ecriture_catalogue_prod_refusee`). Le nettoyage vérifie aussi qu'il ne cible jamais ce chemin.
- **Taille attendue** : `--expected-size` explicite en octets, sinon requête `HEAD` et lecture de `Content-Length`. Si elle reste inconnue (HEAD en échec, en-tête absent), le téléchargement est **refusé avant toute écriture** (`taille_inconnue`), comportement conservateur documenté. L'option explicite `--allow-unknown-size` permet de poursuivre avec la seule marge de sécurité.
- **Marge de sécurité** : `--disk-margin-mib` (défaut **1024 Mio** = 1 GiB), explicite dans le plan et dans le record (`seuils.marge_disque_octets`). La sonde d'espace libre est injectable (`free_bytes_fn`) ; elle interroge le **work-dir lui-même résolu s'il existe déjà** (point de montage ou lien symbolique vers un autre volume compris), sinon son **parent existant** résolu, sans jamais créer le work-dir.
- **Avant téléchargement** : la taille est résolue (`--expected-size` ou `HEAD`), puis `libre >= taille + marge` est contrôlé par `verifier_disque` **avant** `mkdir` du work-dir ; sinon rejet `disque_insuffisant` ou `taille_inconnue` sans téléchargement, sans processus et sans répertoire de travail créé. Un `HEAD` réseau a pu avoir lieu pour résoudre la taille si `--expected-size` n'est pas fourni ; le refus pour espace insuffisant avec taille explicite n'en fait aucun. Si le refus intervient avant création du work-dir et que `--out-jsonl` pointe par défaut dedans, le journal n'est pas écrit (pour ne pas recréer le répertoire) et `journal_erreur` le signale ; une sortie JSONL explicite hors du work-dir reste écrite.
- **Téléchargement atomique** : `telecharger_candidat` écrit `<fichier>.gguf.part` puis `os.replace` vers `<fichier>.gguf` seulement une fois la taille attendue atteinte. Une partie existante est reprise avec `Range: bytes=<offset>-` (réponse `206` ajoutée, `200` réécrite depuis zéro) ; `416` est une erreur. Toute erreur, taille incomplète/dépassée, annulation (`cancel_event`) ou échec de `os.replace` supprime le `.part` et ne laisse aucun fichier final. Le nom de fichier est validé (pas de chemin, extension `.gguf`).

### 2.2 Serveur éphémère isolé

- Port par défaut **18090**, distinct du port de production **8080** (refus si `--port 8080`) et hors plage `startPort: 18100` de llama-swap : **tout port `>= 18100` est refusé** (`PLAGE_SWAP_START`) ; `--port` reste configurable sous cette borne.
- Le modèle servi est **uniquement** le fichier téléchargé dans le bac temporaire ; aucun chemin `/var/lib/bc250/models` n'entre dans la commande, et aucun `--slot-save-path` n'est posé.
- Commande construite par `construire_commande_serveur` :

  ```text
  <llama-server> --host 127.0.0.1 --port 18090 --alias <id> --model <bac>/<fichier>.gguf
    -c 32768 --n-gpu-layers 999 --flash-attn on
    --cache-type-k q8_0 --cache-type-v q4_0 --cache-ram 0
    --parallel 1 --jinja --metrics
  ```

- **Matrice de presets sûrs** (`PRESETS_KV`) : d'abord `q8_0` / `q4_0`, puis **un seul repli** symétrique `q4_0` / `q4_0` si le premier échoue au démarrage (code de sortie, `/health` en timeout ou OOM reconnu dans le log). Aucun troisième essai.
- **Garde `MemAvailable`** : seuil strict `> 512 Mio` (`--mem-seuil-mib`). Vérifiée :
  1. avant même d'instancier le lanceur ;
  2. avant chaque tentative de preset ;
  3. avant chaque requête HTTP du banc (`generate_fn`) ;
  4. avant chaque relevé mémoire des bancs (`memory_fn`) ;
  5. en tâche de fond toutes les `--mem-poll-s` secondes (défaut 2 s), pendant les bancs.
  Une valeur `<= 512 Mio`, une sonde muette ou une exception déclenchent l'arrêt propre du serveur éphémère et le rejet `oom_guard`. En test, `--mem-poll-s 0` désactive la boucle de fond pour un séquencement déterministe.
- **Lanceur abstrait** : `--launcher-factory` est injectable dans `run_candidate`/`main` ; les tests fournissent une fabrique factice simulant prêt, échec ou OOM. Le lanceur réel `ServeurEphemere` (Popen, attente `/health`, arrêt idempotent du groupe de processus) n'est jamais exécuté hors d'une fenêtre opérateur.

### 2.3 Bancs et couplage choisi

Le serveur éphémère expose l'API locale `http://127.0.0.1:<port>/v1/chat/completions` sans passerelle ni SSH. Les deux scripts existants ne sont pas modifiés :

- **Banc standard (`bench_modele.py`)** : `_executer_banc_standard` appelle réellement `bench_modele.main` en processus, en remplaçant temporairement ses globals le temps de l'appel : `generate` pointe le client HTTP local (avec garde mémoire), `memory` pointe la sonde de garde, `EVICT` devient l'id du candidat pour le cold start, et `api` est une doublure locale inerte (`state=ready`, `keep_awake=true`) pour ne jamais contacter la passerelle. Le rapport JSON existant est converti en record JSONL dans le bac. Ce couplage évite de dupliquer la grille standard et ne change pas le script. Les globals et `sys.argv` sont restaurés dans un `finally`, y compris si le banc lève ou appelle `SystemExit` ; un `SystemExit` du banc est converti en `banc_standard_erreur`/`banc_agent_erreur` (record rejeté explicite, jamais de sortie CLI silencieuse 0).
- **Profil agent-code (`bench_catalogue.py`)** : `_executer_agent_code` appelle l'API importée `bench_catalogue.run_campaign(profile="agent-code", api_fn=locale, generate_fn=..., memory_fn=...)`, équivalent de `--profile agent-code --fail-on-error` (code de sortie 1 si un record finit `status=error`). Le JSONL écrit par la campagne est relu depuis le disque pour collecter les métriques (decode, TTFT, préludes 8k/16k, `cache_reuse`, outils, patchs, erreurs).
- **Thinking désactivé** : chaque requête des deux bancs porte `chat_template_kwargs: {"enable_thinking": false}` (même défaut que `bench_modele.generate`, nécessaire aux grilles 256/512 jetons et au profil agent-code #417). Ce défaut est posé avant `payload.update(extra)` : un appelant qui fournit explicitement `chat_template_kwargs` peut donc le surcharger.
- Les sorties JSONL temporaires des deux bancs sont **dans le bac**, donc supprimées au nettoyage ; le verdict persistant conserve les métriques résumées et les records complets sous `metrics.standard` / `metrics.agent_code`.

### 2.4 Verdict et critères

Un enregistrement JSONL par candidat est ajouté à `--out-jsonl` (défaut `<work-dir>/verdicts.jsonl`) avec : `model`, `url`, `timestamp` UTC, `verdict` (`accepte` / `rejete`), `ok`, `reasons`, `metrics`, `sha256`, `yaml_output`, `preset_kv`, `port`, `error`. Le CLI rend **0 si accepté, 1 si rejeté** (le rejet est un résultat normal, consigné). Le JSON stdout de résumé conserve `model`, `verdict`, `reasons`, `sha256`, `yaml_output` et ajoute `journal_erreur` et/ou `error` seulement lorsqu'ils sont renseignés (un journal JSONL impossible à écrire n'est donc plus silencieux, sans changer le code de sortie par défaut). Un identifiant `--id` vide, commençant par `-` ou contenant un caractère de contrôle est refusé en amont (`model_id_invalide` / erreur argparse), pour ne jamais laisser argparse de `bench_modele` interpréter l'id comme une option.

| Raison | Déclencheur |
|---|---|
| `disque_insuffisant` | libre `< taille + marge` (ou `< marge` en `--allow-unknown-size`) |
| `taille_inconnue` | ni `--expected-size` ni `Content-Length`, sans `--allow-unknown-size` |
| `telechargement_echoue` / `telechargement_annule` | erreur réseau/HTTP/taille, rename, annulation ; `.part` supprimé |
| `oom_guard` | `MemAvailable <= 512 Mio` ou sonde indisponible, avant ou pendant |
| `serveur_echec` / `oom_serveur` | les deux presets échouent au démarrage (OOM reconnu ou non) |
| `banc_standard_erreur` / `banc_agent_erreur` | statut non `ok`, code de sortie équivalent `--fail-on-error` non nul, ou `SystemExit` du banc appelé |
| `decode_insuffisant` | une des trois mesures de décodage absente ou minimum **< 15 tok/s** |
| `model_id_invalide` | identifiant vide, commençant par `-` ou avec caractère de contrôle |
| `tool_ko` | tool-calling standard ou agent-code absent, faux ou score nul |
| `qualite_insuffisante` | métrique qualité absente/0 ou score sous le seuil configurable |
| `ecriture_catalogue_prod_refusee` | travail ou sortie explicite dans `/var/lib/bc250/models` |
| `exception` | toute autre exception inattendue, consignée et nettoyée |

**Décodage** : les **trois mesures sont exigées** — `median_gen_tok_s` du banc standard, `decode_prose` et `decode_code` du profil agent-code ; l'absence de l'une d'elles (ou un profil agent-code non `ok`) donne `decode_insuffisant`, même si les autres passent. `decode_tok_s` retenu est le **minimum** de ces mesures. Le seuil par défaut est **15 tok/s** (`--min-decode`), conservateur : la moindre mesure sous le seuil rejette.

**Tool-calling** : exige `tool.ok` du banc standard **et** `tool.ok` du scénario agent-code (3 tours, appels tous valides). Un `status` non `ok` est déjà couvert par `banc_*_erreur` ; un score nul ou un champ manquant sur un banc terminé `ok` donne `tool_ko`.

**Qualité — critère explicite et configurable** :
- contrôle standard : français (`fr.ok`) et JSON strict (`json.ok`) ;
- contrôle agent-code : suite de patches vérifiée (`patch.ok` et `patch.ratio > 0`, 3 tâches) ;
- `quality_score` = nombre de contrôles réussis / 3 ; défaut conservateur `--min-qualite 1.0` (les trois doivent passer) ;
- **toute métrique absente** (dictionnaire ou booléen manquant), **score nul**, ou score `< --min-qualite` → `qualite_insuffisante`, même si le seuil est abaissé ;
- une erreur du banc standard (`status=error` ou décodage absent) est un rejet explicite (`banc_standard_erreur`), de même qu'une erreur du profil agent-code.

### 2.5 SHA256 et extraits YAML

Uniquement si tous les seuils passent, après **arrêt de la garde mémoire et re-vérification finale de `guard.depassee` et `reasons`** :

1. calcul du **SHA256** du GGUF téléchargé (jamais d'un fichier du catalogue de production), suivi d'un dernier contrôle mémoire explicite ;
2. écriture d'un **document YAML de review** dans `--out-yaml` (défaut `<work-dir>/extraits-<id>.yaml`), avec en-tête `À VALIDER` et mention `NE PAS APPLIQUER AUTOMATIQUEMENT`, via fichier temporaire voisin + `os.replace` atomique (pas de fichier partiel) ; un dernier contrôle mémoire suit l'écriture et, si le verdict final est rejeté, le `finally` supprime le YAML écrit et le record rejeté ne porte ni SHA ni `yaml_output` ;
3. le document contient les quatre extraits sous leurs clés de premier niveau réelles : `bc250_models` (10_models_catalog : clés `name`, `url`, `sha256`, `size_gib`), `bc250_model_bundles` (15_model_selection : `id`, `files`), `bc250_swap_models` (25_swap_models : `id`, `name`, `file`, `ctx`, `parallel`, KV, `spec_ngram: false`), `bc250_router_presets` (20_inference_presets : `c`, `parallel`, `cache-type-k`, `cache-type-v`). Les clés sont strictement celles des entrées existantes ; KV symétrique rend `kv_type`, KV asymétrique rend `kv_type_k`/`kv_type_v` ;
4. **aucun fichier de `roles/bc250_node/defaults/main/` n'est écrit**, aucun commit/apply automatique. Le fichier YAML est un brouillon à reporter manuellement après revue et tests.

### 2.6 Nettoyage garanti

Un `finally` unique, après tout succès comme toute exception :

- arrête la boucle de garde mémoire ;
- appelle `arreter()` du lanceur éphémère (idempotent, groupe de processus inclus en réel) ;
- supprime le répertoire temporaire du candidat (GGUF, `.part`, logs serveur, JSONL de bancs) via `rmtree`, avec garde explicite contre le catalogue de production ;
- consigne le verdict final dans le JSONL, même si une étape a levé au milieu.

### 2.7 `--dry-run`

`python3 scripts/bench_candidat.py --dry-run --url <url> --id <id> [--expected-size <octets>]` affiche : identifiant/fichier/URL, répertoire de travail, catalogue protégé, port dédié vs 8080, taille attendue (sans appel `HEAD` — « HEAD non appelé en dry-run »), marge, espace libre mesuré par la sonde, **les deux commandes serveur complètes** (port, `-c 32768`, KV, `--cache-ram 0`), les deux bancs, les seuils et les chemins de sortie. Il ne fait **aucun appel réseau, ne lance aucun processus et n'écrit aucun fichier**, même si les sorties sont fournies ; code de sortie 0. Une taille inconnue y est signalée « refus prévu sauf `--allow-unknown-size` ».

## 3. Tests hors-ligne

Commande : `python -m unittest discover -s tests` (Windows/Zenon) ou `python3` sous Linux. Les tests de ce ticket :

- **Disque** : refus avant téléchargement si libre insuffisant (doublure de téléchargement interdite), borne exacte taille + marge, taille inconnue refusée sans option, comportement `--allow-unknown-size` documenté/testé, résolution par `head_fn` et priorité de `--expected-size`, HEAD en échec → `None` ; sonde sur parent existant si le work-dir est absent, sur le **work-dir résolu lui-même** s'il existe (et sur sa cible résolue via un lien symbolique) et **work-dir inexistant après refus** (y compris avec `--out-jsonl` par défaut).
- **Mémoire** : `MemAvailable` à 512 Mio → aucun démarrage, sonde `None` → rejet, baisse en plein banc → serveur arrêté et `oom_guard`, test direct de `GardeMemoire` ; **boucle de fond** avec faible intervalle où la sonde chute pendant un faux banc qui attend → serveur arrêté et `oom_guard` ; chute pendant le calcul SHA → aucun `extraits.yaml` résiduel, record rejeté `oom_guard`, SHA/YAML nuls.
- **Presets** : commande exacte (port 18090 distinct de 8080, `-c 32768`, KV `q8_0`/`q4_0`, `--cache-ram 0`, pas de chemin de production, pas de slot-save), matrice à deux presets, repli unique après échec OOM, deux échecs → deux tentatives seulement et rejet, port 8080 refusé, **plage `>= 18100` refusée** (18100, 18200), 18090 accepté.
- **Verdicts** : passage → SHA256 exact + JSONL relu + YAML `yaml.safe_load` (test sauté proprement si PyYAML absent, car la CI du rôle ne l'installe pas) et clés incluses dans celles des fichiers cibles ; repli symétrique → `kv_type` ; decode 14 → rejet et nettoyage ; **mesure `decode_code` agent-code absente → rejet `decode_insuffisant`** ; seuil configurable ; tool KO standard/agent ; qualité absente/0 et critère configurable ; métrique qualité absente rejetée même seuil relâché ; banc standard en erreur ; serveur non-OOM en échec ; `SystemExit` d'un banc converti en `banc_standard_erreur` ; `--id` commençant par `-` refusé par validation/argparse.
- **Nettoyage / production** : exception après verdict et exception d'un banc en plein milieu → serveur factice arrêté, logs supprimés, aucun `.gguf`/`.part` restant, verdict `rejete` consigné ; restauration des globals `bench_modele` et `sys.argv` après exception ou `SystemExit` ; travail ou YAML dans le catalogue factice refusé sans écriture ; fichier sentinelle intact ; les defaults du rôle sont inchangés octet pour octet.
- **Téléchargement** : rename atomique (`os.replace` appelé avec le `.part` présent et aucun final), reprise `Range`/206, serveur ignorant le `Range` (200), coupure en cours, taille incomplète, annulation, échec de rename et nom de fichier interdit → `.part` toujours nettoyé.
- **Dry-run** : exit 0, aucun appel `urlopen`/`Popen`/`subprocess.run`/HEAD/téléchargement/lanceur/HTTP (doublures qui lèvent), aucun fichier créé malgré des chemins de sortie fournis, plan complet ; taille inconnue sans HEAD ; port prod refusé.
- **Résumé CLI** : JSON stdout inchangé si tout va bien ; `journal_erreur` non vide exposé quand le JSONL ne peut pas être écrit (candidat accepté, exit 0 conservé), et `journal_erreur` + `error` exposés après refus précoce avec journal par défaut sauté.
- **Intégration des grilles réelles** : `bench_modele.main` et `bench_catalogue.run_campaign(profile="agent-code")` joués sur faux client HTTP, avec `_executer_bac` neutralisé pour n'ouvrir aucun sous-processus ; vérifie la collecte des métriques, le SHA, les extraits et que **toutes** les requêtes capturées des deux bancs portent `chat_template_kwargs: {"enable_thinking": false}`.

Les tests ci-dessus n'utilisent ni réseau, ni processus réel, ni fichier hors bac temporaire.

## 4. Protocole d'exécution réelle (différé, opérateur uniquement)

**Prérequis bloquants** : fenêtre validée par l'opérateur après traitement de la stabilité #359 et des resets #368. Aucun réveil automatique, aucun cycle d'alimentation, aucun redémarrage de service sans opérateur.

1. **Maintenance de la passerelle** : `POST /admin/maintenance` avec raison et TTL, attendre `active_requests=0`, arrêter le service utilisateur `llama-swap` (pratique #285/#370), préflight sans `--no-wake` magique : pas de `POST /admin/wake`. Vérifier `max_loaded_models` et qu'aucun modèle audio/embedding n'est chargé : **un seul GPU, un seul modèle à la fois**.
2. **Instrumentation avant** : relever `boot_id`, `journalctl --list-boots`, températures `edge`/`Tctl` et `MemAvailable`. Logger à 1 Hz (edge, Tctl, MemAvailable, GTT, SCLK, éventuellement `monitor.log`) vers un fichier persistant hors du bac nettoyé. Refroidissement : ne démarrer un tir froid que si `edge <= 58 °C` et `Tctl <= 62 °C` (#359).
3. **Plan** : lancer d'abord le dry-run (aucun réseau) et le conserver :

   ```bash
   python3 scripts/bench_candidat.py --dry-run \
     --url "https://exemple.invalid/candidat.gguf" \
     --id mon-candidat --expected-size <octets>
   ```

4. **Exécution** (exemple avec un seul candidat, jamais suivi automatiquement d'un second sans refroidissement/revue) :

   ```bash
   python3 scripts/bench_candidat.py "https://exemple.invalid/candidat.gguf" \
     --id mon-candidat --expected-size <octets> \
     --work-dir /var/tmp/bc250-bench \
     --out-jsonl /var/tmp/bc250-bench/verdicts.jsonl \
     --out-yaml /var/tmp/bc250-bench/extraits-mon-candidat.yaml
   ```

   Le script télécharge dans `/var/tmp/bc250-bench/candidat-*/`, lance **uniquement** le serveur éphémère sur `127.0.0.1:18090`, exécute les deux bancs, puis nettoie le bac temporaire en `finally`. Il ne touche ni `/var/lib/bc250/models`, ni `llama-swap`, ni les defaults du rôle.
5. **Surveillance opérateur pendant le tir** : seuils d'arrêt immédiat **au premier reset brutal / trace `0xCF9`**, ou au premier signe anormal (OOM, zram anormal, température en approche). Garde thermique de coupure : **`edge = 87 °C` ou `Tctl = 86 °C`** ; limites opérateur `edge < 88 °C`, `Tctl < 86 °C` (#359/#417). Ne pas enchaîner plusieurs benches ; session cumulée bornée (repère #359 : 2 h maximum, refroidissement entre tirs). Si un reset survient : **on s'arrête**, on note l'heure, on relit `journalctl -k -b -1` et le log de surveillance, on attend le retour SSH (deux boots + convergence UMA), puis on décide avec l'opérateur de continuer ou d'abandonner.
6. **Après le tir** : relever `boot_id`, journal, températures, `nvme smart-log` si un reset est suspecté ; conserver les sorties utiles sous un bac dédié (le JSONL de verdict est déjà hors du répertoire temporaire supprimé ; copier les logs de surveillance et, si nécessaire, le log serveur avant nettoyage). Vérifier le verdict et les raisons. Si accepté : relire le SHA256 et le YAML d'extraits, reporter manuellement dans les quatre defaults **après revue**, puis passer les tests et la PR habituelle. Aucun commit/apply n'est fait par le harness.
7. **Nettoyage du bac** : `rm -rf /var/tmp/bc250-bench/` après revue (ou suppression des seuls fichiers temporaires résiduels en cas d'interruption brutale), sans jamais toucher `/var/lib/bc250/models`.
8. **Restauration** : redémarrer le service `llama-swap` utilisateur, vérifier `/health` et `/v1/models`, lever la maintenance de la passerelle. Si un reset est survenu, ne pas redémarrer automatiquement sans opérateur.

## 5. Limites et éléments non vérifiés

- **Aucun essai réel** : le comportement effectif de `llama-server` (arguments binaires épinglés, `/health`, débit réel, OOM Vulkan) n'est pas observé ici ; seule la construction de commande et la logique de garde sont testées.
- **HEAD Hugging Face** : selon le dépôt, une redirection peut ne pas exposer `Content-Length` sur HEAD ; dans ce cas fournir `--expected-size` (ou télécharger via un miroir qui l'expose) plutôt que de dépendre de `--allow-unknown-size`.
- **Métriques mémoire/GPU** : la sonde de garde lit `MemAvailable` local (`/proc/meminfo`) et le transmet comme `avail_mib` aux bancs ; `gtt_used`/température/SCLK ne sont pas collectés par ce script (les logs 1 Hz opérateur restent la source pour #359). Un relevé enrichi serait un ajout séparé.
- **Couplage banc standard** : `bench_modele.main` est appelé en processus avec ses globals remplacés ; ce n'est pas une exécution CLI séparée, mais la même grille et le même rapport JSON, sans passerelle ni SSH. Toute évolution future de ses globals devra être suivie par les tests d'intégration.
- **Patches agent-code** : le harnais existant exécute le code candidat en bac temporaire local (limites #417 inchangées) ; les tests de ce ticket neutralisent `_executer_bac` pour n'ouvrir aucun processus.
- **Qualité** : le score par défaut exige FR + JSON strict + 3/3 patchs ; il ne remplace pas une revue humaine des extraits ni une mesure de qualité sur des prompts réels.

## 6. Convergence #455 — notateur et critères relatifs

Depuis #455, le notateur de référence pour tout banc qualitatif est
`scripts/grade_qualitatif.py` (remplace `grade_b.py`, jamais versionné).
Les futurs bancs candidats (#371, #374, #375) suivent la chaîne unique :

1. **`scripts/bench_candidat.py`** (#418) pour le serveur éphémère isolé,
   les bancs standard + agent-code (#417) et le verdict JSONL ;
2. **profil `--profile agent-code`** (#417) pour le scénario d'outils
   multi-tour et les patchs vérifiés en bac ;
3. **`scripts/grade_qualitatif.py`** en rejeu hors carte sur les sorties
   brutes pour la grille T1–T5/R1/R2/C1/J1/TL2 (son record JSONL
   `grade_qualitatif/1` s'ajoute au verdict #418 sans changer son schéma).

Critères GO **relatifs à la baseline mesurée dans la même session**
(score candidat ≥ baseline − epsilon, epsilon explicite dans le rapport),
jamais de seuil absolu inatteignable : sur #372, la référence prod
Qwen4 IQ1_S plafonne à 4,25/5 à cause de T2 (0,25/1), donc un critère
« ≥ 4,5/5 » échoue même pour la baseline elle-même. T2/TL2 sont évalués
avec l'un des deux contrats corrigés du notateur — prompt parallèle
explicite (« dans un seul et même message, deux appels indépendants »)
ou protocole séquentiel deux tours — jamais avec l'ancien prompt ambigu
« puis » en un seul tour (voir `docs/bc250/issue-455-grade-qualitatif.md`).

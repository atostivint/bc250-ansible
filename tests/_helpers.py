"""Constantes et helpers partagés par les tests structurels du rôle BC-250.

Ces tests lisent les fichiers du dépôt en TEXTE, jamais via YAML ni Ansible :
le job de CI n'installe ni pyyaml ni ansible (voir `.orchestrator/decisions.md`,
décision 4). Un `import yaml` ou `import ansible` ici casserait la CI.

Ce module ne contient aucun test : il n'est pas collecté par
`python3 -m unittest discover -s tests` (le motif par défaut est `test*.py`).
"""

from __future__ import annotations

import pathlib

RACINE = pathlib.Path(__file__).resolve().parents[1]
ROLE = RACINE / "roles/bc250_node"
PLAYBOOK = RACINE / "playbooks/bc250-setup.yml"
DEFAUTS = ROLE / "defaults/main"

MODULES_INTERDITS = (
    "ansible.builtin.dnf",
    "ansible.builtin.dnf5",
    "ansible.builtin.package",
    "ansible.builtin.yum",
    "community.general.rpm_ostree_pkg",
)


def _lire(chemin: pathlib.Path) -> str:
    return chemin.read_text(encoding="utf-8")


def _lire_defauts() -> str:
    """Variables par défaut du rôle, en un seul texte.

    Ansible charge nativement tous les `*.yml` de `defaults/main/` et fusionne
    leurs clés : le découpage par domaine est donc transparent pour le rôle.
    Les tests, eux, lisent le TEXTE (voir `decisions.md`, décision 4) : ce
    helper recolle les fichiers dans l'ordre alphabétique, séparés par une
    ligne vide — exactement l'ordre de chargement d'Ansible. Un motif qui
    s'étendait sur plusieurs blocs de l'ancien `defaults/main.yml` continue
    ainsi de fonctionner ; s'il traverse deux fichiers, c'est le découpage
    qu'il faut corriger, pas l'assertion.
    """
    return "\n".join(_lire(p) for p in sorted(DEFAUTS.glob("*.yml")))


def _fichiers_taches() -> dict[str, str]:
    return {p.name: _lire(p) for p in sorted((ROLE / "tasks").glob("*.yml"))}

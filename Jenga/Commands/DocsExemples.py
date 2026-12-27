# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
# -*- coding: utf-8 -*-
"""
jenga docs exemples : aucun exemple ne ment.

Chaque exemple de la documentation est un vrai programme, `<dossier>/<Couche>/<Module>/<nom>.cpp`, construit par
Jenga sous le nom de projet `<prefixe><Module>_<nom>`. Cette commande lance chaque programme depuis la racine du
workspace (fenêtre cachée, sans console), compare sa sortie à `<nom>.attendu` et écrit exemples.json : le code,
ses extraits balisés (`// [extrait:nom]` ... `// [/extrait]`), la sortie réelle et le verdict. Le générateur du
site n'affiche que ce fichier : la sortie montrée est celle de la construction, jamais recopiée.

Code 1 si un exemple manque d'exécutable, si son exécutable est plus ancien que sa source (la construction a donc
échoué ou n'a pas eu lieu : on ne lance pas un programme périmé), si son code de retour n'est pas 0, ou si sa sortie
diffère de l'attendu.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

_EXTRAIT = re.compile(r"^[ \t]*//[ \t]*\[extrait:([A-Za-z0-9_-]+)\][ \t]*\n(.*?)^[ \t]*//[ \t]*\[/extrait\][ \t]*$",
                      re.M | re.S)


def LireExtraits(code: str) -> Dict[str, str]:
    """Les extraits balisés d'un exemple, sans leurs balises, désindentés."""
    out: Dict[str, str] = {}
    # un exemple extrait en CRLF (git sous Windows) perdait TOUS ses extraits, sans le dire
    for m in _EXTRAIT.finditer(code.replace("\r\n", "\n")):
        lignes = m.group(2).rstrip("\n").split("\n")
        retrait = min((len(l) - len(l.lstrip("\t ")) for l in lignes if l.strip()), default=0)
        out[m.group(1)] = "\n".join(l[retrait:] for l in lignes)
    return out


def CodeSansBalises(code: str) -> str:
    """Le programme complet tel qu'on le montre : les lignes de balises d'extrait retirées."""
    return "\n".join(l for l in code.replace("\r\n", "\n").split("\n")
                     if not re.match(r"^[ \t]*//[ \t]*\[/?extrait(:[A-Za-z0-9_-]+)?\][ \t]*$", l)).rstrip() + "\n"


def _CheminPublie(src: Path, racine: Path, dossier: Path) -> str:
    """Relatif au workspace, sinon au parent du dossier d'exemples (sans Path.is_relative_to : Python 3.9)."""
    try:
        return src.relative_to(racine).as_posix()
    except ValueError:
        return src.relative_to(dossier.parent).as_posix()


def TrouverExecutable(racine: Path, projet: str, config: str) -> Optional[Path]:
    """Le plus récent des exécutables nommés `projet` sous Build/Bin/<config>-*/ (toute plateforme hôte)."""
    candidats: List[Path] = []
    bin_dir = racine / "Build" / "Bin"
    if not bin_dir.is_dir():
        return None
    for d in bin_dir.glob(f"{config}-*"):
        for nom in (projet + ".exe", projet):
            candidats.extend(p for p in d.rglob(nom) if p.is_file())
    if not candidats:
        return None
    return max(candidats, key=lambda p: p.stat().st_mtime)


def Normaliser(texte: str) -> str:
    lignes = texte.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(l.rstrip() for l in lignes).strip("\n") + "\n"


def Lancer(racine: Path, dossier: Path, prefixe: str, config: str, delai: float = 60.0) -> Dict[str, Any]:
    resultats: List[Dict[str, Any]] = []
    for src in sorted(dossier.glob("*/*/*.cpp")):
        module = src.parent.name
        couche = src.parent.parent.name
        nom = src.stem
        projet = f"{prefixe}{module}_{nom}"
        code = src.read_bytes().decode("utf-8")
        attendu_f = src.with_suffix(".attendu")
        r: Dict[str, Any] = {
            "couche": couche, "module": module, "nom": nom, "projet": projet,
            "fichier": _CheminPublie(src, racine, dossier),
            "code": CodeSansBalises(code), "extraits": LireExtraits(code),
            "attendu": attendu_f.read_bytes().decode("utf-8") if attendu_f.exists() else None,
            "sortie": None, "code_retour": None, "statut": "echec", "raison": "",
        }
        exe = TrouverExecutable(racine, projet, config)
        if r["attendu"] is None:
            r["raison"] = f"{attendu_f.name} manque : un exemple sans attendu ne prouve rien"
        elif exe is None:
            r["raison"] = f"exécutable {projet} introuvable sous Build/Bin/{config}-* : construis-le d'abord"
        elif exe.stat().st_mtime < src.stat().st_mtime:
            r["raison"] = (f"{exe.name} est plus ancien que {src.name} : la construction a échoué ou n'a pas été "
                           "relancée ; on ne montre pas la sortie d'un programme périmé")
        else:
            env = dict(os.environ)
            env["NK_FENETRE_CACHEE"] = "1"
            drapeaux = 0x08000000 if os.name == "nt" else 0   # CREATE_NO_WINDOW : aucune console visible
            try:
                p = subprocess.run([str(exe)], cwd=str(racine), env=env, capture_output=True, timeout=delai,
                                   creationflags=drapeaux)
                sortie = p.stdout.decode("utf-8", errors="replace")
                r["sortie"] = Normaliser(sortie)
                r["code_retour"] = p.returncode
                if p.returncode != 0:
                    r["raison"] = f"code de retour {p.returncode}"
                # Contre-épreuve (tests/test_docs_api.py) : JENGA_MUTATION=docs-exemples-sortie-non-comparee.
                elif r["sortie"] != Normaliser(r["attendu"]) \
                        and os.environ.get("JENGA_MUTATION", "") != "docs-exemples-sortie-non-comparee":
                    r["raison"] = "sortie différente de l'attendu"
                else:
                    r["statut"] = "ok"
            except subprocess.TimeoutExpired:
                r["raison"] = f"plus de {delai:.0f} s : arrêté"
        resultats.append(r)
    return {"schema": "nkentseu-exemples/1", "config": config, "exemples": resultats,
            "ok": sum(1 for r in resultats if r["statut"] == "ok"), "total": len(resultats)}


def Ecrire(res: Dict[str, Any], sortie: Path) -> None:
    sortie.parent.mkdir(parents=True, exist_ok=True)
    sortie.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

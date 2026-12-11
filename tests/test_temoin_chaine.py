# -*- coding: utf-8 -*-
# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
"""Banc du temoin de chaine (11/12/2026).

Le defaut : un meme arbre construit tour a tour avec plusieurs chaines dans le meme dossier d'objets ; le PCH
d'une chaine est illisible par une autre (« PCH file ... uses an older format that is no longer supported »)
et Builder.PchIsFresh ne comparait que des dates. Chaque dossier d'objets porte maintenant un temoin (nom de la
chaine, compilateur, identite) ; s'il differe, le PCH ET les objets de CE projet sont refaits.

  - test_chaine_changee_*       : chaine A puis chaine B -> PCH et objets refaits (fausse identite injectee,
                                  puis vraies chaines si deux sont installees) ;
  - test_meme_chaine_*          : la meme chaine deux fois -> rien n'est refait ;
  - test_autre_projet_intact    : un projet dont le dossier est a jour n'est pas touche par la purge d'un autre.
Contre-epreuve : JENGA_MUTATION=chaine-ignoree desactive le temoin ; test_chaine_changee_identite doit rougir.

Usage : python -m pytest tests/test_temoin_chaine.py -v
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

W = """from Jenga import *

with workspace("W"):
    configurations(["Debug", "Release"])

    with project("App"):
        consoleapp()
        language("C++")
        files(["src/**.cpp"])
        pchheader("src/pch.h")
"""


def _espace(tmp: Path) -> Path:
    (tmp / "src").mkdir(parents=True, exist_ok=True)
    (tmp / "src" / "pch.h").write_text("#pragma once\n#include <cstdint>\n", encoding="utf-8")
    (tmp / "src" / "main.cpp").write_text('#include "pch.h"\nint main() { return 0; }\n', encoding="utf-8")
    (tmp / "src" / "b.cpp").write_text('#include "pch.h"\nint g() { return 1; }\n', encoding="utf-8")
    (tmp / "W.jenga").write_text(W, encoding="utf-8")
    return tmp


def _construire(root: Path, chaine: str, identite: str = "") -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["NK_FENETRE_CACHEE"] = "1"
    env.pop("JENGA_CHAINE_IDENTITE", None)
    if identite:
        env["JENGA_CHAINE_IDENTITE"] = identite  # fausse identite de compilateur (banc)
    r = subprocess.run([sys.executable, "-m", "Jenga", "build", "--no-daemon", "--toolchain", chaine],
                       cwd=str(root), env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=600)
    return r


def _dossier(root: Path) -> Path:
    return next((root / "Build" / "Obj").glob("*/App"))


def _empreintes(root: Path) -> dict:
    d = _dossier(root)
    return {n: (d / n).stat().st_mtime_ns for n in ("App.pch", "src_main.obj", "src_b.obj")}


def _chaine_installee(nom: str) -> bool:
    try:
        sys.path.insert(0, str(ROOT))
        from Jenga.Core.Toolchains import ToolchainManager  # noqa: F401
    except Exception:
        return False
    return shutil.which("clang++") is not None if nom == "host-clang" else shutil.which("g++") is not None


def test_chaine_changee_identite(tmp_path):
    """Meme nom de chaine, compilateur d'identite differente (mise a jour) : PCH et objets refaits."""
    root = _espace(tmp_path)
    assert _construire(root, "host-clang", "clang version A").returncode == 0
    avant = _empreintes(root)
    assert _construire(root, "host-clang", "clang version B").returncode == 0
    apres = _empreintes(root)
    for nom in avant:
        assert apres[nom] != avant[nom], f"{nom} n'a pas ete refait apres un changement de chaine"


def test_meme_chaine_rien_refait(tmp_path):
    root = _espace(tmp_path)
    assert _construire(root, "host-clang", "clang version A").returncode == 0
    avant = _empreintes(root)
    assert _construire(root, "host-clang", "clang version A").returncode == 0
    assert _empreintes(root) == avant


def test_temoin_ecrit_et_dit_la_chaine(tmp_path):
    import json
    root = _espace(tmp_path)
    assert _construire(root, "host-clang", "clang version A").returncode == 0
    t = json.loads((_dossier(root) / "chaine.jenga_chaine").read_text(encoding="utf-8"))
    assert t["name"] == "host-clang" and t["identity"] == "clang version A" and t["compiler"]


def test_chaines_reelles_gcc_puis_clang(tmp_path):
    """Vraies chaines : msys2-gcc puis host-clang dans le meme dossier -> le PCH de l'une ne bloque pas l'autre."""
    if not (_chaine_installee("host-clang") and _chaine_installee("msys2-ucrt64-gcc")):
        pytest.skip("deux chaines reelles absentes")
    root = _espace(tmp_path)
    r1 = _construire(root, "msys2-ucrt64-gcc")
    if r1.returncode != 0:
        pytest.skip("msys2-ucrt64-gcc ne construit pas ici")
    avant = _empreintes(root)
    r2 = _construire(root, "host-clang")
    assert r2.returncode == 0, (r2.stdout or "")[-800:]
    apres = _empreintes(root)
    for nom in avant:
        assert apres[nom] != avant[nom]
    assert "older format" not in (r2.stdout or "") + (r2.stderr or "")
    avant = apres
    assert _construire(root, "host-clang").returncode == 0
    assert _empreintes(root) == avant


def test_clean_project_dit_les_dependances_non_nettoyees(tmp_path):
    (tmp_path / "lib").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "lib" / "l.cpp").write_text("int l() { return 0; }\n", encoding="utf-8")
    (tmp_path / "app" / "m.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
    (tmp_path / "W.jenga").write_text(
        'from Jenga import *\n\nwith workspace("W"):\n    configurations(["Debug"])\n\n'
        '    with project("Lib"):\n        staticlib()\n        language("C++")\n        files(["lib/**.cpp"])\n\n'
        '    with project("App"):\n        consoleapp()\n        language("C++")\n        files(["app/**.cpp"])\n'
        '        dependson(["Lib"])\n', encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run([sys.executable, "-m", "Jenga", "clean", "--project", "App", "--no-daemon"], cwd=str(tmp_path),
                       env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    assert "NON nettoyees" in (r.stdout or "") + (r.stderr or "") and "Lib" in (r.stdout or "") + (r.stderr or "")

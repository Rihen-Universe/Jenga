# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
# -*- coding: utf-8 -*-
"""Banc de `jenga docs api`, `docs graphe` et `docs exemples`, sur un petit workspace fabriqué ici.

Ce que le banc juge :
  d1  api : api.json et la page portent les membres publics (pas les privés) ; une méthode retirée de l'en-tête
      disparaît ; --seuil au-dessus de la couverture rend 1 (clang++ demandé) ;
  d2  graphe : chaque projet, son dossier et ses dépendances directes ;
  d3  exemples : sortie conforme = 0 ; sortie différente, attendu absent ou exécutable périmé = 1.
  d4  sans .jenga : api et graphe rendent 1 avec un message, sans planter ;
  d5  api --etiquette : les en-têtes de l'étiquette git, pas ceux de l'arbre de travail (git et clang++ demandés) ;
  d6  l'extraction et exemples marchent sans les nouveautés de Python 3.9 et 3.12 (retirées pour le test).
Contre-épreuves (le banc doit rougir) : JENGA_MUTATION=docs-api-sans-methodes et docs-api-seuil-ignore (d1),
docs-graphe-sans-dependances (d2), docs-exemples-sortie-non-comparee (d3), docs-sans-workspace-plante (d4),
docs-api-etiquette-ignoree (d5). d6 rougit avec le code d'avant (is_relative_to, extractall(filter="data")).
Le banc plus lourd, sur un vrai dépôt, est tests/banc_docs_api.py.
"""
import json
import os
import pathlib
import shutil
import subprocess
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from Jenga.Commands import DocsApi, DocsExemples
from Jenga.Commands.Docs import DocsCommand

WORKSPACE = """from Jenga import *

with workspace("DocsTest"):
    configurations(["Debug"])
    with project("Base"):
        staticlib()
        location("Base")
        files(["src/**.cpp"])
    with project("Jeu"):
        consoleapp()
        location("Jeu")
        files(["src/**.cpp"])
        dependson(["Base"])
"""

ENTETE = """// Une boite pour le banc.
#pragma once
namespace essai {
    /// Une boite.
    class Boite {
    public:
        /// Rend la taille.
        int Taille() const;
        /// Vide la boite.
        void Vider();
    private:
        void Secrete();
    };
}
"""


@pytest.fixture
def espace(tmp_path, monkeypatch):
    (tmp_path / "docs.jenga").write_text(WORKSPACE, encoding="utf-8")
    (tmp_path / "Base" / "src").mkdir(parents=True)
    (tmp_path / "Jeu" / "src").mkdir(parents=True)
    (tmp_path / "Base" / "src" / "Boite.h").write_text(ENTETE, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _Api(ws, *options):
    code = DocsCommand.Execute(["api", "--project", "Base", "--output", "sortie", *options])
    d = ws / "sortie" / "Base"
    api = json.loads((d / "api.json").read_text(encoding="utf-8"))
    pages = "\n".join(p.read_text(encoding="utf-8") for p in sorted((d / "markdown").rglob("*.md")))
    return code, {s["nom"] for s in api["symboles"] if s["nature"] == "methode"}, pages


@pytest.mark.skipif(not DocsApi.TrouverClang(), reason="clang++ absent : d1 n'est PAS prouvé")
def test_d1_api(espace):
    code, methodes, pages = _Api(espace)
    assert code == 0
    assert methodes == {"Taille", "Vider"}
    assert "### Taille" in pages and "### Vider" in pages and "Secrete" not in pages

    h = espace / "Base" / "src" / "Boite.h"
    h.write_text(ENTETE.replace("        /// Vide la boite.\n        void Vider();\n", ""), encoding="utf-8")
    code, methodes, pages = _Api(espace)
    assert code == 0 and methodes == {"Taille"} and "### Vider" not in pages

    h.write_text(ENTETE.replace("        /// Vide la boite.\n", ""), encoding="utf-8")
    assert _Api(espace, "--seuil", "100")[0] == 1
    assert _Api(espace, "--seuil", "1")[0] == 0


def test_d2_graphe(espace):
    assert DocsCommand.Execute(["graphe", "--output", "graphe.json"]) == 0
    projets = json.loads((espace / "graphe.json").read_text(encoding="utf-8"))["projets"]
    assert projets["Jeu"]["depend_de"] == ["Base"]
    assert projets["Base"]["depend_de"] == []
    assert projets["Jeu"]["dossier"] == "Jeu"


def test_d3_exemples(espace, monkeypatch):
    dossier = espace / "Docs" / "exemples" / "Coeur" / "Mod"
    dossier.mkdir(parents=True)
    src = dossier / "bonjour.cpp"
    # fins de ligne CRLF : ce que git pose sous Windows ; les extraits doivent rester lus
    src.write_bytes(b"int main() {\r\n    // [extrait:corps]\r\n    return 0;\r\n    // [/extrait]\r\n}\r\n")
    attendu = dossier / "bonjour.attendu"
    attendu.write_text("bonjour\n", encoding="utf-8")
    exe = espace / "Build" / "Bin" / "Debug-Hote" / "NkDocEx_Mod_bonjour" / "NkDocEx_Mod_bonjour"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    os.utime(src, (1000, 1000))

    lances = []

    def Lancer(args, **kw):   # aucun programme n'est lancé : seule la comparaison est jugée
        lances.append(kw["env"].get("NK_FENETRE_CACHEE"))
        return SimpleNamespace(returncode=0, stdout=b"bonjour\r\n")

    monkeypatch.setattr(DocsExemples, "subprocess",
                        SimpleNamespace(run=Lancer, TimeoutExpired=subprocess.TimeoutExpired))
    resultat = espace / "docs" / "exemples.json"

    def Commande():
        code = DocsCommand.Execute(["exemples"])
        return code, json.loads(resultat.read_text(encoding="utf-8"))["exemples"][0]

    code, r = Commande()
    assert code == 0 and r["statut"] == "ok" and lances == ["1"]
    assert r["extraits"] == {"corps": "return 0;"} and "[extrait" not in r["code"]

    attendu.write_text("bonsoir\n", encoding="utf-8")
    code, r = Commande()
    assert code == 1 and r["raison"] == "sortie différente de l'attendu"

    os.utime(src, None)
    os.utime(exe, (1000, 1000))
    code, r = Commande()
    assert code == 1 and "plus ancien" in r["raison"] and len(lances) == 2

    attendu.unlink()
    assert Commande()[0] == 1


@pytest.mark.parametrize("options", [["api", "--project", "Base"], ["graphe"]])
def test_d4_sans_jenga(tmp_path, monkeypatch, capsys, options):
    monkeypatch.chdir(tmp_path)
    assert DocsCommand.Execute(options) == 1
    assert DocsCommand.Execute(options + ["--jenga-file", "absent.jenga"]) == 1
    sortie = capsys.readouterr()
    assert "Aucun fichier .jenga" in sortie.out + sortie.err and "introuvable" in sortie.out + sortie.err


def _Git(ws, *args):
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="banc",
               GIT_AUTHOR_EMAIL="banc@exemple.invalid", GIT_COMMITTER_NAME="banc",
               GIT_COMMITTER_EMAIL="banc@exemple.invalid")
    return subprocess.run(["git", "-C", str(ws), *args], env=env, check=True, capture_output=True, text=True).stdout


@pytest.mark.skipif(not (DocsApi.TrouverClang() and shutil.which("git")),
                    reason="clang++ ou git absent : d5 n'est PAS prouvé")
def test_d5_etiquette(espace):
    _Git(espace, "init", "-q")
    _Git(espace, "add", "docs.jenga", "Base")
    _Git(espace, "commit", "-q", "-m", "v1")
    _Git(espace, "tag", "v1")
    commit = _Git(espace, "rev-parse", "HEAD").strip()
    (espace / "Base" / "src" / "Boite.h").write_text(
        ENTETE.replace("        void Vider();\n", "        void Vider();\n        void Neuve();\n"), encoding="utf-8")

    code, methodes, pages = _Api(espace, "--etiquette", "v1")
    assert code == 0 and methodes == {"Taille", "Vider"} and "### Neuve" not in pages
    source = json.loads((espace / "sortie" / "Base" / "api.json").read_text(encoding="utf-8"))["source"]
    assert source["etiquette"] == "v1" and source["commit"] == commit
    assert "Neuve" in _Api(espace)[1]


def test_d6_vieux_python(tmp_path, monkeypatch):
    monkeypatch.delattr(pathlib.PurePath, "is_relative_to", raising=False)
    monkeypatch.delattr(tarfile, "data_filter", raising=False)
    origine = tarfile.TarFile.extractall
    # le Python du banc a ses filtres : on lui demande le comportement d'avant eux (tout croire)
    brut = ({"filter": tarfile.fully_trusted_filter} if hasattr(tarfile, "fully_trusted_filter") else {})

    def Ancien(self, path=".", members=None, *, numeric_owner=False):   # la signature d'avant 3.12
        return origine(self, path, members, numeric_owner=numeric_owner, **brut)

    monkeypatch.setattr(tarfile.TarFile, "extractall", Ancien)

    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    with tarfile.open(tmp_path / "a.tar", "w") as tf:
        tf.add(tmp_path / "a.txt", "dedans/a.txt")
        tf.add(tmp_path / "a.txt", "../dehors.txt")
    with tarfile.open(tmp_path / "a.tar") as tf:
        DocsApi._Extraire(tf, tmp_path / "vers")
    assert (tmp_path / "vers" / "dedans" / "a.txt").read_text(encoding="utf-8") == "a"
    assert not (tmp_path / "dehors.txt").exists()

    dossier = tmp_path / "ex"
    (dossier / "C" / "M").mkdir(parents=True)
    (dossier / "C" / "M" / "a.cpp").write_text("int main() {}\n", encoding="utf-8")
    res = DocsExemples.Lancer(tmp_path, dossier, "P_", "Debug")
    assert res["exemples"][0]["fichier"] == "ex/C/M/a.cpp"
    assert DocsExemples.Lancer(tmp_path / "autre", dossier, "P_", "Debug")["exemples"][0]["fichier"] == "ex/C/M/a.cpp"


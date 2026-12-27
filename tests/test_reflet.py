# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
# -*- coding: utf-8 -*-
"""Banc de `jenga reflet` : la réflexion sans macro d'un en-tête C++.

Ce que le banc juge :
  r1  le code émis et la référence, à partir d'une description écrite ici (sans libclang) : champs et méthodes
      enregistrés, noms des paramètres, composant avec --ecs ; une surcharge et un type inconnu sont refusés ;
  r2  la commande (lecture remplacée, sans libclang) : écrit, ne réécrit pas un fichier identique, --verifier
      n'écrit rien et rend 1 dès qu'une sortie différerait ; elle est enregistrée dans Jenga ;
  r3  la lecture réelle par libclang : public seulement, « @interne » et statiques NOMMÉS comme non liés,
      énumérations, composants de NK_COMPONENT avec leurs champs en lecture seule.
  r4  sans le paquet « clang » ou sans libclang : code 1 et la commande d'installation ; la bibliothèque de la
      roue « libclang » est prise d'elle-même ;
  r5  --composants : une unité .cpp, champs en lecture seule marqués, composant existant relié, composant non lu dit.
r3 demande libclang ET le paquet Python « clang ». S'il n'est pas dans ce Python, on le cherche à côté de libclang
(<préfixe>/lib/python*/site-packages) ou dans le dossier nommé par NK_CLANG_PY ; sinon r3 est SAUTÉ : non prouvé.
Contre-épreuves (le banc doit rougir) : JENGA_MUTATION=reflet-surcharge-acceptee (r1), reflet-verifier-muet (r2),
reflet-interne-lie (r3), reflet-sans-conseil (r4), reflet-composants-tout-ecrit (r5).
"""
import glob
import importlib.util
import os
import sys
import types

import pytest

from Jenga.Commands import COMMANDS
from Jenga.Commands.Reflet import RefletCommand
from Jenga.Core import Reflet

IR = {"espace": "essai", "enums": [], "types": [{
    "nom": "Joueur", "taille": 4, "doc": "Un joueur.", "ignores": [],
    "champs": [{"nom": "vie", "type": "int", "decalage": 0, "doc": "Points de vie."}],
    "methodes": [{"nom": "Blesser", "retour": "void", "parametres": [{"nom": "degats", "type": "int"}],
                  "const": False, "doc": ""}]}]}


def test_r1_emission():
    code = Reflet.Emettre(IR, "Joueur.h", "Joueur.h")
    assert '#include "Joueur.h"' in code
    assert "offsetof(T, vie)" in code and 'p_vie.SetTooltip("Points de vie.")' in code
    assert "static_cast<void (T::*)(int)>(&T::Blesser)" in code and 'n_Blesser[] = {"degats"}' in code
    assert "inline void NkEnregistrer_essai()" in code and "NKECS" not in code
    assert "composants.Register<T>()" in Reflet.Emettre(IR, "Joueur.h", "Joueur.h", ecs=True)

    page = Reflet.Reference(IR)["pages"][0]
    assert page["methodes"][0]["python"] == "def Blesser(self, degats: int) -> None"
    assert page["methodes"][0]["blueprint"]["entrees"] == ["Exec", "Cible (Joueur)", "degats (Entier)"]

    t = IR["types"][0]
    double = dict(IR, types=[dict(t, methodes=t["methodes"] * 2)])
    with pytest.raises(Reflet.RefletErreur, match="surcharge"):
        Reflet.Emettre(double, "Joueur.h", "Joueur.h")
    inconnu = dict(IR, types=[dict(t, champs=[{"nom": "p", "type": "char *", "doc": ""}])])
    r = Reflet.Reference(inconnu)
    assert r["pages"] == [] and r["refus"] == [{"type": "Joueur", "type_inconnu": "char *"}]


def test_r2_commande(tmp_path, monkeypatch):
    assert COMMANDS["reflet"] is RefletCommand
    entete = tmp_path / "Joueur.h"
    entete.write_text("struct Rien {};\n", encoding="utf-8")
    ir = {"v": IR}
    monkeypatch.setattr(Reflet, "Lire", lambda *a, **k: ir["v"])
    args = [str(entete), "--espace", "essai", "--reference"]
    gen = tmp_path / "Joueur.reflet.gen.inl"

    assert RefletCommand.Execute(args + ["--verifier"]) == 1 and not gen.exists()
    assert RefletCommand.Execute(args) == 0
    assert gen.exists() and (tmp_path / "Joueur.reference.json").exists() and b"\r\n" not in gen.read_bytes()
    os.utime(gen, (1000, 1000))
    assert RefletCommand.Execute(args) == 0 and gen.stat().st_mtime == 1000
    assert RefletCommand.Execute(args + ["--verifier"]) == 0

    ir["v"] = dict(IR, types=[])
    avant = gen.read_bytes()
    assert RefletCommand.Execute(args + ["--verifier"]) == 1 and gen.read_bytes() == avant
    assert RefletCommand.Execute([str(tmp_path / "absent.h"), "--espace", "essai"]) == 1


def _libclang():
    """Le libclang à employer, ou None ; rend le paquet « clang » importable s'il est rangé à côté."""
    chemin = os.environ.get("NK_LIBCLANG") or next((c for c in Reflet._LIBCLANG_CANDIDATS if os.path.isfile(c)), None)
    if not chemin or not os.path.isfile(chemin):
        return None
    if importlib.util.find_spec("clang") is None:
        prefixe = os.path.dirname(os.path.dirname(chemin))
        voisins = [os.environ.get("NK_CLANG_PY", "")] + glob.glob(os.path.join(prefixe, "lib", "python*",
                                                                              "site-packages"))
        for d in voisins:
            if d and os.path.isfile(os.path.join(d, "clang", "cindex.py")):
                sys.path.append(d)  # en dernier : rien d'autre de ce dossier ne passe devant
                break
    return chemin if importlib.util.find_spec("clang") is not None else None


ENTETE = """#pragma once
namespace essai {
    enum class Etat { Repos, Course };
    /// Un joueur.
    struct Joueur {
        /// Points de vie.
        int vie;
        /// @interne
        int secret;
        /// Blesse.
        void Blesser(int degats);
        int Vie() const;
        static int Compte();
    private:
        int cache;
    };
}
"""

COMPOSANTS = """#pragma once
#define NK_COMPONENT(T)
namespace essai {
    struct Position {
        float x;
        /// @lecture-seule
        float monde;
        mutable bool sale;
        void Calculer();
    };
    NK_COMPONENT(Position)
    NK_COMPONENT(Fantome)
}
"""


def test_r3_lecture_libclang(tmp_path):
    libclang = _libclang()
    if not libclang:
        pytest.skip("libclang ou le paquet Python « clang » absent : la lecture n'est PAS prouvée")
    h = tmp_path / "Joueur.h"
    h.write_text(ENTETE, encoding="utf-8")
    ir = Reflet.Lire(str(h), "essai", libclang=libclang)
    t = ir["types"][0]
    assert [x["nom"] for x in ir["types"]] == ["Joueur"]
    assert [c["nom"] for c in t["champs"]] == ["vie"] and t["champs"][0]["doc"] == "Points de vie."
    assert [m["nom"] for m in t["methodes"]] == ["Blesser", "Vie"]
    assert t["methodes"][0]["parametres"] == [{"nom": "degats", "type": "int"}] and t["methodes"][1]["const"]
    assert sorted(i["nom"] for i in t["ignores"]) == ["Compte", "secret"]
    assert [v["nom"] for v in ir["enums"][0]["valeurs"]] == ["Repos", "Course"]

    c = tmp_path / "Composants.h"
    c.write_text(COMPOSANTS, encoding="utf-8")
    ir = Reflet.Lire(str(c), "essai", libclang=libclang, composants=True)
    champs = ir["types"][0]["champs"]
    assert [(x["nom"], x["lectureSeule"]) for x in champs] == [("x", False), ("monde", True), ("sale", True)]
    assert ir["types"][0]["methodes"] == [] and ir["composants_non_lus"] == ["Fantome"]

    mauvais = tmp_path / "Mauvais.h"
    mauvais.write_text("namespace essai { struct A { Inconnu x; }; }\n", encoding="utf-8")
    with pytest.raises(Reflet.RefletErreur, match="analyse en échec"):
        Reflet.Lire(str(mauvais), "essai", libclang=libclang)


@pytest.mark.parametrize("manque", ["paquet", "bibliotheque"])
def test_r4_clang_absent(tmp_path, monkeypatch, capsys, manque):
    entete = tmp_path / "Joueur.h"
    entete.write_text("struct Rien {};\n", encoding="utf-8")
    monkeypatch.delenv("NK_LIBCLANG", raising=False)
    monkeypatch.setattr(Reflet, "_LIBCLANG_CANDIDATS", [])
    if manque == "paquet":
        monkeypatch.setitem(sys.modules, "clang", None)          # « import clang.cindex » lève ImportError
        monkeypatch.setitem(sys.modules, "clang.cindex", None)
    else:
        faux = types.ModuleType("clang.cindex")
        faux.__file__ = str(tmp_path / "clang" / "cindex.py")
        paquet = types.ModuleType("clang")
        paquet.cindex = faux
        monkeypatch.setitem(sys.modules, "clang", paquet)
        monkeypatch.setitem(sys.modules, "clang.cindex", faux)
    assert RefletCommand.Execute([str(entete), "--espace", "essai"]) == 1
    erreur = capsys.readouterr().err
    assert "-m pip install libclang" in erreur and ("paquet" in erreur if manque == "paquet" else "introuvable" in erreur)
    assert not (tmp_path / "Joueur.reflet.gen.inl").exists()


def test_r4_bibliotheque_de_la_roue(tmp_path, monkeypatch):
    natif = tmp_path / "clang" / "native"
    natif.mkdir(parents=True)
    (natif / "libclang.dll").write_bytes(b"")
    posee = []
    faux = types.ModuleType("clang.cindex")
    faux.__file__ = str(tmp_path / "clang" / "cindex.py")
    faux.Config = types.SimpleNamespace(loaded=False, set_library_file=posee.append)
    paquet = types.ModuleType("clang")
    paquet.cindex = faux
    monkeypatch.setitem(sys.modules, "clang", paquet)
    monkeypatch.setitem(sys.modules, "clang.cindex", faux)
    monkeypatch.delenv("NK_LIBCLANG", raising=False)
    monkeypatch.setattr(Reflet, "_CHEMIN_LIBCLANG", None)
    Reflet._cindex(None)
    assert posee == [str(natif / "libclang.dll")]


def test_r5_composants(tmp_path, monkeypatch, capsys):
    entete = tmp_path / "Comp.h"
    entete.write_text("struct Rien {};\n", encoding="utf-8")
    ir = {"espace": "*", "enums": [], "composants_non_lus": ["Fantome"], "types": [{
        "nom": "Position", "qualifie": "essai::Position", "doc": "", "ignores": [], "methodes": [],
        "champs": [{"nom": "x", "type": "float", "doc": "", "lectureSeule": False},
                   {"nom": "monde", "type": "float", "doc": "Calculé.", "lectureSeule": True}]}]}
    vu = []
    monkeypatch.setattr(Reflet, "Lire", lambda *a: vu.append(a[4]) or ir)
    args = [str(entete), "--espace", "*", "--composants"]
    assert RefletCommand.Execute(args) == 0 and vu == [True]
    assert not (tmp_path / "Comp.reflet.gen.inl").exists()
    code = (tmp_path / "Comp.reflet.gen.cpp").read_text(encoding="utf-8")
    lignes = {l.split("(")[0].split()[-1]: l for l in code.splitlines() if "static NkProperty p_" in l}
    assert "NkPropertyFlags::NK_PropertyFlags_Read_Only" in lignes["p_monde"] and "Read_Only" not in lignes["p_x"]
    assert "Decalage(modele, modele.x)" in lignes["p_x"] and "offsetof" not in code.split("namespace nkgen_")[1]
    assert "composants.SetReflection(composants.Register<T>(), &classe, &Serialiser_Position, " in code
    assert "void NkEnregistrer_Comp() {" in code and "return 1u;" in code and "NK_COMPONENT(Position)" not in code
    assert "composant NON LU : Fantome" in capsys.readouterr().out
    assert RefletCommand.Execute(args + ["--verifier"]) == 0


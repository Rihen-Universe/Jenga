# -*- coding: utf-8 -*-
# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
"""La ligne de commande trop longue sous Windows (15/12/2026).

Un export d'Unkeny dans un dossier au chemin long s'arretait sur « ar.exe rcs : Command not found » : la ligne depassait
les 32 767 caracteres que Windows accepte. Les fichiers objets passent maintenant par un fichier de reponse.
"""
import os
import shutil
import subprocess
import sys

import pytest

from Jenga.Utils.Process import Process

module = sys.modules["Jenga.Utils.Process"]  # Jenga.Utils.Process nomme aussi la classe

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="limite propre a Windows")

BIN = "C:/msys64/ucrt64/bin/"
NB = 400


def _outil(nom):
    # llvm-ar : celui du NDK d'Android, qui archive les bibliotheques d'un APK.
    ndk = os.environ.get("ANDROID_NDK_ROOT") or ""
    for chemin in (BIN + nom + ".exe", ndk + "/toolchains/llvm/prebuilt/windows-x86_64/bin/" + nom + ".exe"):
        if os.path.isfile(chemin):
            return chemin
    return shutil.which(nom)


def _fabriquer(d):
    """400 objets d'une fonction chacun, dans le dossier `d`."""
    clang = _outil("clang++")
    if clang is None:
        pytest.skip("clang++ absent")
    d.mkdir()
    (d / "un.c").write_text("int NOM(void) { return 1; }\n", encoding="utf-8")
    sorties = []
    # Huit objets differents suffisent a verifier le lien ; les autres en sont des copies, pour la longueur.
    for i in range(8):
        o = d / ("base_%d.o" % i)
        subprocess.run([clang, "-x", "c", "-c", "-DNOM=f%d" % i, "un.c", "-o", o.name], cwd=d, check=True)
        sorties.append(str(o))
    for i in range(8, NB):
        o = d / ("copie_%03d.o" % i)
        shutil.copy(sorties[0], o)
        sorties.append(str(o))
    return d, sorties


@pytest.fixture(scope="module")
def objets(tmp_path_factory):
    return _fabriquer(tmp_path_factory.mktemp("rep") / ("Séderis été " + "long" * 18))


@pytest.fixture(scope="module")
def objets_sans_accent(tmp_path_factory):
    """Pour le lien : clang transmet ses arguments a ld dans SON fichier de reponse, en UTF-8, que le ld de GNU lit dans la
    page de code du systeme ; un chemin accentue y echoue deja sans nous. L'espace, lui, doit passer."""
    return _fabriquer(tmp_path_factory.mktemp("rep") / ("un espace " + "long" * 18))


def _restes():
    d = os.environ.get("TEMP") or "."
    return {n for n in os.listdir(d) if n.startswith("jenga_") and n.endswith(".rsp")}


@pytest.mark.parametrize("nom", ["ar", "llvm-ar"])
def test_archive_de_400_objets(objets, nom):
    ar = _outil(nom)
    if ar is None:
        pytest.skip(nom + " absent")
    d, liste = objets
    args = [ar, "rcs", str(d / ("lib_" + nom + ".a"))] + liste
    assert len(subprocess.list2cmdline(args)) > 32767, "le banc ne depasse pas la limite : il ne prouverait rien"
    avant = _restes()
    r = Process.ExecuteCommand(args, captureOutput=True)
    assert r.returnCode == 0, r.stderr
    membres = Process.ExecuteCommand([ar, "t", args[2]], captureOutput=True).stdout.split()
    assert membres == [os.path.basename(o) for o in liste]
    assert _restes() == avant, "le fichier de reponse n'est pas efface"


@pytest.mark.parametrize("nom", ["clang++", "g++"])
def test_lien_direct(objets_sans_accent, nom):
    outil = _outil(nom)
    if outil is None:
        pytest.skip(nom + " absent")
    d, liste = objets_sans_accent
    args = [outil, "-shared", "-o", str(d / "x.dll")] + liste[:8] * 60
    args += ["-Wl,--allow-multiple-definition"]
    assert len(subprocess.list2cmdline(args)) > 32767
    r = Process.ExecuteCommand(args, captureOutput=True)
    assert r.returnCode == 0, r.stderr[:600]


def test_contre_epreuve_sans_le_fichier(objets, monkeypatch):
    """La limite poussee a l'infini : le defaut d'avant revient, et il dit son vrai nom."""
    ar = _outil("ar") or _outil("llvm-ar")
    d, liste = objets
    monkeypatch.setattr(module, "_LIMITE_EXE", 10 ** 9)
    with pytest.raises(OSError, match="too long"):
        Process.ExecuteCommand([ar, "rcs", str(d / "jamais.a")] + liste, captureOutput=True)


def test_une_commande_courte_ne_change_pas():
    args = ["ar", "rcs", "x.a", "a.o", "b.o"]
    assert module._RaccourcirParFichierReponse(args) == (args, [])


def test_l_ordre_du_lien_est_garde(monkeypatch):
    monkeypatch.setattr(module, "_LIMITE_EXE", 10)
    args = ["clang++", "-o", "x.exe", "a.o", "b.o", "-Wl,--start-group", "c.a", "d.a", "-Wl,--end-group", "-lm", "seul.a"]
    courts, fichiers = module._RaccourcirParFichierReponse(args)
    try:
        assert [a if not a.startswith("@") else "@" for a in courts] == [
            "clang++", "-o", "x.exe", "@", "-Wl,--start-group", "@", "-Wl,--end-group", "-lm", "seul.a"]
        contenus = []
        for f in fichiers:
            with open(f, encoding="utf-8") as flux:
                contenus.append(flux.read())
        assert contenus == ['"a.o"\n"b.o"\n', '"c.a"\n"d.a"\n']
    finally:
        for f in fichiers:
            os.remove(f)


def test_un_outil_absent_reste_introuvable():
    with pytest.raises(FileNotFoundError, match="not found"):
        Process.ExecuteCommand(["outil_qui_nexiste_pas_15_12", "a.o"], captureOutput=True)

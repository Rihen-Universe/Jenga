# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
# -*- coding: utf-8 -*-
"""Banc d'androidfeatures() (15/12/2026, unkeny-photo) : les <uses-feature> du manifeste Android généré.

Ce que le banc juge :
  - un projet qui ne déclare rien : le manifeste est IDENTIQUE À L'OCTET à celui d'un projet sans le champ (Jenga d'avant) ;
  - {"android.hardware.camera": False} : la balise, son nom, required="false", hors d'<application> ;
  - une liste : obligatoires ; deux appels s'ajoutent, le dernier mot gagne ; hors d'un projet : refusé ;
  - avec aapt2 du SDK (sinon sauté) : « uses-feature-not-required » dans l'APK lié, c'est-à-dire ce que Google Play lit.
Contre-épreuve du produit : JENGA_MUTATION=android-features-obligatoires rend ce banc rouge.
"""
import os
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

import Jenga
from Jenga.Core import Api
from Jenga.Core.Builders.Android import AndroidBuilder

NS = "{http://schemas.android.com/apk/res/android}"
CAMERA = "android.hardware.camera"
NETTETE = "android.hardware.camera.autofocus"


@pytest.fixture
def projet(monkeypatch):
    p = Api.Project(name="Essai")
    p.androidApplicationId = "com.rihen.essai"
    monkeypatch.setattr(Api, "_currentProject", p)
    return p


def _Manifeste(p, dossier: Path) -> Path:
    dossier.mkdir(parents=True, exist_ok=True)
    constructeur = object.__new__(AndroidBuilder)      # seule l'écriture du manifeste est jugée : pas besoin du SDK
    return constructeur._GenerateManifest(p, dossier)


def _Traits(manifeste: Path):
    racine = ET.parse(manifeste).getroot()
    return {e.get(NS + "name"): e.get(NS + "required") for e in racine.findall("uses-feature")}


def test_rien_declare_rien_ecrit_a_l_octet(projet, tmp_path):
    Jenga.androidpermissions(["android.permission.CAMERA"])
    neuf = _Manifeste(projet, tmp_path / "neuf").read_bytes()
    del projet.androidFeatures                         # un projet d'un Jenga d'avant : le champ n'existe pas
    avant = _Manifeste(projet, tmp_path / "avant").read_bytes()
    assert neuf == avant
    assert b"uses-feature" not in neuf and b"android.permission.CAMERA" in neuf


def test_camera_facultative(projet, tmp_path):
    Jenga.androidpermissions(["android.permission.CAMERA"])
    Jenga.androidfeatures({CAMERA: False, NETTETE: False})
    m = _Manifeste(projet, tmp_path)
    assert _Traits(m) == {CAMERA: "false", NETTETE: "false"}
    assert b'<uses-feature android:name="android.hardware.camera" android:required="false" />' in m.read_bytes()
    assert ET.parse(m).getroot().find("application/uses-feature") is None


def test_liste_obligatoire_et_dernier_mot(projet, tmp_path):
    Jenga.androidfeatures([CAMERA])
    Jenga.androidfeatures("android.hardware.sensor.gyroscope")
    assert _Traits(_Manifeste(projet, tmp_path / "a")) == {CAMERA: "true", "android.hardware.sensor.gyroscope": "true"}
    Jenga.androidfeatures({CAMERA: False})
    assert _Traits(_Manifeste(projet, tmp_path / "b")) == {CAMERA: "false", "android.hardware.sensor.gyroscope": "true"}


def test_hors_d_un_projet(monkeypatch):
    monkeypatch.setattr(Api, "_currentProject", None)
    with pytest.raises(RuntimeError, match="androidfeatures"):      # refusé, jamais ignoré (garde commune du DSL)
        Jenga.androidfeatures({CAMERA: False})
    assert "androidfeatures" in Jenga.__all__


def test_aapt2_dit_facultative(projet, tmp_path):
    sdk = next((Path(os.environ[n]) for n in ("ANDROID_SDK_ROOT", "ANDROID_HOME") if os.environ.get(n)), None)
    outils = sorted(sdk.glob("build-tools/*/aapt2*")) if sdk else []
    jars = sorted(sdk.glob("platforms/android-*/android.jar")) if sdk else []
    if not outils or not jars:
        pytest.skip("SDK Android introuvable (ANDROID_SDK_ROOT)")

    def _Lu(nom):
        apk = tmp_path / f"{nom}.apk"
        m = _Manifeste(projet, tmp_path / nom)
        r = subprocess.run([str(outils[-1]), "link", "-o", str(apk), "-I", str(jars[-1]), "--manifest", str(m)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert r.returncode == 0, r.stderr
        return subprocess.run([str(outils[-1]), "dump", "badging", str(apk)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace").stdout

    Jenga.androidpermissions(["android.permission.CAMERA"])
    sans = _Lu("sans")
    # Le défaut qu'on corrige : sans la balise, l'outil de Google déduit la caméra comme requise de la permission.
    assert f"uses-implied-feature: name='{CAMERA}'" in sans
    Jenga.androidfeatures({CAMERA: False, NETTETE: False})
    avec = _Lu("avec")
    assert f"uses-feature-not-required: name='{CAMERA}'" in avec
    assert f"uses-implied-feature: name='{CAMERA}'" not in avec

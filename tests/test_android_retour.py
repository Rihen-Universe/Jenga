# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
# -*- coding: utf-8 -*-
"""Banc du retour du téléphone au targetSdk 36 (21/12/2026, nkora-playstore-3) : android:enableOnBackInvokedCallback.

Ce que le banc juge :
  - au targetSdk 36, une activité native (NativeActivity ou sa sous-classe) refuse le retour prédictif : « false » ;
  - sous 36, le manifeste est IDENTIQUE À L'OCTET à celui d'un projet sans le champ (Jenga d'avant) ;
  - androidpredictiveback(True) et (False) décident, quel que soit le targetSdk ; hors d'un projet : refusé ;
  - avec aapt2 du SDK (sinon sauté) : l'attribut est dans le manifeste binaire, celui que le téléphone lit.
Contre-épreuve du produit : JENGA_MUTATION=android-retour-muet rend ce banc rouge.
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
RETOUR = NS + "enableOnBackInvokedCallback"


@pytest.fixture
def projet(monkeypatch):
    p = Api.Project(name="Essai")
    p.androidApplicationId = "com.rihen.essai"
    p.androidNativeActivity = True
    monkeypatch.setattr(Api, "_currentProject", p)
    return p


def _Manifeste(p, dossier: Path) -> Path:
    dossier.mkdir(parents=True, exist_ok=True)
    constructeur = object.__new__(AndroidBuilder)      # seule l'écriture du manifeste est jugée : pas besoin du SDK
    return constructeur._GenerateManifest(p, dossier)


def _Retour(manifeste: Path):
    return ET.parse(manifeste).getroot().find("application/activity").get(RETOUR)


def test_cible_36_la_touche_retour_arrive_encore(projet, tmp_path):
    Jenga.androidtargetsdk(36)
    assert _Retour(_Manifeste(projet, tmp_path)) == "false"


def test_sous_36_rien_a_l_octet(projet, tmp_path):
    for cible in (33, 34, 35):
        Jenga.androidtargetsdk(cible)
        projet.androidPredictiveBack = None
        neuf = _Manifeste(projet, tmp_path / f"neuf{cible}").read_bytes()
        del projet.androidPredictiveBack               # un projet d'un Jenga d'avant : le champ n'existe pas
        avant = _Manifeste(projet, tmp_path / f"avant{cible}").read_bytes()
        assert neuf == avant and b"enableOnBackInvokedCallback" not in neuf


def test_le_projet_decide(projet, tmp_path):
    Jenga.androidtargetsdk(36)
    Jenga.androidpredictiveback()
    assert _Retour(_Manifeste(projet, tmp_path / "oui")) == "true"
    Jenga.androidtargetsdk(34)
    Jenga.androidpredictiveback(False)
    assert _Retour(_Manifeste(projet, tmp_path / "non")) == "false"


def test_hors_d_un_projet(monkeypatch):
    monkeypatch.setattr(Api, "_currentProject", None)
    with pytest.raises(RuntimeError, match="androidpredictiveback"):
        Jenga.androidpredictiveback(False)
    assert "androidpredictiveback" in Jenga.__all__


def test_aapt2_l_attribut_est_dans_le_binaire(projet, tmp_path):
    sdk = next((Path(os.environ[n]) for n in ("ANDROID_SDK_ROOT", "ANDROID_HOME") if os.environ.get(n)), None)
    outils = sorted(sdk.glob("build-tools/*/aapt2*")) if sdk else []
    jar = sdk / "platforms" / "android-36" / "android.jar" if sdk else None
    if not outils or not jar.exists():
        pytest.skip("SDK Android 36 introuvable (ANDROID_SDK_ROOT)")
    Jenga.androidtargetsdk(36)
    apk = tmp_path / "essai.apk"
    r = subprocess.run([str(outils[-1]), "link", "-o", str(apk), "-I", str(jar), "--manifest",
                        str(_Manifeste(projet, tmp_path / "m"))], capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr
    lu = subprocess.run([str(outils[-1]), "dump", "xmltree", "--file", "AndroidManifest.xml", str(apk)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    ligne = next((l for l in lu.splitlines() if "enableOnBackInvokedCallback" in l), "")
    assert ligne.rstrip().endswith("=false"), lu

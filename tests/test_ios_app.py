# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
# -*- coding: utf-8 -*-
"""Banc de l'application iOS (16/12/2026, nkora-ios-1) : ce que Jenga met dans le .app et sur la ligne du compilateur.

Aucun Mac ici : le SDK est un dossier factice, et les commandes (clang, sips, actool) sont relevées au lieu d'être lancées.
Ce que le banc juge :
  i1  objcarc() : -fobjc-arc sur les .mm d'iOS, jamais sur les .cpp, jamais sans objcarc() ;
  i2  les frameworks des bibliothèques statiques arrivent au lien de l'application, une seule fois chacun ;
  i3  Info.plist : UILaunchScreen, MinimumOSVersion, nom affiché, et les sens d'avant quand rien n'est demandé ;
  i4  iosorientations() : portrait seul partout, UIRequiresFullScreen ; un sens inconnu est refusé ;
  i5  iosinfoplist() : les textes d'autorisation arrivent, et l'emportent ;
  i6  iosresources() : le dossier des données entier dans le .app ; une ressource absente arrête la construction ;
  i7  l'icône : catalogue fait par actool et relu dans l'Info.plist ; sans actool, le PNG reste (et on le dit).
  i8  la signature d'un vrai iPhone (faux profil, fausse identité) : profil dans le .app, droits du profil à l'identifiant
      exact, ni --timestamp seul ni « runtime » ; un profil fait pour une autre application est refusé.
Contre-épreuve : le Ios.py d'avant le lot (git stash, ou git show main:Jenga/Core/Builders/Ios.py) rend rouges i1 à i7.
"""
import plistlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from Jenga.Core import Api
from Jenga.Core.Builders import Ios as ModuleIos
from Jenga.Core.Builders.Ios import DirectIOSBuilder


def _Constructeur(simulateur=True, projets=None):
    b = object.__new__(DirectIOSBuilder)  # __init__ demande Xcode : seuls les champs lus ici sont posés
    b.targetOs = Api.TargetOS.IOS
    b.targetArch = Api.TargetArch.ARM64
    b.targetEnv = None
    b.platform = "iossimulator" if simulateur else "ios"
    b.target_profile = DirectIOSBuilder._TARGETS[Api.TargetOS.IOS]
    b.is_simulator = simulateur
    b.sdk_name = "iphonesimulator" if simulateur else "iphoneos"
    b.sdk_path = Path("/sdk")
    b.min_version = "14.0"
    b.target_triple = b._GetTargetTriple()
    b.toolchain = SimpleNamespace(cxxPath="clang++", ccPath="clang", frameworks=[], frameworkPaths=[], ldflags=[],
                                  defines=[], cxxflags=[], cflags=[])
    b.workspace = SimpleNamespace(projects=projets or {}, location=".")
    b._ApplyProjectFilters = lambda p: None
    b.ResolveProjectPath = lambda p, c: str(c)
    return b


@pytest.fixture
def commandes(monkeypatch):
    """Les commandes demandées ; `reponse` peut agir à leur place."""
    releve = SimpleNamespace(lignes=[], reponse=None)

    def Executer(args, **kw):
        releve.lignes.append([str(a) for a in args])
        code = releve.reponse(releve.lignes[-1]) if releve.reponse else 0
        return SimpleNamespace(returnCode=code, stdout="", stderr="")

    monkeypatch.setattr(ModuleIos.Process, "ExecuteCommand", staticmethod(Executer))
    return releve


@pytest.fixture
def projet(monkeypatch):
    p = Api.Project(name="Essai")
    p.kind = Api.ProjectKind.WINDOWED_APP
    p.iosBundleId = "com.rihen.essai"
    monkeypatch.setattr(Api, "_currentProject", p)
    monkeypatch.setattr(Api, "_currentFilter", None)
    return p


def _Plist(b, p, dossier: Path):
    dossier.mkdir(parents=True, exist_ok=True)
    with open(b._GenerateInfoPlist(p, dossier), "rb") as f:
        return plistlib.load(f)


def test_i1_arc(projet, commandes, tmp_path):
    b = _Constructeur()
    b.Compile(projet, "a.mm", str(tmp_path / "a.o"))
    assert "-fobjc-arc" not in commandes.lignes[-1]
    Api.objcarc()
    b.Compile(projet, "a.mm", str(tmp_path / "a.o"))
    assert "-fobjc-arc" in commandes.lignes[-1]
    b.Compile(projet, "b.cpp", str(tmp_path / "b.o"))
    assert "-fobjc-arc" not in commandes.lignes[-1]


def test_i2_frameworks_des_bibliotheques(projet, commandes, tmp_path):
    coffre = Api.Project(name="Coffre")
    coffre.kind = Api.ProjectKind.STATIC_LIB
    coffre.frameworks = ["Security", "CoreFoundation", "UIKit"]
    projet.dependsOn = ["Coffre"]
    projet.frameworks = ["Metal", "UIKit"]
    b = _Constructeur(projets={"Coffre": coffre})
    assert b._LinkExecutable(projet, ["x.o"], tmp_path / "Essai")
    ligne = commandes.lignes[-1]
    dits = [ligne[i + 1] for i, a in enumerate(ligne[:-1]) if a == "-framework"]
    assert "Security" in dits and "CoreFoundation" in dits and "Metal" in dits
    assert len(dits) == len(set(dits)), dits


def test_i3_info_plist_par_defaut(projet, tmp_path):
    p = _Plist(_Constructeur(), projet, tmp_path / "Essai.app")
    assert p["UILaunchScreen"] == {}
    assert p["MinimumOSVersion"] == "14.0"
    assert p["CFBundleDisplayName"] == "Essai"
    assert len(p["UISupportedInterfaceOrientations"]) == 3 and "UIRequiresFullScreen" not in p
    Api.iosdisplayname("Mon jeu")
    assert _Plist(_Constructeur(), projet, tmp_path / "Essai.app")["CFBundleDisplayName"] == "Mon jeu"


def test_i4_orientations(projet, tmp_path):
    Api.iosorientations(["UIInterfaceOrientationPortrait"])
    p = _Plist(_Constructeur(), projet, tmp_path / "Essai.app")
    assert p["UISupportedInterfaceOrientations"] == ["UIInterfaceOrientationPortrait"]
    assert p["UISupportedInterfaceOrientations~ipad"] == ["UIInterfaceOrientationPortrait"]
    assert p["UIRequiresFullScreen"] is True
    with pytest.raises(ValueError):
        Api.iosorientations(["Portrait"])


def test_i5_cles_du_projet(projet, tmp_path):
    Api.iosinfoplist({"NSCameraUsageDescription": "Prendre ta photo."})
    Api.iosinfoplist({"UIStatusBarHidden": True, "CFBundleDevelopmentRegion": "fr"})
    p = _Plist(_Constructeur(), projet, tmp_path / "Essai.app")
    assert p["NSCameraUsageDescription"] == "Prendre ta photo."
    assert p["UIStatusBarHidden"] is True and p["CFBundleDevelopmentRegion"] == "fr"


def test_i6_ressources(projet, commandes, tmp_path):
    donnees = tmp_path / "jeu" / "assets"
    (donnees / "sons").mkdir(parents=True)
    (donnees / "jeu.json").write_text("{}", encoding="utf-8")
    (donnees / "sons" / "a.ogg").write_bytes(b"ogg")
    exe = tmp_path / "bin" / "Essai"
    exe.parent.mkdir()
    exe.write_bytes(b"exe")
    Api.iosresources([str(donnees)])
    app = _Constructeur()._CreateAppBundle(projet, exe)
    assert app is not None
    assert (app / "assets" / "jeu.json").is_file() and (app / "assets" / "sons" / "a.ogg").is_file()
    assert (app / "Info.plist").is_file()
    Api.iosresources([str(tmp_path / "absent")])
    assert _Constructeur()._CreateAppBundle(projet, exe) is None


@pytest.mark.parametrize("motif,accepte", [("com.rihen.*", True), ("com.rihen.essai", True), ("com.autre.jeu", False)])
def test_i8_signature(projet, commandes, tmp_path, monkeypatch, motif, accepte):
    app = tmp_path / "Essai.app"
    app.mkdir()
    profil = tmp_path / "faux.mobileprovision"
    profil.write_bytes(b"faux")
    monkeypatch.setenv("JENGA_IOS_IDENTITE", "Identite de banc")
    monkeypatch.setenv("JENGA_IOS_PROFIL", str(profil))

    def Repondre(ligne):
        if ligne[:2] == ["security", "cms"]:
            with open(ligne[ligne.index("-o") + 1], "wb") as f:
                plistlib.dump({"Entitlements": {"application-identifier": "EQUIPE1234." + motif, "get-task-allow": True}}, f)
        return 0

    commandes.reponse = Repondre
    assert _Constructeur(simulateur=False)._Codesign(app, projet) is accepte
    signe = [c for c in commandes.lignes if c[0] == "codesign"]
    assert bool(signe) is accepte
    if accepte:
        assert (app / "embedded.mobileprovision").is_file()
        assert "runtime" not in signe[0] and "--timestamp" not in signe[0] and "Identite de banc" in signe[0]
        with open(signe[0][signe[0].index("--entitlements") + 1], "rb") as f:
            assert plistlib.load(f)["application-identifier"] == "EQUIPE1234.com.rihen.essai"


@pytest.mark.parametrize("outil", [True, False])
def test_i7_icone(projet, commandes, tmp_path, outil):
    icone = tmp_path / "icone.png"
    icone.write_bytes(b"png")
    projet.iosAppIcon = str(icone)
    exe = tmp_path / "bin" / "Essai"
    exe.parent.mkdir()
    exe.write_bytes(b"exe")

    def Repondre(ligne):
        if ligne[:2] == ["xcrun", "actool"]:
            if not outil:
                return 1
            (Path(ligne[ligne.index("--compile") + 1]) / "Assets.car").write_bytes(b"car")
            with open(ligne[ligne.index("--output-partial-info-plist") + 1], "wb") as f:
                plistlib.dump({"CFBundleIcons": {"CFBundlePrimaryIcon": {"CFBundleIconName": "AppIcon"}}}, f)
        return 0

    commandes.reponse = Repondre
    app = _Constructeur()._CreateAppBundle(projet, exe)
    with open(app / "Info.plist", "rb") as f:
        p = plistlib.load(f)
    if outil:
        assert p["CFBundleIcons"]["CFBundlePrimaryIcon"]["CFBundleIconName"] == "AppIcon" and "CFBundleIconFile" not in p
    else:
        assert p["CFBundleIconFile"] == "icone.png" and (app / "icone.png").is_file()

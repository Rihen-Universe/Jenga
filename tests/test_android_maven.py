# -*- coding: utf-8 -*-
# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
"""Banc d'androidmaven (13/12/2026, lot/maven-aar) : les bibliothèques Android venues de Maven, sans Gradle.

Tout se passe sur un FAUX dépôt Maven servi en 127.0.0.1 (aucun accès au réseau) et dans un cache temporaire.
Le lien aapt2 (couches de ressources, classes R des bibliothèques) demande le SDK Android : sauté sans lui.

Contre-épreuves (chaque mutation doit faire rougir au moins un test) :
  JENGA_MUTATION=maven-sans-somme      python -m pytest tests/test_android_maven.py
  JENGA_MUTATION=maven-version-basse   python -m pytest tests/test_android_maven.py
  JENGA_MUTATION=maven-sans-fusion     python -m pytest tests/test_android_maven.py
  JENGA_MUTATION=maven-sans-transitif  python -m pytest tests/test_android_maven.py
  Le chemin de l'AAB (relais 2) : maven-aab-sans-contenu, maven-aab-sans-lien, aab-elf-sans-garde.
"""
import functools
import hashlib
import http.server
import io
import os
import struct
import threading
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

from Jenga.Core.Builders import AndroidMaven as M

A = "{http://schemas.android.com/apk/res/android}"


# ---------------------------------------------------------------------------------------------------------------------
# Le faux dépôt
# ---------------------------------------------------------------------------------------------------------------------

def _Zip(entrees: dict) -> bytes:
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as z:
        for nom, contenu in entrees.items():
            z.writestr(nom, contenu)
    return tampon.getvalue()


def _Pom(g, a, v, emballage="jar", deps=(), parent=None, gestion=(), proprietes=None, licences=(), imports=()):
    x = ['<?xml version="1.0"?>', '<project xmlns="http://maven.apache.org/POM/4.0.0">',
         '<modelVersion>4.0.0</modelVersion>']
    if parent:
        x.append(f"<parent><groupId>{parent[0]}</groupId><artifactId>{parent[1]}</artifactId>"
                 f"<version>{parent[2]}</version></parent>")
    if g:
        x.append(f"<groupId>{g}</groupId>")
    x.append(f"<artifactId>{a}</artifactId>")
    if v:
        x.append(f"<version>{v}</version>")
    x.append(f"<packaging>{emballage}</packaging>")
    if proprietes:
        x.append("<properties>" + "".join(f"<{k}>{val}</{k}>" for k, val in proprietes.items()) + "</properties>")
    if licences:
        x.append("<licenses>" + "".join(f"<license><name>{n}</name><url>{u}</url></license>" for n, u in licences)
                 + "</licenses>")
    if gestion or imports:
        x.append("<dependencyManagement><dependencies>")
        for (dg, da, dv) in gestion:
            x.append(f"<dependency><groupId>{dg}</groupId><artifactId>{da}</artifactId><version>{dv}</version></dependency>")
        for (dg, da, dv) in imports:
            x.append(f"<dependency><groupId>{dg}</groupId><artifactId>{da}</artifactId><version>{dv}</version>"
                     f"<type>pom</type><scope>import</scope></dependency>")
        x.append("</dependencies></dependencyManagement>")
    if deps:
        x.append("<dependencies>")
        for d in deps:
            dg, da, dv = d[0], d[1], d[2]
            portee = d[3] if len(d) > 3 else ""
            opt = d[4] if len(d) > 4 else False
            typ = d[5] if len(d) > 5 else ""
            excl = d[6] if len(d) > 6 else ()
            s = f"<dependency><groupId>{dg}</groupId><artifactId>{da}</artifactId>"
            s += f"<version>{dv}</version>" if dv else ""
            s += f"<scope>{portee}</scope>" if portee else ""
            s += "<optional>true</optional>" if opt else ""
            s += f"<type>{typ}</type>" if typ else ""
            if excl:
                s += "<exclusions>" + "".join(f"<exclusion><groupId>{eg}</groupId><artifactId>{ea}</artifactId>"
                                             f"</exclusion>" for eg, ea in excl) + "</exclusions>"
            x.append(s + "</dependency>")
        x.append("</dependencies>")
    x.append("</project>")
    return "\n".join(x).encode("utf-8")


def _Publier(racine: Path, g, a, v, pom: bytes, artefact: bytes = None, ext="jar", sans_somme=False):
    d = racine / g.replace(".", "/") / a / v
    d.mkdir(parents=True, exist_ok=True)
    for nom, donnees in ((f"{a}-{v}.pom", pom), (f"{a}-{v}.{ext}", artefact)):
        if donnees is None:
            continue
        (d / nom).write_bytes(donnees)
        if not sans_somme:
            (d / (nom + ".sha1")).write_text(hashlib.sha1(donnees).hexdigest() + "  " + nom + "\n")


def _Jar(classe: str, ressources=None) -> bytes:
    e = {"META-INF/MANIFEST.MF": "Manifest-Version: 1.0\n", classe: b"\xca\xfe\xba\xbe"}
    e.update(ressources or {})
    return _Zip(e)


MANIFESTE_LIB = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
          xmlns:tools="http://schemas.android.com/tools" package="com.ex.lib">
  <uses-sdk android:minSdkVersion="21" />
  <uses-permission android:name="android.permission.INTERNET" />
  <uses-permission android:name="com.google.android.gms.permission.AD_ID" />
  <uses-permission android:name="android.permission.CAMERA" tools:node="remove" />
  <queries><intent><action android:name="android.intent.action.VIEW" /></intent></queries>
  <application android:appComponentFactory="androidx.core.app.CoreComponentFactory">
    <activity android:name="com.ex.lib.PubActivity" android:exported="false" tools:replace="android:theme" />
    <provider android:name="androidx.startup.InitializationProvider"
              android:authorities="${applicationId}.androidx-startup" android:exported="false">
      <meta-data android:name="com.ex.lib.Init" android:value="androidx.startup" />
    </provider>
  </application>
</manifest>
"""

MANIFESTE_CORE = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="com.ex.core">
  <uses-sdk android:minSdkVersion="19" />
  <uses-permission android:name="android.permission.ACCESS_NETWORK_STATE" />
  <application>
    <provider android:name="androidx.startup.InitializationProvider"
              android:authorities="${applicationId}.androidx-startup" android:exported="false">
      <meta-data android:name="com.ex.core.Init" android:value="androidx.startup" />
    </provider>
  </application>
</manifest>
"""

STRINGS_LIB = """<?xml version="1.0" encoding="utf-8"?>
<resources><string name="titre_lib">Bibliothèque</string><color name="fond_lib">#FF102030</color></resources>
"""


def _Aar(manifeste: str, classe: str, res: dict = None, extra: dict = None) -> bytes:
    e = {"AndroidManifest.xml": manifeste, "classes.jar": _Jar(classe, {"META-INF/services/com.ex.Service": "com.ex.Impl\n"}),
         "R.txt": "int string titre_lib 0x7f010001\n" if res else ""}
    for nom, contenu in (res or {}).items():
        e["res/" + nom] = contenu
    e.update(extra or {})
    return _Zip(e)


class _Silencieux(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def _Elf64(alignement: int) -> bytes:
    """(relais 2) Un ELF64 minimal à un segment LOAD aligné sur `alignement` : le .so d'une bibliothèque Maven, que
    l'AAB vérifie sur 16 Ko comme ceux du projet."""
    tete = bytearray(64)
    tete[0:4] = b"\x7fELF"
    tete[4], tete[5], tete[6] = 2, 1, 1
    struct.pack_into("<Q", tete, 0x20, 64)
    struct.pack_into("<HH", tete, 0x36, 56, 1)
    return bytes(tete) + struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, 0x100, 0x100, alignement)


@pytest.fixture
def depot(tmp_path, monkeypatch):
    """Un faux Maven en 127.0.0.1 et un cache neuf. Rend (url, racine du dépôt, cache)."""
    racine = tmp_path / "depot"
    cache = tmp_path / "cache"
    G = "com.ex"
    _Publier(racine, G, "parent", "1", _Pom(G, "parent", "1", "pom", gestion=[(G, "util", "1.0")],
                                           proprietes={"lib.version": "2.0"},
                                           licences=[("Apache-2.0", "https://www.apache.org/licenses/LICENSE-2.0")]))
    _Publier(racine, G, "bom", "1.0", _Pom(G, "bom", "1.0", "pom", gestion=[(G, "core-jvm", "1.0")]))
    _Publier(racine, G, "app-lib", "1.0",
             _Pom(G, "app-lib", "1.0", "aar", deps=[
                 (G, "util", "1.0"), (G, "core", "[2.0]", "", False, "aar"), (G, "test-only", "1.0", "test"),
                 (G, "opt", "1.0", "compile", True), (G, "pomonly", "1.0"),
                 (G, "withexcl", "1.0", "runtime", False, "", [(G, "banned")])]),
             _Aar(MANIFESTE_LIB, "com/ex/lib/Pub.class", {"values/strings.xml": STRINGS_LIB},
                  {"assets/lib_asset.txt": "asset", "jni/x86_64/libexlib.so": _Elf64(16384)}), "aar")
    _Publier(racine, G, "core", "2.0", _Pom(G, "core", "2.0", "aar"),
             _Aar(MANIFESTE_CORE, "com/ex/core/Core.class"), "aar")
    _Publier(racine, G, "util", "1.0", _Pom(G, "util", "1.0"), _Jar("com/ex/util/U10.class"))
    _Publier(racine, G, "util", "1.5", _Pom(G, "util", "1.5"), _Jar("com/ex/util/U15.class"))
    _Publier(racine, G, "test-only", "1.0", _Pom(G, "test-only", "1.0"), _Jar("T.class"))
    _Publier(racine, G, "opt", "1.0", _Pom(G, "opt", "1.0"), _Jar("O.class"))
    _Publier(racine, G, "pomonly", "1.0", _Pom(G, "pomonly", "1.0", "pom", deps=[(G, "core-jvm", "")],
                                               imports=[(G, "bom", "1.0")]))
    _Publier(racine, G, "core-jvm", "1.0", _Pom(G, "core-jvm", "1.0"), _Jar("com/ex/cj/C.class"))
    _Publier(racine, G, "withexcl", "1.0", _Pom(G, "withexcl", "1.0", deps=[(G, "banned", "1.0")]),
             _Jar("W.class"))
    _Publier(racine, G, "banned", "1.0", _Pom(G, "banned", "1.0"), _Jar("B.class"))
    _Publier(racine, G, "other", "1.0", _Pom(G, "other", "1.0", deps=[(G, "util", "1.5")]), _Jar("Oth.class"))
    _Publier(racine, G, "child", "1.0", _Pom("", "child", "", parent=(G, "parent", "1"),
                                             deps=[(G, "util", ""), (G, "lib-prop", "${lib.version}")]),
             _Jar("Ch.class"))
    _Publier(racine, G, "lib-prop", "2.0", _Pom(G, "lib-prop", "2.0"), _Jar("LP.class"))

    gest = functools.partial(_Silencieux, directory=str(racine))
    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), gest)
    fil = threading.Thread(target=serveur.serve_forever, daemon=True)
    fil.start()
    url = f"http://127.0.0.1:{serveur.server_address[1]}"
    monkeypatch.setenv("JENGA_MAVEN_CACHE", str(cache))
    try:
        yield SimpleNamespace(url=url, racine=racine, cache=cache)
    finally:
        serveur.shutdown()
        serveur.server_close()


RACINES = ["com.ex:app-lib:1.0", "com.ex:other:1.0", "com.ex:child:1.0"]


def _Resoudre(depot, racines=RACINES):
    r = M.ResolveurMaven([depot.url], depot.cache)
    return r, r.Resoudre(racines)


# ---------------------------------------------------------------------------------------------------------------------
# Versions
# ---------------------------------------------------------------------------------------------------------------------

def test_ordre_des_versions():
    assert M.ComparerVersions("1.0.0-beta05", "1.0.0") < 0
    assert M.ComparerVersions("1.10.1", "1.9.0") > 0
    assert M.ComparerVersions("1.0", "1.0.0") == 0
    assert M.ComparerVersions("25.5.0", "25.4.0") > 0
    assert M.ComparerVersions("2.1.0-rc1", "2.1.0-beta2") > 0
    assert M.VersionDemandee("[25.5.0]") == "25.5.0"
    assert M.VersionDemandee("[1.0,2.0)") == "1.0"


def test_coordonnee_invalide_refusee():
    with pytest.raises(M.ErreurMaven):
        M.LireCoordonnee("com.ex:sans-version")


# ---------------------------------------------------------------------------------------------------------------------
# Résolution
# ---------------------------------------------------------------------------------------------------------------------

def test_resolution_transitive(depot):
    _, arts = _Resoudre(depot)
    par_ga = {a.coordonnee.ga: a for a in arts}
    attendus = {"com.ex:app-lib": "1.0", "com.ex:core": "2.0", "com.ex:util": "1.5", "com.ex:pomonly": "1.0",
                "com.ex:core-jvm": "1.0", "com.ex:withexcl": "1.0", "com.ex:other": "1.0", "com.ex:child": "1.0",
                "com.ex:lib-prop": "2.0"}
    assert {ga: a.coordonnee.version for ga, a in par_ga.items()} == attendus
    # écartés : portée test, optionnel, exclu
    for ga in ("com.ex:test-only", "com.ex:opt", "com.ex:banned"):
        assert ga not in par_ga
    assert par_ga["com.ex:pomonly"].emballage == "pom" and par_ga["com.ex:pomonly"].fichier is None
    assert par_ga["com.ex:app-lib"].emballage == "aar" and par_ga["com.ex:core"].emballage == "aar"
    assert par_ga["com.ex:child"].licences == [("Apache-2.0", "https://www.apache.org/licenses/LICENSE-2.0")]


def test_la_plus_haute_version_gagne(depot):
    _, arts = _Resoudre(depot, ["com.ex:app-lib:1.0", "com.ex:other:1.0"])
    util = [a for a in arts if a.coordonnee.ga == "com.ex:util"]
    assert len(util) == 1 and util[0].coordonnee.version == "1.5"
    with zipfile.ZipFile(util[0].fichier) as z:
        assert "com/ex/util/U15.class" in z.namelist()


def test_dependances_d_abord(depot):
    _, arts = _Resoudre(depot)
    ordre = [a.coordonnee.ga for a in arts]
    assert ordre.index("com.ex:core") < ordre.index("com.ex:app-lib")
    assert ordre.index("com.ex:util") < ordre.index("com.ex:app-lib")
    assert ordre.index("com.ex:core-jvm") < ordre.index("com.ex:pomonly")


def test_le_cache_sert_sans_retelecharger(depot):
    r1, _ = _Resoudre(depot)
    assert r1.telechargements > 0
    r2, arts = _Resoudre(depot)
    assert r2.telechargements == 0 and len(arts) == 9


# ---------------------------------------------------------------------------------------------------------------------
# Sommes SHA-1
# ---------------------------------------------------------------------------------------------------------------------

def test_artefact_abime_refuse(depot):
    jar = depot.racine / "com/ex/util/1.5/util-1.5.jar"
    jar.write_bytes(jar.read_bytes() + b"abime")
    with pytest.raises(M.ErreurMaven, match="FAUSSE"):
        _Resoudre(depot, ["com.ex:other:1.0"])


def test_artefact_sans_somme_refuse(depot):
    _Publier(depot.racine, "com.ex", "nue", "1.0", _Pom("com.ex", "nue", "1.0"), _Jar("N.class"), sans_somme=True)
    with pytest.raises(M.ErreurMaven, match="somme"):
        _Resoudre(depot, ["com.ex:nue:1.0"])


def test_cache_abime_refuse(depot):
    _Resoudre(depot, ["com.ex:other:1.0"])
    dans_cache = depot.cache / "com/ex/util/1.5/util-1.5.jar"
    dans_cache.write_bytes(b"remplace")
    with pytest.raises(M.ErreurMaven, match="FAUSSE"):
        _Resoudre(depot, ["com.ex:other:1.0"])


# ---------------------------------------------------------------------------------------------------------------------
# AAR, ressources Java, licences
# ---------------------------------------------------------------------------------------------------------------------

def test_extraction_des_aar(depot):
    ens = M.Preparer(["com.ex:app-lib:1.0"], [depot.url], depot.cache)
    libs = {b.nom: b for b in ens.bibliotheques}
    lib = libs["com.ex:app-lib:1.0"]
    assert lib.paquet == "com.ex.lib" and lib.res is not None and lib.aDesRessources
    assert lib.assets is not None and lib.jni is not None
    assert ens.paquetsR == ["com.ex.lib"]  # core n'a pas de ressources
    noms = [j.name for j in ens.jars]
    assert noms.count("classes.jar") == 2 and "util-1.0.jar" in noms


def test_entree_d_aar_dangereuse_refusee(tmp_path):
    aar = tmp_path / "x.aar"
    aar.write_bytes(_Zip({"../dehors.txt": "x", "AndroidManifest.xml": MANIFESTE_CORE}))
    art = M.Artefact(M.Coordonnee("com.ex", "x", "1.0", "aar"), "aar", aar, [], "")
    with pytest.raises(M.ErreurMaven, match="dangereuse"):
        M.ExtraireAar(art, tmp_path / "extraits")


def test_ressources_java(tmp_path):
    jar = tmp_path / "a.jar"
    jar.write_bytes(_Jar("com/A.class", {"META-INF/services/x.Y": "z\n", "a.properties": "k=v\n",
                                         "META-INF/CERT.RSA": "sig"}))
    noms = [n for n, _ in M.RessourcesJava([jar])]
    assert sorted(noms) == ["META-INF/services/x.Y", "a.properties"]


def test_licences_ecrites(depot, tmp_path):
    _, arts = _Resoudre(depot, ["com.ex:child:1.0"])
    sortie = tmp_path / "LICENCES_TIERCES.txt"
    M.EcrireLicences(arts, sortie)
    texte = sortie.read_text(encoding="utf-8")
    assert "com.ex:child:1.0 (jar) : Apache-2.0 <https://www.apache.org/licenses/LICENSE-2.0>" in texte
    assert "com.ex:util:1.0 (jar) : licence non déclarée dans le POM" in texte


# ---------------------------------------------------------------------------------------------------------------------
# Fusion des manifestes
# ---------------------------------------------------------------------------------------------------------------------

MANIFESTE_APP = """<?xml version='1.0' encoding='utf-8'?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="com.ex.demo">
  <uses-sdk android:minSdkVersion="24" android:targetSdkVersion="35" />
  <application android:label="Demo" android:hasCode="true">
    <activity android:name="android.app.NativeActivity" android:exported="true" />
  </application>
  <uses-permission android:name="android.permission.INTERNET" />
</manifest>
"""


def _Fusion(tmp_path, libs, min_app="24"):
    app = tmp_path / "AndroidManifest.xml"
    app.write_text(MANIFESTE_APP.replace('minSdkVersion="24"', f'minSdkVersion="{min_app}"'), encoding="utf-8")
    chemins = []
    for i, texte in enumerate(libs):
        p = tmp_path / f"lib{i}.xml"
        p.write_text(texte, encoding="utf-8")
        chemins.append((f"lib{i}", p))
    sortie = tmp_path / "fusionne.xml"
    stats = M.FusionnerManifestes(app, chemins, "com.ex.demo", sortie)
    return ET.parse(sortie).getroot(), stats, sortie.read_text(encoding="utf-8")


def test_fusion_des_manifestes(tmp_path):
    racine, stats, texte = _Fusion(tmp_path, [MANIFESTE_CORE, MANIFESTE_LIB])
    perms = [e.get(A + "name") for e in racine.findall("uses-permission")]
    assert perms.count("android.permission.INTERNET") == 1
    assert "com.google.android.gms.permission.AD_ID" in perms
    assert "android.permission.ACCESS_NETWORK_STATE" in perms
    assert "android.permission.CAMERA" not in perms  # tools:node="remove"
    app = racine.find("application")
    assert [a.get(A + "name") for a in app.findall("activity")] == ["android.app.NativeActivity",
                                                                    "com.ex.lib.PubActivity"]
    providers = app.findall("provider")
    assert len(providers) == 1
    assert providers[0].get(A + "authorities") == "com.ex.demo.androidx-startup"
    assert sorted(m.get(A + "name") for m in providers[0].findall("meta-data")) == ["com.ex.core.Init",
                                                                                    "com.ex.lib.Init"]
    assert app.get(A + "appComponentFactory") == "androidx.core.app.CoreComponentFactory"
    assert racine.find("queries") is not None and len(list(racine.find("queries"))) == 1
    assert "${applicationId}" not in texte and "schemas.android.com/tools" not in texte
    assert stats["bibliotheques"] == 2


def test_min_sdk_trop_bas_refuse(tmp_path):
    with pytest.raises(M.ErreurMaven, match="minSdk"):
        _Fusion(tmp_path, [MANIFESTE_LIB], min_app="19")


# ---------------------------------------------------------------------------------------------------------------------
# Dans le constructeur Android : lien aapt2 (SDK requis) et contenu de l'APK
# ---------------------------------------------------------------------------------------------------------------------

def _Sdk():
    racine = Path(os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME") or "C:/Android/Sdk")
    bts = sorted((racine / "build-tools").glob("*")) if (racine / "build-tools").is_dir() else []
    plats = sorted((racine / "platforms").glob("android-*")) if (racine / "platforms").is_dir() else []
    for bt in reversed(bts):
        for nom in ("aapt2.exe", "aapt2"):
            if (bt / nom).is_file() and plats and (plats[-1] / "android.jar").is_file():
                return bt / nom, plats[-1] / "android.jar"
    return None, None


def _Faux(tmp_path):
    from Jenga.Core.Builders.Android import AndroidBuilder

    class Faux:
        _MavenPreparer = AndroidBuilder._MavenPreparer
        _MavenSiPrete = AndroidBuilder._MavenSiPrete
        _MavenPourLien = AndroidBuilder._MavenPourLien
        _MavenDansLeZip = AndroidBuilder._MavenDansLeZip
        _MavenContenu = AndroidBuilder._MavenContenu
        _MavenPourAAB = AndroidBuilder._MavenPourAAB
        _LinkResources = AndroidBuilder._LinkResources
        _LinkResourcesProto = AndroidBuilder._LinkResourcesProto

        def __init__(self):
            self.aapt2, self.platform_jar = _Sdk()
            self.racine = tmp_path / "projet"
            self.racine.mkdir()
            (self.racine / "AndroidManifest.xml").write_text(MANIFESTE_APP, encoding="utf-8")

        def ResolveProjectPath(self, project, p):
            return str(self.racine / p)

        def GetTargetDir(self, project):
            return str(self.racine)

    return Faux()


def _Projet(maven):
    return SimpleNamespace(name="demo", androidMaven=list(maven), androidMavenRepos=[],
                           androidApplicationId="com.ex.demo", androidAssets=[])


def test_sans_androidmaven_rien_ne_change(tmp_path):
    faux = _Faux(tmp_path)
    manifeste = faux.racine / "AndroidManifest.xml"
    assert faux._MavenPourLien(_Projet([]), tmp_path, manifeste) == (True, [], manifeste)
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as z:
        faux._MavenDansLeZip(_Projet([]), z, ["x86_64"])
        assert z.namelist() == []


def test_contenu_ajoute_a_l_apk(depot, tmp_path, monkeypatch):
    monkeypatch.setenv("JENGA_MAVEN_DEPOTS", depot.url)
    faux = _Faux(tmp_path)
    projet = _Projet(["com.ex:app-lib:1.0"])
    ok, _ens = faux._MavenPreparer(projet)
    assert ok
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as z:
        faux._MavenDansLeZip(projet, z, ["x86_64", "arm64-v8a"])
        noms = set(z.namelist())
    assert {"META-INF/services/com.ex.Service", "assets/lib_asset.txt", "lib/x86_64/libexlib.so"} <= noms
    assert not any(n.endswith(".class") or n == "META-INF/MANIFEST.MF" for n in noms)


def test_lien_aapt2_couches_et_classes_r(depot, tmp_path, monkeypatch):
    aapt2, jar = _Sdk()
    if aapt2 is None:
        pytest.skip("SDK Android absent (aapt2, android.jar)")
    monkeypatch.setenv("JENGA_MAVEN_DEPOTS", depot.url)
    faux = _Faux(tmp_path)
    projet = _Projet(["com.ex:app-lib:1.0"])
    build = tmp_path / "build"
    gen = build / "gen"
    gen.mkdir(parents=True)
    assert faux._LinkResources(projet, build / "absent.zip", gen, build) is True, \
        getattr(getattr(faux, "_lastResult", None), "stderr", "")
    r_lib = gen / "com" / "ex" / "lib" / "R.java"
    assert r_lib.is_file() and "titre_lib" in r_lib.read_text(encoding="utf-8")
    assert (gen / "com" / "ex" / "demo" / "R.java").is_file()
    with zipfile.ZipFile(build / "resources.apk") as z:
        assert "resources.arsc" in z.namelist() and "AndroidManifest.xml" in z.namelist()
    fusionne = (build / "AndroidManifest.fusionne.xml").read_text(encoding="utf-8")
    assert "com.ex.lib.PubActivity" in fusionne and "com.google.android.gms.permission.AD_ID" in fusionne
    assert (build / "LICENCES_TIERCES.txt").is_file()


# ---------------------------------------------------------------------------------------------------------------------
# (13/12/2026, relais 2) Le chemin de l'AAB du Play Store (BuildAAB) : mêmes crochets que l'APK.
# Contre-épreuves : JENGA_MUTATION=maven-aab-sans-contenu, maven-aab-sans-lien, aab-elf-sans-garde.
# ---------------------------------------------------------------------------------------------------------------------

def _ApkProto(dossier: Path) -> Path:
    p = dossier / "proto.apk"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("AndroidManifest.xml", b"\x0a\x00")
        z.writestr("resources.pb", b"\x0a\x00")
    return p


def test_sans_androidmaven_l_aab_ne_change_pas(tmp_path):
    faux = _Faux(tmp_path)
    libs = {"x86_64": ["libjeu.so"]}
    donnees = [(tmp_path / "d.txt", "d.txt")]
    assert faux._MavenPourAAB(_Projet([]), tmp_path / "absent.apk", libs, donnees) == (True, [])
    assert libs == {"x86_64": ["libjeu.so"]} and donnees == [(tmp_path / "d.txt", "d.txt")]


def test_contenu_ajoute_a_l_aab(depot, tmp_path, monkeypatch):
    from Jenga.Core.Builders import AndroidBundle as AB
    monkeypatch.setenv("JENGA_MAVEN_DEPOTS", depot.url)
    faux = _Faux(tmp_path)
    projet = _Projet(["com.ex:app-lib:1.0"])
    assert faux._MavenPreparer(projet)[0]
    libs_appelant = {"x86_64": []}
    libs = dict(libs_appelant)
    donnees = []
    ok, racine = faux._MavenPourAAB(projet, _ApkProto(tmp_path), libs, donnees)
    assert ok
    assert libs_appelant == {"x86_64": []}, "la liste de l'appelant ne doit pas grandir"
    noms = AB.WriteAppBundle(tmp_path / "a.aab", _ApkProto(tmp_path), [], libs, donnees, AB.EncodeBundleConfig(),
                             racine=racine)
    attendus = {"base/root/META-INF/services/com.ex.Service", "base/assets/lib_asset.txt",
                "base/lib/x86_64/libexlib.so", "base/native.pb", "base/assets.pb"}
    assert attendus <= set(noms), sorted(set(attendus) - set(noms))
    assert not any(n.endswith(".class") or n.endswith("MANIFEST.MF") for n in noms)


def test_aab_refuse_un_so_maven_mal_aligne(depot, tmp_path, monkeypatch):
    monkeypatch.setenv("JENGA_MAVEN_DEPOTS", depot.url)
    faux = _Faux(tmp_path)
    projet = _Projet(["com.ex:app-lib:1.0"])
    ok, ens = faux._MavenPreparer(projet)
    assert ok
    sos = [so for b in ens.bibliotheques if b.jni is not None for so in (b.jni / "x86_64").glob("*.so")]
    assert sos
    for so in sos:
        so.write_bytes(_Elf64(4096))
    assert faux._MavenPourAAB(projet, _ApkProto(tmp_path), {"x86_64": []}, []) == (False, [])


def test_lien_proto_aapt2_couches_et_classes_r(depot, tmp_path, monkeypatch):
    aapt2, jar = _Sdk()
    if aapt2 is None:
        pytest.skip("SDK Android absent (aapt2, android.jar)")
    monkeypatch.setenv("JENGA_MAVEN_DEPOTS", depot.url)
    faux = _Faux(tmp_path)
    projet = _Projet(["com.ex:app-lib:1.0"])
    build = tmp_path / "build"
    gen = build / "gen"
    gen.mkdir(parents=True)
    proto = build / "resources-proto.apk"
    assert faux._LinkResourcesProto(projet, build / "absent.zip", gen, build, proto) is True, \
        getattr(getattr(faux, "_lastResult", None), "stderr", "")
    r_lib = gen / "com" / "ex" / "lib" / "R.java"
    assert r_lib.is_file() and "titre_lib" in r_lib.read_text(encoding="utf-8")
    with zipfile.ZipFile(proto) as z:
        noms = set(z.namelist())
    assert {"AndroidManifest.xml", "resources.pb"} <= noms and "resources.arsc" not in noms
    fusionne = (build / "AndroidManifest.fusionne.xml").read_text(encoding="utf-8")
    assert "com.ex.lib.PubActivity" in fusionne

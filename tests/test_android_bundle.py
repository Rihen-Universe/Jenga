# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
# -*- coding: utf-8 -*-
"""Banc de l'Android App Bundle (AAB) du Google Play Store (13/12/2026, nkora-playstore).

Ce que le banc juge :
  - BundleConfig.pb : octet pour octet celui que bundletool 1.18.1 écrit pour « uncompressNativeLibraries 16K » ;
  - le juge ELF des 16 Ko : les trois exemples de Google (developer.android.com/guide/practices/page-sizes) et deux
    vraies bibliothèques liées par le NDK (16 Ko par défaut, puis -z max-page-size=4096) ; BuildAAB refuse la seconde ;
  - l'AAB écrit par Jenga, de bout en bout, JUGÉ PAR BUNDLETOOL : validate, dump config (PAGE_ALIGNMENT_16K),
    jarsigner (clé jetable du banc, mot de passe par variable d'environnement), build-apks, puis zipalign -P 16 sur
    l'APK que bundletool en tire ; contre-épreuves : sans manifeste, sans BundleConfig.pb, sans l'alignement 16 Ko.
Contre-épreuves du produit : JENGA_MUTATION=aab-alignement-4k et JENGA_MUTATION=aab-elf-sans-garde rendent ce banc rouge.

Le bout en bout demande le SDK Android (aapt2, zipalign, android.jar), le NDK, le JDK et bundletool : JENGA_BUNDLETOOL_CP
(le classpath) ou, à défaut, les jars du cache de Gradle. Sans eux, ces tests sont sautés (avec la raison).
"""
import io
import os
import secrets
import struct
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from Jenga.Core.Builders import AndroidBundle as AB


# =============================================================================
# Outils du banc
# =============================================================================
def _Elf64(segments):
    """Un ELF64 minimal : l'en-tête et ses en-têtes de programme (type, offset, vaddr, filesz, memsz, align)."""
    tete = bytearray(64)
    tete[0:4] = b"\x7fELF"
    tete[4], tete[5], tete[6] = 2, 1, 1
    struct.pack_into("<Q", tete, 0x20, 64)
    struct.pack_into("<HH", tete, 0x36, 56, len(segments))
    corps = b"".join(struct.pack("<IIQQQQQQ", t, 4, o, v, v, f, m, a) for (t, o, v, f, m, a) in segments)
    return bytes(tete) + corps


def _Sdk():
    for nom in ("ANDROID_SDK_ROOT", "ANDROID_HOME"):
        if os.environ.get(nom) and Path(os.environ[nom]).is_dir():
            return Path(os.environ[nom])
    return None


def _Exe(p: Path) -> Path:
    return p.with_suffix(".exe") if os.name == "nt" and p.with_suffix(".exe").exists() else p


def _Outils():
    """Les outils du bout en bout, ou la raison de sauter."""
    sdk = _Sdk()
    if sdk is None:
        return None, "SDK Android introuvable (ANDROID_SDK_ROOT)"
    bts = sorted((sdk / "build-tools").glob("*"), key=lambda p: [int(x) for x in p.name.split(".") if x.isdigit()])
    if not bts:
        return None, "aucun build-tools"
    bt = bts[-1]
    jars = sorted((sdk / "platforms").glob("android-*/android.jar"), key=lambda p: int(p.parent.name.split("-")[1]))
    ndks = sorted((sdk / "ndk").glob("*"))
    java_home = os.environ.get("JAVA_HOME")
    if not (jars and ndks and java_home):
        return None, "android.jar, NDK ou JAVA_HOME manquant"
    clang = _Exe(ndks[-1] / "toolchains" / "llvm" / "prebuilt" / ("windows-x86_64" if os.name == "nt" else "linux-x86_64") / "bin" / "clang")
    cp = os.environ.get("JENGA_BUNDLETOOL_CP") or _ClasspathGradle()
    if not cp:
        return None, "bundletool introuvable (JENGA_BUNDLETOOL_CP ou cache de Gradle)"
    o = SimpleNamespace(aapt2=_Exe(bt / "aapt2"), zipalign=_Exe(bt / "zipalign"), android_jar=jars[-1], clang=clang,
                        java=_Exe(Path(java_home) / "bin" / "java"), keytool=_Exe(Path(java_home) / "bin" / "keytool"),
                        jarsigner=_Exe(Path(java_home) / "bin" / "jarsigner"), cp=cp)
    manque = [n for n, p in vars(o).items() if n != "cp" and not Path(p).exists()]
    return (None, "manque : " + ", ".join(manque)) if manque else (o, "")


def _ClasspathGradle():
    """bundletool 1.18.1 et ses dépendances, pris dans le cache de Gradle (bundletool n'est pas dans le SDK)."""
    racine = Path.home() / ".gradle" / "caches" / "modules-2" / "files-2.1"
    voulus = ["com.android.tools.build/bundletool/1.18.1", "com.google.guava/guava", "com.google.guava/failureaccess",
              "com.google.protobuf/protobuf-java", "com.google.protobuf/protobuf-java-util", "com.google.code.gson/gson",
              "com.google.dagger/dagger", "javax.inject/javax.inject", "org.bitbucket.b_c/jose4j",
              "com.android.tools.build/aapt2-proto", "com.google.code.findbugs/jsr305",
              "com.google.errorprone/error_prone_annotations", "com.android.tools.build/apksig",
              "com.android.tools.build/apkzlib", "org.slf4j/slf4j-api", "com.google.auto.value/auto-value-annotations"]
    morceaux = []
    for v in voulus:
        d = racine / v
        if not d.is_dir():
            return None
        if v.count("/") == 1:  # la version la plus haute
            versions = sorted(d.iterdir(), key=lambda p: [int(x) if x.isdigit() else 0 for x in p.name.replace("-", ".").split(".")])
            d = versions[-1]
        jars = [j for j in d.rglob("*.jar") if "sources" not in j.name]
        if not jars:
            return None
        morceaux.append(str(jars[0]))
    return os.pathsep.join(morceaux)


def _Bundletool(o, *args):
    return subprocess.run([str(o.java), "-cp", o.cp, "com.android.tools.build.bundletool.BundleToolMain", *args],
                          capture_output=True, text=True)


def _Lier(o, dossier: Path, nom: str, page: int = 0) -> Path:
    src = dossier / "essai.c"
    src.write_text("int nk_essai(int x) { return x * 3 + 1; }\nint nk_donnee[4096] = {1};\n", encoding="utf-8")
    sortie = dossier / nom
    cmd = [str(o.clang), "--target=aarch64-linux-android24", "-shared", "-fPIC", "-O1", "-o", str(sortie), str(src)]
    if page:
        cmd += [f"-Wl,-z,max-page-size={page}", f"-Wl,-z,common-page-size={page}"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return sortie


_MANIFESTE = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="com.exemple.banc.aab"
    android:versionCode="3" android:versionName="1.0.2">
  <uses-sdk android:minSdkVersion="24" android:targetSdkVersion="36"/>
  <application android:label="Banc" android:hasCode="false" android:appCategory="game">
    <activity android:name="android.app.NativeActivity" android:exported="true">
      <meta-data android:name="android.app.lib_name" android:value="essai"/>
      <intent-filter><action android:name="android.intent.action.MAIN"/><category android:name="android.intent.category.LAUNCHER"/></intent-filter>
    </activity>
  </application>
</manifest>
"""


# =============================================================================
# BundleConfig.pb
# =============================================================================
def test_bundleconfig_octet_pour_octet_celui_de_bundletool():
    # Relevé le 13/12/2026 : `bundletool build-bundle --config` avec
    # {"optimizations":{"uncompressNativeLibraries":{"enabled":true,"alignment":"PAGE_ALIGNMENT_16K"}}}.
    assert AB.EncodeBundleConfig() == bytes.fromhex("0a081206312e31382e311206120408011002")


def test_bundleconfig_4k_et_sans_demande():
    assert AB.EncodeBundleConfig(alignement_ko=4) == bytes.fromhex("0a081206312e31382e311206120408011001")
    assert AB.EncodeBundleConfig(alignement_ko=0) == bytes.fromhex("0a081206312e31382e31")


# =============================================================================
# Le juge des 16 Ko
# =============================================================================
L, R = AB.PT_LOAD, AB.PT_GNU_RELRO


def test_exemple_1_de_google_relro_au_milieu_d_une_page_est_refuse():
    elf = _Elf64([(L, 0, 0, 0xcfaf0, 0xcfaf0, 0x4000), (L, 0xcfaf0, 0xdfaf0, 0x2510, 0x4510, 0x4000),
                  (R, 0xcfaf0, 0xdfaf0, 0x1510, 0x1510, 1)])
    assert AB.JugerAlignement16K(elf)[0] is False


def test_exemple_2_de_google_relro_sur_une_limite_est_admis():
    elf = _Elf64([(L, 0, 0, 0xcfaf0, 0xcfaf0, 0x4000), (L, 0xcfaf0, 0xdfaf0, 0x1510, 0x3510, 0x4000),
                  (R, 0xcfaf0, 0xdfaf0, 0x510, 0x510, 1)])
    assert AB.JugerAlignement16K(elf)[0] is True


def test_exemple_4_de_google_relro_seul_dans_son_load_est_admis():
    elf = _Elf64([(L, 0, 0, 0x680, 0x680, 0x4000), (L, 0x680, 0x4680, 0x1d8, 0x980, 0x4000),
                  (R, 0x680, 0x4680, 0x1d8, 0x980, 1)])
    assert AB.JugerAlignement16K(elf)[0] is True


def test_un_load_de_4_ko_est_refuse():
    elf = _Elf64([(L, 0, 0, 0x1000, 0x1000, 0x1000), (L, 0x1000, 0x5000, 0x100, 0x100, 0x4000)])
    bon, texte = AB.JugerAlignement16K(elf)
    assert bon is False and "4096" in texte


def test_vraies_bibliotheques_du_ndk(tmp_path):
    o, raison = _Outils()
    if o is None:
        pytest.skip(raison)
    bonne = _Lier(o, tmp_path, "libbonne.so")
    mauvaise = _Lier(o, tmp_path, "libmauvaise.so", page=4096)
    assert AB.JugerAlignement16K(bonne.read_bytes())[0] is True
    assert AB.JugerAlignement16K(mauvaise.read_bytes())[0] is False
    # BuildAAB s'arrête avant tout paquet quand un .so n'est pas aligné.
    from Jenga.Core.Builders.Android import AndroidBuilder
    faux = SimpleNamespace(ndk_abi="arm64-v8a")
    projet = SimpleNamespace(name="Banc", androidTargetSdk=36)
    assert AndroidBuilder.BuildAAB(faux, projet, [str(mauvaise)]) is False


# =============================================================================
# Le paquet
# =============================================================================
def _ApkProto(dossier: Path) -> Path:
    p = dossier / "proto.apk"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("AndroidManifest.xml", b"manifeste-proto")
        z.writestr("resources.pb", b"table")
        z.writestr("res/mipmap/ic_launcher.png", b"png")
        z.writestr("META-INF/MANIFEST.MF", b"x")
    return p


def test_la_disposition_et_le_meme_fichier_deux_fois(tmp_path):
    so = tmp_path / "libjeu.so"
    so.write_bytes(b"\x7fELF-faux")
    don = tmp_path / "scene.nks"
    don.write_bytes(b"scene")
    dex = tmp_path / "a.dex"
    dex.write_bytes(b"dex")
    proto = _ApkProto(tmp_path)
    entrees = AB.WriteAppBundle(tmp_path / "a.aab", proto, [dex], {"x86_64": [str(so)], "arm64-v8a": [str(so)]},
                                [(don, "Scenes/scene.nks")], AB.EncodeBundleConfig())
    assert entrees == ["BundleConfig.pb", "base/assets.pb", "base/assets/Scenes/scene.nks", "base/dex/classes.dex",
                       "base/lib/arm64-v8a/libjeu.so", "base/lib/x86_64/libjeu.so", "base/manifest/AndroidManifest.xml",
                       "base/native.pb", "base/res/mipmap/ic_launcher.png", "base/resources.pb"]
    AB.WriteAppBundle(tmp_path / "b.aab", proto, [dex], {"arm64-v8a": [str(so)], "x86_64": [str(so)]},
                      [(don, "Scenes/scene.nks")], AB.EncodeBundleConfig())
    assert (tmp_path / "a.aab").read_bytes() == (tmp_path / "b.aab").read_bytes()


def test_sans_manifeste_pas_de_paquet(tmp_path):
    p = tmp_path / "vide.apk"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("resources.pb", b"table")
    with pytest.raises(ValueError):
        AB.WriteAppBundle(tmp_path / "x.aab", p, [], {}, [], AB.EncodeBundleConfig())


def test_le_mot_de_passe_ne_parait_pas_sur_la_ligne_de_commande():
    cmd = AB.JarsignerCommand(Path("jarsigner"), "cle.jks", "televersement", "env:NK_ANDROID_CLE_MDP",
                              Path("in.aab"), Path("out.aab"))
    assert cmd[cmd.index("-storepass:env") + 1] == "NK_ANDROID_CLE_MDP"
    assert cmd[cmd.index("-keypass:env") + 1] == "NK_ANDROID_CLE_MDP"
    assert "-signedjar" in cmd and cmd[-1] == "televersement"
    cmd = AB.JarsignerCommand(Path("jarsigner"), "cle.jks", "a", "file:mdp.txt", Path("i"), Path("o"))
    assert cmd[cmd.index("-storepass:file") + 1] == "mdp.txt"


# =============================================================================
# De bout en bout, jugé par bundletool
# =============================================================================
@pytest.fixture(scope="module")
def chaine(tmp_path_factory):
    o, raison = _Outils()
    if o is None:
        pytest.skip(raison)
    d = tmp_path_factory.mktemp("aab")
    (d / "AndroidManifest.xml").write_text(_MANIFESTE, encoding="utf-8")
    proto = d / "proto.apk"
    r = subprocess.run([str(o.aapt2), "link", "--proto-format", "-I", str(o.android_jar), "--manifest",
                        str(d / "AndroidManifest.xml"), "-o", str(proto)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    so = _Lier(o, d, "libessai.so")
    don = d / "donnee.txt"
    don.write_text("NKORA", encoding="utf-8")
    # La clé JETABLE du banc : mot de passe tiré au hasard, passé par une variable d'environnement.
    mdp = secrets.token_hex(12)
    os.environ["JENGA_BANC_AAB_MDP"] = mdp
    ks = d / "banc.jks"
    r = subprocess.run([str(o.keytool), "-genkeypair", "-keystore", str(ks), "-alias", "banc", "-keyalg", "RSA",
                        "-keysize", "2048", "-validity", "2", "-dname", "CN=Banc jetable", "-storepass:env",
                        "JENGA_BANC_AAB_MDP", "-keypass:env", "JENGA_BANC_AAB_MDP"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    (d / "mdp.txt").write_text(mdp, encoding="utf-8")
    return SimpleNamespace(o=o, d=d, proto=proto, so=so, don=don, ks=ks)


def _Paquet(c, nom, config=None, sans=None):
    aab = c.d / nom
    AB.WriteAppBundle(aab, c.proto, [], {"arm64-v8a": [str(c.so)]}, [(c.don, "donnees/donnee.txt")],
                      AB.EncodeBundleConfig() if config is None else config)
    if sans:
        abime = c.d / ("abime_" + nom)
        with zipfile.ZipFile(aab) as zin, zipfile.ZipFile(abime, "w") as zout:
            for it in zin.infolist():
                if it.filename != sans:
                    zout.writestr(it, zin.read(it.filename))
        return abime
    return aab


def test_bundletool_valide_l_aab_de_jenga(chaine):
    r = _Bundletool(chaine.o, "validate", f"--bundle={_Paquet(chaine, 'valide.aab')}")
    assert r.returncode == 0, r.stdout + r.stderr


def test_meme_contenu_que_l_aab_de_bundletool(chaine, tmp_path):
    """Les memes fichiers donnes a `bundletool build-bundle` : chaque entree, octet pour octet."""
    jenga = _Paquet(chaine, "jenga.aab")
    module = tmp_path / "base.zip"
    with zipfile.ZipFile(jenga) as zin, zipfile.ZipFile(module, "w") as zout:
        for n in zin.namelist():
            if n.startswith("base/") and n not in ("base/native.pb", "base/assets.pb"):
                zout.writestr(n[len("base/"):], zin.read(n))
    config = tmp_path / "config.json"
    config.write_text('{"optimizations":{"uncompressNativeLibraries":{"enabled":true,"alignment":"PAGE_ALIGNMENT_16K"}}}',
                      encoding="utf-8")
    ref = tmp_path / "bundletool.aab"
    r = _Bundletool(chaine.o, "build-bundle", f"--modules={module}", f"--config={config}", f"--output={ref}")
    assert r.returncode == 0, r.stdout + r.stderr
    with zipfile.ZipFile(jenga) as a, zipfile.ZipFile(ref) as b:
        assert sorted(a.namelist()) == sorted(b.namelist())
        for n in b.namelist():
            assert a.read(n) == b.read(n), n


def test_bundletool_lit_la_demande_des_16_ko(chaine):
    r = _Bundletool(chaine.o, "dump", "config", f"--bundle={_Paquet(chaine, 'config.aab')}")
    assert r.returncode == 0, r.stderr
    assert "PAGE_ALIGNMENT_16K" in r.stdout and "1.18.1" in r.stdout


def test_contre_epreuve_sans_manifeste_bundletool_refuse(chaine):
    abime = _Paquet(chaine, "sans_manifeste.aab", sans="base/manifest/AndroidManifest.xml")
    assert _Bundletool(chaine.o, "validate", f"--bundle={abime}").returncode != 0


def test_contre_epreuve_sans_bundleconfig_bundletool_refuse(chaine):
    abime = _Paquet(chaine, "sans_config.aab", sans="BundleConfig.pb")
    assert _Bundletool(chaine.o, "validate", f"--bundle={abime}").returncode != 0


def test_jarsigner_signe_sans_montrer_le_mot_de_passe(chaine):
    o = chaine.o
    signe = chaine.d / "signe.aab"
    cmd = AB.JarsignerCommand(o.jarsigner, str(chaine.ks), "banc", "env:JENGA_BANC_AAB_MDP",
                              _Paquet(chaine, "a_signer.aab"), signe)
    assert os.environ["JENGA_BANC_AAB_MDP"] not in " ".join(cmd)
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    v = subprocess.run([str(o.jarsigner), "-verify", str(signe)], capture_output=True, text=True)
    assert v.returncode == 0 and "jar verified" in v.stdout
    assert _Bundletool(o, "validate", f"--bundle={signe}").returncode == 0


def _ApkDeBundletool(c, aab, nom):
    apks = c.d / (nom + ".apks")
    r = _Bundletool(c.o, "build-apks", f"--bundle={aab}", f"--output={apks}", "--overwrite",
                    f"--ks={c.ks}", "--ks-key-alias=banc", f"--ks-pass=file:{c.d / 'mdp.txt'}",
                    f"--aapt2={c.o.aapt2}")
    assert r.returncode == 0, r.stdout + r.stderr
    # L'APK qui porte la bibliotheque (une seule ABI : base-master ; plusieurs : base-arm64_v8a).
    with zipfile.ZipFile(apks) as z:
        for nom_split in (n for n in z.namelist() if n.endswith(".apk")):
            octets = z.read(nom_split)
            with zipfile.ZipFile(io.BytesIO(octets)) as apk:
                if "lib/arm64-v8a/libessai.so" in apk.namelist():
                    sortie = c.d / (nom + "_" + Path(nom_split).name)
                    sortie.write_bytes(octets)
                    return sortie
    raise AssertionError("aucun APK de bundletool ne porte lib/arm64-v8a/libessai.so")


def test_l_apk_que_google_tirerait_est_aligne_sur_16_ko(chaine):
    apk = _ApkDeBundletool(chaine, _Paquet(chaine, "seize.aab"), "seize")
    with zipfile.ZipFile(apk) as z:
        info = z.getinfo("lib/arm64-v8a/libessai.so")
        assert info.compress_type == zipfile.ZIP_STORED
    r = subprocess.run([str(chaine.o.zipalign), "-c", "-P", "16", "4", str(apk)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


def test_contre_epreuve_en_4k_l_apk_n_est_pas_aligne_sur_16_ko(chaine):
    # (Sans aucune demande, bundletool 1.18.1 aligne deja sur 16 Ko : mesure du 13/12, ce n'est donc pas un negatif.)
    aab = _Paquet(chaine, "quatre.aab", config=AB.EncodeBundleConfig(alignement_ko=4))
    apk = _ApkDeBundletool(chaine, aab, "quatre")
    r = subprocess.run([str(chaine.o.zipalign), "-c", "-P", "16", "4", str(apk)], capture_output=True, text=True)
    assert r.returncode != 0, "bundletool a aligne sur 16 Ko malgre la demande de 4 Ko"

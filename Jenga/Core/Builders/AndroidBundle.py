# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
"""
L'Android App Bundle (AAB) écrit sans bundletool, pour le Google Play Store (13/12/2026, nkora-playstore).

Pourquoi sans bundletool : il n'est pas livré avec le SDK Android (ni build-tools, ni cmdline-tools) ; l'ancien
BuildAAB le cherchait, ne le trouvait pas, et, l'eût-il trouvé, lui passait un DOSSIER (il veut un zip), un manifeste
et des ressources en format binaire (il veut le protobuf de `aapt2 link --proto-format`), puis signait l'AAB avec
apksigner (Google : « You cannot use apksigner to sign your app bundle » ; c'est jarsigner).

Le format (developer.android.com/guide/app-bundle/app-bundle-format) :
    BundleConfig.pb                      la configuration (protobuf, voir EncodeBundleConfig)
    base/manifest/AndroidManifest.xml    le manifeste en protobuf
    base/resources.pb                    la table des ressources en protobuf
    base/res/...                         les ressources (protobuf pour les XML)
    base/dex/classes.dex ...             le code Java, s'il y en a
    base/lib/<abi>/*.so                  les bibliothèques natives
    base/assets/...                      les données
    base/native.pb, base/assets.pb       les tables de ciblage (ABI, dossiers de données), comme bundletool
    base/root/...                        tout autre fichier à poser à la racine de l'APK

Juge : bundletool 1.18.1 (validate, dump config, build-apks) dans tests/test_android_bundle.py ; le BundleConfig.pb
écrit ici est octet pour octet celui que bundletool 1.18.1 écrit pour la même configuration, et l'AAB entier a les
mêmes entrées, octet pour octet, que celui que bundletool construit des mêmes fichiers.
"""
import os
import struct
import zipfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

# La version de bundletool dont ce fichier reproduit le format, écrite dans BundleConfig.pb comme le fait bundletool.
BUNDLETOOL_VERSION = "1.18.1"
# Google Play : une nouvelle application ou une mise à jour vise Android 16 au moins depuis le 31/08/2026.
PLAY_MIN_TARGET_SDK = 36
# Une page de 16 Ko : le p_align minimal des segments LOAD d'un .so 64 bits (Google Play, applications qui visent 35+).
PAGE_16K = 16384
# Horodatage fixe des entrées (celui de bundletool) : deux constructions des mêmes fichiers donnent le même AAB.
_DATE_FIXE = (2010, 1, 1, 0, 0, 0)

PT_LOAD = 1
PT_GNU_RELRO = 0x6474E552


# -----------------------------------------------------------------------------
# Protobuf minimal (seulement ce dont BundleConfig a besoin)
# -----------------------------------------------------------------------------
def _Varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _ChampOctets(numero: int, valeur: bytes) -> bytes:
    return _Varint((numero << 3) | 2) + _Varint(len(valeur)) + valeur


def _ChampEntier(numero: int, valeur: int) -> bytes:
    return _Varint(numero << 3) + _Varint(valeur)


def EncodeBundleConfig(version: str = BUNDLETOOL_VERSION, alignement_ko: int = 16) -> bytes:
    """
    BundleConfig.pb (bundletool, src/main/proto/config.proto) :
        BundleConfig { Bundletool bundletool = 1; Optimizations optimizations = 2; }
        Bundletool { string version = 2; }
        Optimizations { UncompressNativeLibraries uncompress_native_libraries = 2; }
        UncompressNativeLibraries { bool enabled = 1; PageAlignment alignment = 2; }   4K = 1, 16K = 2, 64K = 3
    Les .so des APK que Google tire du paquet sont alors livrés NON compressés et alignés sur 16 Ko dans le zip
    (Google : sans cet alignement, « the app may appear to work, but when built from a bundle in Play, it won't
    install »). Mesuré le 13/12/2026 : bundletool 1.18.1 aligne déjà sur 16 Ko quand rien n'est demandé ; la demande
    reste ÉCRITE, comme le fait le plugin Gradle d'Android : le paquet ne dépend pas du défaut de l'outil de Google.
    `alignement_ko` 0 : aucune demande.
    """
    bundletool = _ChampOctets(2, version.encode("utf-8"))
    optimisations = b""
    # Contre-epreuve des bancs (tests/test_android_bundle.py) : JENGA_MUTATION=aab-alignement-4k demande 4 Ko.
    if os.environ.get("JENGA_MUTATION") == "aab-alignement-4k":
        alignement_ko = 4
    if alignement_ko:
        valeur = {4: 1, 16: 2, 64: 3}[alignement_ko]
        optimisations = _ChampOctets(2, _ChampEntier(1, 1) + _ChampEntier(2, valeur))
    return _ChampOctets(1, bundletool) + (_ChampOctets(2, optimisations) if optimisations else b"")


# bundletool, src/main/proto/targeting.proto : enum AbiAlias.
ABI_ALIAS = {"armeabi": 1, "armeabi-v7a": 2, "arm64-v8a": 3, "x86": 4, "x86_64": 5, "mips": 6, "mips64": 7, "riscv64": 8}


def EncodeNativeLibraries(abis: Iterable[str]) -> bytes:
    """
    base/native.pb (files.proto) : NativeLibraries { repeated TargetedNativeDirectory directory = 1; }
    TargetedNativeDirectory { string path = 1; NativeDirectoryTargeting targeting = 2; }
    NativeDirectoryTargeting { Abi abi = 1; }   Abi { AbiAlias alias = 1; }
    Sans lui, bundletool (et Google Play) ne voit pas les ABI : pas d'APK par ABI, et les .so restent compressés malgré
    PAGE_ALIGNMENT_16K (mesuré le 13/12/2026). Dossiers triés, comme bundletool.
    """
    out = b""
    for abi in sorted(abis):
        if abi not in ABI_ALIAS:
            raise ValueError(f"ABI inconnue de Google Play : {abi}")
        cible = _ChampOctets(1, _ChampEntier(1, ABI_ALIAS[abi]))
        out += _ChampOctets(1, _ChampOctets(1, f"lib/{abi}".encode("utf-8")) + _ChampOctets(2, cible))
    return out


def EncodeAssets(dossiers: Iterable[str]) -> bytes:
    """
    base/assets.pb (files.proto) : Assets { repeated TargetedAssetsDirectory directory = 1; }
    TargetedAssetsDirectory { string path = 1; AssetsDirectoryTargeting targeting = 2; } (vide : sans ciblage).
    Un dossier par dossier qui porte au moins un fichier, triés : la règle relevée sur bundletool 1.18.1.
    """
    out = b""
    for d in sorted(set(dossiers)):
        out += _ChampOctets(1, _ChampOctets(1, d.encode("utf-8")) + _ChampOctets(2, b""))
    return out


# -----------------------------------------------------------------------------
# Les en-têtes ELF : l'alignement de 16 Ko
# -----------------------------------------------------------------------------
def ElfSegments(data: bytes) -> Tuple[int, List[Tuple[int, int, int, int, int, int]]]:
    """(classe 1|2, [(type, offset, vaddr, filesz, memsz, align)]) des en-têtes de programme d'un ELF."""
    if data[:4] != b"\x7fELF":
        raise ValueError("pas un fichier ELF")
    classe, boutisme = data[4], data[5]
    e = "<" if boutisme == 1 else ">"
    segments = []
    if classe == 2:
        phoff = struct.unpack_from(e + "Q", data, 0x20)[0]
        taille, nombre = struct.unpack_from(e + "HH", data, 0x36)
        for i in range(nombre):
            typ, _f, off, vaddr, _p, filesz, memsz, align = struct.unpack_from(e + "IIQQQQQQ", data, phoff + i * taille)
            segments.append((typ, off, vaddr, filesz, memsz, align))
    else:
        phoff = struct.unpack_from(e + "I", data, 0x1C)[0]
        taille, nombre = struct.unpack_from(e + "HH", data, 0x2A)
        for i in range(nombre):
            typ, off, vaddr, _p, filesz, memsz, _f, align = struct.unpack_from(e + "IIIIIIII", data, phoff + i * taille)
            segments.append((typ, off, vaddr, filesz, memsz, align))
    return classe, segments


def JugerAlignement16K(data: bytes) -> Tuple[bool, str]:
    """
    Vrai si l'ELF tient sur une page de 16 Ko (developer.android.com/guide/practices/page-sizes) : chaque segment LOAD a
    p_align >= 16384, et GNU_RELRO finit sur une limite de 16 Ko ou occupe seul la fin de son LOAD. Un ELF 32 bits
    n'est pas concerné (l'exigence vise les appareils 64 bits) : vrai, avec la raison.
    """
    classe, segments = ElfSegments(data)
    charges = [s for s in segments if s[0] == PT_LOAD]
    alignements = sorted({s[5] for s in charges})
    texte = f"ELF{64 if classe == 2 else 32} p_align(LOAD)={','.join(str(a) for a in alignements) or 'aucun'}"
    # Contre-epreuve des bancs : JENGA_MUTATION=aab-elf-sans-garde laisse tout passer.
    if os.environ.get("JENGA_MUTATION") == "aab-elf-sans-garde":
        return True, texte
    if classe != 2:
        return True, texte + " (32 bits : non concerne)"
    if not charges or min(alignements) < PAGE_16K:
        return False, texte
    for r in (s for s in segments if s[0] == PT_GNU_RELRO):
        fin = r[2] + r[4]
        if fin % PAGE_16K == 0:
            continue
        contenant = [c for c in charges if c[2] <= r[2] < c[2] + c[4]]
        if not (contenant and contenant[0][2] + contenant[0][4] == fin):
            return False, texte + f" GNU_RELRO finit a {fin:#x}, au milieu d'une page de 16 Ko"
    return True, texte


# -----------------------------------------------------------------------------
# L'écriture du paquet
# -----------------------------------------------------------------------------
def _Ecrire(zf: zipfile.ZipFile, nom: str, contenu: bytes) -> None:
    info = zipfile.ZipInfo(nom, date_time=_DATE_FIXE)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    zf.writestr(info, contenu)


def WriteAppBundle(sortie: Path, apk_proto: Path, dex: Iterable[Path], libs_par_abi: Dict[str, List[str]],
                   donnees: Iterable[Tuple[Path, str]], bundle_config: bytes,
                   racine: Iterable[Tuple[str, bytes]] = ()) -> List[str]:
    """
    Écrit l'AAB `sortie` à partir de :
      - `apk_proto` : la sortie de `aapt2 link --proto-format` (AndroidManifest.xml, resources.pb, res/...) ;
      - `dex` : les .dex (renommés classes.dex, classes2.dex... dans l'ordre reçu) ;
      - `libs_par_abi` : {« arm64-v8a » : [chemins des .so]} ;
      - `donnees` : (fichier, chemin relatif sous assets/) ;
      - `bundle_config` : les octets de BundleConfig.pb ;
      - `racine` : (chemin, octets) à poser sous base/root/, à la racine de l'APK que Google Play tire de l'AAB (les
        ressources Java des bibliothèques Maven : META-INF/services...). Vide par défaut : le fichier d'avant.
    Rend la liste des entrées écrites, dans l'ordre. Les entrées sont triées et datées du même jour : le même contenu
    donne le même fichier.
    """
    entrees: Dict[str, bytes] = {"BundleConfig.pb": bundle_config}
    with zipfile.ZipFile(apk_proto, "r") as proto:
        for item in proto.infolist():
            nom = item.filename
            if item.is_dir() or nom.startswith("META-INF/"):
                continue
            if nom == "AndroidManifest.xml":
                entrees["base/manifest/AndroidManifest.xml"] = proto.read(nom)
            elif nom == "resources.pb" or nom.startswith("res/"):
                entrees["base/" + nom] = proto.read(nom)
            else:
                entrees["base/root/" + nom] = proto.read(nom)
    if "base/manifest/AndroidManifest.xml" not in entrees:
        raise ValueError(f"{apk_proto} n'a pas de AndroidManifest.xml (aapt2 link --proto-format)")
    for i, fichier in enumerate(dex):
        entrees["base/dex/" + ("classes.dex" if i == 0 else f"classes{i + 1}.dex")] = Path(fichier).read_bytes()
    for abi in sorted(libs_par_abi):
        for lib in libs_par_abi[abi]:
            entrees[f"base/lib/{abi}/{Path(lib).name}"] = Path(lib).read_bytes()
    dossiers_donnees = []
    for fichier, relatif in donnees:
        chemin = "assets/" + relatif.replace("\\", "/").lstrip("/")
        entrees["base/" + chemin] = Path(fichier).read_bytes()
        dossiers_donnees.append(chemin.rsplit("/", 1)[0])
    for chemin, contenu in racine:
        chemin = chemin.replace("\\", "/").lstrip("/")
        if ".." in chemin.split("/"):
            raise ValueError(f"chemin refuse sous base/root/ : {chemin}")
        entrees.setdefault("base/root/" + chemin, contenu)
    # Les tables de ciblage que bundletool ecrit (et que Google Play lit) : native.pb et assets.pb.
    abis_avec_libs = [abi for abi in libs_par_abi if libs_par_abi[abi]]
    if abis_avec_libs:
        entrees["base/native.pb"] = EncodeNativeLibraries(abis_avec_libs)
    if dossiers_donnees:
        entrees["base/assets.pb"] = EncodeAssets(dossiers_donnees)

    ordre = ["BundleConfig.pb"] + sorted(n for n in entrees if n != "BundleConfig.pb")
    Path(sortie).parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(sortie, "w") as zf:
        for nom in ordre:
            _Ecrire(zf, nom, entrees[nom])
    return ordre


# -----------------------------------------------------------------------------
# La signature (jarsigner, jamais apksigner)
# -----------------------------------------------------------------------------
def _OptionMotDePasse(option: str, valeur: str) -> List[str]:
    """« env:NOM » -> -storepass:env NOM ; « file:chemin » -> -storepass:file chemin ; sinon le texte tel quel."""
    if valeur.startswith("env:"):
        return [f"{option}:env", valeur[4:]]
    if valeur.startswith("file:"):
        return [f"{option}:file", valeur[5:]]
    return [option, valeur]


def JarsignerCommand(jarsigner: Path, keystore: str, alias: str, mot_de_passe: str, entree: Path,
                     sortie: Path, mot_de_passe_cle: Optional[str] = None) -> List[str]:
    """
    La commande qui signe l'AAB `entree` en `sortie` avec la clé `alias` de `keystore`. Le mot de passe se donne de
    préférence par « env:NOM » (la variable que Rodolf pose) ou « file:chemin » : il ne paraît alors ni sur la ligne
    de commande, ni dans un journal, ni dans un .jenga. Un keystore PKCS12 (défaut de keytool) a le même mot de passe
    pour le magasin et pour la clé : `mot_de_passe_cle` vide reprend celui du magasin.
    """
    cmd = [str(jarsigner), "-keystore", keystore]
    cmd += _OptionMotDePasse("-storepass", mot_de_passe)
    cmd += _OptionMotDePasse("-keypass", mot_de_passe_cle or mot_de_passe)
    # Ni -sigalg ni -digestalg : ceux que jarsigner tire de la clé (SHA256withRSA pour une RSA de 2048 bits), comme
    # dans l'exemple de Google (developer.android.com/build/building-cmdline).
    cmd += ["-signedjar", str(sortie), str(entree), alias]
    return cmd

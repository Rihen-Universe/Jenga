#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
"""
AndroidMaven : les bibliothèques Android venues d'un dépôt Maven, SANS Gradle (13/12/2026, lot/maven-aar).

Le besoin (Unkeny, la publicité) : AdMob (com.google.android.gms:play-services-ads) et l'outil de consentement de
Google (com.google.android.ump:user-messaging-platform) arrivent en AAR, avec une quarantaine de dépendances
(androidx, Kotlin, coroutines). Gradle les résout, les fusionne et les empaquette ; Jenga le fait ici, en quatre temps :

1. RÉSOUDRE (ResolveurMaven) : les POM, transitivement (parent, dependencyManagement, BOM importé, propriétés,
   intervalles « [25.5.0] », portées compile et runtime, optionnels et exclusions écartés). Un artefact demandé en
   plusieurs versions : la PLUS HAUTE gagne (la règle de Gradle). Les dépôts, dans l'ordre : Maven de Google, puis
   Maven Central (Kotlin, coroutines, guava viennent de Central, comme pour Gradle : google() + mavenCentral()).
2. TÉLÉCHARGER dans un cache HORS de tout dépôt git (%LOCALAPPDATA%\\Jenga\\maven sous Windows,
   $XDG_CACHE_HOME/jenga/maven ailleurs ; JENGA_MAVEN_CACHE le change). Chaque fichier est vérifié par sa somme SHA-1
   publiée par le dépôt (refusé sans elle), et revérifié à chaque lecture du cache.
3. EXTRAIRE chaque AAR (classes.jar, libs/*.jar, res/, AndroidManifest.xml, assets/, jni/, R.txt).
4. FUSIONNER les manifestes des bibliothèques dans celui de l'application (permissions, <queries>, composants de
   <application> fusionnés par nom, ${applicationId} remplacé, attributs tools: retirés) ; minSdk vérifié.

Les licences de chaque artefact (lues dans les POM, parent compris) sont écrites dans LICENCES_TIERCES.txt.

Contre-épreuves (tests/test_android_maven.py), par JENGA_MUTATION :
  maven-sans-somme      : la somme SHA-1 n'est plus comparée (un artefact abîmé passe) ;
  maven-version-basse   : la plus BASSE version gagne ;
  maven-sans-fusion     : les manifestes des bibliothèques ne sont pas fusionnés ;
  maven-sans-transitif  : les dépendances des dépendances sont ignorées.
"""

import hashlib
import http.client
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

DEPOTS_PAR_DEFAUT = [
    "https://dl.google.com/dl/android/maven2",
    "https://repo1.maven.org/maven2",
]

NS_ANDROID = "http://schemas.android.com/apk/res/android"
NS_TOOLS = "http://schemas.android.com/tools"
_A = "{" + NS_ANDROID + "}"
_T = "{" + NS_TOOLS + "}"


class ErreurMaven(Exception):
    """Une résolution, un téléchargement ou une fusion impossible : le message dit quoi et où."""


def _Mutation(nom: str) -> bool:
    return os.environ.get("JENGA_MUTATION", "") == nom


def DossierCache() -> Path:
    """Le cache des artefacts, hors de tout dépôt git."""
    env = os.environ.get("JENGA_MAVEN_CACHE", "").strip()
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "Jenga" / "maven"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "jenga" / "maven"


# ---------------------------------------------------------------------------------------------------------------------
# Coordonnées et versions
# ---------------------------------------------------------------------------------------------------------------------

@dataclass
class Coordonnee:
    groupe: str
    artefact: str
    version: str = ""
    type: str = ""  # « aar », « jar », « pom » ; vide : selon le POM

    @property
    def ga(self) -> str:
        return f"{self.groupe}:{self.artefact}"

    def __str__(self) -> str:
        return f"{self.groupe}:{self.artefact}:{self.version}"


def LireCoordonnee(texte: str) -> Coordonnee:
    """« groupe:artefact:version » ou « groupe:artefact:version@aar »."""
    t = (texte or "").strip()
    typ = ""
    if "@" in t:
        t, typ = t.split("@", 1)
    parts = t.split(":")
    if len(parts) != 3 or not all(p.strip() for p in parts):
        raise ErreurMaven(f"coordonnée Maven invalide : « {texte} » (attendu groupe:artefact:version)")
    return Coordonnee(parts[0].strip(), parts[1].strip(), parts[2].strip(), typ.strip())


_RANG_QUALIFICATIF = {"alpha": 1, "a": 1, "beta": 2, "b": 2, "milestone": 3, "m": 3, "rc": 4, "cr": 4,
                      "snapshot": 5, "ga": 7, "final": 7, "release": 7, "sp": 8}


def _ElementsVersion(v: str) -> List[Tuple[int, int]]:
    """Un élément : (3, n) un nombre, (1, rang) un qualificatif ; l'absence vaudra (2, 0) : entre les deux."""
    out = []
    for it in re.findall(r"\d+|[A-Za-z]+", (v or "").lower()):
        if it.isdigit():
            out.append((3, int(it)))
        else:
            r = _RANG_QUALIFICATIF.get(it, 0)
            out.append((2, 0) if r == 7 else (1, r))
    return out


def ComparerVersions(a: str, b: str) -> int:
    """-1, 0, 1 : l'ordre des versions de Maven, simplifié (1.0 = 1.0.0 ; 1.0.0-beta05 < 1.0.0 < 1.0.1)."""
    ea, eb = _ElementsVersion(a), _ElementsVersion(b)
    n = max(len(ea), len(eb))
    for i in range(n):
        x = ea[i] if i < len(ea) else (2, 0)
        y = eb[i] if i < len(eb) else (2, 0)
        if x == (3, 0) and y == (2, 0) or x == (2, 0) and y == (3, 0):
            continue  # 1.0 = 1.0.0
        if x != y:
            return -1 if x < y else 1
    return 0


def VersionDemandee(spec: str) -> str:
    """« [25.5.0] » -> « 25.5.0 » ; « [1.0,2.0) » -> la borne basse ; « 1.2 » -> « 1.2 »."""
    s = (spec or "").strip()
    if s[:1] in "[(" and s[-1:] in "])":
        bornes = [b.strip() for b in s[1:-1].split(",")]
        return bornes[0] or (bornes[-1] if len(bornes) > 1 else "")
    return s


def _Plus(a: str, b: str) -> str:
    """La version qui gagne entre deux demandes."""
    if not a:
        return b
    if not b:
        return a
    c = ComparerVersions(a, b)
    if _Mutation("maven-version-basse"):
        return a if c <= 0 else b
    return a if c >= 0 else b


# ---------------------------------------------------------------------------------------------------------------------
# POM
# ---------------------------------------------------------------------------------------------------------------------

@dataclass
class Dependance:
    groupe: str
    artefact: str
    version: str
    portee: str
    type: str
    optionnelle: bool
    exclusions: Set[str]

    @property
    def ga(self) -> str:
        return f"{self.groupe}:{self.artefact}"


@dataclass
class Pom:
    groupe: str
    artefact: str
    version: str
    emballage: str = "jar"
    proprietes: Dict[str, str] = field(default_factory=dict)
    gestion: Dict[str, str] = field(default_factory=dict)
    imports: List[Tuple[str, str, str]] = field(default_factory=list)
    dependances: List[Dependance] = field(default_factory=list)
    licences: List[Tuple[str, str]] = field(default_factory=list)
    parent: Optional[Tuple[str, str, str]] = None


def _SansEspace(racine: ET.Element) -> ET.Element:
    for el in racine.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return racine


def _Texte(el: Optional[ET.Element], chemin: str) -> str:
    if el is None:
        return ""
    t = el.find(chemin)
    return (t.text or "").strip() if t is not None and t.text else ""


def LirePom(donnees: bytes) -> Pom:
    try:
        racine = _SansEspace(ET.fromstring(donnees))
    except ET.ParseError as e:
        raise ErreurMaven(f"POM illisible : {e}")
    parent = racine.find("parent")
    pg, pa, pv = _Texte(parent, "groupId"), _Texte(parent, "artifactId"), _Texte(parent, "version")
    pom = Pom(groupe=_Texte(racine, "groupId") or pg, artefact=_Texte(racine, "artifactId"),
              version=_Texte(racine, "version") or pv, emballage=_Texte(racine, "packaging") or "jar")
    if pa:
        pom.parent = (pg, pa, pv)
    props = racine.find("properties")
    if props is not None:
        for p in props:
            if isinstance(p.tag, str):
                pom.proprietes[p.tag] = (p.text or "").strip()
    for lic in racine.findall("licenses/license"):
        pom.licences.append((_Texte(lic, "name"), _Texte(lic, "url")))
    for d in racine.findall("dependencyManagement/dependencies/dependency"):
        g, a, v = _Texte(d, "groupId"), _Texte(d, "artifactId"), _Texte(d, "version")
        if _Texte(d, "scope") == "import" and _Texte(d, "type") == "pom":
            pom.imports.append((g, a, v))
        else:
            pom.gestion.setdefault(f"{g}:{a}", v)
    for d in racine.findall("dependencies/dependency"):
        excl = set()
        for x in d.findall("exclusions/exclusion"):
            excl.add(f"{_Texte(x, 'groupId')}:{_Texte(x, 'artifactId')}")
        pom.dependances.append(Dependance(
            groupe=_Texte(d, "groupId"), artefact=_Texte(d, "artifactId"), version=_Texte(d, "version"),
            portee=_Texte(d, "scope") or "compile", type=_Texte(d, "type"),
            optionnelle=_Texte(d, "optional").lower() == "true", exclusions=excl))
    return pom


def _Exclu(ga: str, exclusions: Set[str]) -> bool:
    g, a = ga.split(":", 1)
    return ga in exclusions or f"{g}:*" in exclusions or f"*:{a}" in exclusions or "*:*" in exclusions


# ---------------------------------------------------------------------------------------------------------------------
# Le résolveur
# ---------------------------------------------------------------------------------------------------------------------

@dataclass
class Artefact:
    coordonnee: Coordonnee
    emballage: str            # aar, jar, pom
    fichier: Optional[Path]   # None pour un POM seul
    licences: List[Tuple[str, str]]
    depot: str


class ResolveurMaven:
    """Résout, télécharge et vérifie. `depots` : URL de dépôts Maven (http, https ou file:)."""

    def __init__(self, depots: Optional[List[str]] = None, cache: Optional[Path] = None, journal=None):
        self.depots = [d.rstrip("/") for d in (depots or DEPOTS_PAR_DEFAUT)]
        self.cache = Path(cache) if cache else DossierCache()
        self.journal = journal or (lambda _m: None)
        self._poms: Dict[str, Pom] = {}
        self._depotDe: Dict[str, str] = {}
        self._depotDuGroupe: Dict[str, str] = {}
        self.telechargements = 0

    # --- fichiers ------------------------------------------------------------------------------------------------
    @staticmethod
    def _Relatif(g: str, a: str, v: str, ext: str) -> str:
        return f"{g.replace('.', '/')}/{a}/{v}/{a}-{v}.{ext}"

    def _Lire(self, url: str) -> Optional[bytes]:
        """Le contenu de `url` ; None : absent du dépôt (403, 404, 410). Trois essais sur une coupure passagère."""
        derniere = ""
        for essai in range(3):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Jenga"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code in (403, 404, 410):
                    return None
                derniere = f"HTTP {e.code}"
                if e.code < 500:
                    break
            except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
                derniere = str(e)
            time.sleep(1.0 + 2.0 * essai)
        raise ErreurMaven(f"{url} : réseau injoignable ({derniere})")

    @staticmethod
    def _Sha1(donnees: bytes) -> str:
        return hashlib.sha1(donnees).hexdigest()

    def _Verifier(self, nom: str, donnees: bytes, somme: str) -> None:
        if _Mutation("maven-sans-somme"):
            return
        attendu = (somme or "").strip().split()[0].lower() if (somme or "").strip() else ""
        if not re.fullmatch(r"[0-9a-f]{40}", attendu):
            raise ErreurMaven(f"{nom} : somme SHA-1 du dépôt absente ou illisible ; refusé")
        if self._Sha1(donnees) != attendu:
            raise ErreurMaven(f"{nom} : somme SHA-1 FAUSSE (attendu {attendu}, lu {self._Sha1(donnees)}) ; refusé")

    def Obtenir(self, relatif: str, depotPrefere: str = "") -> Optional[Tuple[Path, str]]:
        """Le fichier `relatif` (disposition Maven), vérifié, depuis le cache ou un dépôt. None : introuvable."""
        local = self.cache / relatif
        somme = local.with_name(local.name + ".sha1")
        if local.is_file() and somme.is_file():
            donnees = local.read_bytes()
            self._Verifier(f"{relatif} (cache)", donnees, somme.read_text(encoding="utf-8", errors="replace"))
            return local, depotPrefere or "cache"
        # Le dépôt où ce groupe a déjà été trouvé d'abord (évite un 404 par fichier sur l'autre dépôt).
        groupe = relatif.rsplit("/", 3)[0]
        premier = depotPrefere if depotPrefere in self.depots else self._depotDuGroupe.get(groupe, "")
        depots = ([premier] if premier else []) + [d for d in self.depots if d != premier]
        for depot in depots:
            donnees = self._Lire(f"{depot}/{relatif}")
            if donnees is None:
                continue
            s = self._Lire(f"{depot}/{relatif}.sha1")
            self._Verifier(f"{depot}/{relatif}", donnees, (s or b"").decode("ascii", errors="replace"))
            local.parent.mkdir(parents=True, exist_ok=True)
            tmp = local.with_name(local.name + ".partiel")
            tmp.write_bytes(donnees)
            os.replace(tmp, local)
            somme.write_text((s or b"").decode("ascii", errors="replace").strip() + "\n", encoding="utf-8")
            self.telechargements += 1
            self._depotDuGroupe[groupe] = depot
            self.journal(f"[maven] téléchargé {relatif} ({len(donnees)} octets) depuis {depot}")
            return local, depot
        return None

    # --- POM -----------------------------------------------------------------------------------------------------
    def _Pom(self, g: str, a: str, v: str) -> Pom:
        cle = f"{g}:{a}:{v}"
        if cle in self._poms:
            return self._poms[cle]
        trouve = self.Obtenir(self._Relatif(g, a, v, "pom"))
        if trouve is None:
            raise ErreurMaven(f"POM introuvable : {cle} (dépôts : {', '.join(self.depots)})")
        chemin, depot = trouve
        pom = LirePom(chemin.read_bytes())
        self._depotDe[cle] = depot
        # Le parent : propriétés, gestion des versions et licences héritées.
        if pom.parent:
            pg, pa, pv = pom.parent
            par = self._Pom(pg, pa, pv)
            for k, val in par.proprietes.items():
                pom.proprietes.setdefault(k, val)
            for k, val in par.gestion.items():
                pom.gestion.setdefault(k, val)
            pom.imports = par.imports + pom.imports
            if not pom.licences:
                pom.licences = list(par.licences)
        pom.proprietes.setdefault("project.version", pom.version)
        pom.proprietes.setdefault("project.groupId", pom.groupe)
        pom.proprietes.setdefault("pom.version", pom.version)
        # Les BOM importés (scope import) : leur gestion des versions.
        for (ig, ia, iv) in pom.imports:
            bom = self._Pom(self._Remplacer(ig, pom), self._Remplacer(ia, pom), self._Remplacer(iv, pom))
            for k, val in bom.gestion.items():
                pom.gestion.setdefault(k, val)
        self._poms[cle] = pom
        return pom

    @staticmethod
    def _Remplacer(texte: str, pom: Pom) -> str:
        def rempl(m):
            return pom.proprietes.get(m.group(1), m.group(0))
        prec = None
        t = texte or ""
        while prec != t:  # une propriété peut en citer une autre
            prec, t = t, re.sub(r"\$\{([^}]+)\}", rempl, t)
        return t

    # --- résolution ----------------------------------------------------------------------------------------------
    def Resoudre(self, demandes: List[str]) -> List[Artefact]:
        """Les artefacts de `demandes` et de leurs dépendances, dans l'ordre « dépendances d'abord »."""
        racines = [LireCoordonnee(d) for d in demandes]
        typeDemande: Dict[str, str] = {}
        choix: Dict[str, str] = {}
        for r in racines:
            choix[r.ga] = _Plus(choix.get(r.ga, ""), VersionDemandee(r.version))
            if r.type:
                typeDemande[r.ga] = r.type
        aretes: Dict[str, List[str]] = {}
        for _tour in range(30):
            nouveau: Dict[str, str] = {}
            for r in racines:
                nouveau[r.ga] = _Plus(nouveau.get(r.ga, ""), VersionDemandee(r.version))
            aretes = {}
            vus: Set[str] = set()
            file: List[Tuple[str, Set[str]]] = [(r.ga, set()) for r in racines]
            while file:
                ga, excl = file.pop(0)
                if ga in vus:
                    continue
                vus.add(ga)
                g, a = ga.split(":", 1)
                pom = self._Pom(g, a, choix[ga])
                aretes[ga] = []
                if _Mutation("maven-sans-transitif") and ga not in [r.ga for r in racines]:
                    continue
                for d in pom.dependances:
                    if d.optionnelle or d.portee not in ("compile", "runtime", ""):
                        continue
                    dg, da = self._Remplacer(d.groupe, pom), self._Remplacer(d.artefact, pom)
                    dga = f"{dg}:{da}"
                    if _Exclu(dga, excl):
                        continue
                    v =VersionDemandee(self._Remplacer(d.version or pom.gestion.get(dga, ""), pom))
                    if not v:
                        raise ErreurMaven(f"{pom.groupe}:{pom.artefact}:{pom.version} : version absente pour {dga}")
                    nouveau[dga] = _Plus(nouveau.get(dga, ""), v)
                    if d.type and dga not in typeDemande:
                        typeDemande[dga] = d.type
                    if dga not in choix:
                        choix[dga] = nouveau[dga]
                    aretes[ga].append(dga)
                    file.append((dga, excl | d.exclusions))
            if nouveau == choix:
                break
            choix = nouveau
        else:
            raise ErreurMaven("la résolution ne se stabilise pas (versions qui oscillent)")

        # Ordre : dépendances d'abord (parcours en profondeur, suffixe), stable.
        ordre: List[str] = []
        faits: Set[str] = set()

        def visiter(ga: str, pile: Set[str]):
            if ga in faits or ga in pile:
                return
            pile.add(ga)
            for e in aretes.get(ga, []):
                visiter(e, pile)
            pile.discard(ga)
            faits.add(ga)
            ordre.append(ga)

        for r in racines:
            visiter(r.ga, set())

        artefacts: List[Artefact] = []
        for ga in ordre:
            g, a = ga.split(":", 1)
            v = choix[ga]
            pom = self._Pom(g, a, v)
            # Un POM « pom » (la racine d'une bibliothèque Kotlin multiplateforme : kotlinx-coroutines-core) n'apporte
            # que ses dépendances (-jvm), même demandé « jar » : son jar ne porte que des métadonnées, pas une classe.
            emb = "pom" if (pom.emballage or "").lower() == "pom" else (typeDemande.get(ga) or pom.emballage or "jar").lower()
            if emb in ("bundle", "maven-plugin", ""):
                emb = "jar"
            coord = Coordonnee(g, a, v, emb)
            depot = self._depotDe.get(f"{g}:{a}:{v}", "")
            if emb == "pom":
                artefacts.append(Artefact(coord, "pom", None, pom.licences, depot))
                continue
            exts = [emb] + [e for e in ("aar", "jar") if e != emb]
            trouve = None
            for ext in exts:
                trouve = self.Obtenir(self._Relatif(g, a, v, ext), depot)
                if trouve is not None:
                    emb = ext
                    break
            if trouve is None:
                raise ErreurMaven(f"artefact introuvable : {g}:{a}:{v} ({'/'.join(exts)})")
            artefacts.append(Artefact(Coordonnee(g, a, v, emb), emb, trouve[0], pom.licences, trouve[1]))
        return artefacts


def EcrireLicences(artefacts: List[Artefact], chemin: Path) -> None:
    """LICENCES_TIERCES.txt : chaque artefact, sa version, sa licence (lue dans son POM) et son dépôt."""
    lignes = ["# Bibliothèques tierces embarquées (résolues par Jenga depuis Maven ; licences lues dans les POM)", ""]
    for art in artefacts:
        lic = "; ".join(f"{n} <{u}>" if u else n for (n, u) in art.licences) or "licence non déclarée dans le POM"
        lignes.append(f"{art.coordonnee} ({art.emballage}) : {lic}")
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text("\n".join(lignes) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------------------------------------------------
# Les AAR
# ---------------------------------------------------------------------------------------------------------------------

@dataclass
class BibliothequeAndroid:
    nom: str
    jars: List[Path] = field(default_factory=list)
    res: Optional[Path] = None
    manifeste: Optional[Path] = None
    paquet: str = ""
    assets: Optional[Path] = None
    jni: Optional[Path] = None
    aDesRessources: bool = False


def _PaquetDuManifeste(chemin: Path) -> str:
    try:
        return ET.parse(chemin).getroot().get("package", "") or ""
    except (ET.ParseError, OSError):
        return ""


def ExtraireAar(art: Artefact, racine: Path) -> BibliothequeAndroid:
    """Ouvre l'AAR dans racine/<groupe>/<artefact>/<version> (une fois : une marque garde la somme de l'AAR)."""
    c = art.coordonnee
    dest = racine / c.groupe / c.artefact / c.version
    somme = hashlib.sha1(art.fichier.read_bytes()).hexdigest()
    marque = dest / ".jenga_extrait"
    if not (marque.is_file() and marque.read_text(encoding="utf-8").strip() == somme):
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(art.fichier) as z:
            for info in z.infolist():
                nom = info.filename.replace("\\", "/")
                if nom.startswith("/") or ".." in nom.split("/") or ":" in nom:
                    raise ErreurMaven(f"{c} : entrée d'AAR dangereuse refusée : {nom}")
            z.extractall(dest)
        marque.write_text(somme + "\n", encoding="utf-8")
    lib = BibliothequeAndroid(nom=str(c))
    if (dest / "classes.jar").is_file():
        lib.jars.append(dest / "classes.jar")
    if (dest / "libs").is_dir():
        lib.jars += sorted(p for p in (dest / "libs").glob("*.jar") if p.is_file())
    if (dest / "res").is_dir() and any(p.is_file() for p in (dest / "res").rglob("*")):
        lib.res = dest / "res"
    if (dest / "AndroidManifest.xml").is_file():
        lib.manifeste = dest / "AndroidManifest.xml"
        lib.paquet = _PaquetDuManifeste(lib.manifeste)
    if (dest / "assets").is_dir():
        lib.assets = dest / "assets"
    if (dest / "jni").is_dir():
        lib.jni = dest / "jni"
    rtxt = dest / "R.txt"
    lib.aDesRessources = (rtxt.is_file() and rtxt.stat().st_size > 0) or lib.res is not None
    return lib


@dataclass
class EnsembleMaven:
    """Ce qu'un projet reçoit de ses dépendances Maven."""
    artefacts: List[Artefact] = field(default_factory=list)
    bibliotheques: List[BibliothequeAndroid] = field(default_factory=list)
    jars: List[Path] = field(default_factory=list)

    @property
    def paquetsR(self) -> List[str]:
        """Les paquets dont il faut générer la classe R (les bibliothèques à ressources)."""
        vus, out = set(), []
        for b in self.bibliotheques:
            if b.paquet and b.aDesRessources and b.paquet not in vus:
                vus.add(b.paquet)
                out.append(b.paquet)
        return out


def Preparer(demandes: List[str], depots: Optional[List[str]] = None, cache: Optional[Path] = None,
             journal=None) -> EnsembleMaven:
    res = ResolveurMaven(depots, cache, journal)
    ens = EnsembleMaven(artefacts=res.Resoudre(demandes))
    extraits = res.cache / "_extraits"
    for art in ens.artefacts:
        if art.emballage == "aar":
            lib = ExtraireAar(art, extraits)
            ens.bibliotheques.append(lib)
            ens.jars += lib.jars
        elif art.emballage == "jar" and art.fichier is not None:
            ens.jars.append(art.fichier)
    return ens


# ---------------------------------------------------------------------------------------------------------------------
# Les ressources Java des jars (ce que Gradle met à la racine de l'APK : META-INF/services, *.properties...)
# ---------------------------------------------------------------------------------------------------------------------

_EXCLUS_RESSOURCES = re.compile(r"(^META-INF/MANIFEST\.MF$)|(^META-INF/[^/]+\.(SF|RSA|DSA|EC)$)|(module-info\.class$)"
                                r"|(\.class$)|(/$)", re.IGNORECASE)


def RessourcesJava(jars: List[Path]) -> List[Tuple[str, Path]]:
    """(nom dans l'APK, jar d'où il vient) : la première occurrence gagne."""
    vus, out = set(), []
    for jar in jars:
        try:
            with zipfile.ZipFile(jar) as z:
                for nom in z.namelist():
                    if _EXCLUS_RESSOURCES.search(nom) or nom in vus:
                        continue
                    vus.add(nom)
                    out.append((nom, jar))
        except zipfile.BadZipFile:
            raise ErreurMaven(f"jar illisible : {jar}")
    return out


# ---------------------------------------------------------------------------------------------------------------------
# La fusion des manifestes
# ---------------------------------------------------------------------------------------------------------------------

_COMPOSANTS = ("activity", "activity-alias", "service", "receiver", "provider", "meta-data", "uses-library",
               "property", "uses-native-library")


def _RetirerTools(el: ET.Element) -> Optional[ET.Element]:
    """Copie de `el` sans attributs tools: ; None si tools:node="remove" (et ses enfants retirés pareil)."""
    if el.get(_T + "node") in ("remove", "removeAll"):
        return None
    copie = ET.Element(el.tag, {k: v for k, v in el.attrib.items() if not k.startswith(_T)})
    copie.text, copie.tail = el.text, el.tail
    for enfant in el:
        c = _RetirerTools(enfant)
        if c is not None:
            copie.append(c)
    return copie


def _Cle(el: ET.Element) -> str:
    return el.get(_A + "name", "") or ET.tostring(el, encoding="unicode")


def _Signature(el: ET.Element) -> str:
    return ET.tostring(el, encoding="unicode").strip()


def FusionnerManifestes(manifesteApp: Path, manifestesLibs: List[Tuple[str, Path]], idApplication: str,
                        sortie: Path) -> Dict[str, int]:
    """Écrit dans `sortie` le manifeste de l'application enrichi de ceux des bibliothèques.
    Rend des compteurs (permissions, composants, requetes) pour le journal et les bancs."""
    ET.register_namespace("android", NS_ANDROID)
    ET.register_namespace("tools", NS_TOOLS)
    arbre = ET.parse(manifesteApp)
    racine = arbre.getroot()
    app = racine.find("application")
    if app is None:
        app = ET.SubElement(racine, "application")
    usesSdk = racine.find("uses-sdk")
    minApp = int(usesSdk.get(_A + "minSdkVersion", "1")) if usesSdk is not None else 1
    stats = {"permissions": 0, "composants": 0, "requetes": 0, "bibliotheques": 0}
    if _Mutation("maven-sans-fusion"):
        arbre.write(sortie, encoding="utf-8", xml_declaration=True)
        return stats

    def existant(parent: ET.Element, tag: str, cle: str) -> Optional[ET.Element]:
        for e in parent.findall(tag):
            if _Cle(e) == cle:
                return e
        return None

    def ajouterAvant(parent: ET.Element, el: ET.Element, avant: Optional[ET.Element]):
        if avant is not None and avant in list(parent):
            parent.insert(list(parent).index(avant), el)
        else:
            parent.append(el)

    for nom, chemin in manifestesLibs:
        texte = chemin.read_text(encoding="utf-8").replace("${applicationId}", idApplication)
        try:
            lib = _RetirerTools(ET.fromstring(texte))
        except ET.ParseError as e:
            raise ErreurMaven(f"{nom} : manifeste illisible ({e})")
        if lib is None:
            continue
        stats["bibliotheques"] += 1
        sdk = lib.find("uses-sdk")
        if sdk is not None:
            minLib = int(sdk.get(_A + "minSdkVersion", "1") or "1")
            if minLib > minApp:
                raise ErreurMaven(f"{nom} demande minSdk {minLib} ; l'application a minSdk {minApp} "
                                  f"(relever androidminsdk)")
        for el in lib:
            if el.tag in ("uses-permission", "uses-permission-sdk-23", "permission", "permission-group",
                          "uses-feature"):
                if existant(racine, el.tag, _Cle(el)) is None:
                    ajouterAvant(racine, el, app)
                    stats["permissions"] += 1
            elif el.tag == "queries":
                q = racine.find("queries")
                if q is None:
                    q = ET.Element("queries")
                    ajouterAvant(racine, q, app)
                deja = {_Signature(x) for x in q}
                for x in el:
                    if _Signature(x) not in deja:
                        q.append(x)
                        deja.add(_Signature(x))
                        stats["requetes"] += 1
            elif el.tag == "application":
                for k, v in el.attrib.items():
                    if k not in app.attrib:
                        app.set(k, v)
                for comp in el:
                    if comp.tag not in _COMPOSANTS:
                        continue
                    autre = existant(app, comp.tag, _Cle(comp))
                    if autre is None:
                        app.append(comp)
                        stats["composants"] += 1
                        continue
                    for k, v in comp.attrib.items():
                        if k not in autre.attrib:
                            autre.set(k, v)
                    deja = {_Signature(x) for x in autre}
                    nomsMeta = {x.get(_A + "name") for x in autre if x.tag == "meta-data"}
                    for x in comp:
                        if x.tag == "meta-data" and x.get(_A + "name") in nomsMeta:
                            continue
                        if _Signature(x) not in deja:
                            autre.append(x)
                            deja.add(_Signature(x))
    arbre.write(sortie, encoding="utf-8", xml_declaration=True)
    return stats

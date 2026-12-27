# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
# -*- coding: utf-8 -*-
"""
jenga docs api : la référence d'API lue par clang (échafaudage de lecture), écrite dans un contrat pauvre et
stable, api.json, puis rendue en Markdown (la « jumelle » lisible par NKCode et par les agents).

Pourquoi clang : l'analyseur à expressions régulières de Docs.py ne voyait que 11 éléments de NkVector.h (1 classe,
10 alias), aucune méthode et pas l'espace de noms (mesuré le 25/11/2026). clang lit le C++ comme le compilateur :
espaces de noms réels, membres, surcharges, paramètres et valeurs par défaut. Il n'est qu'un outil externe (licence
Apache 2.0 avec exceptions LLVM), rien n'est embarqué ; un autre extracteur peut le remplacer sans toucher au reste,
puisque tout passe par api.json.

Les commentaires sont relus dans la source (le bloc /** ... */ ou /// collé à la déclaration), pas pris dans
l'arbre de clang : la même lecture sert aux macros, que l'arbre de clang ne contient pas.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SCHEMA = "nkentseu-api/1"

# ---------------------------------------------------------------------------------------------------------------
# Trouver clang
# ---------------------------------------------------------------------------------------------------------------

_CLANG_CANDIDATS = [
    "C:/msys64/ucrt64/bin/clang++.exe",
    "C:/msys64/clang64/bin/clang++.exe",
    "C:/Program Files/LLVM/bin/clang++.exe",
]


def TrouverClang(explicite: Optional[str] = None) -> Optional[str]:
    """Rend le chemin de clang++ : l'option, puis JENGA_DOCS_CLANG, puis le PATH, puis les emplacements connus."""
    for c in (explicite, os.environ.get("JENGA_DOCS_CLANG")):
        if c and Path(c).exists():
            return str(Path(c))
    w = shutil.which("clang++")
    if w:
        return w
    for c in _CLANG_CANDIDATS:
        if Path(c).exists():
            return c
    return None


def VersionClang(clang: str) -> str:
    try:
        r = subprocess.run([clang, "--version"], capture_output=True, text=True, timeout=30,
                           env=_EnvClang(clang))
        premiere = (r.stdout or "").splitlines()[0] if r.stdout else ""
        m = re.search(r"clang version ([0-9.]+)", premiere)
        return f"clang {m.group(1)}" if m else premiere.strip()
    except Exception:
        return "clang"


def _EnvClang(clang: str) -> Dict[str, str]:
    """clang de msys2 a besoin de ses DLL : son dossier passe en tête du PATH, pour ce processus seulement."""
    env = dict(os.environ)
    env["PATH"] = str(Path(clang).parent) + os.pathsep + env.get("PATH", "")
    return env


# ---------------------------------------------------------------------------------------------------------------
# Lire les commentaires de documentation
# ---------------------------------------------------------------------------------------------------------------

_BALISES_SECTION = {
    "brief", "param", "tparam", "return", "returns", "retval", "note", "warning", "see", "sa", "deprecated",
    "since", "ingroup", "defgroup", "def", "var", "throws", "throw", "exception", "pre", "post", "example",
    "value", "struct", "class", "enum", "typedef", "fn", "file", "details", "remark", "remarks", "attention",
    "complexity", "threadsafe", "author", "date", "version", "todo", "bug", "invariant", "addtogroup", "name",
    "internal", "private", "copydoc", "overload", "code", "endcode", "verbatim", "endverbatim", "namespace",
    "brief_", "par", "li", "result", "{", "}",
}


def NettoyerBloc(brut: str) -> List[str]:
    """Retire les marques de commentaire (/**, */, *, ///, //!) et rend les lignes du texte."""
    lignes = brut.replace("\r\n", "\n").split("\n")
    sortie: List[str] = []
    for i, l in enumerate(lignes):
        s = l.strip()
        if s.startswith("///") or s.startswith("//!"):
            s = s[3:]
            if s.startswith("<"):
                s = s[1:]
            sortie.append(s[1:] if s.startswith(" ") else s)
            continue
        if i == 0:
            s = re.sub(r"^/\*[*!]<?", "", s)
        if s.endswith("*/"):
            s = s[:-2].rstrip()
        if s.startswith("*") and not s.startswith("*/"):
            s = s[1:]
            if s.startswith(" "):
                s = s[1:]
        sortie.append(s.rstrip())
    while sortie and not sortie[0].strip():
        sortie.pop(0)
    while sortie and not sortie[-1].strip():
        sortie.pop()
    return sortie


def AnalyserDoc(brut: str) -> Dict[str, Any]:
    """Découpe un bloc Doxygen en champs : brief, details, params, tparams, retour, notes, avertissements,
    voir, groupe, depuis, deprecie, exemples (blocs @code), valeurs (@value), def / var (nom annoncé)."""
    doc: Dict[str, Any] = {
        "brief": "", "details": [], "params": {}, "tparams": {}, "retour": "", "notes": [], "avertissements": [],
        "voir": [], "groupe": "", "depuis": "", "deprecie": None, "exemples": [], "valeurs": [], "exceptions": [],
        "pre": [], "post": [], "annonce": "",
    }
    lignes = NettoyerBloc(brut)
    courant: Optional[Tuple[str, Optional[str]]] = None   # (balise, nom)
    tampon: List[str] = []
    dans_code = False
    code: List[str] = []
    paragraphe_libre: List[str] = []

    def vider() -> None:
        nonlocal courant, tampon
        texte = " ".join(t.strip() for t in tampon if t.strip()).strip()
        if courant is None:
            if texte:
                paragraphe_libre.append(texte)
        else:
            b, nom = courant
            if b == "brief":
                doc["brief"] = (doc["brief"] + " " + texte).strip()
            elif b == "param" and nom:
                doc["params"][nom] = texte
            elif b == "tparam" and nom:
                doc["tparams"][nom] = texte
            elif b in ("return", "returns", "result"):
                doc["retour"] = (doc["retour"] + " " + texte).strip()
            elif b == "retval":
                doc["retour"] = (doc["retour"] + " " + ((nom or "") + " : " + texte)).strip()
            elif b in ("note", "remark", "remarks", "par"):
                if texte:
                    doc["notes"].append(texte)
            elif b in ("warning", "attention", "bug"):
                if texte:
                    doc["avertissements"].append(texte)
            elif b in ("see", "sa"):
                for x in re.split(r"[,\s]+", texte):
                    if x:
                        doc["voir"].append(x)
            elif b == "ingroup":
                doc["groupe"] = texte.split()[0] if texte else ""
            elif b == "since":
                doc["depuis"] = texte
            elif b == "deprecated":
                doc["deprecie"] = texte or ""
            elif b in ("throws", "throw", "exception"):
                doc["exceptions"].append(((nom or "") + " " + texte).strip())
            elif b == "pre":
                doc["pre"].append(texte)
            elif b == "post":
                doc["post"].append(texte)
            elif b == "value":
                if texte:
                    doc["valeurs"].append(texte)
            elif b in ("def", "var", "fn", "struct", "class", "enum", "typedef", "namespace"):
                if nom:
                    doc["annonce"] = nom
                if texte:
                    paragraphe_libre.append(texte)
            elif b == "details":
                if texte:
                    paragraphe_libre.append(texte)
            # les autres balises (author, date, todo...) ne sont pas publiques : on les ignore
        tampon = []

    for l in lignes:
        s = l.strip()
        if dans_code:
            if re.match(r"^[@\\]endcode\b", s):
                doc["exemples"].append("\n".join(code).rstrip())
                code = []
                dans_code = False
            else:
                code.append(l)
            continue
        m = re.match(r"^[@\\]([A-Za-z_]+)(\[[a-z,]+\])?\s*(.*)$", s)
        if m and m.group(1).lower() in _BALISES_SECTION:
            balise = m.group(1).lower()
            reste = m.group(3)
            if balise == "code":
                vider()
                courant = None
                dans_code = True
                code = []
                continue
            if balise == "example":
                vider()
                courant = None
                continue
            vider()
            nom = None
            if balise in ("param", "tparam", "retval", "def", "var", "fn", "struct", "class", "enum", "typedef",
                          "throws", "throw", "exception", "namespace"):
                mm = re.match(r"^(\S+)\s*(.*)$", reste)
                if mm:
                    nom, reste = mm.group(1), mm.group(2)
                    if balise == "def":
                        nom = re.sub(r"\(.*$", "", nom)
            courant = (balise, nom)
            tampon = [reste]
            continue
        if not s:
            # une ligne vide ferme la balise en cours (le texte qui suit est de la description)
            vider()
            courant = None
            continue
        tampon.append(s)
    if dans_code and code:
        doc["exemples"].append("\n".join(code).rstrip())
    vider()

    if not doc["brief"] and paragraphe_libre:
        doc["brief"] = paragraphe_libre.pop(0)
    doc["details"] = paragraphe_libre
    return doc


def CommentaireAvant(texte: str, debut: int) -> Optional[Tuple[str, int]]:
    """Le bloc de documentation collé avant l'octet `debut` (/** */, /*! */ ou une suite de /// ou //!).
    Rend (bloc brut, ligne de début) ou None. Une ligne vide entre les deux : pas de lien (règle de Doxygen)."""
    # une macro vide en tête de ligne (NKENTSEU_PLATFORM_API, NKENTSEU_NODISCARD...) ou un attribut [[...]] n'entre
    # pas dans l'étendue que clang donne à la déclaration : le commentaire est au-dessus de CETTE ligne
    deb_ligne = texte.rfind("\n", 0, debut) + 1
    prefixe = texte[deb_ligne:debut]
    if prefixe.strip() and re.fullmatch(r"\s*(?:(?:[A-Z_][A-Z0-9_]*(?:\([^()]*\))?|\[\[[^\]]*\]\])\s*)+", prefixe):
        debut = deb_ligne + (len(prefixe) - len(prefixe.lstrip()))
    i = debut
    # remonter les espaces de la même ligne et au plus un saut de ligne
    j = i - 1
    while j >= 0 and texte[j] in " \t":
        j -= 1
    if j >= 0 and texte[j] == "\n":
        j -= 1
        if j >= 0 and texte[j] == "\r":
            j -= 1
        while j >= 0 and texte[j] in " \t":
            j -= 1
    if j < 1:
        return None
    if texte[j] == "/" and texte[j - 1] == "*":
        ouv = texte.rfind("/*", 0, j - 1)
        if ouv < 0:
            return None
        if not (texte.startswith("/**", ouv) or texte.startswith("/*!", ouv)) or texte.startswith("/**/", ouv):
            return None
        return texte[ouv:j + 1], texte.count("\n", 0, ouv) + 1
    # lignes /// ou //! consécutives
    fin_ligne = j + 1
    blocs: List[str] = []
    pos = fin_ligne
    while True:
        deb_ligne = texte.rfind("\n", 0, pos) + 1
        ligne = texte[deb_ligne:pos].strip()
        if ligne.startswith("///") or ligne.startswith("//!"):
            blocs.insert(0, ligne)
            if deb_ligne == 0:
                break
            pos = deb_ligne - 1
            if pos > 0 and texte[pos - 1] == "\r":
                pos -= 1
        else:
            break
    if blocs:
        return "\n".join(blocs), texte.count("\n", 0, pos) + 1
    return None


# ---------------------------------------------------------------------------------------------------------------
# Parcourir l'arbre JSON de clang
# ---------------------------------------------------------------------------------------------------------------

_NATURES = {
    "CXXRecordDecl": None,                  # classe, struct ou union selon tagUsed
    "FunctionDecl": "fonction",
    "CXXMethodDecl": "methode",
    "CXXConstructorDecl": "constructeur",
    "CXXDestructorDecl": "destructeur",
    "CXXConversionDecl": "conversion",
    "EnumDecl": "enum",
    "TypedefDecl": "alias",
    "TypeAliasDecl": "alias",
    "VarDecl": "variable",
    "FieldDecl": "champ",
}

_FONCTIONS = {"fonction", "methode", "constructeur", "destructeur", "conversion"}


class _Lecteur:
    """Parcourt le JSON dans l'ordre où clang l'a écrit, pour retrouver le fichier et la ligne de chaque nœud
    (clang n'écrit « file » et « line » que quand ils changent)."""

    def __init__(self, fichiers_retenus: Dict[str, str], sources: Dict[str, str]):
        self.retenus = fichiers_retenus      # chemin normalisé -> chemin relatif publié
        self.sources = sources               # chemin normalisé -> texte
        self.fichier = ""
        self.ligne = 0
        self.symboles: List[Dict[str, Any]] = []
        self._cles: set = set()

    # --- positions -------------------------------------------------------------------------------------------
    def _loc(self, loc: Any) -> Tuple[str, int, int]:
        """Met à jour l'état avec une position, rend (fichier, ligne, octet) de cette position."""
        if not isinstance(loc, dict):
            return self.fichier, self.ligne, -1
        if "spellingLoc" in loc or "expansionLoc" in loc:
            f, l, o = self.fichier, self.ligne, -1
            for k in ("spellingLoc", "expansionLoc"):
                if k in loc:
                    r = self._loc(loc[k])
                    if k == "expansionLoc":
                        f, l, o = r
            return f, l, o
        if "file" in loc:
            self.fichier = _Norm(loc["file"])
        if "line" in loc:
            self.ligne = loc["line"]
        return self.fichier, self.ligne, loc.get("offset", -1)

    def _positions(self, n: Dict[str, Any]) -> Tuple[Tuple[str, int, int], Tuple[str, int, int],
                                                         Tuple[str, int, int]]:
        p = self._loc(n.get("loc"))
        rg = n.get("range") or {}
        b = self._loc(rg.get("begin"))
        e = self._loc(rg.get("end"))
        return p, b, e

    def _consommer(self, n: Any) -> None:
        """Parcourt un sous-arbre qu'on ne garde pas, seulement pour tenir le fichier et la ligne à jour."""
        if isinstance(n, dict):
            for k, v in n.items():
                if k in ("loc", "begin", "end", "spellingLoc", "expansionLoc"):
                    self._loc(v)
                elif k == "range" and isinstance(v, dict):
                    self._loc(v.get("begin"))
                    self._loc(v.get("end"))
                elif isinstance(v, (dict, list)):
                    self._consommer(v)
        elif isinstance(n, list):
            for v in n:
                self._consommer(v)

    # --- parcours --------------------------------------------------------------------------------------------
    def Lire(self, racine: Dict[str, Any]) -> None:
        for n in racine.get("inner", []) or []:
            self._noeud(n, espace=[], parent=None, acces="public", modele=None)

    def _noeud(self, n: Dict[str, Any], espace: List[str], parent: Optional[Dict[str, Any]], acces: str,
               modele: Optional[Tuple[Dict[str, Any], Tuple[str, int, int]]]) -> None:
        kind = n.get("kind", "")
        p, b, e = self._positions(n)
        fichier = p[0] or b[0]
        retenu = fichier in self.retenus
        implicite = bool(n.get("isImplicit"))

        if kind == "NamespaceDecl":
            nom = n.get("name", "")
            sous = espace + [nom] if nom else espace
            self._enfants(n, sous, None, "public")
            return
        if kind == "LinkageSpecDecl":
            self._enfants(n, espace, parent, acces)
            return
        if kind in ("ClassTemplateDecl", "FunctionTemplateDecl", "TypeAliasTemplateDecl", "VarTemplateDecl"):
            # le modèle porte le début (« template<...> ») ; la déclaration intérieure porte le reste
            for c in n.get("inner", []) or []:
                ck = c.get("kind", "")
                if ck in ("CXXRecordDecl", "FunctionDecl", "CXXMethodDecl", "CXXConstructorDecl",
                          "CXXDestructorDecl", "CXXConversionDecl", "TypeAliasDecl", "VarDecl"):
                    self._noeud(c, espace, parent, acces, modele=(n, b))
                else:
                    self._consommer(c)
            return
        if kind == "AccessSpecDecl":
            return
        if kind in ("ClassTemplateSpecializationDecl", "ClassTemplatePartialSpecializationDecl"):
            self._consommer(n.get("inner"))
            return

        nature = _NATURES.get(kind)
        if kind == "CXXRecordDecl":
            tag = n.get("tagUsed", "class")
            nature = {"class": "classe", "struct": "struct", "union": "union"}.get(tag, "classe")
        if nature is None or implicite or not retenu or acces != "public":
            # descendre quand même dans les classes publiques des fichiers retenus (elles portent des membres)
            self._consommer(n.get("inner"))
            return
        if kind in ("CXXMethodDecl", "CXXConstructorDecl", "CXXDestructorDecl", "CXXConversionDecl") and parent is None:
            # définition hors de la classe (« template <class T> void NkEnvVector<T>::PushBack(...) {...} ») : le
            # membre est déjà déclaré, et documenté, dans sa classe ; le compter deux fois fausserait la jauge
            self._consommer(n.get("inner"))
            return
        if kind in ("FunctionDecl", "VarDecl") and n.get("previousDecl"):
            # redéclaration (ou définition) d'un nom déjà vu : la première déclaration porte la documentation
            self._consommer(n.get("inner"))
            return
        if kind == "CXXRecordDecl" and not n.get("completeDefinition"):
            self._consommer(n.get("inner"))
            return
        nom = n.get("name", "")
        if nature in ("constructeur", "destructeur"):
            nom = re.sub(r"<.*>$", "", nom)   # clang nomme « NkVector<T, Allocator> » le constructeur d'un modèle
        if not nom and kind not in ("CXXRecordDecl", "EnumDecl"):
            self._consommer(n.get("inner"))
            return

        src = self.sources.get(fichier, "")
        deb_octet = modele[1][2] if modele else b[2]
        ligne_decl = modele[1][1] if modele else (b[1] or p[1])
        sym: Dict[str, Any] = {
            "nom": nom,
            "nature": nature,
            "espace": "::".join(espace),
            "parent": parent["id"] if parent else None,
            "fichier": self.retenus[fichier],
            "ligne": ligne_decl,
            "acces": acces,
        }
        if parent:
            qual = parent["qualifie"] + "::" + nom
        else:
            qual = "::".join(espace + [nom]) if nom else "::".join(espace)
        sym["qualifie"] = qual
        sym["qualifie_court"] = nom

        # signature : le texte source du début de la déclaration jusqu'au corps ou au point-virgule
        if src and deb_octet >= 0:
            sym["signature"] = _Signature(src, deb_octet, kind)
            com = CommentaireAvant(src, deb_octet)
            sym["doc"] = AnalyserDoc(com[0]) if com else None
        else:
            sym["signature"] = nom
            sym["doc"] = None
        if modele:
            sym["modele"] = True
        props = []
        for k, lib in (("storageClass", None), ("virtual", "virtual"), ("pure", "pure"), ("constexpr", "constexpr"),
                       ("explicitlyDeleted", "delete"), ("explicitlyDefaulted", "default"), ("inline", "inline"),
                       ("isConstexpr", "constexpr")):
            v = n.get(k)
            if v:
                props.append(v if lib is None else lib)
        if props:
            sym["proprietes"] = sorted(set(str(x) for x in props))
        if any(c.get("kind") == "DeprecatedAttr" for c in n.get("inner", []) or []):
            sym["deprecie_attr"] = True

        if nature in _FONCTIONS:
            t = (n.get("type") or {}).get("qualType", "")
            sym["type"] = t
            sym["retour_type"] = _TypeRetour(t) if nature not in ("constructeur", "destructeur") else ""
            params = []
            for c in n.get("inner", []) or []:
                if c.get("kind") == "ParmVarDecl":
                    cp, cb, ce = self._positions(c)
                    pt = (c.get("type") or {}).get("qualType", "")
                    pd = None
                    if c.get("init") and src and cb[2] >= 0 and ce[2] >= 0:
                        txt = src[cb[2]:ce[2] + _LongJeton(src, ce[2])]
                        mm = _EgalHautNiveau(txt)
                        if mm is not None:
                            pd = txt[mm + 1:].strip()
                    self._consommer(c.get("inner"))
                    params.append({"nom": c.get("name", ""), "type": pt, "defaut": pd})
                else:
                    self._consommer(c)
            sym["parametres"] = params
        elif nature in ("classe", "struct", "union"):
            sym["id"] = qual
            # les classes de base, telles que clang les a résolues (la hiérarchie se tire de l'AST, jamais du texte)
            bases = [{"type": (b.get("type") or {}).get("qualType", ""), "acces": b.get("access", ""),
                      "virtuelle": bool(b.get("isVirtual"))} for b in (n.get("bases") or [])]
            if bases:
                sym["bases"] = bases
            self._ajouter(sym)
            defaut = "public" if nature in ("struct", "union") else "private"
            self._enfants(n, espace, sym, defaut, membres=True)
            return
        elif nature == "enum":
            sym["portee"] = bool(n.get("scopedEnumTag"))
            vals = []
            for c in n.get("inner", []) or []:
                if c.get("kind") == "EnumConstantDecl":
                    cp, cb, ce = self._positions(c)
                    vdoc = None
                    if src and cb[2] >= 0:
                        com = CommentaireAvant(src, cb[2])
                        vdoc = AnalyserDoc(com[0])["brief"] if com else None
                        if vdoc is None:
                            # commentaire de fin de ligne ///< ou //!<
                            fin = src.find("\n", cb[2])
                            lig = src[cb[2]:fin if fin >= 0 else len(src)]
                            mm = re.search(r"//[/!]<\s*(.*)$", lig)
                            vdoc = mm.group(1).strip() if mm else None
                    self._consommer(c.get("inner"))
                    vals.append({"nom": c.get("name", ""), "doc": vdoc})
                else:
                    self._consommer(c)
            sym["valeurs"] = vals
        elif nature in ("alias", "variable", "champ"):
            sym["type"] = (n.get("type") or {}).get("qualType", "")
            self._consommer(n.get("inner"))
        sym["id"] = qual + (("(" + ", ".join(p["type"] for p in sym.get("parametres", [])) + ")")
                            if nature in _FONCTIONS else "")
        self._ajouter(sym)

    def _enfants(self, n: Dict[str, Any], espace: List[str], parent: Optional[Dict[str, Any]], acces: str,
                 membres: bool = False) -> None:
        a = acces
        for c in n.get("inner", []) or []:
            if c.get("kind") == "AccessSpecDecl":
                self._positions(c)
                a = c.get("access", a)
                continue
            if membres and c.get("kind") == "CXXRecordDecl" and c.get("isImplicit"):
                self._consommer(c)   # le nom injecté de la classe
                continue
            if membres and c.get("kind") == "FullComment":
                self._consommer(c)
                continue
            self._noeud(c, espace, parent, a, modele=None)

    def _ajouter(self, sym: Dict[str, Any]) -> None:
        # une même déclaration vue par deux unités de traduction ne compte qu'une fois
        cle = (sym["fichier"], sym["ligne"], sym["nature"], sym["qualifie"], sym.get("signature", ""))
        if cle in self._cles:
            return
        # Contre-épreuve (tests/test_docs_api.py) : JENGA_MUTATION=docs-api-sans-methodes oublie les méthodes.
        if sym["nature"] == "methode" and os.environ.get("JENGA_MUTATION", "") == "docs-api-sans-methodes":
            return
        self._cles.add(cle)
        self.symboles.append(sym)


def _Norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p.replace("\\", "/")))


def _LongJeton(src: str, o: int) -> int:
    m = re.match(r"[A-Za-z_0-9]+|\S", src[o:o + 256])
    return len(m.group(0)) if m else 0


def _EgalHautNiveau(txt: str) -> Optional[int]:
    prof = 0
    for i, ch in enumerate(txt):
        if ch in "([{<":
            prof += 1
        elif ch in ")]}>":
            prof -= 1
        elif ch == "=" and prof <= 0:
            if i + 1 < len(txt) and txt[i + 1] == "=":
                continue
            if i > 0 and txt[i - 1] in "!<>=":
                continue
            return i
    return None


def _TypeRetour(qual: str) -> str:
    """« void (SizeType) const » -> « void » : tout ce qui précède la liste de paramètres de plus haut niveau."""
    prof = 0
    for i in range(len(qual) - 1, -1, -1):
        ch = qual[i]
        if ch == ")":
            prof += 1
        elif ch == "(":
            prof -= 1
            if prof == 0:
                return qual[:i].strip()
    return qual


_MACROS_DECORATIVES = re.compile(r"\b(NK[A-Z0-9_]*_(API|INLINE|FORCE_INLINE|EXPORT|IMPORT|FORCEINLINE)|"
                                 r"NKENTSEU_[A-Z0-9_]*API)\b\s*")


def _Signature(src: str, debut: int, kind: str) -> str:
    """Le texte de la déclaration, du début jusqu'au corps « { », à la liste d'initialisation « : » ou au « ; »."""
    i = debut
    prof = 0
    vu_paren = False
    n = len(src)
    fin = min(n, debut + 4000)
    while i < fin:
        ch = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = j if j >= 0 else fin
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = j + 2 if j >= 0 else fin
            continue
        if ch in "([":
            prof += 1
            if ch == "(":
                vu_paren = True
        elif ch in ")]":
            prof -= 1
        elif prof == 0:
            if ch == ";":
                break
            if ch == "{":
                break
            if ch == ":" and vu_paren and kind == "CXXConstructorDecl" and not src.startswith("::", i) \
                    and (i == 0 or src[i - 1] != ":"):
                break
        i += 1
    s = src[debut:i]
    s = re.sub(r"\s+", " ", s).strip()
    s = _MACROS_DECORATIVES.sub("", s).strip()
    return s


# ---------------------------------------------------------------------------------------------------------------
# Les macros (absentes de l'arbre de clang) : lues dans le texte
# ---------------------------------------------------------------------------------------------------------------

_GARDE = re.compile(r"(_H|_H_|_HPP|_HPP_|_INCLUDED|_INCLUDED_|_GUARD)$")


def LireMacros(texte: str, chemin_publie: str, prefixes: Tuple[str, ...]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Rend (macros documentées ou publiques, problèmes). Une macro est publique si son nom commence par un des
    préfixes et n'est pas une garde d'inclusion. Sa doc : un bloc @def NOM n'importe où dans le fichier, ou le bloc
    collé au #define."""
    definies: Dict[str, Dict[str, Any]] = {}
    # les #define écrits DANS un commentaire (un exemple d'usage) ne définissent rien : on les masque, en gardant
    # la place de chaque caractère (les positions restent celles du texte)
    code = re.sub(r"/\*.*?\*/|//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group(0)), texte, flags=re.S)
    for m in re.finditer(r"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_][A-Za-z0-9_]*)(\([^)]*\))?", code, re.M):
        nom = m.group(1)
        if not nom.startswith(prefixes) or _GARDE.search(nom):
            continue
        if nom in definies:
            continue
        ligne = texte.count("\n", 0, m.start()) + 1
        com = CommentaireAvant(texte, m.start() + (len(m.group(0)) - len(m.group(0).lstrip())))
        doc = AnalyserDoc(com[0]) if com else None
        if doc and doc.get("annonce") and doc["annonce"] != nom:
            doc = None   # le bloc collé parle d'une autre macro (son @def la nomme)
        if doc is None:
            # commentaire de fin de ligne : « #define NOM 0x10DE ///< NVIDIA Corporation »
            fin = texte.find("\n", m.start())
            mm = re.search(r"//[/!]<\s*(.*?)\s*$", texte[m.start():fin if fin >= 0 else len(texte)])
            if mm and mm.group(1):
                doc = AnalyserDoc("/// " + mm.group(1))
        definies[nom] = {"nom": nom, "nature": "macro", "espace": "", "parent": None, "fichier": chemin_publie,
                         "ligne": ligne, "acces": "public", "qualifie": nom, "qualifie_court": nom,
                         "signature": "#define " + nom + (m.group(2) or ""), "doc": doc, "id": nom}
    problemes: List[str] = []
    for m in re.finditer(r"/\*[*!](.*?)\*/", texte, re.S):
        bloc = m.group(0)
        mm = re.search(r"[@\\]def\s+([A-Za-z_][A-Za-z0-9_]*)", bloc)
        if not mm:
            continue
        nom = mm.group(1)
        ligne = texte.count("\n", 0, m.start()) + 1
        if nom not in definies:
            if re.search(r"^[ \t]*#[ \t]*define[ \t]+" + re.escape(nom) + r"\b", texte, re.M):
                continue   # définie, mais hors des préfixes publics
            # documentée mais jamais définie par le module : une option que l'utilisateur définit lui-même
            # (NKENTSEU_FORCE_WINDOWING_XCB_ONLY...) ; elle entre dans la référence, marquée « option »
            definies[nom] = {"nom": nom, "nature": "macro", "espace": "", "parent": None, "fichier": chemin_publie,
                             "ligne": ligne, "acces": "public", "qualifie": nom, "qualifie_court": nom,
                             "signature": "#define " + nom, "doc": AnalyserDoc(bloc), "id": nom, "option": True}
            continue
        if definies[nom]["doc"] is None:
            definies[nom]["doc"] = AnalyserDoc(bloc)
    return list(definies.values()), problemes


# ---------------------------------------------------------------------------------------------------------------
# Extraction d'un projet
# ---------------------------------------------------------------------------------------------------------------

def Extraire(entetes: List[Path], racine_publiee: Path, dossiers_inclusion: List[Path], clang: str,
             std: str = "c++20", definitions: Iterable[str] = (), prefixes_macros: Tuple[str, ...] = ("NKENTSEU_", "NK_"),
             journal: Optional[Path] = None) -> Dict[str, Any]:
    """Lit chaque en-tête avec clang (une unité de traduction par en-tête, qui l'inclut) et rend le dict api.json.
    `racine_publiee` : les chemins de fichiers sont écrits relativement à elle (ce que le lecteur verra)."""
    entetes = [h.resolve() for h in entetes]
    retenus = {_Norm(str(h)): h.relative_to(racine_publiee.resolve()).as_posix() for h in entetes}
    sources = {}
    for h in entetes:
        sources[_Norm(str(h))] = h.read_bytes().decode("utf-8", errors="replace")
    lecteur = _Lecteur(retenus, {})
    # clang compte les octets : le texte lu doit l'être octet pour octet. On garde les octets décodés en latin-1
    # pour les positions, puis on redécode chaque extrait en UTF-8.
    sources_octets = {k: _TexteOctets(Path(k)) for k in retenus}
    lecteur.sources = sources_octets
    erreurs: List[str] = []
    with tempfile.TemporaryDirectory(prefix="jenga_docs_") as tmp:
        for h in entetes:
            tu = Path(tmp) / "tu.cpp"
            tu.write_text(f'#include "{h.resolve().as_posix()}"\n', encoding="utf-8")
            cmd = [clang, f"-std={std}", "-fsyntax-only", "-Xclang", "-ast-dump=json", "-Wno-everything"]
            for d in dossiers_inclusion:
                cmd += ["-I", str(d)]
            for d in definitions:
                cmd += ["-D", d]
            cmd.append(str(tu))
            sortie = Path(tmp) / "ast.json"
            with open(sortie, "wb") as fo:
                r = subprocess.run(cmd, stdout=fo, stderr=subprocess.PIPE, env=_EnvClang(clang), timeout=600)
            if r.returncode != 0:
                msg = r.stderr.decode("utf-8", errors="replace").strip().splitlines()
                erreurs.append(f"{retenus[_Norm(str(h))]} : clang a échoué ({r.returncode}) : "
                               + (msg[0] if msg else ""))
                if journal:
                    with open(journal, "a", encoding="utf-8") as j:
                        j.write("\n".join(msg) + "\n")
                continue
            with open(sortie, "r", encoding="utf-8", errors="replace") as fi:
                arbre = json.load(fi)
            lecteur.fichier, lecteur.ligne = "", 0
            lecteur.Lire(arbre)
            del arbre
    symboles = lecteur.symboles
    # les textes ont été lus en latin-1 (octets) : on remet l'UTF-8
    for s in symboles:
        _ReparerUtf8(s)
    problemes = list(erreurs)
    for h in entetes:
        k = _Norm(str(h))
        macros, pb = LireMacros(sources[k], retenus[k], prefixes_macros)
        symboles.extend(macros)
        problemes.extend(pb)
    for s in symboles:
        s.pop("qualifie_court", None)
    symboles.sort(key=lambda s: (s["fichier"], s["ligne"], s["nature"], s["qualifie"]))
    fichiers = []
    for h in entetes:
        k = _Norm(str(h))
        texte = sources[k]
        fichiers.append({"chemin": retenus[k], "brief": _BriefFichier(texte), "lignes": texte.count("\n") + 1})
    api = {"schema": SCHEMA, "symboles": symboles, "fichiers": fichiers, "problemes": problemes}
    api["verification"] = Verifier(api)
    return api


# (24/12) En latin-1, les octets 0x85 et 0xA0 sont des ESPACES pour Python (str.strip, \s) ; or ce sont aussi
# des octets de suite de l'UTF-8 (« à » = C3 A0). Une ligne qui finissait par « à » perdait son A0, et tout le
# résumé restait en latin-1. On les remplace, le temps de l'analyse, par deux caractères privés de même
# longueur (les positions de clang restent justes), rendus avant le redécodage en UTF-8.
_PROTEGE = str.maketrans({"\x85": "\ue085", "\xa0": "\ue0a0"})
_RENDU = str.maketrans({"\ue085": "\x85", "\ue0a0": "\xa0"})


def _TexteOctets(p: Path) -> str:
    return p.read_bytes().decode("latin-1").translate(_PROTEGE)


def _ReparerUtf8(o: Any) -> Any:
    if isinstance(o, dict):
        for k, v in list(o.items()):
            o[k] = _ReparerUtf8(v)
        return o
    if isinstance(o, list):
        return [_ReparerUtf8(v) for v in o]
    if isinstance(o, str):
        o = o.translate(_RENDU)
        try:
            return o.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return o
    return o


# (24/12) La ligne « // AUTEUR : ... » posée en tête de chaque fichier (règle de Rodolf) n'est pas le cartouche :
# elle est sautée, pour que le résumé du fichier (et son empreinte de traduction) reste celui d'avant.
_LIGNE_AUTEUR = re.compile(r"^\s*(?://+|#+)\s*AUTEUR\s*:")


def _BriefFichier(texte: str) -> str:
    """Le @brief du premier bloc qui porte @file, sinon la troisième ligne du cartouche (« // Rôle du fichier »)."""
    m = re.search(r"/\*[*!].*?[@\\]file.*?\*/", texte[:20000], re.S)
    if m:
        d = AnalyserDoc(m.group(0))
        if d["brief"]:
            return d["brief"]
    lignes = [l for l in texte.splitlines()[:7] if not _LIGNE_AUTEUR.match(l)][:6]
    for l in lignes[1:]:
        s = l.strip()
        if s.startswith("//") and not s.startswith("// ===") and not s.startswith("// ---"):
            t = s.lstrip("/").strip()
            if t and "/" not in t.split(" ")[0]:
                return t
    return ""


# ---------------------------------------------------------------------------------------------------------------
# Vérifier : couverture, paramètres nommés, tirets longs
# ---------------------------------------------------------------------------------------------------------------

def Verifier(api: Dict[str, Any]) -> Dict[str, Any]:
    total = 0
    documentes = 0
    par_nature: Dict[str, List[int]] = {}
    problemes: List[str] = []
    tirets = 0
    for s in api["symboles"]:
        if s["nature"] in ("champ",):
            continue
        if re.search(r"(^|::)(\w*_)?(detail|details|internal|impl)(::|$)", s.get("espace", "")):
            continue   # un espace de noms de détail n'est pas l'API publique : il ne compte pas dans la jauge
        total += 1
        d = s.get("doc")
        ok = bool(d and d.get("brief"))
        documentes += 1 if ok else 0
        pn = par_nature.setdefault(s["nature"], [0, 0])
        pn[0] += 1 if ok else 0
        pn[1] += 1
        if d:
            noms = {p["nom"] for p in s.get("parametres", [])}
            if s["nature"] in _FONCTIONS:
                for p in d.get("params", {}):
                    if p not in noms:
                        problemes.append(f"{s['fichier']}:{s['ligne']} : @param {p} ne nomme aucun paramètre de "
                                         f"{s['qualifie']}")
            for v in _Textes(d):
                tirets += v.count("\u2014")
    return {
        "couverture": {"documentes": documentes, "total": total,
                       "pourcent": round(100.0 * documentes / total, 1) if total else 100.0,
                       "par_nature": {k: {"documentes": v[0], "total": v[1]} for k, v in sorted(par_nature.items())}},
        "problemes": problemes,
        "tirets_longs": tirets,
    }


def _Textes(o: Any) -> Iterable[str]:
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from _Textes(v)
    elif isinstance(o, list):
        for v in o:
            yield from _Textes(v)


# ---------------------------------------------------------------------------------------------------------------
# Rendre la jumelle Markdown
# ---------------------------------------------------------------------------------------------------------------

def _Txt(s: Optional[str]) -> str:
    # un tiret long dans un commentaire devient deux-points (règle de la documentation ; la vérification le compte)
    return (s or "").replace(" \u2014 ", " : ").replace("\u2014", ":")


def RendreMarkdown(api: Dict[str, Any], dossier: Path) -> List[Path]:
    """Une page par classe, struct, union ou enum ; une page par en-tête pour le reste (fonctions libres, alias,
    variables, macros). Rend la liste des pages écrites."""
    dossier.mkdir(parents=True, exist_ok=True)
    ecrites: List[Path] = []
    par_parent: Dict[str, List[Dict[str, Any]]] = {}
    for s in api["symboles"]:
        if s.get("parent"):
            par_parent.setdefault(s["parent"], []).append(s)
    types = [s for s in api["symboles"] if s["nature"] in ("classe", "struct", "union", "enum") and not s.get("parent")]
    for t in types:
        p = dossier / (_NomPage(t["qualifie"]) + ".md")
        p.write_text(_PageType(t, par_parent, api), encoding="utf-8")
        ecrites.append(p)
    par_fichier: Dict[str, List[Dict[str, Any]]] = {}
    for s in api["symboles"]:
        if not s.get("parent") and s["nature"] not in ("classe", "struct", "union", "enum"):
            par_fichier.setdefault(s["fichier"], []).append(s)
    for f in api.get("fichiers", []):
        p = dossier / ("fichier_" + _NomPage(f["chemin"]) + ".md")
        p.write_text(_PageFichier(f, par_fichier.get(f["chemin"], []), types), encoding="utf-8")
        ecrites.append(p)
    idx = dossier / "index.md"
    lignes = [f"# Référence : {api.get('projet', '')}", ""]
    v = api.get("verification", {}).get("couverture", {})
    if v:
        lignes += [f"Couverture : {v.get('documentes')} symboles documentés sur {v.get('total')} "
                   f"({v.get('pourcent')} %).", ""]
    src = api.get("source", {})
    if src:
        lignes += [f"Générée depuis `{src.get('etiquette') or src.get('commit') or 'l’arbre de travail'}`.", ""]
    lignes += ["## Types", ""] + [f"- [{t['qualifie']}]({_NomPage(t['qualifie'])}.md) : {_Txt((t.get('doc') or {}).get('brief'))}"
                                  for t in types]
    lignes += ["", "## En-têtes", ""] + [f"- [{f['chemin']}](fichier_{_NomPage(f['chemin'])}.md)" for f in api.get("fichiers", [])]
    idx.write_text("\n".join(lignes) + "\n", encoding="utf-8")
    ecrites.append(idx)
    return ecrites


def _NomPage(q: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", q).strip("_")


def _BlocMembre(s: Dict[str, Any]) -> List[str]:
    d = s.get("doc") or {}
    out = [f"### {s['nom'] or s['nature']}", "", "```cpp", s.get("signature", ""), "```", ""]
    if d.get("brief"):
        out += [_Txt(d["brief"]), ""]
    for x in d.get("details", []):
        out += [_Txt(x), ""]
    ps = s.get("parametres") or []
    if ps:
        out += ["| Paramètre | Type | Rôle | Défaut |", "|---|---|---|---|"]
        for p in ps:
            out.append(f"| `{p['nom']}` | `{p['type']}` | {_Txt(d.get('params', {}).get(p['nom'], ''))} | "
                       f"{('`' + p['defaut'] + '`') if p.get('defaut') else ''} |")
        out.append("")
    if d.get("retour"):
        out += [f"**Retour** : {_Txt(d['retour'])}", ""]
    for n in d.get("notes", []):
        out += [f"> {_Txt(n)}", ""]
    for w in d.get("avertissements", []):
        out += [f"> **Attention** : {_Txt(w)}", ""]
    if d.get("deprecie") is not None or s.get("deprecie_attr"):
        out += [f"> **Déprécié** {_Txt(d.get('deprecie') or '')}", ""]
    for v in s.get("valeurs", []) or []:
        out.append(f"- `{v['nom']}` : {_Txt(v.get('doc') or '')}")
    if s.get("valeurs"):
        out.append("")
    for c in d.get("exemples", []):
        out += ["```cpp fragment", c, "```", ""]
    out += [f"*Déclaré dans `{s['fichier']}`, ligne {s['ligne']}.*", ""]
    return out


def _PageType(t: Dict[str, Any], par_parent: Dict[str, List[Dict[str, Any]]], api: Dict[str, Any]) -> str:
    d = t.get("doc") or {}
    l = [f"# {t['qualifie']}", "", f"*{t['nature']}* · `#include \"{t['fichier'].split('src/', 1)[-1]}\"` · "
         f"espace de noms `{t['espace'] or '(global)'}`", ""]
    if d.get("brief"):
        l += [_Txt(d["brief"]), ""]
    for x in d.get("details", []):
        l += [_Txt(x), ""]
    l += ["```cpp", t.get("signature", ""), "```", ""]
    membres = par_parent.get(t["id"], [])
    if t.get("valeurs"):
        l += ["## Valeurs", ""] + [f"- `{v['nom']}` : {_Txt(v.get('doc') or '')}" for v in t["valeurs"]] + [""]
    if membres:
        l += ["## Membres", "", "| Membre | Nature | Résumé |", "|---|---|---|"]
        for m in membres:
            l.append(f"| `{m['nom']}` | {m['nature']} | {_Txt((m.get('doc') or {}).get('brief'))} |")
        l += ["", "## Détail des membres", ""]
        for m in membres:
            l += _BlocMembre(m)
    l += [f"*Déclaré dans `{t['fichier']}`, ligne {t['ligne']}.*", ""]
    return "\n".join(l) + "\n"


def _PageFichier(f: Dict[str, Any], syms: List[Dict[str, Any]], types: List[Dict[str, Any]]) -> str:
    l = [f"# {f['chemin']}", ""]
    if f.get("brief"):
        l += [_Txt(f["brief"]), ""]
    ts = [t for t in types if t["fichier"] == f["chemin"]]
    if ts:
        l += ["## Types", ""] + [f"- [{t['qualifie']}]({_NomPage(t['qualifie'])}.md)" for t in ts] + [""]
    for nat, titre in (("fonction", "Fonctions"), ("alias", "Alias"), ("variable", "Variables"), ("macro", "Macros")):
        g = [s for s in syms if s["nature"] == nat]
        if g:
            l += [f"## {titre}", ""]
            for s in g:
                l += _BlocMembre(s)
    return "\n".join(l) + "\n"


# ---------------------------------------------------------------------------------------------------------------
# Le lien au projet Jenga : en-têtes, dossiers d'inclusion, étiquette git
# ---------------------------------------------------------------------------------------------------------------

def DossiersInclusion(workspace: Any, nom_projet: str, racine: Path) -> List[Path]:
    """Les dossiers src/, include/ et pch/ du projet et de ses dépendances (transitives), lus dans le .jenga.
    `racine` remplace la racine du workspace (utile pour lire une étiquette extraite ailleurs)."""
    vus: List[str] = []
    pile = [nom_projet]
    while pile:
        n = pile.pop()
        if n in vus or n not in workspace.projects:
            continue
        vus.append(n)
        pile.extend(getattr(workspace.projects[n], "dependsOn", []) or [])
    ws = Path(workspace.location).resolve()
    dossiers: List[Path] = []
    for n in vus:
        loc = Path(workspace.projects[n].location)
        if not loc.is_absolute():
            loc = ws / loc
        try:
            rel = loc.resolve().relative_to(ws)
        except ValueError:
            continue
        for sous in ("src", "include", "pch"):
            d = racine / rel / sous
            if d.is_dir():
                dossiers.append(d)
    return dossiers


def _Extraire(archive: Any, vers: Path) -> None:
    """extractall sûr sur tous les Python annoncés par Jenga (>= 3.8) : le filtre « data » quand il existe (3.12 et
    correctifs), sinon seuls les fichiers et dossiers restant sous `vers` sont sortis."""
    import tarfile
    if hasattr(tarfile, "data_filter"):
        archive.extractall(vers, filter="data")
        return
    surs = [m for m in archive.getmembers()
            if (m.isfile() or m.isdir()) and not os.path.isabs(m.name) and ".." not in Path(m.name).parts]
    archive.extractall(vers, members=surs)


def ExtraireEtiquette(depot: Path, etiquette: str, chemins: List[str], vers: Path) -> str:
    """Extrait `chemins` tels qu'ils étaient à l'étiquette (git archive) dans `vers`. Rend le commit."""
    vers.mkdir(parents=True, exist_ok=True)
    commit = subprocess.run(["git", "-C", str(depot), "rev-parse", etiquette + "^{commit}"], capture_output=True,
                            text=True, check=True).stdout.strip()
    arch = vers / "_etiquette.tar"
    with open(arch, "wb") as fo:
        subprocess.run(["git", "-C", str(depot), "archive", "--format=tar", commit, "--"] + chemins, stdout=fo,
                       check=True)
    import tarfile
    with tarfile.open(arch) as tf:
        _Extraire(tf, vers)
    arch.unlink()
    return commit

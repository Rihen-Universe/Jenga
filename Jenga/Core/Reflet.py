#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
"""
Jenga — la réflexion SANS MACRO (`jenga reflet`), 25/11/2026.

Trois étapes, éprouvées par des prototypes (lire un en-tête, émettre la réflexion, écrire la référence)
avant d'être réunies ici :

  1. LIRE un en-tête C++ ordinaire (aucune macro) : types d'un espace de noms, champs, méthodes, NOMS des
     paramètres, commentaires « /// ». Frontal emprunté : libclang (échafaudage accepté par Rodolf le 25/11,
     jusqu'à notre propre lecteur) ; ce qui n'est pas lié est NOMMÉ (« /// @interne », statique, opérateur) ;
  2. ÉMETTRE un fichier C++ (`.reflet.gen.inl`) qui remplit NKReflection (NkClass, NkProperty, NkMethod liée à
     sa CLASSE, noms des paramètres) et une fonction explicite NkEnregistrer_<espace>() ; avec `ecs=True`, chaque
     type est AUSSI un composant de NKECS, nommé et relié à sa classe (remplace NK_COMPONENT). Aucune disposition
     n'est calculée ici : offsetof et decltype laissent le compilateur de chaque plateforme la calculer ;
  3. la RÉFÉRENCE de la documentation (`.reference.json`) : la même API dans les cinq syntaxes (C++, AngelScript,
     Python, Lua, Blueprint), avec les MÊMES noms partout (décision de Rodolf du 25/11).
Les surcharges sont REFUSÉES (NkClass::AddMethod dédoublonne par nom) ; un type inconnu de la référence aussi.
"""
import json
import os
from typing import Dict, List, Optional

OUTIL = "jenga reflet"

# Où chercher libclang si rien n'est dit (--libclang, puis NK_LIBCLANG).
_LIBCLANG_CANDIDATS = [
    "C:/msys64/ucrt64/bin/libclang.dll",
    "C:/msys64/clang64/bin/libclang.dll",
    "C:/Program Files/LLVM/bin/libclang.dll",
    "/usr/lib/llvm-18/lib/libclang.so",
    "/usr/lib/x86_64-linux-gnu/libclang-18.so.1",
    "/opt/homebrew/opt/llvm/lib/libclang.dylib",
    "/usr/local/opt/llvm/lib/libclang.dylib",
]


class RefletErreur(Exception):
    """Une erreur que la commande rend telle quelle (code 1)."""


def _conseil(constat: str) -> str:
    """Le constat et la commande qui répare : la roue « libclang » porte les liaisons ET la bibliothèque. Rien n'est
    installé ni cherché à la place de l'utilisateur (décision du 27/12/2026).
    Contre-épreuve (tests/test_reflet.py) : JENGA_MUTATION=reflet-sans-conseil ne dit que le constat."""
    if os.environ.get("JENGA_MUTATION", "") == "reflet-sans-conseil":
        return constat
    lanceur = "py" if os.name == "nt" else "python3"
    return "%s\nPour l'installer : %s -m pip install libclang" % (constat, lanceur)


def _libclang_de_la_roue(ci) -> Optional[str]:
    """La bibliothèque rangée dans le paquet « clang » lui-même (roue « libclang » : clang/native/), ou None."""
    dossier = os.path.join(os.path.dirname(os.path.abspath(getattr(ci, "__file__", "") or "")), "native")
    for nom in ("libclang.dll", "libclang.so", "libclang.dylib"):
        if os.path.isfile(os.path.join(dossier, nom)):
            return os.path.join(dossier, nom)
    return None


def _cindex(libclang: Optional[str]):
    try:
        import clang.cindex as ci  # échafaudage : le paquet Python « clang » (liaisons de libclang)
    except ImportError as e:
        raise RefletErreur(_conseil("le paquet Python « clang » (liaisons de libclang) est absent de ce Python (%s)." % e))
    chemin = libclang or os.environ.get("NK_LIBCLANG") or _libclang_de_la_roue(ci)
    if not chemin:
        for c in _LIBCLANG_CANDIDATS:
            if os.path.isfile(c):
                chemin = c
                break
    if not chemin or not os.path.isfile(chemin):
        raise RefletErreur(_conseil("libclang introuvable : donner --libclang <chemin> ou NK_LIBCLANG."))
    if not ci.Config.loaded:
        ci.Config.set_library_file(chemin)
    global _CHEMIN_LIBCLANG
    _CHEMIN_LIBCLANG = chemin
    return ci


_CHEMIN_LIBCLANG = None


def _ressources_clang() -> List[str]:
    """Les en-têtes propres du compilateur (float.h, stddef.h...) : à côté de libclang
    (<préfixe>/bin/libclang.dll -> <préfixe>/lib/clang/<version>). Sans eux, un en-tête du moteur qui inclut
    <float.h> ne se lit pas. Rien si le dossier n'existe pas (les en-têtes sans inclusion n'en ont pas besoin)."""
    if not _CHEMIN_LIBCLANG:
        return []
    base = os.path.join(os.path.dirname(os.path.dirname(_CHEMIN_LIBCLANG)), "lib", "clang")
    if not os.path.isdir(base):
        return []
    versions = sorted(v for v in os.listdir(base) if os.path.isdir(os.path.join(base, v, "include")))
    return ["-resource-dir", os.path.join(base, versions[-1]).replace("\\", "/")] if versions else []


# ── 1. Lire ─────────────────────────────────────────────────────────────────────────────────────────
def _composants_declares(entete: str) -> List[str]:
    """Les types nommés par NK_COMPONENT(...) dans le texte de l'en-tête (les composants du moteur)."""
    import re
    with open(entete, "r", encoding="utf-8", errors="replace") as f:
        texte = f.read()
    # Une ligne de commentaire ne compte pas (les EXEMPLES de NkReflectComponents.h en sont).
    sans = "\n".join(l for l in texte.split("\n") if not l.lstrip().startswith(("//", "*", "/*")))
    return sorted(set(re.findall(r"^\s*NK_COMPONENT\(\s*(\w+)\s*\)", sans, re.M)))


def _sans_bandeau(doc: str) -> str:
    """Un commentaire de section (« ── Locale ──── », « ===== X ===== ») n'est pas une aide : les traits
    du début et de la fin sont ôtés ; s'il ne reste rien, pas d'aide."""
    traits = "─═=-—~*# \t"
    return doc.strip(traits) if doc else ""


def _qualifie(curseur) -> str:
    """Le nom complet (« nkentseu::ecs::NkTransform ») ; vide dans un espace anonyme."""
    noms = []
    c = curseur
    while c is not None and c.kind.name != "TRANSLATION_UNIT":
        if not c.spelling:
            return ""
        noms.append(c.spelling)
        c = c.semantic_parent
    return "::".join(reversed(noms))


def Lire(entete: str, espace: str, inclusions: Optional[List[str]] = None, libclang: Optional[str] = None,
         composants: bool = False, definitions: Optional[List[str]] = None) -> Dict:
    """composants : seulement les types de NK_COMPONENT(...), leurs CHAMPS (pas les méthodes)."""
    ci = _cindex(libclang)
    noms_composants = _composants_declares(entete) if composants else None

    def doc_de(curseur):
        brut = curseur.brief_comment
        return brut if brut else ""

    def lire_type(t):
        champs, methodes, ignores = [], [], []
        for m in t.get_children():
            if m.access_specifier != ci.AccessSpecifier.PUBLIC:
                continue
            if composants and m.kind == ci.CursorKind.CXX_METHOD:
                continue  # un composant : ses données seulement
            if composants and m.kind == ci.CursorKind.FIELD_DECL:
                genre = m.type.get_canonical().kind
                if m.is_bitfield():
                    ignores.append({"nom": m.spelling, "raison": "champ de bits (pas d'adresse)"})
                    continue
                if genre in (ci.TypeKind.LVALUEREFERENCE, ci.TypeKind.RVALUEREFERENCE):
                    ignores.append({"nom": m.spelling, "raison": "référence"})
                    continue
                if not m.spelling:
                    ignores.append({"nom": "(anonyme)", "raison": "membre anonyme"})
                    continue
            # Ce que le générateur ne lie pas est NOMMÉ, jamais oublié en silence.
            if m.kind in (ci.CursorKind.FIELD_DECL, ci.CursorKind.CXX_METHOD):
                # Contre-épreuve (tests/test_reflet.py) : JENGA_MUTATION=reflet-interne-lie lie aussi « @interne ».
                if "@interne" in (m.raw_comment or "") \
                        and os.environ.get("JENGA_MUTATION", "") != "reflet-interne-lie":
                    ignores.append({"nom": m.spelling, "raison": "@interne"})
                    continue
                if m.kind == ci.CursorKind.CXX_METHOD and m.is_static_method():
                    ignores.append({"nom": m.spelling, "raison": "méthode statique (pas encore prise en charge)"})
                    continue
                if m.kind == ci.CursorKind.CXX_METHOD and m.spelling.startswith("operator"):
                    ignores.append({"nom": m.spelling, "raison": "opérateur (pas encore pris en charge)"})
                    continue
            if m.kind == ci.CursorKind.FIELD_DECL:
                champ = {
                    "nom": m.spelling,
                    "type": m.type.get_canonical().spelling,
                    "decalage": t.type.get_offset(m.spelling) // 8,
                    "doc": doc_de(m),
                }
                if composants:
                    # lu par les scripts, jamais écrit (nk.Set refusé) : « /// @lecture-seule », un
                    # champ const, ou un champ `mutable` (dans le moteur, un cache calculé : worldMatrix,
                    # worldPosition, worldDirty de NkTransform, écrits par NkTransformSystem)
                    champ["lectureSeule"] = "@lecture-seule" in (m.raw_comment or "") or \
                        m.type.is_const_qualified() or m.is_mutable_field()
                    champ["doc"] = _sans_bandeau(champ["doc"])
                champs.append(champ)
            elif m.kind == ci.CursorKind.CXX_METHOD:
                methodes.append({
                    "nom": m.spelling,
                    "retour": m.result_type.get_canonical().spelling,
                    "parametres": [{"nom": a.spelling, "type": a.type.get_canonical().spelling}
                                   for a in m.get_arguments()],
                    "const": m.is_const_method(),
                    "doc": doc_de(m),
                })
        r = {"nom": t.spelling, "taille": t.type.get_size(), "champs": champs, "methodes": methodes,
             "doc": doc_de(t), "ignores": ignores}
        if composants:
            r["qualifie"] = _qualifie(t)
            r["doc"] = _sans_bandeau(r["doc"])
        return r

    index = ci.Index.create()
    args = ["-x", "c++", "-std=c++17", "-fparse-all-comments"] + ["-I" + i for i in (inclusions or [])] + \
        ["-D" + d for d in (definitions or [])] + _ressources_clang()
    unite = index.parse(entete, args=args)
    erreurs = [d.spelling for d in unite.diagnostics if d.severity >= ci.Diagnostic.Error]
    if erreurs:
        raise RefletErreur("analyse en échec : " + "; ".join(erreurs))
    types = []
    enums = []  # les énumérations définies dans l'en-tête, vues des scripts par leur NOM
    cible = entete.replace("\\", "/")

    def lire_enum(e):
        valeurs = [{"nom": v.spelling, "valeur": v.enum_value} for v in e.get_children()
                   if v.kind == ci.CursorKind.ENUM_CONSTANT_DECL]
        return {"nom": e.spelling, "qualifie": _qualifie(e), "valeurs": valeurs, "doc": _sans_bandeau(doc_de(e))}

    def garder_enum(e):
        # Une énumération sans nom, ou dans un espace anonyme, n'a pas de nom à donner aux scripts : NOMMÉE à part.
        if not e.spelling or not _qualifie(e) or not e.is_definition():
            return
        if not any(x["qualifie"] == _qualifie(e) for x in enums):
            enums.append(lire_enum(e))

    def visiter(noeud, dans_espace):
        for enfant in noeud.get_children():
            if enfant.location.file is None or enfant.location.file.name.replace("\\", "/") != cible:
                continue
            if enfant.kind == ci.CursorKind.NAMESPACE:
                visiter(enfant, dans_espace or enfant.spelling == espace)
            elif dans_espace and enfant.kind == ci.CursorKind.ENUM_DECL:
                garder_enum(enfant)
            elif dans_espace and enfant.kind in (ci.CursorKind.STRUCT_DECL, ci.CursorKind.CLASS_DECL) \
                    and enfant.is_definition():
                for interne in enfant.get_children():  # une énumération déclarée dans un type
                    if interne.kind == ci.CursorKind.ENUM_DECL and interne.access_specifier in (
                            ci.AccessSpecifier.PUBLIC, ci.AccessSpecifier.INVALID):
                        garder_enum(interne)
                if noms_composants is not None and enfant.spelling not in noms_composants:
                    continue  # pas un composant (une aide, un _NkAutoReg_ de NK_COMPONENT)
                types.append(lire_type(enfant))

    # « * » avec --composants : tout espace nommé (les composants sont désignés par NK_COMPONENT)
    visiter(unite.cursor, composants and espace == "*")
    r = {"espace": espace, "types": types, "enums": enums}
    if noms_composants is not None:
        # un NK_COMPONENT dont la définition n'a pas été lue est NOMMÉ (autre espace, macro...)
        lus = set(t["nom"] for t in types)
        r["composants_non_lus"] = [n for n in noms_composants if n not in lus]
    return r


# ── 2. Émettre ──────────────────────────────────────────────────────────────────────────────────────
def _chaine_cpp(texte: str) -> str:
    return '"' + texte.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _nom_affiche(qualifie: str) -> str:
    """Le nom qu'écrivent les scripts : sans l'espace de noms ni le préfixe « Nk » (« MatchState » pour
    nkentseu::ecs::NkMatchState) ; une énumération déclarée dans un type : « Camera.Projection »."""
    morceaux = qualifie.split("::")
    retenus = [m for m in morceaux if m and m[0].isupper()]  # les types (les espaces de noms sont en minuscules)
    if not retenus:
        retenus = morceaux[-1:]
    return ".".join(m[2:] if m.startswith("Nk") and len(m) > 2 and m[2].isupper() else m for m in retenus)


def _lignes_enums(ir: Dict) -> List[str]:
    """Chaque énumération de l'en-tête dans NkEnumRegistry : ses valeurs (si personne ne les a mises) et
    son NOM D'AFFICHAGE ; les scripts la lisent par son nom (nk.EnumValue, nk.EnumName). Rien si l'en-tête n'en a pas."""
    l = []
    for e in ir.get("enums", []):
        ident = e["qualifie"].replace("::", "_")
        l.append("")
        l.append("\t// %s%s" % (e["qualifie"], (" : " + e["doc"]) if e["doc"] else ""))
        l.append("\tinline void Enum_%s() {" % ident)
        l.append("\t\tusing E = ::%s;" % e["qualifie"])
        l.append("\t\t::nkentseu::reflection::NkEnumDescriptor &d = ::nkentseu::reflection::NkEnumRegistry::Get()"
                 ".GetOrCreate<E>();")
        if e["valeurs"]:
            l.append("\t\tif (d.GetCount() == 0u) {")
            for v in e["valeurs"]:
                l.append("\t\t\td.Add(%s, static_cast<::nkentseu::nk_int64>(E::%s));" % (_chaine_cpp(v["nom"]), v["nom"]))
            l.append("\t\t}")
        l.append("\t\td.SetDisplayName(%s);" % _chaine_cpp(_nom_affiche(e["qualifie"])))
        l.append("\t}")
    return l


def Emettre(ir: Dict, entete_inclus: str, source_lue: str, ecs: bool = False, outil: str = OUTIL) -> str:
    esp = ir["espace"]
    l = []
    l.append("// AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen")
    l.append("// GÉNÉRÉ par %s depuis %s : ne pas modifier à la main." % (outil, source_lue))
    l.append("// Réflexion SANS MACRO : la structure du créateur reste une simple structure.")
    l.append("#pragma once")
    l.append("")
    l.append("#include <stddef.h> // offsetof")
    l.append('#include "NKReflection/NkClass.h"')
    l.append('#include "NKReflection/NkMethod.h"')
    l.append('#include "NKReflection/NkProperty.h"')
    l.append('#include "NKReflection/NkRegistry.h"')
    l.append('#include "NKReflection/NkType.h"')
    if ecs:
        l.append('#include "NKECS/Core/NkTypeRegistry.h"')
    if ir.get("enums"):
        l.append('#include "NKReflection/NkEnumDescriptor.h" // les énumérations, par leur nom')
    l.append('#include "%s"' % entete_inclus)
    l.append("")
    l.append("namespace nkgen_%s {" % esp)
    l.append("")
    l.append("\t// Type de retour d'une méthode membre, déduit par le compilateur.")
    l.append("\ttemplate <typename C, typename R, typename... A>")
    l.append("\tconst ::nkentseu::reflection::NkType &RetourDe(R (C::*)(A...)) {")
    l.append("\t\treturn ::nkentseu::reflection::NkTypeOf<R>();")
    l.append("\t}")
    l.append("\ttemplate <typename C, typename R, typename... A>")
    l.append("\tconst ::nkentseu::reflection::NkType &RetourDe(R (C::*)(A...) const) {")
    l.append("\t\treturn ::nkentseu::reflection::NkTypeOf<R>();")
    l.append("\t}")
    for t in ir["types"]:
        nom, qual = t["nom"], "::%s::%s" % (esp, t["nom"])
        # NkClass::AddMethod dédoublonne par NOM (NkClass.h:333-339) : une surcharge serait perdue en silence.
        vus = {}
        for m in t["methodes"]:
            vus[m["nom"]] = vus.get(m["nom"], 0) + 1
        surcharges = sorted(n for n, k in vus.items() if k > 1)
        # Contre-épreuve (tests/test_reflet.py) : JENGA_MUTATION=reflet-surcharge-acceptee.
        if surcharges and os.environ.get("JENGA_MUTATION", "") != "reflet-surcharge-acceptee":
            raise RefletErreur("surcharge non prise en charge : %s ; renommer, ou marquer « /// @interne » les "
                               "variantes à cacher" % ", ".join("%s::%s" % (qual[2:], n) for n in surcharges))
        l.append("")
        l.append("\t// %s%s" % (qual[2:], (" : " + t["doc"]) if t["doc"] else ""))
        l.append("\tinline ::nkentseu::reflection::NkClass &Classe_%s() {" % nom)
        l.append("\t\tstatic ::nkentseu::reflection::NkClass classe(%s, sizeof(%s)," % (_chaine_cpp(qual[2:]), qual))
        l.append("\t\t\t\t\t\t\t\t\t\t\t\t\t  ::nkentseu::reflection::NkTypeOf<%s>());" % qual)
        l.append("\t\treturn classe;")
        l.append("\t}")
        l.append("")
        l.append("\tinline void Enregistrer_%s() {" % nom)
        l.append("\t\tusing T = %s;" % qual)
        l.append("\t\tusing namespace ::nkentseu::reflection;")
        l.append("\t\tNkClass &classe = Classe_%s();" % nom)
        for c in t["champs"]:
            n = c["nom"]
            l.append("\t\tstatic NkProperty p_%s(%s, NkTypeOf<decltype(T::%s)>(), offsetof(T, %s));"
                     % (n, _chaine_cpp(n), n, n))
            if c["doc"]:
                l.append("\t\tp_%s.SetTooltip(%s);" % (n, _chaine_cpp(c["doc"])))
            l.append("\t\tclasse.AddProperty(&p_%s);" % n)
        for m in t["methodes"]:
            n = m["nom"]
            params = ", ".join(p["type"] for p in m["parametres"])
            sig = "%s (T::*)(%s)%s" % (m["retour"], params, " const" if m["const"] else "")
            l.append("\t\tstatic NkMethod m_%s = NkMethod::MakeFromClassMember(static_cast<%s>(&T::%s), %s,"
                     % (n, sig, n, _chaine_cpp(n)))
            l.append("\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t RetourDe(static_cast<%s>(&T::%s)));" % (sig, n))
            if m["parametres"]:
                noms = ", ".join(_chaine_cpp(p["nom"]) for p in m["parametres"])
                l.append("\t\tstatic const ::nkentseu::nk_char *const n_%s[] = {%s};" % (n, noms))
                l.append("\t\tm_%s.SetParameterNames(n_%s);" % (n, n))
            l.append("\t\tclasse.AddMethod(&m_%s);" % n)
        l.append("\t\tconst_cast<NkType &>(NkTypeOf<T>()).SetClass(&classe);")
        l.append("\t\tNkRegistry::Get().RegisterClass(&classe);")
        if ecs:
            l.append("\t\t// Composant NKECS : nommé et relié à sa classe (remplace NK_COMPONENT).")
            l.append("\t\t::nkentseu::ecs::NkTypeRegistry &composants = ::nkentseu::ecs::NkTypeRegistry::Global();")
            l.append("\t\tconst ::nkentseu::ecs::NkComponentId id = composants.Register<T>();")
            l.append("\t\tcomposants.SetName(id, %s);" % _chaine_cpp(qual[2:]))
            l.append("\t\tcomposants.SetReflection(id, &classe, nullptr, nullptr);")
        l.append("\t}")
    l += _lignes_enums(ir)
    l.append("")
    l.append("} // namespace nkgen_%s" % esp)
    l.append("")
    l.append("// À appeler UNE fois à l'initialisation du module (idempotent : NkClass et NkRegistry dédoublonnent).")
    l.append("inline void NkEnregistrer_%s() {" % esp)
    for t in ir["types"]:
        l.append("\tnkgen_%s::Enregistrer_%s();" % (esp, t["nom"]))
    for e in ir.get("enums", []):
        l.append("\tnkgen_%s::Enum_%s();" % (esp, e["qualifie"].replace("::", "_")))
    l.append("}")
    l.append("")
    return "\n".join(l)


def EmettreComposants(ir: Dict, entete_inclus: str, source_lue: str, nom: str, outil: str = OUTIL) -> str:
    """Les COMPOSANTS DÉJÀ DÉCLARÉS du moteur (NK_COMPONENT) : leurs champs dans NKReflection, la classe
    reliée au composant NKECS existant (son nom n'est pas changé : les scènes le lisent), et la (dé)sérialisation
    branchée sur NkReflectSerializer. Les décalages sont pris sur un objet modèle (le compilateur les calcule ; pas
    d'offsetof, qu'un type non « standard layout » refuserait). Les scripts y lisent « Transform.localPosition »."""
    l = []
    l.append("// AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen")
    l.append("// GÉNÉRÉ par %s --composants depuis %s : ne pas modifier à la main." % (outil, source_lue))
    l.append("// Les champs des composants du moteur, SANS MACRO : la structure reste une simple structure.")
    l.append("// UNE unité de compilation par en-tête : inclus ensemble, les en-têtes du moteur se contredisent")
    l.append("// (NkShaderHandle, NkSpan, NkIKConstraint : deux déclarations visibles à la fois).")
    l.append('#include "NKReflection/NkClass.h"')
    l.append('#include "NKReflection/NkProperty.h"')
    l.append('#include "NKReflection/NkRegistry.h"')
    l.append('#include "NKReflection/NkType.h"')
    l.append('#include "NKECS/Core/NkTypeRegistry.h"')
    l.append('#include "NKSerialization/Reflection/NkReflectSerializer.h"')
    if ir.get("enums"):
        l.append('#include "NKReflection/NkEnumDescriptor.h" // les énumérations, par leur nom')
    l.append('#include "%s"' % entete_inclus)
    l.append("")
    l.append("// windows.h fait de RegisterClass une macro (RegisterClassA) : NkRegistry::RegisterClass n'en sait rien.")
    l.append('#pragma push_macro("RegisterClass")')
    l.append("#undef RegisterClass")
    l.append("")
    l.append("namespace nkgen_%s {" % nom)
    l.append("")
    l.append("\t// Le décalage d'un champ, pris sur un objet modèle.")
    l.append("\ttemplate <typename T, typename C>")
    l.append("\tinline ::nkentseu::nk_usize Decalage(const T &objet, const C &champ) {")
    l.append("\t\treturn static_cast<::nkentseu::nk_usize>(reinterpret_cast<const char *>(&champ) -")
    l.append("\t\t\t\t\t\t\t\t\t\t\t\treinterpret_cast<const char *>(&objet));")
    l.append("\t}")
    for t in ir["types"]:
        n, qual = t["nom"], "::" + t["qualifie"]
        l.append("")
        l.append("\t// %s%s" % (t["qualifie"], (" : " + t["doc"]) if t["doc"] else ""))
        l.append("\tinline ::nkentseu::reflection::NkClass &Classe_%s() {" % n)
        l.append("\t\tstatic ::nkentseu::reflection::NkClass classe(%s, sizeof(%s)," % (_chaine_cpp(t["qualifie"]), qual))
        l.append("\t\t\t\t\t\t\t\t\t\t\t\t\t  ::nkentseu::reflection::NkTypeOf<%s>());" % qual)
        l.append("\t\treturn classe;")
        l.append("\t}")
        l.append("")
        l.append("\tinline void Serialiser_%s(const void *c, ::nkentseu::NkArchive &ar) {" % n)
        l.append("\t\t::nkentseu::NkReflectSerializer::SerializeReflected(&Classe_%s(), c, ar);" % n)
        l.append("\t}")
        l.append("")
        l.append("\tinline void Deserialiser_%s(void *c, const ::nkentseu::NkArchive &ar) {" % n)
        l.append("\t\t::nkentseu::NkReflectSerializer::DeserializeReflected(&Classe_%s(), c, ar);" % n)
        l.append("\t}")
        l.append("")
        l.append("\tinline void Enregistrer_%s() {" % n)
        l.append("\t\tusing T = %s;" % qual)
        l.append("\t\tusing namespace ::nkentseu::reflection;")
        l.append("\t\tNkClass &classe = Classe_%s();" % n)
        if t["champs"]:
            l.append("\t\tstatic const T modele{};")
        for c in t["champs"]:
            cn = c["nom"]
            # Contre-épreuve (tests/test_reflet.py) : JENGA_MUTATION=reflet-composants-tout-ecrit.
            lecture = c.get("lectureSeule") and os.environ.get("JENGA_MUTATION", "") != "reflet-composants-tout-ecrit"
            drapeaux = ", static_cast<::nkentseu::nk_uint32>(NkPropertyFlags::NK_PropertyFlags_Read_Only)" if lecture else ""
            l.append("\t\tstatic NkProperty p_%s(%s, NkTypeOf<decltype(T::%s)>(), Decalage(modele, modele.%s)%s);"
                     % (cn, _chaine_cpp(cn), cn, cn, drapeaux))
            if c["doc"]:
                l.append("\t\tp_%s.SetTooltip(%s);" % (cn, _chaine_cpp(c["doc"])))
            l.append("\t\tclasse.AddProperty(&p_%s);" % cn)
        l.append("\t\tconst_cast<NkType &>(NkTypeOf<T>()).SetClass(&classe);")
        l.append("\t\tNkRegistry::Get().RegisterClass(&classe);")
        l.append("\t\t// Le composant existe (NK_COMPONENT) : sa classe et sa (dé)sérialisation, son nom inchangé.")
        l.append("\t\t::nkentseu::ecs::NkTypeRegistry &composants = ::nkentseu::ecs::NkTypeRegistry::Global();")
        l.append("\t\tcomposants.SetReflection(composants.Register<T>(), &classe, &Serialiser_%s, &Deserialiser_%s);"
                 % (n, n))
        l.append("\t}")
    l += _lignes_enums(ir)
    l.append("")
    l.append("} // namespace nkgen_%s" % nom)
    l.append("")
    l.append("// Appelées par l'enregistrement du moteur (déclarées dans la liste générée à côté). Idempotent :")
    l.append("// NkClass et NkRegistry dédoublonnent.")
    l.append("void NkEnregistrer_%s();" % nom)
    l.append("::nkentseu::uint32 NkNombre_%s();" % nom)
    l.append("")
    l.append("void NkEnregistrer_%s() {" % nom)
    for t in ir["types"]:
        l.append("\tnkgen_%s::Enregistrer_%s();" % (nom, t["nom"]))
    for e in ir.get("enums", []):
        l.append("\tnkgen_%s::Enum_%s();" % (nom, e["qualifie"].replace("::", "_")))
    l.append("}")
    l.append("")
    l.append("/// Le nombre de composants décrits ici.")
    l.append("::nkentseu::uint32 NkNombre_%s() {" % nom)
    l.append("\treturn %du;" % len(ir["types"]))
    l.append("}")
    l.append("")
    l.append('#pragma pop_macro("RegisterClass")')
    l.append("")
    return "\n".join(l)


# ── 3. La référence de la documentation ─────────────────────────────────────────────────────────────
# Type canonique C++ -> (AngelScript, Python, Lua, Blueprint). Un type absent de la table est refusé : le
# générateur ne devine pas (il le signale, et la page n'est pas écrite).
TYPES = {
    "void": ("void", "None", "nil", ""),
    "bool": ("bool", "bool", "boolean", "Booléen"),
    "float": ("float", "float", "number", "Flottant"),
    "double": ("double", "float", "number", "Flottant double"),
    "int": ("int", "int", "integer", "Entier"),
    "unsigned int": ("uint", "int", "integer", "Entier non signé"),
    "long long": ("int64", "int", "integer", "Entier 64"),
}


class _TypeInconnu(Exception):
    pass


def _traduire(canonique: str, langue: int) -> str:
    if canonique not in TYPES:
        raise _TypeInconnu(canonique)
    return TYPES[canonique][langue]


def _signatures(classe: str, m: Dict) -> Dict:
    p = m["parametres"]
    const = " const" if m["const"] else ""
    cpp = "%s %s::%s(%s)%s" % (m["retour"], classe, m["nom"], ", ".join("%s %s" % (a["type"], a["nom"]) for a in p),
                              const)
    ang = "%s %s(%s)%s" % (_traduire(m["retour"], 0), m["nom"],
                           ", ".join("%s %s" % (_traduire(a["type"], 0), a["nom"]) for a in p), const)
    py = "def %s(self%s) -> %s" % (m["nom"], "".join(", %s: %s" % (a["nom"], _traduire(a["type"], 1)) for a in p),
                                   _traduire(m["retour"], 1))
    lua = "function %s:%s(%s)" % (classe, m["nom"], ", ".join(a["nom"] for a in p))
    lua_types = "; ".join("%s : %s" % (a["nom"], _traduire(a["type"], 2)) for a in p)
    if m["retour"] != "void":
        lua_types = (lua_types + "; " if lua_types else "") + "rend : " + _traduire(m["retour"], 2)
    if lua_types:
        lua += "  -- " + lua_types
    bp_entrees = ["Exec", "Cible (%s)" % classe] + ["%s (%s)" % (a["nom"], _traduire(a["type"], 3)) for a in p]
    bp_sorties = ["Exec"] + (["Valeur de retour (%s)" % _traduire(m["retour"], 3)] if m["retour"] != "void" else [])
    if m["const"]:  # une méthode const est un nœud PUR : pas de broche d'exécution
        bp_entrees, bp_sorties = bp_entrees[1:], bp_sorties[1:]
    return {"cpp": cpp, "angelscript": ang, "python": py, "lua": lua,
            "blueprint": {"noeud": m["nom"], "entrees": bp_entrees, "sorties": bp_sorties, "pur": m["const"]}}


def _champ(classe: str, c: Dict) -> Dict:
    return {"nom": c["nom"], "doc": c["doc"],
            "cpp": "%s %s::%s" % (c["type"], classe, c["nom"]),
            "angelscript": "%s %s" % (_traduire(c["type"], 0), c["nom"]),
            "python": "%s: %s" % (c["nom"], _traduire(c["type"], 1)),
            "lua": "%s  -- %s" % (c["nom"], _traduire(c["type"], 2)),
            "blueprint": {"lire": "Lire %s" % c["nom"], "ecrire": "Écrire %s" % c["nom"],
                          "type": _traduire(c["type"], 3)}}


def Reference(ir: Dict) -> Dict:
    pages, refus = [], []
    for t in ir["types"]:
        try:
            pages.append({"type": t["nom"], "espace": ir["espace"], "doc": t["doc"],
                          "champs": [_champ(t["nom"], c) for c in t["champs"]],
                          "methodes": [dict(nom=m["nom"], doc=m["doc"], **_signatures(t["nom"], m))
                                       for m in t["methodes"]]})
        except _TypeInconnu as e:
            refus.append({"type": t["nom"], "type_inconnu": str(e)})
    return {"module": ir["espace"], "version": 1, "pages": pages, "refus": refus}


def Ecrire(chemin: str, texte: str) -> None:
    """Écrit en UTF-8, fins de ligne « \\n », sans toucher un fichier déjà identique (deux passes = 0 écriture)."""
    if os.path.isfile(chemin):
        with open(chemin, "r", encoding="utf-8", newline="") as f:
            if f.read() == texte:
                return
    dossier = os.path.dirname(chemin)
    if dossier:
        os.makedirs(dossier, exist_ok=True)
    with open(chemin, "w", encoding="utf-8", newline="\n") as f:
        f.write(texte)


def ReferenceJson(ir: Dict) -> str:
    return json.dumps(Reference(ir), ensure_ascii=False, indent=1)


def IrJson(ir: Dict) -> str:
    return json.dumps(ir, ensure_ascii=False, indent=1)

# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
# -*- coding: utf-8 -*-
"""
Banc de `jenga docs api` (25/11/2026) : NkVector.h donne TOUTES ses méthodes publiques, et une méthode retirée de
l'en-tête disparaît de la page.

Deux compteurs sans code commun :
  - le produit : clang (DocsApi.Extraire), puis la page Markdown (DocsApi.RendreMarkdown) ;
  - le témoin : un relevé maison sur le texte de l'en-tête (commentaires et chaînes retirés, profondeur des
    accolades, sections public/private), écrit ici sans rien importer de DocsApi.

Critères :
  1. les NOMS des membres fonctions publics (méthodes, constructeurs, destructeur, opérateurs) sont les mêmes des
     deux côtés, et leur NOMBRE de déclarations aussi (les surcharges comptent) ;
  2. la page de NkVector porte un titre « ### <nom> » pour chacun ;
  3. NkVector.h copié avec une méthode retirée (ShrinkToFit, déclaration et commentaire) : elle disparaît de
     api.json ET de la page ; les autres restent.
  4. la commande entière (`python -m Jenga docs api`) rend 0 et écrit api.json et la page.
  5. (24/12) une ligne de bloc qui finit par « à » garde son « à » et tout le résumé reste en UTF-8.
  6. (24/12) la ligne « // AUTEUR : » en tête et la balise @author du bloc @file ne changent ni le résumé du
     fichier ni celui du bloc (empreintes de traduction stables).
Contre-épreuves (--contre-epreuve) : chacune doit rendre le banc ROUGE :
  a. l'extracteur oublie les méthodes modèles (template) ;
  b. le rendu oublie un membre dans la page ;
  c. le témoin réclame une méthode qui n'existe pas ;
  d. l'analyse ne protège plus l'octet A0 (« à ») ;
  e. le cartouche ne saute plus la ligne d'auteur.

Usage : py -3 tests/banc_docs_api.py [--racine <dossier du dépôt Nkentseu>] [--contre-epreuve]
Le dépôt lu : --racine, sinon la variable JENGA_BANC_RACINE, sinon le dossier « Nkentseu » voisin de celui de Jenga.
Il est seulement lu.
Code 0 si vert (et, avec --contre-epreuve, si les trois mutations rougissent), 1 sinon.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI.parent))
from Jenga.Commands import DocsApi  # noqa: E402

REL_VECTOR = "Kernel/Foundation/NKContainers/src/NKContainers/Sequential/NkVector.h"
FONCTIONS = ("methode", "constructeur", "destructeur", "conversion")


# ------------------------------------------------------------------------------------------ le témoin (maison)
def SansCommentaires(t: str) -> str:
    sortie = []
    i, n = 0, len(t)
    while i < n:
        if t.startswith("//", i):
            j = t.find("\n", i)
            i = n if j < 0 else j
        elif t.startswith("/*", i):
            j = t.find("*/", i + 2)
            sortie.append(" ")
            i = n if j < 0 else j + 2
        elif t[i] in "\"'":
            q = t[i]
            j = i + 1
            while j < n and t[j] != q:
                j += 2 if t[j] == "\\" else 1
            sortie.append(q + q)
            i = j + 1
        else:
            sortie.append(t[i])
            i += 1
    return "".join(sortie)


def ReleveTemoin(texte: str, classe: str) -> list:
    """Les déclarations de fonctions membres PUBLIQUES de `classe`, lues au texte : liste de noms (un par
    déclaration, surcharges comprises)."""
    t = SansCommentaires(texte)
    t = re.sub(r"^[ \t]*#.*$", "", t, flags=re.M)          # directives du préprocesseur
    m = re.search(r"\bclass\s+(?:[A-Z][A-Z0-9_]*\s+)*" + classe + r"\b[^;{]*\{", t)   # macro d'export permise
    if not m:
        return []
    i = m.end()
    prof = 1
    instr = []                                               # le texte de l'instruction courante, au niveau 1
    acces = "private"
    noms = []

    def finir(s: str):
        nonlocal acces
        s = s.strip()
        while True:
            ma = re.match(r"^(public|private|protected)\s*:(?!:)\s*", s)
            if not ma:
                break
            acces = ma.group(1)
            s = s[ma.end():]
        if not s or acces != "public":
            return
        if re.match(r"^(using|typedef|friend|static_assert|enum|class|struct|union)\b", s):
            return
        s = re.sub(r"\b[A-Z][A-Z0-9_]{2,}\s*\([^()]*\)", " ", s)   # macros à parenthèses (NKENTSEU_DEPRECATED(...))
        s = re.sub(r"^template\s*<[^()]*?>\s*(?=[A-Za-z~\[])", "", s)
        mo = re.search(r"\boperator\s*(\(\)|\[\]|[^\s(]+|\s+[A-Za-z_][A-Za-z0-9_ ]*?)\s*\(", s)
        if mo:
            noms.append("operator" + mo.group(1).strip() if not mo.group(1).startswith(" ") else
                        "operator " + mo.group(1).strip())
            return
        mf = re.search(r"(~?[A-Za-z_][A-Za-z0-9_]*)\s*\(", s)
        if not mf:
            return
        avant = s[:mf.start()]
        if "=" in avant:                                    # un champ initialisé, pas une fonction
            return
        noms.append(mf.group(1))

    n = len(t)
    while i < n and prof > 0:
        c = t[i]
        if c == "{":
            if prof == 1:
                finir("".join(instr))
                instr = []
            prof += 1
        elif c == "}":
            prof -= 1
            if prof == 1:
                instr = []
                # « } ; » éventuel après un corps : rien à faire
        elif prof == 1:
            if c == ";":
                finir("".join(instr))
                instr = []
            elif c == ":" and re.search(r"(public|private|protected)\s*$", "".join(instr)) and t[i + 1] != ":":
                instr.append(c)
                finir("".join(instr))
                instr = []
            else:
                instr.append(c)
        i += 1
    return noms


# ------------------------------------------------------------------------------------------ le produit
def Inclusions(racine: Path) -> list:
    ds = []
    for couche in ("Foundation", "System"):
        for mod in sorted((racine / "Kernel" / couche).glob("*")):
            for sous in ("src", "pch"):
                if (mod / sous).is_dir():
                    ds.append(mod / sous)
    return ds


def Produit(entete: Path, base: Path, racine: Path, sortie: Path):
    clang = DocsApi.TrouverClang()
    api = DocsApi.Extraire([entete], base, Inclusions(racine), clang)
    api["projet"] = "NKContainers"
    pages = DocsApi.RendreMarkdown(api, sortie)
    page = next(p for p in pages if p.name == "nkentseu_NkVector.md")
    noms = [s["nom"] for s in api["symboles"]
            if s["nature"] in FONCTIONS and s.get("parent") == "nkentseu::NkVector"]
    return noms, page.read_text(encoding="utf-8"), api


def Comparer(temoin: list, produit: list, page: str, etiquette: str) -> list:
    fautes = []
    st, sp = sorted(set(temoin)), sorted(set(produit))
    if st != sp:
        fautes.append(f"[{etiquette}] noms différents : témoin seul {sorted(set(st) - set(sp))}, "
                      f"produit seul {sorted(set(sp) - set(st))}")
    if len(temoin) != len(produit):
        fautes.append(f"[{etiquette}] nombre de déclarations : témoin {len(temoin)}, produit {len(produit)}")
    absents = [x for x in sorted(set(temoin)) if not re.search(r"^### " + re.escape(x) + r"$", page, re.M)]
    if absents:
        fautes.append(f"[{etiquette}] absents de la page : {absents}")
    return fautes


def RetirerMethode(texte: str, nom: str) -> str:
    """Retire la déclaration de `nom` (sans paramètre) et son bloc de commentaire, dans une copie."""
    m = re.search(r"^[ \t]*(?:[A-Za-z_][\w:<>&* ]*\s+)?" + nom + r"\s*\(\s*\)", texte, re.M)
    if not m:
        raise SystemExit(f"méthode {nom} introuvable dans la copie")
    debut = texte.rfind("/**", 0, m.start())
    if texte.find("*/", debut) > m.start():
        debut = m.start()
    # fin : le « ; » ou l'accolade fermante du corps (accolades comptées)
    i = m.end()
    while texte[i] not in "{;":
        i += 1
    if texte[i] == "{":
        prof = 0
        while True:
            if texte[i] == "{":
                prof += 1
            elif texte[i] == "}":
                prof -= 1
                if prof == 0:
                    break
            i += 1
    return texte[:debut] + texte[i + 1:]


# ------------------------------------------------------------------------------------------ le banc
def Banc(racine: Path, mutation: str = "") -> list:
    fautes = []
    vec = racine / REL_VECTOR
    texte = vec.read_bytes().decode("utf-8")
    temoin = ReleveTemoin(texte, "NkVector")
    if mutation == "temoin_fantome":
        temoin = temoin + ["Fantome"]
    with tempfile.TemporaryDirectory(prefix="banc_docs_api_") as tmp:
        tmp = Path(tmp)
        produit, page, api = Produit(vec, racine / "Kernel/Foundation/NKContainers", racine, tmp / "md")
        print(f"  témoin : {len(temoin)} déclarations, {len(set(temoin))} noms ; produit : {len(produit)} "
              f"déclarations, {len(set(produit))} noms")
        fautes += Comparer(temoin, produit, page, "NkVector.h")

        # 3. une méthode retirée disparaît
        copie_dir = tmp / "copie" / "NKContainers" / "Sequential"
        copie_dir.mkdir(parents=True)
        copie = copie_dir / "NkVector.h"
        mut = RetirerMethode(texte, "ShrinkToFit")
        copie.write_bytes(mut.encode("utf-8"))
        temoin2 = ReleveTemoin(mut, "NkVector")
        produit2, page2, _ = Produit(copie, tmp / "copie", racine, tmp / "md2")
        if "ShrinkToFit" in produit2 or re.search(r"^### ShrinkToFit$", page2, re.M):
            fautes.append("[retrait] ShrinkToFit retirée de l'en-tête est encore dans api.json ou la page")
        if "ShrinkToFit" not in produit or "ShrinkToFit" not in temoin:
            fautes.append("[retrait] ShrinkToFit absente de l'original : le retrait ne prouve rien")
        if len(produit2) != len(produit) - 1:
            fautes.append(f"[retrait] attendu {len(produit) - 1} déclarations après retrait, lu {len(produit2)}")
        fautes += Comparer(temoin2, produit2, page2, "copie sans ShrinkToFit")
    return fautes


def CommandeEntiere(racine: Path) -> list:
    with tempfile.TemporaryDirectory(prefix="banc_docs_cmd_") as tmp:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ICI.parent)
        r = subprocess.run([sys.executable, "-m", "Jenga", "docs", "api", "--project", "NKContainers", "--entete",
                            "*NkVector.h", "--output", tmp], cwd=str(racine), env=env, capture_output=True)
        api = Path(tmp) / "NKContainers" / "api.json"
        page = Path(tmp) / "NKContainers" / "markdown" / "nkentseu_NkVector.md"
        if r.returncode != 0 or not api.exists() or not page.exists():
            return [f"[commande] code {r.returncode}, api.json {api.exists()}, page {page.exists()}"]
        a = json.loads(api.read_text(encoding="utf-8"))
        if a.get("schema") != DocsApi.SCHEMA:
            return ["[commande] schéma inattendu"]
    return []


def ResumeA() -> list:
    """Critère 5 : « voilà » en fin de ligne de bloc (octets C3 A0 ; A0 est une espace en latin-1)."""
    import tempfile
    src = "/**\n * @brief Rend la valeur la plus proche, voil\u00e0\n *        tout ce qu'il faut.\n */\n"
    with tempfile.NamedTemporaryFile(delete=False, suffix=".h") as f:
        f.write(src.encode("utf-8"))
    try:
        texte = DocsApi._TexteOctets(Path(f.name))
        brief = DocsApi._ReparerUtf8(dict(DocsApi.AnalyserDoc(texte[:texte.index("*/") + 2])))["brief"]
    finally:
        os.unlink(f.name)
    attendu = "Rend la valeur la plus proche, voil\u00e0 tout ce qu'il faut."
    return [] if brief == attendu else [f"résumé abîmé par « à » en fin de ligne : {ascii(brief)}"]


def ResumeAuteur() -> list:
    """Critère 6 : la ligne d'auteur et @author ne changent aucun résumé."""
    auteur = "// AUTEUR : TEUGUIA TADJUIDJE Rodolf S\u00e9deris \u2014 Rihen\n"
    fautes = []
    for texte in ("// =====\n// NkX.h\n// R\u00f4le du fichier.\n#pragma once\n",
                  "// NkX.h \u2014 r\u00f4le du fichier\n// suite\n#pragma once\n",
                  "/**\n * @file    x.h\n * @brief   Un fichier.\n */\n#pragma once\n"):
        avec = auteur + texte.replace(" * @file    x.h\n",
                                      " * @file    x.h\n * @author  TEUGUIA TADJUIDJE Rodolf S\u00e9deris\n")
        if DocsApi._BriefFichier(texte) != DocsApi._BriefFichier(avec):
            fautes.append(f"résumé de fichier changé par l'auteur : {DocsApi._BriefFichier(texte)!r} -> "
                          f"{DocsApi._BriefFichier(avec)!r}")
    bloc = "/**\n * @brief Un fichier\n *        sur deux lignes.\n * @author TEUGUIA TADJUIDJE Rodolf S\u00e9deris\n */"
    if DocsApi.AnalyserDoc(bloc)["brief"] != "Un fichier sur deux lignes.":
        fautes.append("@author entre dans le résumé du bloc")
    return fautes


def TrouverRacine(explicite: str) -> Path:
    """Le dépôt Nkentseu à lire : l'argument, puis JENGA_BANC_RACINE, puis le voisin du dépôt de Jenga."""
    donne = explicite or os.environ.get("JENGA_BANC_RACINE", "")
    racine = Path(donne) if donne else ICI.parent.parent / "Nkentseu"
    if not (racine / REL_VECTOR).is_file():
        raise SystemExit(f"banc_docs_api : {REL_VECTOR} absent sous {racine} ; "
                         "donner --racine <dossier du dépôt Nkentseu> ou JENGA_BANC_RACINE")
    return racine.resolve()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--racine", default="")
    ap.add_argument("--contre-epreuve", action="store_true")
    a = ap.parse_args()
    racine = TrouverRacine(a.racine)
    print("banc_docs_api : NkVector.h")
    fautes = Banc(racine) + CommandeEntiere(racine) + ResumeA() + ResumeAuteur()
    for f in fautes:
        print("  ROUGE " + f)
    vert = not fautes
    print("VERT" if vert else "ROUGE")
    if not a.contre_epreuve:
        return 0 if vert else 1

    ok = True
    # a. l'extracteur oublie les méthodes modèles
    orig = DocsApi._Lecteur._noeud

    def sans_modeles(self, n, espace, parent, acces, modele):
        if n.get("kind") == "FunctionTemplateDecl" and parent is not None:
            self._consommer(n)
            return None
        return orig(self, n, espace, parent, acces, modele)

    DocsApi._Lecteur._noeud = sans_modeles
    fa = Banc(racine)
    DocsApi._Lecteur._noeud = orig
    print(f"contre-épreuve a (extracteur sans modèles) : {'ROUGE, attendu' if fa else 'VERTE : le banc ne voit rien'}")
    ok &= bool(fa)
    # b. le rendu oublie un membre
    orig_b = DocsApi._BlocMembre

    def bloc_oublieux(s):
        return [] if s.get("nom") == "Reserve" else orig_b(s)

    DocsApi._BlocMembre = bloc_oublieux
    fb = Banc(racine)
    DocsApi._BlocMembre = orig_b
    print(f"contre-épreuve b (page sans Reserve) : {'ROUGE, attendu' if fb else 'VERTE : le banc ne voit rien'}")
    ok &= bool(fb)
    # c. le témoin réclame un fantôme
    fc = Banc(racine, mutation="temoin_fantome")
    print(f"contre-épreuve c (témoin avec un fantôme) : {'ROUGE, attendu' if fc else 'VERTE : le banc ne voit rien'}")
    ok &= bool(fc)
    # d. sans la protection des octets 0x85 et 0xA0
    orig_d = DocsApi._PROTEGE
    DocsApi._PROTEGE = {}
    fd = ResumeA()
    DocsApi._PROTEGE = orig_d
    print(f"contre-épreuve d (« à » non protégé) : {'ROUGE, attendu' if fd else 'VERTE : le banc ne voit rien'}")
    ok &= bool(fd)
    orig_e = DocsApi._LIGNE_AUTEUR
    DocsApi._LIGNE_AUTEUR = re.compile(r"(?!)")
    fe = ResumeAuteur()
    DocsApi._LIGNE_AUTEUR = orig_e
    print(f"contre-épreuve e (ligne d'auteur prise pour le cartouche) : {'ROUGE, attendu' if fe else 'VERTE : le banc ne voit rien'}")
    ok &= bool(fe)
    print("CONTRE-ÉPREUVES : " + ("toutes rouges, comme attendu" if ok else "AU MOINS UNE NE ROUGIT PAS"))
    return 0 if (vert and ok) else 1


if __name__ == "__main__":
    sys.exit(main())

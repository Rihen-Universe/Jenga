#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
"""
jenga reflet — la réflexion SANS MACRO d'un en-tête C++ (25/11/2026).

    jenga reflet <entete.h> --espace <ns> [--sortie <dossier>] [--inclure <chemin_vu_par_le_.inl>]
                 [--ecs] [--reference] [--ir] [-I <dossier>]... [--libclang <libclang.dll>] [--verifier]

Écrit <sortie>/<nom>.reflet.gen.inl (et, sur demande, <nom>.reference.json, <nom>.nkapi.json). Un fichier
déjà identique n'est pas réécrit. --verifier n'écrit rien : code 1 si un fichier à jour DIFFÉRERAIT (pour la CI :
le code généré suit l'en-tête). Le moteur : Jenga/Core/Reflet.py.
"""
import argparse
import os
import sys
from typing import List

from ..Core import Reflet


class RefletCommand:
    """Génère la réflexion (NKReflection, et NKECS avec --ecs) d'un en-tête C++ sans macro."""

    @staticmethod
    def Execute(args: List[str]) -> int:
        p = argparse.ArgumentParser(prog="jenga reflet",
                                    description="Réflexion SANS MACRO d'un en-tête C++ (NKReflection, NKECS).")
        p.add_argument("entete", help="l'en-tête à lire")
        p.add_argument("--espace", required=True, help="l'espace de noms dont les types sont lus")
        p.add_argument("--sortie", default=None, help="dossier de sortie (défaut : celui de l'en-tête)")
        p.add_argument("--inclure", default=None,
                       help="le chemin d'inclusion de l'en-tête vu depuis le .inl (défaut : son nom)")
        p.add_argument("--ecs", action="store_true", help="chaque type devient aussi un composant NKECS nommé")
        p.add_argument("--reference", action="store_true", help="écrit aussi la référence (5 syntaxes, JSON)")
        p.add_argument("--ir", action="store_true", help="écrit aussi la description lue (.nkapi.json)")
        p.add_argument("-I", dest="inclusions", action="append", default=[], help="dossier d'inclusion pour la lecture")
        p.add_argument("--libclang", default=None, help="chemin de libclang (sinon NK_LIBCLANG, puis les usuels)")
        p.add_argument("--verifier", action="store_true", help="n'écrit rien ; code 1 si une sortie différerait")
        # (26/11/2026) les composants DÉJÀ déclarés du moteur (NK_COMPONENT) : leurs champs seulement
        p.add_argument("--composants", action="store_true",
                       help="les types de NK_COMPONENT(...) de l'en-tête : leurs champs, reliés au composant existant")
        p.add_argument("--nom", default=None, help="le nom des fonctions émises (défaut : l'espace ; --composants : "
                                                   "le nom de l'en-tête)")
        p.add_argument("-D", dest="definitions", action="append", default=[], help="une définition pour la lecture")
        o = p.parse_args(args)

        entete = os.path.abspath(o.entete)
        if not os.path.isfile(entete):
            print("jenga reflet : en-tête absent : %s" % entete, file=sys.stderr)
            return 1
        base = os.path.basename(entete)
        racine = os.path.splitext(base)[0]
        sortie = os.path.abspath(o.sortie) if o.sortie else os.path.dirname(entete)
        try:
            ir = Reflet.Lire(entete, o.espace, o.inclusions, o.libclang, o.composants, o.definitions)
            if o.composants:
                # une unité de compilation (.cpp), pas un .inl : voir EmettreComposants
                fichiers = [(os.path.join(sortie, racine + ".reflet.gen.cpp"),
                             Reflet.EmettreComposants(ir, o.inclure or base, base, o.nom or racine))]
                for n in ir.get("composants_non_lus", []):
                    print("jenga reflet : composant NON LU : %s (NK_COMPONENT sans définition dans l'espace %s)"
                          % (n, o.espace))
            else:
                fichiers = [(os.path.join(sortie, racine + ".reflet.gen.inl"),
                             Reflet.Emettre(ir, o.inclure or base, base, o.ecs))]
            if o.reference:
                fichiers.append((os.path.join(sortie, racine + ".reference.json"), Reflet.ReferenceJson(ir)))
            if o.ir:
                fichiers.append((os.path.join(sortie, racine + ".nkapi.json"), Reflet.IrJson(ir)))
        except Reflet.RefletErreur as e:
            print("jenga reflet : %s" % e, file=sys.stderr)
            return 1
        ignores = [(t["nom"], i) for t in ir["types"] for i in t.get("ignores", [])]
        for t, i in ignores:
            print("jenga reflet : non lié : %s::%s::%s (%s)" % (o.espace, t, i["nom"], i["raison"]))
        ecarts = 0
        for chemin, texte in fichiers:
            actuel = None
            if os.path.isfile(chemin):
                with open(chemin, "r", encoding="utf-8", newline="") as f:
                    actuel = f.read()
            if o.verifier:
                if actuel != texte:
                    print("jenga reflet : PAS À JOUR : %s" % chemin)
                    ecarts += 1
                continue
            if actuel == texte:
                print("jenga reflet : à jour : %s" % chemin)
            else:
                Reflet.Ecrire(chemin, texte)
                print("jenga reflet : écrit : %s" % chemin)
        print("jenga reflet : %d type(s) lu(s) dans %s (espace %s)" % (len(ir["types"]), base, o.espace))
        # Contre-épreuve (tests/test_reflet.py) : JENGA_MUTATION=reflet-verifier-muet ne rend jamais l'écart.
        if os.environ.get("JENGA_MUTATION", "") == "reflet-verifier-muet":
            return 0
        return 1 if ecarts else 0

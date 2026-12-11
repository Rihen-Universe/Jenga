#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Source UNIQUE de vérité des métadonnées du package Jenga.

Modèle éditeur → produit :
  - **Rihen** est l'entreprise / l'éditeur (PUBLISHER / AUTHOR).
  - **Jenga** est l'un de ses produits (le nom du logiciel de build).

⚠️ Pour changer la version OU l'éditeur, ne modifier QUE ce fichier. Tout le
reste lit ces valeurs :
  - Jenga/__init__.py        (réexporte __version__, __author__)
  - pyproject.toml           ([tool.setuptools.dynamic] version = attr Jenga._version.__version__)
  - Jenga/Commands/Info.py, Core/Daemon.py, Core/Variables.py,
    Core/JengaConfig.py, Utils/Display.py, Core/IDEConfigurator.py  (import)
  - Jenga/Commands/Package.py (éditeur par défaut des installeurs MSI/EXE/DEB)
  - scripts/build_examples_archive.py, .github/workflows/release.yml
    (lisent ce fichier par parsing)

Ce module est volontairement minimal et SANS import : il peut être lu très
tôt et par n'importe quel sous-module sans risque d'import circulaire.
"""

# Version du produit Jenga.
# 2.2.0 (2026-08-11) : frameworks() Apple par PROJET et par FILTRE (avant :
# toolchain seulement, perdus en silence au niveau projet) + builder iOS
# direct réparé (init _GetMinimumVersion, packaging Info.plist) — première
# chaîne complète compile+link+bundle iOS/macOS prouvée en CI GitHub Actions.
# 2.5.0 (2026-09-04) : dutc/dute acceptent une liste blanche `allow=[...]`
# (politique de tests par PROJET) et --force traverse jusqu'au Builder
# (jenga test/run --force, jenga build --force-tests).
# 2.6.0 (2026-09-04) : le runner de test/run met le bin de la chaine en tete
# du PATH et DIT un binaire qui n'a pas demarre (DLL manquante, 127) ;
# testownmain() — la suite fournit son main, deux main() sont refuses.
# 2.6.1 (2026-09-04) : test() rend le projet courant (plusieurs suites par
# projet, les mots apres le bloc s'appliquent au parent) ; un mot du DSL hors
# de sa portee se refuse en nommant le mot et la ligne.
# 2.6.2 (2026-09-04) : `%{Projet.location}` se resout sous `with filter(...)`
# (formes filtrees expansees au chargement, ResolveProjectPath expanse avant
# de resoudre) et lit une location absolue en espace mono-fichier.
# 2.6.3 (2026-09-08) : `jenga kit` extrait un kit redistribuable d'un
# workspace (fermeture transitive des modules, en-tetes publics,
# bibliotheques construites, fichier de configuration charge par
# useconfig()) ; l'evaluateur de filtres traite &&, || et ! -- sans quoi
# un kit Windows sortait sans user32 ni gdi32.
# 2.7.0 (2026-09-10) : binaires universels Apple. `macosarchs([...])` et
# `iosarchs([...])` compilent une fois PAR architecture puis assemblent avec
# `lipo` — equivalent Apple de androidabis/harmonyabis. Sans eux, un
# executable macOS ne tournait que sur la moitie du parc, Apple Silicon OU
# Intel. Corrige au passage un defaut latent : l'edition de liens macOS ne
# recevait pas `-arch`, ce qui ne se voyait que le jour ou l'on croise les
# architectures. La chaine d'outils HarmonyOS s'enregistre desormais toute
# seule apres `jenga install harmony-sdk` (la branche installait le SDK sans
# jamais appeler `_UpsertToolchains`, donc aucune construction HarmonyOS ne
# demarrait). `jenga kit` emporte les dossiers de bibliotheques externes au
# workspace.
# 2.8.0 (2026-09-10) : signature des applications de BUREAU. Android et iOS
# avaient la leur, Windows/macOS/Linux non, et cela se payait : Defender met en
# quarantaine les executables sans auteur connu. windowssign(),
# macossign()+macosnotaryprofile(), linuxsign() ; `jenga sign --platform <os>
# --file A --file B`. Les trois systemes ne font PAS la meme chose : Windows et
# macOS ecrivent la signature dans le fichier, Linux n'a aucun equivalent ELF
# et publie des signatures detachees .asc plus un SHA256SUMS. Les secrets
# viennent de JENGA_WINDOWS_CERT_PASSWORD et JENGA_GPG_PASSPHRASE, jamais du
# .jenga, et rien de secret n'est journalise.
# 2.8.1 (2026-09-23) : ccache/sccache se place DEVANT le compilateur au lieu de
# le remplacer. Avec ccache dans le PATH, toute compilation GCC/Clang echouait
# sur « ccache: unknown option -- g » : g++ avait disparu de la commande et
# ccache lisait les drapeaux du compilateur comme les siens.
# 2.8.2 (2026-09-24) : Android. libc++_shared.so empaquetee quand un .so en
# depend (lu dans DT_NEEDED) -- l'app mourait au lancement sur un vrai
# telephone. EGL/GLESv2 ne sont plus lies d'office : seuls -llog et -landroid,
# exiges par la colle NativeActivity. `jenga deploy` nomme la cause d'un echec
# d'installation. Le code de retour de prebuild/postbuild arrete le projet.
# 2.8.3 (2026-09-24) : Windows. La detection automatique fouille aussi
# C:\msys64\{ucrt64,clang64,mingw64}\bin apres le PATH (MSYS2_ROOT pour une
# autre racine), et ar/ld sont pris a cote du compilateur retenu. « No suitable
# toolchain found » liste desormais chaque candidat et la raison de son rejet.
# 2.8.4 (2026-09-24) : `jenga gen` reconstruit contre les vrais outils. CMake
# (chemins « \ » refuses, OBJC exige), Visual Studio (v143 en dur : MSB8020
# sous VS 2026 ; GUID divergents), Makefile (chemin mange par le shell) et
# Android.mk (ni -llog ni colle NativeActivity ; minsdk ignore) ne
# construisaient plus. Nouveau : --compile-commands, capture des commandes
# reelles du build.
# 2.8.5 (2026-09-27) : le diagnostic de binaire VERROUILLE ne devine plus. Il
# NOMME le tenant (Restart Manager), ATTEND quand c'est un tiers -- antivirus,
# indexeur, assistant d'editeur relachent seuls -- et echoue tout de suite quand
# c'est une execution de la cible, qui ne se fermera pas d'elle-meme. L'ancien
# message affirmait « une execution precedente tourne encore » et conseillait
# `taskkill` sur un binaire dont aucun processus n'existait : quarante minutes
# passees a chercher un coupable qui n'existait pas. Plafond d'attente reglable
# par JENGA_ATTENTE_VERROU (0 = echouer tout de suite, pour l'integration
# continue).
# 2.8.6 (2026-09-29) : VS Code et le C++. `jenga build` tient a jour
# Build/compile_commands.json et .vscode/c_cpp_properties.json -- regeneres
# quand un .jenga change OU quand la liste des sources change -- sans quoi
# l'extension C/C++ ne resolvait aucun #include (ni Ctrl+clic, ni definition).
# Corrige le strip JSONC, qui prenait `/*` DANS les chaines pour un
# commentaire : `"**/*.jenga", "**/*.py"` devenait `"***.py"`, et chaque build
# en ajoutait un dans settings.json (150 dans Nkentseu). Les restes sont purges.
# 2.8.7 (2026-09-30) : macOS, Linux et Web passent enfin les cxxflags()/cflags()
# d'un PROJET au compilateur (seul Windows le faisait) ; l'exemple 27 (NKWindow)
# recompile sur toutes les plateformes -- ses neuf backends suivent l'API a
# pointeurs, et Win32 livre ses evenements -- verifie sur un vrai Mac par la CI.
# 2.8.8 (2026-10-01) : macOS -- les frameworks des bibliotheques STATIQUES
# arrivent au lien de l'executable ; objcarc() (ARC sur les .m/.mm, eteint par
# defaut) ; clang-native designe le clang de l'hote ; un toolchain introuvable
# revient au defaut du build au lieu d'heriter du projet precedent. Verifie par
# la CI macOS de Nkentseu (Metal dans NKRenderer et NKCanvas).
# 2.8.14 (2026-10-06) : les sondes « ce compilateur repond-il ? » sont retenues 24 h
# (~/.jenga/cache/sondes_compilateurs.json), invalidees par l'executable, le PATH ou
# le temps ; un echec n'est jamais retenu. Un build sans rien a faire : 2,1 s -> 1,2 s.
# 2.8.15 (2026-10-07) : la signature de compilation ne porte plus la facon d'appeler jenga
# (cible demandee, action, verbose, no-daemon) : changer de cible ne recompile plus tout
# (380 fichiers sur le workspace Nkentseu). Le premier build apres la mise a jour recompile
# tout une derniere fois.
# `jenga info --json` decrit le workspace et ses projets pour un
# outil (inclusions suivies, variables et conditions resolues), derriere une ligne-repere
# et une valeur par ligne. NKCode en tire le graphe et l'architecture d'un workspace.
# 2.8.16 (2026-10-08) : la fiche d'identite de l'executable Windows (VERSIONINFO : editeur,
# produit, description, version, copyright ; appdescription, appcopyright, apppublisher au niveau
# du workspace). Le cache du Jenga embarque surveille aussi les fichiers INCLUS (un include
# corrige n'etait pas relu). CLANG_MINGW_CC/CXX valent pour la detection automatique.
# 2.8.17 (2026-10-08) : « quel compilateur, quelle bibliotheque C++ ». Une chaine PAR
# compilateur installe (msys2-ucrt64-clang, msys2-ucrt64-gcc, msys2-clang64, llvm-mingw...),
# et `jenga info` dit le compilateur et la bibliotheque C++ de chacune. Un lien manque parce
# que libc++ et libstdc++ (ou clang et gcc) sont melanges est EXPLIQUE. Un kit dit ce qu'il
# exige (kitrequire) et refuse une configuration qu'il ne contient pas (builderror), au lieu
# de centaines de symboles introuvables. Chaque compilateur tourne avec son dossier en tete.
# 2.8.19 (2026-10-13) : six retours de terrain. Un compilateur ou un editeur de liens mort sans
# ecrire une ligne ne laisse plus un cadre d'erreur vide : la commande, le code de retour et ce
# qu'il veut dire. `--toolchain` vaut pour run, rebuild, test, gdb et clean. `run` et `gdb` sans
# `--platform` prennent la machine hote, comme `build` (sous Linux et macOS ils cherchaient un
# .exe). Jenga vit sans flux standard (sys.stdout None). Le compilateur d'un NKCode present sur
# la machine est trouve (JENGA_NKCODE_DIR, emplacement.cfg, installateur). Un kit refuse faute
# de chaine qui lie sa bibliotheque C++ dit quoi faire.
# 2.9.0 (2026-10-14) : un kit se charge ou qu'il soit sur la machine. loadkit("R3D") ou
# loadkit("D:/Kits/R3D") ; un nom se cherche a cote du .jenga qui appelle, dans kitpaths(...),
# dans JENGA_KITS, dans le dossier de kits de l'utilisateur, puis a la racine du workspace.
# findkit() cherche sans charger. `jenga kit` conseille loadkit avec le chemin absolu du kit,
# et `jenga kit --build` passe le fichier du workspace a chaque construction. Rien ne casse :
# useconfig() et les kits deja livres restent valables (d'ou y, pas x : regle du 12/10).
# 2.10.0 (2026-10-22) : la famille du compilateur suit `--toolchain` (gcc ne recoit plus `-include-pch`
# quand clang est aussi installe) ; `jenga run` propose `--args` quand le projet et --target se
# contredisent ; les objets orphelins (source retiree ou renommee) sont retires apres un lien reussi, la
# cible ne passe plus pour a jour, une archive statique se refait de zero ; `jenga clean --taille` dit la
# place prise par configuration et plateforme, sans rien supprimer. y et non z (regle du 12/10) :
# `clean --taille` est une fonction nouvelle ; rien ne casse l'existant.
# 2.10.1 (2026-11-05) : `jenga kit` range chaque ABI dans son dossier et `jenga package` accepte une liste
# d'ABI pour Android et HarmonyOS ; iOS ne supprime plus le bundle .app quand il est deja la sortie ; le mot
# de passe de signature Android peut venir d'un fichier ou d'une variable d'environnement.
# 2.10.2 (2026-11-06) : `jenga package --abi` fait un APK universel avec libc++_shared.so dans chaque ABI ;
# `jenga deploy --run` lance vraiment l'application, choisit une ABI que l'appareil accepte et le dit ;
# HarmonyOS : `jenga package` passe par la construction, HAP universel sans --target, deploy sur l'emulateur
# (hdc tconn, ABI lue, aa start) ; une construction s'arrete proprement (Core/Cancel.py, code 130).
# 2.10.3 (2026-11-07) : Android et HarmonyOS, chaque architecture hors arm64 a son dossier de sortie
# (Release-Android-x86_64 : x86_64 n'ecrase plus arm64), et `jenga kit` suit la meme regle ; `harmonykeypwd`
# accepte `env:` et `file:` ; la detection des toolchains indexe le PATH (FastWhich), deux fois plus rapide.
# 2.11.0 (2026-11-18) : le mode interactif ecrit ce qu'on lui repond. `jenga file -i` (et `--src/--def...`)
# modifie le fichier qui DECLARE le projet (un projet `--separate` vit dans son .jenga, plus « Project block
# not found ») ; `jenga workspace -i` ecrit le compilateur prefere (mot nouveau prefercompiler, lu au choix
# de la chaine) et active Unitest quand on repond oui ; `jenga project -i` respecte « Create starter files? »
# non. y et non z (regle du 12/10) : prefercompiler est une fonction nouvelle ; rien ne casse l'existant.
# 2.12.0 (2026-12-02) : l'objet et sa signature s'ecrivent en tout ou rien. Le compilateur ecrit un objet
# provisoire (<objet>.jenga_tmp, et son .d) ; Jenga ecrit la signature, puis renomme l'objet. Un arret (le
# bouton « Arreter » de NKCode, le fichier drapeau, un arret brutal) laisse au pire un objet absent, que la
# construction suivante recompile. y et non z (decision du 02/12) : le comportement de l'arret change.
# 2.12.1 (2026-12-11) : un PCH et des objets faits par une AUTRE chaine ne passent plus pour frais. Chaque
# dossier d'objets porte un temoin (chaine.jenga_chaine : nom, compilateur, --version) ; s'il differe, le PCH et
# les objets de ce projet sont refaits. `clean --project X` dit les dependances qu'il ne nettoie pas.
# z (correction) : rien ne change pour qui garde la meme chaine.
__version__ = "2.12.1"

# Éditeur / entreprise. Rihen édite Jenga. Utilisé comme valeur par défaut
# du publisher des installeurs (Manufacturer MSI, AppPublisher Inno, Maintainer
# DEB) quand le développeur ne fournit pas apppublisher() dans son .jenga.
__author__ = "Rihen"
__publisher__ = "Rihen"
__email__ = "rihen.universe@gmail.com"

# Changelog

Toutes les modifications notables de Jenga sont documentées ici.
Format inspiré de [Keep a Changelog](https://keepachangelog.com) ; versionnage [SemVer](https://semver.org).

**Ce que valent `x.y.z`** (règle du 12/10/2026, la même que pour NKCode) : `x` change quand quelque chose
peut casser l'existant ; `y` avance d'**un** pas quand une sortie apporte des fonctions nouvelles ; `z`
avance d'**un** pas par sortie de corrections. Le nombre ne compte ni les fonctions ni les corrections :
c'est le journal ci-dessous qui les dit. Quand `x` ou `y` augmente, les nombres à sa droite reviennent à
zéro. (La règle du 08/10/2026 faisait avancer `z` d'autant de pas que de corrections ; elle a été
abandonnée le 12/10 : un numéro qui saute de cinq inquiète sans rien apprendre.)

## À venir (2.13.0 proposé : `y` avance, une fonction nouvelle ; numéro posé à l'intégration)

Les kits des cours (« il y a encore des défauts sur les kits », Rodolf, 11/12/2026).

- **`jenga kit --kit-version X.Y.Z`** (`Commands/Kit.py`) : le `.jenga` du kit porte `KIT_VERSION`, `KIT.txt` sa
  ligne « version », et le chargement écrit `[kit R3D 1.1.0] charge depuis <dossier>` (une fois par processus).
- **Un module, une origine** (`Commands/Kit.py`) : chaque kit porte l'empreinte (sha256) de ses archives. Deux kits
  qui donnent le même module (R3D et NKXR) : archives identiques, le second le saute (lien unique) ; différentes,
  la fonction d'usage refuse avec un message qui nomme les deux kits. Avant : NKCore lié deux fois, en silence.
- **Argument vide** (`Core/Builder.py`) : une valeur vide ou faite de guillemets (`""`, `' '`) dans links, libDirs,
  ldflags, cflags, cxxflags, includeDirs ou frameworks est retirée, avec un avertissement. clang 18 la prenait pour
  un fichier (« clang-18: no such file or directory: "" ») au lien du projet de tests.
- **Ligne de commande trop longue** (`Utils/Process.py`) : sous Windows, une bibliothèque de plusieurs centaines de
  fichiers dans un dossier au chemin long échouait sur « ar.exe : Command not found ». Les fichiers objets passent
  maintenant par un fichier de réponse (`@fichier`) dès que la ligne dépasse la limite, et l'erreur dit son vrai nom.
- **Sources en double** (`Core/Builder.py`) : un fichier cité deux fois par les motifs n'est compilé qu'une fois.
- **Module de kit dans `dependson`** (`Core/DependencyResolver.py`, `Core/Api.py`) : « unknown project 'NKCore' »
  dit maintenant que c'est un module de kit (loadkit puis fonction d'usage) et cite les kits chargés ; la
  dépendance inconnue jusqu'ici ignorée en silence à l'ordre de construction est signalée une fois.
- **Ordre de construction stable** (`Core/DependencyResolver.py`) : les successeurs du tri topologique sont pris
  dans l'ordre alphabétique, plus dans l'ordre d'un ensemble (hachage tiré au hasard par processus). Deux
  `jenga kit` de suite écrivent maintenant le même `.jenga`. Contre-épreuve `JENGA_MUTATION=ordre-instable`.
- **L'Android App Bundle du Google Play Store** (13/12/2026, NKORA publiable ; `Core/Builders/AndroidBundle.py`, neuf ;
  `Core/Builders/Android.py`, `Commands/Package.py`). `jenga package --type aab` faisait un AAB inutilisable :
  bundletool (absent du SDK) recevait un dossier au lieu d'un zip, le manifeste et les ressources en binaire au lieu du
  protobuf, et l'AAB était signé par apksigner, que Google refuse. Désormais Jenga écrit l'AAB lui-même :
  `aapt2 link --proto-format`, `BundleConfig.pb` qui demande l'alignement de 16 Ko, `native.pb` et `assets.pb` (sans
  eux, Google ne voit pas les ABI), le même contenu octet pour octet que `bundletool build-bundle` 1.18.1 des mêmes
  fichiers. Chaque `.so` 64 bits est vérifié sur 16 Ko (p_align des segments LOAD et règle RELRO de Google) : un `.so`
  mal aligné arrête le paquet. Signature par **jarsigner** (clé de téléversement ; `androidkeystorepass("env:NOM")`
  passe à `-storepass:env`, le mot de passe ne paraît nulle part), puis `jarsigner -verify`. Plusieurs ABI : un seul
  AAB (avant : refus). Avertissement si targetSdk < 36 (Google Play, depuis le 31/08/2026). Le chemin de l'APK n'est
  pas touché (l'AAB se fait dans `android-build-aab`). Banc `tests/test_android_bundle.py` (18), juge : bundletool
  1.18.1 (validate, dump config, build-apks) et zipalign -P 16 ; contre-épreuves `JENGA_MUTATION=aab-alignement-4k`
  (5 rouges) et `JENGA_MUTATION=aab-elf-sans-garde` (3 rouges).
- **Les bibliothèques Android de Maven, sans Gradle** (13/12/2026, la publicité dans Unkeny ; `Core/Builders/
  AndroidMaven.py`, neuf ; `Core/Builders/Android.py`, `Core/Builders/AndroidBundle.py`, `Core/Api.py`). Mots
  nouveaux `androidmaven([coordonnées])`, `androidmavenrepos([url])` et `androidmetadata({nom: valeur})` : les POM
  sont résolus avec leurs dépendances (Maven Google puis Maven Central, la version la plus haute gagne, parent, BOM
  importé, propriétés, intervalles, portées, optionnels, exclusions) ; cache hors git (`%LOCALAPPDATA%\Jenga\maven`,
  `JENGA_MAVEN_CACHE`), SHA-1 vérifié à chaque lecture ; les AAR donnent leurs jars, leurs ressources (couches
  `aapt2 link -R`, une classe R par bibliothèque), leurs manifestes (fusionnés : permissions, composants, requêtes,
  `${applicationId}`), leurs assets et leurs .so ; `LICENCES_TIERCES.txt` à côté du paquet. Le même contenu dans
  l'APK et dans l'AAB (sous `base/root/`, `base/assets/`, `base/lib/<abi>/`, les .so des bibliothèques vérifiés sur
  16 Ko). Sans `androidmaven`, rien ne change. Banc `tests/test_android_maven.py` (22, sur un faux Maven en
  127.0.0.1) ; contre-épreuves `JENGA_MUTATION=maven-sans-somme`, `maven-version-basse`, `maven-sans-fusion`,
  `maven-sans-transitif`, `maven-aab-sans-contenu`, `maven-aab-sans-lien` et `aab-elf-sans-garde`, toutes rouges.
- **Bancs** (dossier `Tests\agents_14-10\kits_correctifs_1\` du coordinateur) : banc_sources_doublon,
  banc_argument_vide (contre-épreuve `JENGA_MUTATION=arguments-vides`), banc_kit_doublon, banc_module_inconnu
  (rouges avec le Jenga d'avant), banc_ordre_stable (8 graines de hachage : 1 ordre ; mutation : 8 ordres).
- **`.jenga-typings` versionné** (`Core/IDEConfigurator.py`, `MigrateLegacyTypings`) : la migration vers
  `.jenga/typings` ne déplace plus que ce que git ne suit pas. Elle déplaçait aussi les fichiers versionnés
  (`.jenga-typings/jengaconfig.py` et `.pyi` de Nkentseu), qui paraissaient alors supprimés dans le dépôt après un
  `jenga build` ou un `jenga docs api`. Banc : `tests/test_dossier_jenga.py::test_migration_garde_les_fichiers_suivis_par_git`
  (un fichier suivi reste, intact, `git status` vide ; un fichier non suivi part) ; rouge avec le Jenga d'avant.

## v2.12.1 (2026-12-11)

`z` avance : une correction. Rien ne change pour qui garde la même chaîne de compilation.

### Un PCH fait par une autre chaîne ne passe plus pour frais

Construire le même arbre avec clang-mingw, puis msys2-ucrt64-clang ou host-clang, laissait dans
`Build/Obj/<config>/<Projet>/` l'en-tête précompilé de la chaîne précédente : il était jugé frais (seules les
dates comptaient), et le compilateur suivant rejetait chaque source (« PCH file ... uses an older format that is
no longer supported », 0 projet construit sur 22).

- **Corrigé** (`Core/Builder.py`) : chaque dossier d'objets porte un témoin `chaine.jenga_chaine` (nom de la
  chaîne, chemin du compilateur, sortie de `--version`, à défaut taille et date de l'exécutable). S'il diffère
  de la chaîne courante, le PCH et les objets de CE projet sont refaits, et un avertissement le dit. Un dossier
  d'avant le correctif (sans témoin) ne voit que son PCH refait. Le chemin `objdir` ne change pas.
- **`jenga clean --project X`** (`Commands/Clean.py`) dit les dépendances qu'il ne nettoie pas.
- **Bancs** : `tests/test_temoin_chaine.py` (5 tests, dont de vraies chaînes msys2-ucrt64-gcc puis host-clang) ;
  contre-épreuve `JENGA_MUTATION=chaine-ignoree` (3 tests rougissent). Suite : 366 passés, 3 ignorés, avant et après.

## v2.12.0 (2026-12-02)

`y` avance (décision du 02/12/2026) : l'arrêt d'une construction change de comportement, l'objet et sa
signature s'écrivent désormais en tout ou rien. Rien ne casse l'existant : un projet se construit comme avant,
et un objet absent après un arrêt est simplement recompilé.

### Un objet et sa signature s'écrivent en tout ou rien

À l'arrêt d'une construction (le bouton « Arrêter » de NKCode, le fichier drapeau, un arrêt brutal), un
objet pouvait rester sans sa signature (`.jenga_sig`), ou à moitié écrit à sa place définitive.

- **La cause** : le compilateur écrivait l'objet à sa place définitive, puis le fil principal écrivait sa
  signature, en deux temps ; un arrêt entre les deux laissait l'objet seul.
- **Corrigé** (`Core/Builder.py`) : le compilateur écrit un objet provisoire (`<objet>.jenga_tmp`, et son
  `.d`) ; la publication retire l'ancien objet, met le `.d` en place, écrit la signature (fichier provisoire
  puis renommage) et seulement alors renomme l'objet. À chaque instant, un objet visible a la signature de
  sa compilation ; un arrêt laisse au pire un objet absent, que la construction suivante recompile.
- **Bancs** : `tests/test_signature_compilation.py`, `tests/test_objets_orphelins.py`,
  `correctifs/2.10.2-annulation/banc_annulation.py` (contre-épreuve `sans-nettoyage`) ; côté NKCode,
  `banc_arreter.sh` (b3) et sa contre-épreuve `jenga:signature-apres-objet` (`JENGA_MUTATION` : l'ancien
  ordre, la fenêtre rendue visible).

## v2.11.0 (2026-11-18)

`y` avance (règle du 12/10) : le mot `prefercompiler` est une fonction nouvelle ; le reste corrige. Rien
ne casse l'existant. Constats du 18/11 : séances interactives réelles rejouées pour le cours Jenga.

### `jenga file -i` échouait sur un projet rangé dans son propre fichier

Un projet créé par `jenga project Jeu --separate` (ou `--own-file`, ou « oui » à la question du fichier
séparé) vit dans `Jeu/Jeu.jenga`, inclus par le workspace. `jenga file Jeu -i` répondait « Project block
for 'Jeu' not found », code 1 ; `jenga file Jeu --def X=1` aussi.

- **La cause** : le bloc `with project("Jeu"):` n'était cherché que dans le fichier du workspace.
- **Corrigé** : Jenga modifie le fichier qui DÉCLARE le projet (celui que le chargement a noté), le
  workspace sinon. Sur des `include` imbriqués, c'est le fichier le plus profond qui est retenu.

### `jenga workspace -i` : le compilateur choisi n'était écrit nulle part

La réponse à « Preferred compiler » était demandée, affichée dans le résumé, puis perdue.

- **Corrigé** : GCC, Clang, MSVC ou Zig s'écrit `prefercompiler("gcc")` (`"clang"`, `"msvc"`, `"zig"`)
  dans le `.jenga` du workspace ; Auto-detect n'écrit rien.
- **Mot nouveau `prefercompiler(famille)`** (dans le workspace) : pour chaque cible, les chaînes détectées
  de cette famille passent en tête de l'ordre automatique. C'est une préférence : sans chaîne de cette
  famille pour la cible (Android, Web, compilateur absent), l'ordre automatique s'applique ;
  `usetoolchain()` et `--toolchain` l'emportent toujours. « clang » ne retient pas Zig.

### `jenga workspace -i` : « oui » aux tests unitaires laissait Unitest en commentaire

- **Corrigé** : le bloc `with unitest() as u: u.Compile()` est écrit actif ; le projet `__Unitest__`
  existe au chargement. Mode `Compile` (Unitest compilé depuis ses sources) : le mode `Precompiled`,
  proposé jusqu'ici en commentaire, attend une `Unitest/libs/Unitest.lib` que le paquet ne fournit pas.

### `jenga project -i` : « non » à « Create starter files? » était ignoré

Le `main.cpp` de départ était écrit quand même. Il ne l'est plus ; les dossiers `src/` et `include/`
suivent toujours leur propre question.

### Bancs

`tests/test_interactif_reponses.py` (23 cas) : les séances passent par les vraies commandes, `input()`
nourri réponse par réponse. Sur le code 2.10.3 : 15 cas tombent, les 8 témoins passent. Chaque correctif
retiré seul fait tomber au moins un cas. Suite complète : 366 réussis, 3 ignorés (2.10.3 : 343 et 3).

### In English

The minor number moves (rule of 12/10): the `prefercompiler` word is a new feature; everything else is a
fix. Nothing existing breaks. Found on 18/11 by replaying real interactive sessions for the Jenga course.

- **`jenga file -i` failed on a project kept in its own file.** A project created with `jenga project Jeu
  --separate` (or `--own-file`) lives in `Jeu/Jeu.jenga`, included by the workspace; `jenga file Jeu -i`
  (and `--def`, `--src`...) said "Project block for 'Jeu' not found", exit code 1. The block was only
  searched in the workspace file. Jenga now edits the file that DECLARES the project (the innermost one
  with nested includes), the workspace file otherwise.
- **`jenga workspace -i` lost the preferred compiler.** GCC, Clang, MSVC or Zig is now written as
  `prefercompiler("gcc")` (`"clang"`, `"msvc"`, `"zig"`); Auto-detect writes nothing. **New word
  `prefercompiler(family)`** (workspace level): for each target, detected toolchains of that family come
  first in the automatic order. It is a preference: with no toolchain of that family for the target, the
  automatic order applies; `usetoolchain()` and `--toolchain` always win. "clang" does not pick Zig.
- **`jenga workspace -i`: answering yes to unit tests left Unitest commented out.** The `with unitest() as
  u: u.Compile()` block is now written active and `__Unitest__` exists on load. `Compile` mode, because
  `Precompiled` expects a `Unitest/libs/Unitest.lib` the package does not ship.
- **`jenga project -i` ignored "no" to "Create starter files?"**: the starter `main.cpp` is no longer
  written; `src/` and `include/` still follow their own question.
- Tests: `tests/test_interactif_reponses.py` (23 cases) drive the real commands with `input()` fed answer
  by answer. On 2.10.3 code, 15 cases fail and the 8 controls pass; removing any single fix makes at least
  one case fail. Full suite: 366 passed, 3 skipped (2.10.3: 343 and 3).

## v2.10.0 (2026-10-22)

`y` avance (règle du 12/10) : `jenga clean --taille` est une fonction nouvelle ; le reste corrige. Rien
ne casse l'existant.

### `--toolchain host-gcc` donnait à gcc les drapeaux de clang

Essai du flux de publication des kits (runner Ubuntu, clang ET gcc installés) : avec `--toolchain
host-gcc`, chaque fichier tombait sur « `<command-line>: fatal error: -pch: No such file or directory` ».
gcc recevait `-include-pch`, drapeau de clang, qu'il lit comme `-include` du fichier `-pch`.

- **La cause** : les builders Linux, macOS et Windows figeaient la famille du compilateur (`is_gcc`,
  `is_clang`, `is_apple_clang`, `is_msvc`, `is_mingw`, `is_clang_cl`) dans leur `__init__`, avec la chaîne
  choisie AUTOMATIQUEMENT (host-clang passe avant host-gcc sous Linux). `Build.py` applique `--toolchain`
  APRÈS `__init__`, et `BuildProject` change la chaîne d'un projet qui a la sienne : la famille ne suivait
  ni l'un ni l'autre.
- **Corrigé** : ces noms sont des propriétés, lues sur la chaîne COURANTE à chaque usage.
- Banc `tests/test_famille_compilateur.py` ; banc réel sous WSL (NKPlatform, clang et gcc présents) :
  2.9.0 échoue sur 7 fichiers, 2.10.0 construit avec gcc 13.3 sans `-include-pch`.

### `jenga run` : un argument du programme pris pour un nom de projet

Rodolf a tapé `jenga run --target Context vulkan` : « vulkan » voulait être un argument du programme.
Le refus dit maintenant : « Pour passer des arguments au programme : jenga run --target Context --args
vulkan ».

### Les objets orphelins

Une source retirée ou renommée laissait son objet (et ses `.d`, `.jenga_sig`) dans le dossier des objets,
pour toujours. Pire : la cible, plus récente que les objets restants, passait pour à jour et gardait le code
retiré, et une archive statique gardait le membre retiré (`ar rcs` remplace et ajoute, ne retire jamais).

- **Après un lien réussi, les objets orphelins sont retirés**, avec leurs compagnons. Un fichier n'est
  orphelin que si Jenga l'a compilé (son `.jenga_sig` existe), s'il n'est pas dans la liste des objets de la
  construction, si son nom ne commence pas par `__jenga`, et si le dossier est PROPRE au projet (le dossier
  par défaut, ou un `objdir()` qui nomme le projet et qu'aucun autre projet ne partage). Au moindre doute,
  rien n'est retiré. Rien n'est recompilé.
- **Tant qu'il reste un orphelin, la cible n'est plus « à jour »** : elle se relie, sans rien recompiler.
- **Une archive statique se refait de zéro** à chaque nouveau lien.
- Banc `tests/test_objets_orphelins.py`, dont une vraie construction : renommer une source, en retirer une,
  puis ne rien changer.

### `jenga clean --taille` : où part la place

Rodolf : « Jenga nécessite énormément d'espace disque : comment y remédier sans perdre l'efficacité ? ».
D'abord savoir où elle part.

- **`jenga clean --taille`** (ou `--size`) dit la place prise par `Build/`, une ligne par
  configuration-plateforme (`Debug-Windows`, `Release-Linux-xlib`...), une colonne par dossier (`Obj`,
  `Lib`, `Bin`...), puis ce qui n'est rattaché à aucune configuration. **Rien n'est supprimé.**
  `--config` et `--platform` filtrent ; `--detail` nomme les plus gros projets de chaque ligne.
- Un fichier lié plusieurs fois (lien physique) ne compte qu'une fois.
- Sur le workspace Nkentseu (22/10) : 6,3 Go, dont 3,1 Go pour `Debug-Windows` (1,7 Go d'exécutables liés
  en statique avec leurs symboles) et 2,5 Go hors configuration (`Build/Demo`).

### Examiné, écarté : le lien physique à la place de la copie

Les seuls fichiers que Jenga pose à côté d'un programme sur ordinateur sont les bibliothèques dynamiques de
ses dépendances. Un lien physique les partagerait avec leur original : sous Windows, une DLL chargée par un
programme en cours verrouille alors AUSSI l'original, et la reconstruire échoue tant que le programme
tourne ; une modification de l'une serait une modification de l'autre. Et le gain serait nul pour un
workspace lié en statique (Nkentseu). La copie reste.

## v2.9.0 (2026-10-14)

### Un kit se charge où qu'il soit sur la machine

Rodolf : « Jenga recherche le kit forcément à la racine du workspace, pourtant on peut mettre une
bibliothèque n'importe où sur le système ». Le kit n'a jamais tenu à sa place : son `.jenga` calcule
`KIT_ROOT` d'après son propre fichier. Ce qui l'attachait à la racine, c'était la façon de le charger :
`useconfig()` part de la racine du workspace pour un chemin relatif, rien ne cherchait un kit par son
nom, et `jenga kit` conseillait un chemin relatif à la racine.

- **`loadkit("R3D")`** charge un kit par son NOM. Il le cherche, dans l'ordre :
  1. à côté du `.jenga` qui appelle ;
  2. dans les dossiers donnés par **`kitpaths("D:/MesKits", ...)`** ;
  3. dans la variable **`JENGA_KITS`**, plusieurs dossiers séparés par `;` sous Windows et `:` ailleurs ;
  4. dans le dossier de kits de l'utilisateur, `%LOCALAPPDATA%\Jenga\kits` ou `~/.jenga/kits` ;
  5. enfin à la racine du workspace et dans ses dossiers `Kits/`, comme avant.

  Dans chaque dossier, il cherche `<nom>/<nom>.jenga` puis `<nom>.jenga`.
- **`loadkit("D:/Kits/R3D")`** charge par un CHEMIN : absolu, ou relatif au `.jenga` qui appelle (puis à la
  racine). Un dossier vaut `<dossier>/<nom du dossier>.jenga`.
- **Introuvable, l'erreur dit chaque endroit fouillé**, et comment en ajouter un.
- **Un chemin Windows dont les `\` sont devenus une tabulation ou un saut de ligne** dans une chaîne Python
  (`"C:\kits\tests"`) est dit tel quel, avec le conseil d'écrire `/` ou `r"..."`.
- **`findkit()`** cherche sans charger.
- **Le nom n'est pas `usekit`** : la fonction qu'un kit génère s'appelle « use » + son nom, et un kit
  nommé « Kit » l'aurait écrasée.
- **`jenga kit` conseille `loadkit("<chemin absolu du kit>")`**, juste quel que soit le dossier du
  consommateur, et l'en-tête du `.jenga` écrit dans le kit dit les deux façons.
- **`jenga kit --build` passe le fichier du workspace à chaque construction.** Lancé depuis un autre
  dossier (NKCode), il ne trouvait plus ses projets (« Target project ... not found »).

Rien ne casse : `useconfig()` et les kits déjà livrés restent valables, d'où `y` et non `x`.

Preuves : `tests/test_loadkit.py`, 9 essais :
- un kit hors du workspace ;
- par nom, dans `JENGA_KITS`, dans `kitpaths` relatif, dans le dossier de l'utilisateur ;
- l'usage d'avant à la racine ;
- un chemin relatif depuis un sous-dossier ;
- un kit introuvable ;
- un chemin cassé par les antislashs ;
- un kit nommé « Kit ».

Cinq contre-épreuves rougissent chacune leur essai. Suite entière : 327 verts, 3 sautés.

## v2.8.19 — 2026-10-13

### Six retours de terrain

Des étudiants, un utilisateur de NKCode et nos propres essais sous Linux ont rencontré ces six points
entre le 8 et le 13 octobre 2026.

- **Le cadre d'erreur vide.** Un compilateur (ou un éditeur de liens) qui s'arrête sans écrire une
  ligne — vu chez un utilisateur : le clang de MSYS2 lancé depuis PowerShell, ses DLL hors du PATH —
  laissait un cadre rouge sans rien dedans. Le cadre dit maintenant la commande, le code de retour et
  ce que ce code veut dire (« il n'a PAS démarré : une DLL dont il a besoin est introuvable », la liste
  des DLL manquantes quand elle se lit, le dossier absent du PATH), puis quoi faire. Une exception
  pendant une compilation parallèle affichait « ✓ Compiled module » en vert pour un fichier jamais
  compilé : c'est un échec, compté et dit.
- **`--toolchain` pour `run`, `rebuild`, `test`, `gdb` et `clean`.** Seul `build` connaissait l'option.
  Les quatre premiers construisent eux aussi : sans elle, ils refaisaient avec la chaîne par défaut ce
  que `build --toolchain X` venait de faire avec X, ou refusaient la ligne (« unrecognized
  arguments »). `clean` l'accepte pour qu'une même ligne de commande serve partout.
- **`run` et `gdb` sans `--platform` prennent la machine hôte**, comme `build` et `test`. Ils prenaient
  le premier système déclaré par le workspace : sous Linux et macOS, `jenga run` cherchait un `.exe`
  que `jenga build` n'avait jamais produit.
- **Jenga vit sans flux standard.** Lancé par `pythonw` ou par une application fenêtrée sans console,
  `sys.stdout` et `sys.stderr` valent `None` ; cinq endroits les touchaient sans regarder
  (`Commands/Docs.py` à l'import, `Commands/Run.py`, `Core/Daemon.py`, `Utils/Colored.py`).
- **Le compilateur de NKCode est trouvé.** NKCode embarque llvm-mingw, qui lie libc++. Le Jenga du
  système ne le cherchait que par `LLVM_MINGW_BIN`, `JENGA_COMPILERS_DIR` et le PATH. Il regarde
  maintenant aussi là où un NKCode se trouve : `JENGA_NKCODE_DIR`, puis
  `%LOCALAPPDATA%\NKCode\emplacement.cfg` (lignes `dossier = <chemin>`, écrites par NKCode à son
  démarrage — le seul moyen de trouver un NKCode simplement décompressé), puis la clé de l'installateur
  Windows, puis `%LOCALAPPDATA%\Programs\NKCode`. La chaîne s'appelle `llvm-mingw`, comme avant.
- **Un kit refusé dit quoi faire.** Quand la chaîne lie une autre bibliothèque C++ que celle du kit,
  Jenga refuse avant de compiler (2.8.17) et nomme les chaînes qui conviennent. S'il n'y en avait
  aucune sur la machine, il ne restait que « Ou refaites le kit », que celui qui reçoit un kit ne peut
  pas faire. Le refus dit maintenant où trouver le compilateur : NKCode pour libc++ (trois façons de
  s'en servir), MSYS2 pour libstdc++.

Test : `tests/test_lot_2819.py`, 19 témoins. Sur 2.8.18, 18 sont rouges ; le dix-neuvième (« un
compilateur qui parle est laissé tel quel ») garde le comportement d'avant.

## v2.8.18 — 2026-10-08

### L'API embarquée dit la même chose que `jenga info`

`Embed.Info()` sert les outils qui embarquent Jenga (NKCode). Elle rendait le genre d'un projet par le
**nom** de l'énumération (`CONSOLE_APP`), là où `jenga info` imprime sa **valeur** (`ConsoleApp`). Un
hôte qui cherchait « Console » ou « Windowed » prenait une application pour une bibliothèque : mesuré le
08/10/2026 dans NKCode, « Démarrer » répondait « rien à exécuter » dans tous les paquets, dont le réglage
par défaut est le Jenga embarqué.

- **`ProjectInfo.kind`** vaut maintenant `ConsoleApp`, `WindowedApp`, `StaticLib`, `SharedLib` ou
  `TestSuite`, comme la commande.
- **`ToolchainInfo.cxx`** et **`ToolchainInfo.stdlib`** : le compilateur C++ de la chaîne et sa
  bibliothèque C++ (le bloc `Toolchain compilers:` de `jenga info`).
- **`WorkspaceInfo.targetOses`, `targetArchs`, `workspaceToolchains`, `defaultToolchain`** : ce que le
  workspace déclare (les lignes `Target OSes`, `Target Architectures`, `Workspace toolchains` et
  `Default toolchain`).

Test : `tests/test_embed_info.py` compare, pour un même workspace, ce que rend `Embed.Info()` à ce
qu'imprime `jenga info`.

## v2.8.17 — 2026-10-08

### Quel compilateur, quelle bibliothèque C++ : la chaîne le dit

« clang-mingw » ne dit pas *quel* clang. Celui de MSYS2 ucrt64 lie **libstdc++** ; llvm-mingw et MSYS2
clang64 lient **libc++**. Des bibliothèques compilées avec l'une ne se lient pas avec l'autre. Mesuré le
08/10/2026 sur le projet d'un cours : un kit fait avec le clang de MSYS2, lié par llvm-mingw, donnait
600 lignes `undefined symbol: std::__cxx11::…` sans un mot sur la cause.

- **Une chaîne par compilateur installé** (Windows), à son nom : `msys2-ucrt64-clang`, `msys2-ucrt64-gcc`,
  `msys2-clang64`, `msys2-mingw64-clang`, `msys2-mingw64-gcc`, `llvm-mingw`. `--toolchain <nom>` désigne
  un compilateur sans ambiguïté. `clang-mingw` et `mingw` gardent leur sens (le premier trouvé).
- **`jenga info`** ajoute, après la table des chaînes, une ligne par chaîne :
  `nom | compilateur C++ | bibliothèque C++` (bloc `Toolchain compilers:`, fait pour être lu par un outil).
  La bibliothèque est demandée au compilateur lui-même, et retenue 24 h avec les autres sondes.
- **Un lien manqué est expliqué.** Quand les symboles introuvables n'existent que dans une bibliothèque
  C++, Jenga le dit sous l'erreur : quelles archives, compilées avec quoi, liées par quelle chaîne, et
  quelles chaînes de la machine conviendraient. De même pour des objets de clang et de gcc mélangés
  (`multiple definition of guard variable…` sous MinGW).
- **Chaque compilateur tourne avec son propre dossier en tête du PATH** (Windows). Le `g++` de MSYS2,
  lancé avec le `bin/` d'un autre compilateur devant lui, sortait en erreur sans un mot.

### Un kit dit ce qu'il exige, et refuse ce qu'il ne sert pas

Un kit qui ne contenait que `Release`, un projet construit en `Debug` : le kit ne branchait **aucune**
bibliothèque, et l'utilisateur recevait 230 `undefined reference`.

- **`builderror("message")`** (nouveau, dans un projet, sous un filtre ou non) : le projet refuse de se
  construire dans ce contexte, avec ce message, **avant** de compiler.
- **`kitrequire(nom, stdlib=…, compiler=…, system=…)`** (nouveau) : ce qu'un kit exige de la chaîne qui
  le lie. Une bibliothèque C++ différente : refus, avec les chaînes qui conviendraient. Une autre
  famille de compilateur (clang / gcc) sous MinGW : avertissement.
- **`jenga kit`** lit dans les archives la bibliothèque C++ et la famille du compilateur
  (`KIT_STDLIB`, `KIT_COMPILER`, et dans `KIT.txt`), écrit ces exigences dans le fichier du kit, et y
  ajoute un refus pour chaque configuration du consommateur que le kit ne contient pas :
  « Le kit X ne contient pas de bibliothèques pour Debug-Windows (il contient : Release)… ».
  Il prévient aussi celui qui fabrique un kit partiel. Un kit écrit par une version antérieure garde son
  ancien comportement : il faut le refaire.

Tests : `tests/test_refus_et_chaines.py` (16). Contre-épreuve : sans le refus, les trois tests du refus
rougissent (dont le kit Release seul construit en Debug).

## v2.8.16

### Nouveau : la fiche d'identité de l'exécutable Windows

Un exécutable construit par Jenga n'avait ni société, ni produit, ni description, ni version :
`0.0.0.0` et des champs vides dans *Propriétés › Détails*. Sur une machine où Smart App Control
est actif, le journal d'intégrité du code montre pour chaque exécutable refusé zéro signature **et**
une fiche vide — un inconnu complet. Toute application (`consoleapp`, `windowedapp`) reçoit
maintenant une ressource de version, tirée de son `.jenga` :

```python
with workspace("Studio"):
    apppublisher("Mon Studio")              # l'éditeur par défaut de tous les projets
    appcopyright("© 2026 Mon Studio")
    with project("Jeu"):
        windowedapp()
        appversion("1.2.0")
        appdescription("Le jeu du studio")  # à défaut : le nom du projet
```

- `appdescription(texte)` et `appcopyright(texte)` sont nouveaux ; `apppublisher` et
  `appcopyright` s'écrivent aussi **au niveau du workspace**, comme valeur par défaut.
- Sans rien écrire, la fiche porte le nom du projet, le nom du fichier et la version `1.0.0`.
- La ressource est compilée en UTF-8 (un nom accentué), avec l'icône quand il y en a une ; si la
  fiche ne se compile pas, l'icône est gardée et un avertissement le dit.

Cette fiche ne remplace pas une signature de code : elle dit qui et quoi, à Windows comme à
l'utilisateur.

### Corrigé : un fichier inclus modifié était ignoré par le Jenga en processus

`with include("Projet/Projet.jenga")` lit son fichier lui-même, sans passer par le chargeur : le
registre des fichiers lus (`GetLoadedFiles`) ne contenait que le fichier d'entrée. Un hôte qui garde
le workspace en cache — le Jenga embarqué de NKCode — ne voyait donc pas un fichier inclus changer,
et reconstruisait avec l'ancien contenu : un `location("app")` corrigé en `location(".")` donnait
toujours `Not a directory: ...\app`, jusqu'au redémarrage de NKCode. Les fichiers inclus sont
maintenant enregistrés, et le cache les surveille.

### Corrigé : `CLANG_MINGW_CC` / `CLANG_MINGW_CXX` valent aussi pour la détection automatique

Ces deux variables désignaient déjà le compilateur de `clang-mingw` pour `RegisterJengaGlobalToolchains()`.
La détection automatique, elle, ne lisait que le PATH. Un hôte qui choisit son compilateur (NKCode,
Réglages › Jenga) le dit par ces variables, et les deux chemins de détection lui obéissent.

Mesuré le 08/10 sur un projet lié à un kit compilé par le clang de msys64, avec le lanceur `jenga.cmd` de
NKCode (qui met llvm-mingw en tête du PATH) : sans rien, le lien échoue (`std::__cxx11…`) ; msys64 ajouté
en tête du PATH seulement, il échoue encore ; avec les deux variables, il réussit.

*Rectification* : une première rédaction de cette note disait que llvm-mingw « n'a que des noms préfixés ».
C'est faux : il a aussi `clang.exe` et `clang++.exe`.

**À savoir** : `clang-mingw` cherche `C:\msys64\...` **avant** le PATH. Un kit compilé avec le clang de
msys64 (libstdc++) ne se lie pas avec llvm-mingw (libc++) : `undefined symbol std::__cxx11::basic_string…`.
Compilez un kit avec le compilateur qui le liera.

## v2.8.15

### Corrigé : changer de cible ne recompile plus tout

La signature qui décide si un objet est à jour portait la façon dont `jenga` avait été appelé :
l'action (`build`, `run`, `test`) et tous les jetons d'option, dont `target:<cible demandée>`,
`verbose` et `no-daemon`. Demander une autre cible changeait donc la signature de **chaque** objet
de **chaque** projet dont elle dépend, et tout se recompilait — de même `jenga run --build` ou
`jenga test` après `jenga build`, ou le simple ajout de `--verbose`.
Mesure sur un workspace de 341 projets : passer de `--target PV3DE` à `--target NKCode`
recompilait 380 fichiers, dont tout le noyau, sans qu'une ligne ait changé (5 à 10 minutes à
chaque changement de cible).

Ces jetons n'agissent sur la compilation que par les filtres (`filter("options:...")`,
`filter("action:...")`), dont les effets — définitions, dossiers d'en-têtes, drapeaux, PCH,
optimisation — sont déjà posés sur le projet et font partie de la signature. Un filtre qui change
vraiment la compilation invalide donc toujours l'objet, par ce qu'il change.

La signature change de forme : **le premier build après la mise à jour recompile tout, une
dernière fois.**

### Nouveau : `jenga info --json`, le workspace décrit pour un outil

`jenga info --json` écrit le workspace et ses projets en JSON : pour chaque projet son type, son
langage, sa norme, son emplacement, le fichier `.jenga` qui le déclare, ses dépendances
(`dependson`), ses bibliothèques, ses motifs de sources et ses définitions. C'est ce que Jenga a
réellement chargé : les fichiers inclus sont suivis, les variables évaluées, les conditions
résolues — ce qu'une lecture du texte des `.jenga` ne peut pas voir. Rien n'est détecté
(ni compilateurs ni démon), la commande est donc rapide : 6 s pour un workspace de 341 projets.

La description suit une ligne-repère, `@@JENGA-INFO-JSON@@`, parce qu'un `.jenga` est un
programme et peut écrire lui-même sur la sortie ; elle tient une valeur par ligne, pour les
lecteurs qui bornent la longueur d'une ligne. Sans `--json`, `jenga info` ne change pas.

NKCode s'en sert pour le graphe et l'architecture en couches d'un workspace.

## v2.8.14

### Plus rapide : les compilateurs ne sont plus interrogés à chaque commande

Chaque `jenga build` relançait une douzaine de compilateurs (`clang++ --version`, `g++ --version`,
un essai de compilation croisée par cible…) pour savoir lesquels répondent : environ une seconde,
même quand il n'y avait rien à construire. Une réponse positive est désormais retenue 24 heures dans
`~/.jenga/cache/sondes_compilateurs.json`. Elle tombe dès que quelque chose a pu changer :
l'exécutable (date ou taille), le `PATH`, ou le temps écoulé. Un échec n'est jamais retenu : un
compilateur qu'on vient d'installer ou de réparer est vu à la commande suivante.
Mesure sur un workspace de cours (Windows, clang-mingw) : un build sans rien à faire passe de 2,1 s
à 1,2 s.

`JENGA_SONDES_SANS_CACHE=1` coupe ce cache ; `JENGA_SONDES_CACHE=<fichier>` le déplace.

## v2.8.13

### Corrigé : sous Windows, l'en-tête précompilé n'est plus refait à chaque build

Avec `pchheader(...)` sans `pchsource(...)`, Jenga écrit lui-même un petit source
(`__jenga_pch.cpp`). Il le réécrivait à chaque build, avant de vérifier si le PCH était à jour :
ce fichier, toujours plus récent que le PCH, le faisait donc reconstruire **à chaque fois**.
Mesure sur un projet de cours lié à un kit (clang-mingw) : 5,9 s de PCH par build, alors que le
source modifié se compile en 0,9 s avec un PCH réutilisé ; un fichier touché passe de 9,9 s à 3,7 s.
Le source n'est plus écrit que si son contenu change.

### Ajouté : `jenga info` nomme les toolchains du workspace

Deux lignes de plus : `Workspace toolchains:` (celles que le workspace déclare, inclusions comprises)
et `Default toolchain:` (celle de `usetoolchain`). « Available Toolchains » liste ce que la machine
détecte ; un IDE peut désormais n'afficher que ce que le workspace définit.

## v2.8.12

### Corrigé : tout ce que Jenga crée pour un workspace vit sous `.jenga/` de sa racine

`jenga workspace MonJeu` laissait un `.jenga\` vide à côté de `MonJeu\` (et même `jenga --version`
en créait un) : le cache des outils externes était résolu relativement au dossier courant, et créé dès
l'import. Il est désormais ancré à la racine du workspace (`<racine>/.jenga/tools_cache.json`), ou au
dossier global `~/.jenga` hors workspace, et n'est créé qu'à l'écriture. Une commande sans workspace
ne crée aucun dossier ; une commande lancée depuis un sous-dossier n'y écrit rien.

Les stubs d'éditeur passent de `.jenga-typings/` à `.jenga/typings/` (pyrightconfig.json et
configuration VS Code générée mises à jour). Un ancien `.jenga-typings/` est déplacé une fois vers
`.jenga/typings`, sans rien écraser ni supprimer d'autre que le dossier vidé.

## v2.8.11

### Corrigé : sur ordinateur, `jenga run --target` nomme le projet à lancer

`jenga build --target X` désigne le projet X ; `jenga run --target X`, lui, réservait
`--target` à l'appareil mobile et ignorait le nom : sans projet positionnel, il lançait le
premier exécutable du workspace, sans le dire (`jenga run --target TD` lançait Snake).

Désormais :

- sur ordinateur, `--target X` désigne le projet à lancer, comme pour `jenga build` ;
- un projet positionnel et un `--target` différents sont refusés, avec les deux noms ;
- sur Android et iOS, `--target` (et son alias `--device`) reste l'appareil ;
- quand aucun projet n'est donné, le repli sur le premier exécutable est annoncé.

Tests : `tests/test_run_target.py` (10 cas, sans compilateur, dont la contre-épreuve :
l'ancien code cherche `Snake.exe`) ; suite complète : 235 réussis, 2 sautés, 1 échec
instable sous charge (`test_missing_dll_is_said_with_its_name`, vert seul et avec le
nouveau banc).

## v2.8.10

### Corrigé : un motif de fichiers qui nomme un dossier part de la location du projet

`files(["src/**.cpp"])` désigne le dossier `src` placé **directement** dans la location
du projet. Jusqu'ici, la recherche récursive passait par `Path.rglob`, qui cherche le motif
à n'importe quelle profondeur : le motif revenait à `**/src/**/*.cpp`, et un projet
ramassait aussi les `src/` de ses sous-dossiers. Le défaut est apparu quand des
applications ont été rangées sous une bibliothèque (`Engine/NKEditorKit/Applications/…`) :
leurs `main.cpp` entraient dans la bibliothèque.

Désormais, dans `files()`, `excludefiles()`, `testfiles()`, `embedresources()` et
`dependfiles()` :

- un motif qui contient un `/` est **ancré à la location** (`src/**.cpp`,
  `Applications/**.cpp`, `../voisin/src/**.cpp`) ;
- un motif sans dossier reste cherché à toute profondeur (`**.cpp`, `*.obj`).

Pour retrouver l'ancien sens d'un motif, l'écrire explicitement : `**/src/**.cpp`.
Vérifié sur Nkentseu : sur 334 projets, aucun ensemble final de fichiers ne change. Trois
motifs se comportent autrement : deux sont le défaut corrigé, et le troisième
(`Synchronization/**.h` de NKThreading, redondant avec `src/NKThreading/**.h`) a été retiré
de Nkentseu. Tests : `tests/test_glob_ancre.py` (6 cas, dont la contre-épreuve de
l'application rangée sous la bibliothèque) ; suite complète : 226 réussis, 2 sautés.

## v2.8.9

### Licence : version 2.0, propriétaire et explicite

La licence 1.0 s'intitulait « propriétaire » mais autorisait la modification, les œuvres
dérivées et la redistribution, et sa date d'effet n'avait jamais été remplie. La version 2.0
(en vigueur au 04/10/2026, bilingue) nomme l'auteur et titulaire des droits, TEUGUIA
TADJUIDJE Rodolf Séderis (« Rihen »), qui exploite Jenga sous le nom Rihen Universe ; elle
autorise l'utilisation de Jenga non modifié pour construire ses propres projets (les
programmes construits appartiennent à l'utilisateur, les exemples peuvent servir de point de
départ) et interdit sans autorisation écrite la copie, la modification, les œuvres dérivées,
la redistribution, ainsi que l'usage par une intelligence artificielle (entraînement,
alimentation, reproduction d'un produit concurrent). Aucun changement de code.

## v2.8.8

### Corrigé : sur macOS, les frameworks d'une bibliothèque statique n'arrivaient pas au lien

Une `.a` ne porte pas ses frameworks : un `frameworks(["Metal"])` posé sur une
bibliothèque statique n'atteignait jamais l'édition de liens de l'exécutable,
et chaque application devait les recopier. Le lien macOS ajoute désormais les
frameworks des bibliothèques STATIQUES atteintes par `dependsOn`
(transitivement, filtres appliqués, arrêt aux bibliothèques partagées), sans
doublon. Vérifié par la CI macOS de Nkentseu (`otool -L` : MetalKit, déclaré
par NKRHI seul, est lié dans Tuto02Renderer et NKCraft).

### Nouveau : `objcarc()`

Compile les `.m` / `.mm` du projet sous ARC (`-fobjc-arc`), et eux seuls.
Éteint par défaut (du code en retain/release manuel ne compile pas sous ARC).
Respecte les filtres : sous `filter("system:macOS")`, il ne vaut que pour macOS.

### Corrigé : `usetoolchain("clang-native")` ne désignait aucun toolchain

`clang-native` est un alias du clang de l'hôte : host-apple-clang puis
host-clang sur macOS, host-clang sur Linux, le clang détecté sous Windows
(host-clang, clang-mingw, clang-cl). Un toolchain déclaré sous ce nom
l'emporte ; un candidat qui ne vise pas l'OS cible est écarté (build croisé).

### Corrigé : un toolchain introuvable héritait de celui du projet précédent

Un `usetoolchain(nom)` qui ne se résout pas ramène désormais le projet au
toolchain par défaut du build (y compris après `--toolchain`), avec un
avertissement nommé, une fois par projet ; avant, son compilateur dépendait
de l'ordre de construction. Un projet **sans** `usetoolchain` garde le
comportement d'avant (inchangé volontairement : les liens Windows en dépendent).

pytest : 220 verts, 2 sautés.

## v2.8.7

### Corrigé : les options de compilation d'un projet sont ignorées sur macOS, Linux et Web

Un `cxxflags([...])` ou un `cflags([...])` posé dans un **projet** n'atteignait le
compilateur que sous Windows : `Macos.py`, `Linux.py` et `Emscripten.py` ne
passaient que les options du **toolchain**, sans rien dire. Trouvé par Nkentseu :
son `-ffp-contract=off` n'arrivait pas au Mac, et la physique n'y calculait pas
comme sous Windows. Les trois builders suivent désormais Windows : les options du
toolchain d'abord, celles du projet ensuite.

Test : `TestFlagsDeProjetPosix` (trois builders, C et C++, sans compilateur) ;
contre-épreuve à l'écriture : sans le correctif, les six cas disent « absent ».

### Corrigé : l'exemple 27 (NKWindow) ne compilait sur aucune plateforme

Mac compris, où des étudiants l'utilisaient. `IEventImpl` était passé à une API à
pointeurs, mais ses neuf backends (Win32, Cocoa, XLib, XCB, Android, WASM, UIKit,
UWP, Noop) étaient restés à l'ancienne : ils la suivent maintenant. Sous Win32,
les événements n'arrivaient pas à l'application (croix, clavier, souris) : c'est
réparé. Un include mort (`NKPatform/NkPlatformDetect.h`) est retiré. Le README de
l'exemple dit quoi faire si NKWindow ne compile pas, et un workflow construit
l'exemple sur un vrai Mac (vert).

pytest : 203 verts, 2 sautés.

## v2.8.6

### VS Code : le Ctrl+clic sur un `#include` marche sans rien lancer

Sous VS Code, l'extension C/C++ ne résolvait **aucun** `#include "NKCore/..."`
d'un workspace Jenga : ni Ctrl+clic sur le chemin, ni « aller à la définition ».
L'auto-configuration lancée par `jenga build` ne s'occupait que du Python des
`.jenga` ; la base `compile_commands.json` n'existait que si l'on pensait à
`jenga gen --compile-commands`.

- **`jenga build` tient la base à jour.** `Build/compile_commands.json` est
  régénéré quand il manque, quand un `.jenga` change, **et quand la liste des
  sources change** (ajout, suppression, renommage) : la date des `.jenga` seule
  ne voit pas un fichier créé à côté d'un motif `src/**.cpp`. Une empreinte de
  la liste est rangée dans `Build/compile_commands.stamp`. À jour, le contrôle
  coûte une fraction de seconde (0,2 à 0,6 s sur Nkentseu, 9 000 fichiers) ;
  une régénération, 5 à 11 s.
- **`.vscode/c_cpp_properties.json`, configuration « Jenga ».** Elle pointe la
  base, et donne en repli l'union des chemins d'inclusion du workspace : une
  source créée depuis le dernier build — ou qu'aucun projet ne compile encore —
  a déjà ses `#include` résolus. Un fichier qui contient **une autre**
  configuration appartient à l'utilisateur : Jenga n'y touche pas.
- **`settings.json` reçoit `C_Cpp.default.compileCommands`**, pour qui garde sa
  propre configuration C/C++.

### Corrigé : `settings.json` grossissait d'une ligne à chaque build

Le retrait des commentaires JSONC se faisait par expression régulière, sans
lire les chaînes : dans `"**/*.jenga", "**/*.py"`, il prenait `/*.jenga", "**/`
pour un commentaire et laissait `"***.py"`. L'union des listes rajoutait alors
les bonnes valeurs, que la lecture suivante abîmait à nouveau : **150**
entrées `"***.py"` dans le `settings.json` de Nkentseu, et un fichier suivi par
git modifié à chaque build. Une URL (`"https://..."`) était coupée de la même
façon par `//`. Le retrait lit désormais les chaînes, et les `"***.py"` /
`"***.jenga"` déjà écrits sont purgés à la lecture.

Bancs : `tests/test_jenga_complete.py`, `TestIDEJsonc` (4 cas) et `TestIDECpp`
(3 cas). Mutation vérifiée : ne plus compter les sources dans l'empreinte fait
rougir `test_source_ajoutee_change_l_empreinte`. Vérifié de bout en bout sur
Nkentseu : une source ajoutée sous `NKCore/src` entre dans la base au build
suivant sans qu'aucun `.jenga` ne change, et en sort quand on la retire.

## v2.8.5

### Le binaire VERROUILLÉ : Jenga nomme le tenant au lieu de le deviner

Quand la sortie ne peut pas être remplacée, le message disait **« une exécution
précédente tourne encore »** et conseillait `taskkill /IM <cible>`. Cas réel du
26/09/2026 : **aucun processus de ce binaire n'existait**. Le tenant était
l'assistant Python d'un éditeur, et le message a envoyé chercher pendant
**quarante minutes** un coupable qui n'existait pas.

> Un diagnostic qui **nomme** une cause qu'il n'a pas mesurée coûte plus cher
> qu'un diagnostic muet : on lui fait confiance.

Trois changements :

- **Il nomme.** Le Restart Manager de Windows (`rstrtmgr.dll`, via `ctypes`) dit
  quels processus tiennent le fichier — PID **et** nom. Quand il ne nomme
  personne, le message le **dit**, au lieu de formuler une hypothèse.
- **Il attend, quand c'est un tiers.** Un antivirus, un indexeur ou un assistant
  d'éditeur relâche seul. Échouer à la première tentative transformait un
  passage en panne. Plafond : `JENGA_ATTENTE_VERROU` secondes (défaut 90 ;
  `0` = échouer tout de suite, ce que veut une intégration continue).
- **Il n'attend pas quand c'est la cible.** Une exécution du binaire ne se
  fermera pas d'elle-même : l'attente ne retarderait que le même échec. Ce
  cas-là échoue immédiatement, avec la commande pour la fermer.

Le message propose aussi le contournement immédiat : **l'autre configuration**
(`--config Debug` / `Release`) écrit dans un autre fichier.

Bancs : `tests/test_verrou_cible.py` (8 cas). L'un d'eux tient un fichier en
exclusif depuis le processus de test et exige que le Restart Manager **nomme ce
PID-là** — sans lui, les autres ne prouveraient que la mise en forme du message.
Deux mutations vérifiées : retirer la voie rapide « la cible se tient elle-même »
et retirer l'attente font chacune rougir un cas.

## v2.8.4

`jenga gen` n'avait pas été modifié depuis mai. Chaque format a été construit
avec son outil réel (CMake 4.4 + Ninja, MSBuild de Visual Studio 2026,
`make`, `ndk-build` r27, CMake 3.22 sous WSL2 Ubuntu) : quatre sur cinq ne
construisaient plus.

### Corrigé

- **CMake : refusé dès la configuration sous Windows.** Les chemins étaient
  écrits avec des `\`, que CMake lit comme des échappements
  (`Invalid character escape '\U'`). Ils sont désormais en `/` et **relatifs**
  à `${CMAKE_CURRENT_SOURCE_DIR}` : le dossier généré se déplace avec les
  sources, et un `CMakeLists.txt` produit sous Windows se construit tel quel
  sous Linux. `project()` ne demande plus que les langages qui ont des sources
  (il exigeait un compilateur Objective-C pour un projet C++). Les
  bibliothèques de `dependson()` sont liées comme le fait `jenga build`, et une
  application fenêtrée est déclarée `WIN32`.
- **Visual Studio : inconstructible sous VS 2026.** `PlatformToolset` était
  figé à `v143` (VS 2022) : `MSB8020`. C'est désormais
  `$(DefaultPlatformToolset)`, l'ensemble d'outils de la version qui ouvre le
  projet. Le `.vcxproj` porte le **même GUID** que la solution (il en tirait un
  second au hasard) et le bon `SubSystem` (Windows pour une application
  fenêtrée). `--vs` est un alias de `--vs2022`.
- **Makefile / `.mk` : chemin mangé par le shell.** Le `.jenga` était passé
  sans guillemets et avec des `\` (`C:\Users` devenait `C:Users`).
- **Android.mk : refusé au lien.** Il manquait `-llog`/`-landroid` et la colle
  `android_native_app_glue` d'une NativeActivity (sans elle, une application
  qui liait quand même mourait au lancement). `APP_PLATFORM` prenait le
  **minimum** entre 21 et les `androidminsdk()` — tout minsdk supérieur était
  ignoré ; c'est maintenant le plus élevé déclaré. `APP_STL` suit
  `androidstl()`, et le standard C++ est posé par module d'après `cppdialect()`
  au lieu d'un `-std=c++17` global.

### Ajouté

- **`jenga gen --compile-commands`** : `compile_commands.json` pour clangd,
  VS Code, CLion. L'aide l'annonçait depuis longtemps, aucune commande ne
  l'écrivait. Les commandes ne sont pas reconstruites : le vrai
  `builder.Compile()` de la plateforme est appelé, et la commande qu'il
  lancerait est **capturée** au lieu d'être exécutée. Vérifié : chaque commande
  rejouée produit son fichier objet.

### Non éprouvé

- `--xcode` : aucun Mac disponible pour `xcodebuild`.

## v2.8.3

### Corrigé

- **« No suitable toolchain found for Windows x86_64 » avec clang et g++
  installés.** Cas réel : le `PATH` d'un utilisateur pointait sur
  `C:\msys64\ucrt64\x86_64-w64-mingw32\bin` (qui ne contient que `ar`, `ld`,
  `as`…) au lieu de `C:\msys64\ucrt64\bin`. Dans le terminal MSYS2 tout
  marchait, puisque MSYS2 ajoute lui-même le bon dossier ; dans PowerShell et
  VS Code, Jenga ne trouvait rien. La détection automatique fouille désormais
  `C:\msys64\{ucrt64,clang64,mingw64}\bin` **après** le `PATH` (une autre
  racine se donne par `MSYS2_ROOT`) — comme le faisait déjà
  `RegisterJengaGlobalToolchains()`, mais seulement pour les workspaces qui
  l'appelaient.
- **`ar` et `ld` sont pris à côté du compilateur retenu**, et non plus au
  hasard du `PATH` : un clang de `ucrt64` n'est plus associé à l'`ar` d'une
  autre installation.

### Amélioré

- **Le refus « No suitable toolchain found » dit ce qui a été cherché** :
  l'hôte et le Python vus par Jenga, puis chaque candidat avec son sort
  (introuvable, trouvé à tel endroit, ou trouvé mais `--version` a échoué — une
  DLL manquante est nommée comme telle), et le geste à faire.
- Classifieurs PyPI : Python 3.12, 3.13 et 3.14 (testé sous 3.13.13 et 3.14.5).

## v2.8.2

Trois défauts Android, trouvés sur un vrai téléphone par un étudiant (22P033),
traces à l'appui, et un quatrième qui empêchait une garde de faire son travail.

### Corrigé

- **Le code de retour de `prebuild()` / `postbuild()` était ignoré.** Un
  `prebuild` en échec laissait le projet se compiler, un `postbuild` en échec
  laissait le build vert : une garde écrite en `prebuild` ne gardait rien.
  Désormais un `prebuild` en échec arrête le projet avant compilation
  (`<projet>: prebuild command failed (exit N): <commande>`), un `postbuild` en
  échec le marque en échec, et un `postbuild` ne s'exécute plus après une
  compilation ratée (comme Visual Studio et Premake). ⚠️ Une commande qui peut
  échouer sans gravité doit maintenant le dire : `cmd || exit 0`.

- **`libc++_shared.so` manquait dans l'APK.** L'application se construisait,
  s'installait, se lançait et mourait : `dlopen failed: library
  "libc++_shared.so" not found`, puis `SIG: 9`, retour au bureau sans un mot.
  Deux causes empilées : le test comparait `project.language` (un enum
  `Language.CPP`) à la chaîne `'C++'`, donc il était toujours faux sans
  `cppdialect()` ; et le chemin **une seule ABI** ne l'ajoutait jamais. Désormais
  la décision se prend sur les `.so` produits : si l'un porte `libc++_shared.so`
  dans ses dépendances dynamiques (`DT_NEEDED`), le fichier du NDK est
  empaqueté — sur les trois chemins (une ABI, plusieurs ABI, `ndk-build`).
  `androidstl("c++_shared")` le force ; `androidstl("c++_static")` n'ajoute
  rien. S'il est requis et introuvable dans le NDK, **le build échoue** au lieu
  de produire un APK qui meurt au lancement.
- **Le builder Android forçait `-landroid -lEGL -lGLESv2`** (et `-llog`) pour
  toute application non-console, quoi que dise `links()` : retirer EGL de
  `links()` construisait sans erreur. Ne restent implicites que `-llog` et
  `-landroid`, et seulement pour une NativeActivity : la colle
  `android_native_app_glue` injectée par Jenga les exige. EGL, GLES, Vulkan…
  se déclarent dans `links()`. ⚠️ Un projet qui utilisait EGL/GLES sans les
  déclarer échoue maintenant au lien (`undefined symbol: egl…`) : ajouter
  `links(["EGL", "GLESv3"])` sous `filter("system:Android")`.
- **`jenga deploy` affichait `adb install failed.` pour tout échec.** L'état de
  l'appareil est vérifié avant l'installation, et la sortie d'adb est lue :
  `Deploy failed: device <série> is 'unauthorized' — accept the USB debugging
  prompt on the device, then retry.` Idem pour `offline`, aucun appareil,
  plusieurs appareils sans `--target`, signature incompatible, ABI absente,
  stockage plein, rétrogradation de version, APK non signé… Un code inconnu est
  cité tel quel.

## v2.8.1

### Corrigé

- **ccache / sccache cassait toute compilation GCC/Clang.** Quand l'un des deux
  est dans le `PATH`, Jenga l'active tout seul, mais il **remplaçait** le
  compilateur au lieu de se mettre devant : la commande devenait
  `ccache -c -o main.o -g ... main.cpp`, sans `g++`, et ccache prenait les
  drapeaux du compilateur pour les siens.

  ```
  ccache: unknown option -- g
  ```

  Les variables `CCACHE_CC` / `CCACHE_CXX` que Jenga posait pour « dire » le
  vrai compilateur n'existent pas dans ccache. Désormais la toolchain garde son
  vrai compilateur, et le cache est placé en tête des seules commandes de
  **compilation** (`ccache g++ -c ...`) : Linux, macOS, MinGW et clang sous
  Windows (hors clang-cl). L'édition de liens et MSVC ne passent pas par le
  cache. Signalé par un utilisateur de Jenga et Nkentseu sous GCC, correctif
  validé chez lui.

  Contournement pour les versions antérieures : `JENGA_DISABLE_CCACHE=1`.

## v2.8.0

### Ajouté

- **Signature des applications de bureau : Windows, macOS et Linux.** Android
  et iOS avaient la leur ; le bureau non, et cela avait un coût mesurable.
  Windows Defender met en quarantaine les exécutables sans auteur connu, et
  d'autant plus volontiers qu'ils installent une chaîne de compilation.

  ```python
  with filter("system:Windows"):
      windowssign()
      windowscertificate("certs/rihen.pfx")

  with filter("system:macOS"):
      macossign()
      macossigningidentity("Developer ID Application: Rihen (XXXXXXXXXX)")
      macosnotaryprofile("rihen")

  with filter("system:Linux"):
      linuxsign()
      linuxgpgkey("rihen.universe@gmail.com")
  ```

  ```bash
  jenga sign --platform windows --file dist/App.exe --file dist/App-setup.exe
  ```

  **Les trois systèmes ne font pas la même chose, et le module ne fait pas
  semblant.** Windows et macOS écrivent la signature *dans* le fichier ; Linux
  n'a **aucun équivalent pour un ELF**, le noyau ne vérifie rien au lancement.
  Ce que le monde Linux attend est ailleurs : des signatures **détachées** GPG
  (`.asc`) et un `SHA256SUMS`, publiés à côté du téléchargement. C'est ce que
  Jenga produit.

  Détails qui coûtent cher quand on les découvre en production, et que le
  module traite par défaut : l'**horodatage** est toujours posé, sans quoi
  toute la production déjà distribuée devient non fiable à l'expiration du
  certificat ; sur macOS le *hardened runtime* est activé, sans quoi la
  notarisation est acceptée puis rejetée par courriel ; et le ticket est
  **agrafé** au fichier, sans quoi un utilisateur hors ligne voit encore
  l'avertissement.

  Deux outils par système, parce qu'ils ne vivent pas au même endroit :
  `signtool` du SDK Windows ou `osslsigncode`, qui permet de signer un binaire
  Windows **depuis un CI Linux** ; `codesign` ou `rcodesign`.

  **Les mots de passe ne vont pas dans le fichier de projet** : Jenga lit
  `JENGA_WINDOWS_CERT_PASSWORD` et `JENGA_GPG_PASSPHRASE` d'abord, avertit
  quand un secret vient du `.jenga`, et ne journalise jamais un secret.

  Jenga **relit** la signature après l'avoir posée : une signature écrite n'est
  pas une signature valide, et c'est justement la différence qui compte pour
  l'utilisateur final. Un certificat auto-signé se pose parfaitement et ne vaut
  rien chez lui ; le message le dit.

  Neuf tests, dont un de bout en bout qui signe un vrai PE avec un certificat
  jetable et relit l'en-tête.

## v2.7.0

### Ajouté

- **Binaires universels macOS et iOS.** `macosarchs(["arm64", "x86_64"])` et
  `iosarchs([...])` sont l'équivalent Apple de `androidabis` et `harmonyabis` :
  Jenga compile une fois **par architecture**, chacune dans son propre dossier
  d'objets, puis assemble le résultat avec `lipo`. Sans eux, un exécutable
  macOS ne tourne que sur la moitié du parc : Apple Silicon **ou** Intel, et
  jamais les deux. Le mécanisme est dans `Core/Builders/AppleUniversal.py`, qui
  reprend délibérément la structure du chemin multi-ABI d'Android pour qu'on
  puisse lire les trois côte à côte.

  Un seul appel `clang -arch arm64 -arch x86_64` aurait été plus court, et
  c'est ce que fait Xcode. Il est inutilisable ici : clang refuse de combiner
  plusieurs `-arch` avec la génération des dépendances (`-MD -MF`), donc avec
  la compilation incrémentale.

  **Sur iOS, cela ne concerne que le simulateur.** Ce n'est pas une limitation
  de Jenga : `lipo` refuse deux tranches de la même architecture, et depuis les
  Mac Apple Silicon l'appareil et le simulateur sont tous deux en `arm64`. Sur
  une cible appareil, `iosarchs` est ignoré avec un message qui le dit. Pour
  livrer appareil **et** simulateur dans un même paquet, le format est le
  `.xcframework`, qui empile des binaires au lieu de les fusionner.

- **`jenga kit` emporte les dossiers de bibliothèques externes au workspace.**
  Un kit dont un module dépendait d'une bibliothèque rangée hors de l'espace de
  travail se montait sans elle, et l'édition de liens échouait chez celui qui
  recevait le kit.

### Corrigé

- **L'édition de liens macOS ne recevait pas `-arch`.** La compilation, si.
  Tant que la cible était l'architecture de la machine, clang devinait juste et
  le défaut restait invisible. Dès qu'on croise les architectures, pour un
  binaire universel ou pour un Mac Intel qui construit vers Apple Silicon, le
  lieur prend sa valeur par défaut et refuse les objets :

  ```
  ld: building for macOS-x86_64 but attempting to link file built for macOS-arm64
  ```

  Le message accuse les objets, alors que c'est la ligne de liaison qui est
  incomplète. Compilation et liaison lisent maintenant la même fonction.

- **`jenga install harmony-sdk` n'enregistrait aucune chaîne d'outils.** La
  branche `android-ndk` appelait `_UpsertToolchains` après installation, la
  branche `harmony-sdk` ne le faisait pas. Le SDK s'installait donc
  correctement, `OHOS_SDK` était posée, et **toute construction HarmonyOS
  échouait sans dire pourquoi**. La chaîne s'enregistre désormais sous le nom
  `ohos-ndk`, celui que `Core/Builder.py` demande.

### Documentation

- L'URL d'installation du guide complet pointait sur `github.com/votre-org/jenga.git`,
  un texte à remplacer que personne n'avait remplacé. Elle pointe maintenant sur
  le vrai dépôt, avec la mise en garde qui manquait : **le dépôt est public, donc
  si Git réclame un mot de passe, c'est que l'URL est fausse.** GitHub répond la
  même chose pour un dépôt privé et pour un dépôt inexistant, et le message parle
  d'authentification alors que le problème est l'adresse. S'y ajoutent les deux
  sorties de `externally-managed-environment` sur macOS et Linux récents.

## v2.6.3

### Ajouté

- **`jenga kit` — extraire un kit redistribuable d'un workspace.**
  `jenga kit --target M --config all --platform P --output D` récolte les
  en-têtes publics et les bibliothèques déjà construites des modules demandés,
  puis écrit un fichier de configuration Jenga que le consommateur charge par
  `useconfig()`. La commande résout la **fermeture transitive** : une archive
  statique ne contient pas ses dépendances, elle garde ses trous — demander
  `NKLogger` emporte les six modules, sans quoi le kit compile et ne lie pas.

### Corrigé

- **L'évaluateur de filtres renonçait devant `!` et `||`.** Un kit Windows
  sortait donc **sans `user32` ni `gdi32`** — impossible d'ouvrir une fenêtre
  chez celui qui le reçoit — parce que les liens Windows sont posés sous
  `system:Windows && !options:windows-runtime=uwp && !system:XboxSeries && !system:XboxOne`.
  L'évaluateur traite maintenant `&&`, `||` et `!`. Une option n'est jamais
  posée au moment de fabriquer un kit : `options:x` est faux, `!options:x` vrai.
  Un atome de genre inconnu rend l'expression fausse, **sans** négation — on
  préfère un lien manquant, qui se voit, à un lien de trop, qui ne se voit pas.
  Le kit NKWindow passe de 0 à 15 bibliothèques système.

## v2.6.2

### Corrigé

- **`%{Projet.location}` ne se résolvait pas sous `with filter(...)`.**
  Mesuré par l'agent Noge sur Nkentseu le 2026-09-04 : dans la sous-suite
  `ReflectPhase5` de `NKSerialization` (déclarée sous le filtre desktop, comme
  toutes les suites de Nkentseu), `includedirs(["%{NKMath.location}/src"])`
  arrivait **littéral** au compilateur — `-I%{NKMath.location}/src` —
  parce que `includedirs()` sous filtre écrit dans `_filteredIncludeDirs`,
  que l'expansion du Loader sautait (attribut privé) et que le Builder
  fusionnait tel quel ; `ResolveProjectPath` rendait ensuite la chaîne
  intacte dès qu'elle contenait `%{`. Ce n'était pas la sous-suite : hors
  filtre, la même ligne se résolvait. Trois gestes, du bas vers le haut :
  - `Variables.ExpandAll` expanse les formes filtrées (`_filtered*`) comme
    les formes nues — même propriété, même expansion ;
  - `Builder.ResolveProjectPath` **expanse avant de résoudre** : une variable
    qui ne se lit qu'à la construction (`%{cfg.*}`) ou une forme filtrée d'un
    espace construit sans Loader arrive absolue au compilateur ; une variable
    inconnue reste intacte, jamais inventée ;
  - le Loader rend les locations de projet **absolues avant l'expansion** :
    en espace mono-fichier, `%{A.location}` lisait `location("libA")` tel
    qu'écrit — relatif — puis le collait à la location du *lecteur*
    (`<wks>/libB/libA/src`), faux en silence. C'est la forme « reste relatif »
    du même signalement.

  Les `.jenga` inclus (`with include(...)`) avaient déjà une location absolue
  à la sortie de l'`include` : c'est pour cela que la forme nue de
  `%{X.location}` marchait dans Nkentseu depuis toujours, et que seule la
  forme sous filtre manquait.

### Témoin

`tests/test_filtered_variables.py` — 9 cas. Par le Loader : sous-suite sous
filtre → `_filteredIncludeDirs` et `_filteredLibDirs` absolus ; sous-suite
sans filtre et suite principale inchangées ; espace mono-fichier à locations
relatives → `%{A.location}/src` absolu, sous filtre aussi ; une variable de
construction (`%{cfg.buildcfg}`) est laissée au Builder. Par le Builder sans
Loader : `ResolveProjectPath` expanse puis résout, les listes filtrées
fusionnées se résolvent à l'usage, un projet inconnu reste intact. Espace
réel compilé : une sous-suite sous filtre inclut un en-tête qui n'existe
**que** sous `%{Far.location}/include` et `jenga test` la lance
(`REACH RAN 9`) ; **mutation** — l'en-tête déplacé → rouge. Contre-épreuve
sur le produit : `_filtered*` de nouveau sautés par `ExpandAll` → rouge ;
`ResolveProjectPath` rendu sourd → rouge ; locations rendues absolues après
l'expansion → rouge. Le chargement réel de `Nkentseu.jenga` (60 suites)
passe inchangé, et ne laisse plus aucun `%{X.location}` littéral dans les
listes filtrées.

## v2.6.1

### Corrigé

- **Le bloc `test()` remettait le projet courant à `None` en sortant**
  (`Api.py`, `test.__exit__`). Deux conséquences, mesurées par l'agent Noge sur
  Nkentseu le 2026-09-04 après usage de 2.6.0 : **un second `with test("…")`
  dans le même projet échouait** (*« test context must be placed directly
  inside a project block »*), et **tout mot du DSL écrit après un bloc `test()`
  était ignoré en silence** — un `.jenga` qui déclare et dont la déclaration ne
  produit rien. Les sous-suites que `testownmain()` rend possibles
  (NKSerialization ×5, NKECS, NKXR, bancs NKLogger/NKTime) étaient nommées,
  pas actives. Le bloc **rend le projet tel qu'il l'a trouvé** : plusieurs
  `test()` par projet = plusieurs suites (`X_Tests`, `X_Sub_Tests`) ; un mot
  après le bloc s'applique au parent.

### Ajouté

- **Un mot du DSL hors de sa portée se refuse, en le disant.** 128 mots
  commençaient par `if _currentProject:` et ne faisaient rien sinon. Ils sont
  désormais enveloppés (`_RefuseOutside`, fin de `Core/Api.py`) : hors portée,
  `RuntimeError` qui nomme **le mot et la ligne du `.jenga`** —
  `'files()' used outside any project block (at D:\…\Core.jenga:12). It would
  have had no effect: refused rather than ignored.` Quatre portées : projet
  (120 mots), `test()` (5 : `testfiles`, `testoptions`, `testmainfile`,
  `testmaintemplate`, `testownmain`), projet-ou-toolchain (`cflags`,
  `cxxflags`, `ldflags`), projet-ou-workspace (`emscriptenfullscreenshell`).
  Les mots qui portent déjà leur refus (`usetoolchain`, `firewallrule`, …) ou
  qui ont un repli d'une portée à l'autre (`defines`, `warnings`, …) ne
  changent pas. À l'intérieur de leur portée, rien ne change.

### Témoin

`tests/test_dsl_scope.py` — 10 cas : deux `test()` dans un projet → deux
suites (`Serial_Tests`, `Serial_Bench_Tests` avec `testownmain`) ; un mot après
le bloc → honoré par le parent, pas par la suite ; le projet courant est le
parent à la sortie ; `files()` hors projet → erreur nommant le mot et la
ligne ; `testfiles()`/`testownmain()` hors `test()` → erreur ; `ldflags()`
accepté dans une toolchain, refusé hors des deux ; noms conservés ; par le
Loader : le `.jenga` à deux suites + mot après charge, le `.jenga` au mot hors
projet est refusé avec `Wl.jenga:4`. Contre-épreuve sur le produit : `None`
remis à la sortie de `test()` → rouge ; enveloppes retirées → rouge. Le
chargement réel de `Nkentseu.jenga` (60 suites, 35+ fichiers) passe inchangé.

## v2.6.0

### Ajouté

- **`testownmain()` — la suite fournit son propre `main()`, Jenga n'en génère
  pas.** Jusqu'ici la seule forme était un contournement : `testmaintemplate()`
  pointé sur un fichier **vide**, pour que rien ne soit injecté (Nkentseu :
  NKPhysics, NKCollision, NKImage). Le mot dit ce qu'il fait, et le Builder
  vérifie avant de compiler — **une suite, un `main()`** :
  - `testownmain()` sans aucun `main()` dans ses sources → erreur ;
  - **deux `main()` ou plus, quelle que soit la forme → refusé en nommant les
    fichiers** (`Test suite 'X_Tests' defines main() in 2 files: a.cpp, b.cpp`)
    et en disant la forme attendue : une sous-suite par programme
    (`with test("Sub"):`). NKSerialization en a 6, NKXR 5, NKAudio 5 : ce sont
    des sous-suites à déclarer, pas une suite à fusionner ;
  - un `main()` sans le mot alors que Jenga en génère un → refusé **en disant
    le mot** (`declare testownmain()`), plutôt qu'un `multiple definition of
    main` du lieur. L'ancien contournement au gabarit vide reste accepté.
  - `testownmain()` et `testmaintemplate()` dans la même suite se contredisent :
    erreur au chargement.

  Détection textuelle (`int|auto|void main|wmain|WinMain|wWinMain(` suivi d'une
  accolade avant tout point-virgule, commentaires retirés) : bruyante quand
  elle se trompe, jamais silencieuse ; dans l'autre sens le lieur rattrape.

- **`jenga test` / `jenga run` mettent le `bin` de la chaîne en tête du
  `PATH` au moment d'exécuter la cible** — et les dossiers de sortie des
  `SharedLib` dont elle dépend, transitivement. Mesuré sur Nkentseu le
  2026-09-04 : `NKMath_Tests.exe`, lié contre `libstdc++-6.dll` de clang-mingw,
  sortait en **127 muet** dès que `ucrt64/bin` n'était pas sur le `PATH` de
  l'appelant ; la suite était verte, le verdict n'arrivait pas. La chaîne est
  celle **du projet** (filtres appliqués, `Builder.ResolveProjectToolchain`),
  pas celle de l'espace de travail. `--no-runtime-path` reproduit
  l'environnement d'un utilisateur — c'est ainsi qu'on vérifie qu'un binaire
  est autonome.

- **Un binaire qui n'a PAS démarré se dit.** `0xC0000135`
  (`STATUS_DLL_NOT_FOUND`), `0xC0000139`, `0xC000007B` — sous leur forme signée
  aussi, telle que Python les rend — et `127` ne sont plus des échecs
  ordinaires : `jenga test`/`run` nomment la cible, le code, et **les DLL
  importées introuvables** (table d'import PE lue sans dépendance externe ;
  les API sets `api-ms-win-*` sont ignorés) à côté du binaire, sur le `PATH`
  réellement utilisé et dans les répertoires système ; puis le remède
  (`staticruntime()` / `-static-libstdc++ -static-libgcc`, ou livrer la DLL).
  Sur le vrai `NKMath_Tests.exe` : `libgcc_s_seh-1.dll, libwinpthread-1.dll,
  libstdc++-6.dll`. Nouveau module `Jenga/Utils/RuntimeDiag.py`.

### Mesuré, et pas corrigé côté Jenga

- **`config/toolchain.jenga:92-94` de Nkentseu (`-static`) n'atteint pas le
  lien — parce qu'il n'est pas dans la branche exécutée.** Ces lignes sont dans
  le bloc *« Cross-compilation Windows depuis Linux/WSL2 »* (`else:`). Le bloc
  Windows natif (`if os.name == "nt":`, l. 34-55) promet en commentaire le
  lien statique du runtime et ne passe que `--target=x86_64-w64-windows-gnu`.
  Mesuré sur l'espace de travail chargé : `nk-windows-clang-mingw.ldflags ==
  ['--target=x86_64-w64-windows-gnu']`, et `NKMath_Tests` résout bien vers
  cette chaîne (`_explicitToolchain=True` après filtres). Jenga honore ce
  qu'on lui donne ; le défaut est dans le `.jenga`, à corriger là.

### Témoin

`tests/test_unittest_runner.py` — 14 cas. Sans compilateur : définition contre
déclaration contre commentaire, `WinMain`, deux fichiers ; codes du chargeur
sous les deux signes ; un fichier qui n'est pas un PE. Avec compilateur : la
suite démarre quand le `PATH` de l'appelant ignore la chaîne ; avec
`--no-runtime-path` sur ce même `PATH`, `jenga test` et `jenga run` disent
`STATUS_DLL_NOT_FOUND` et `libstdc++-6.dll` ; `testownmain()` compile et son
`main` s'exécute (`OWN MAIN RAN 5`) ; deux `main()` refusés en nommant les deux
fichiers ; un `main()` sans le mot refusé en disant le mot ; mutation : le mot
retiré → rouge ; `testownmain()` + `testmaintemplate()` → contradiction dite.
Contre-épreuve sur le produit : runner sans PATH d'exécution → 2 rouges ;
Builder qui ne compte plus les `main()` → 3 rouges.

## v2.5.0

### Ajouté

- **`dutc(enable, allow=[...])` / `dute(enable, allow=[...])` — les politiques
  de tests unitaires ont une liste blanche par projet.** Mesuré sur Nkentseu le
  2026-09-04 : `Nkentseu.jenga` porte `dutc(enable=True)` / `dute(enable=True)`
  depuis le 2026-03-12, et **aucun des 60 projets `*_Tests` ne pouvait rougir**
  depuis six mois — la politique n'avait qu'une portée : tout l'espace de
  travail. Rouvrir les tests « module par module » n'avait pas de forme.

  ```python
  dutc(enable=True, allow=["NKCore_Tests", "NKMath_Tests"])
  dute(enable=True, allow=["NKCore_Tests", "NKMath_Tests"])
  ```

  La politique reste posée ; les suites nommées y échappent. Les deux listes
  sont **distinctes**, comme les deux politiques : une suite peut être
  compilable sans être exécutable, et inversement. `allow` remplace la liste
  précédente (il ne l'étend pas) ; une chaîne seule vaut une liste d'un élément.
  Lue par le Builder (`_ApplyUnitTestCompilationPolicy`), `jenga test` et
  `jenga run`. `__Unitest__`, la bibliothèque du cadre de test, suit les
  suites : elle se construit dès qu'une suite autorisée en dépend.

  **Un nom inconnu est une erreur dite, pas un silence** — vérifiée à la
  fermeture du bloc `with workspace(...)`, quand les projets des `include` sont
  connus : `dutc(allow=...) : projet de test inconnu 'NKCore' dans l'espace de
  travail 'Nkentseu' — vouliez-vous dire 'NKCore_Tests' ? Suites connues : …`.
  Une liste blanche qui accepterait l'inconnu « autoriserait » une faute de
  frappe et laisserait la vraie suite bloquée sans un mot.

  Variables : `%{wks.unittestcompilationallow}` / `%{wks.unittestexecutionallow}`.

- **`jenga build --force-tests`** — construit une cible de test malgré `dutc`,
  pour cette invocation. C'est le relais que `jenga test --force` et
  `jenga run --force` transmettent au Builder (voir Corrigé). Nommé
  `--force-tests` et non `--force` : sur `build`, un `--force` nu se lirait
  « recompile tout ».

### Corrigé

- **`jenga test --force` et `jenga run --force` n'avaient aucun effet.** Les
  deux commandes levaient leurs propres contrôles (`Test.py`, `Run.py`) puis
  appelaient `jenga build --target X_Tests` **sans rien transmettre** : le
  Builder rebloquait la cible que la commande venait d'autoriser — mesuré sur
  Nkentseu : *« Blocked target: 'NKPhysics_Tests' »* malgré `--force
  --no-daemon`. Le drapeau traverse désormais jusqu'au Builder
  (`Builder.forceUnitTests`), en direct comme via le daemon (`force` / `force_tests`
  relayés dans les trois commandes).

### Comportement inchangé

- Un espace de travail **sans** `allow` et **sans** `--force` se comporte
  exactement comme avant : tests exclus du build par défaut, cible de test
  explicite bloquée avec le même message (complété d'une phrase qui dit comment
  la lever), `jenga test` refusé par `dute`.

### Témoin

`tests/test_unittest_policy.py` — 23 cas. Sept sur la politique du Builder
(liste blanche, `__Unitest__` conservé pour une suite autorisée, `--force`,
politique éteinte), sept sur le DSL (forme, chaîne seule, erreur dite avec les
suites connues et la suggestion `_Tests`, exception en vol non masquée), et
**neuf sur un espace de travail réel** compilé par le compilateur de la machine
(sautés, en le disant, s'il n'y en a pas) : suite listée compilée **et lancée**,
suite non listée bloquée avec le message, `--force` qui débloque `test`, `run`
et `build --force-tests`, puis **deux mutations qui font rougir** — la suite
retirée de la liste redevient bloquée, et une assertion cassée dans le `.cpp`
fait échouer `jenga test` (preuve que le binaire est lancé, pas seulement
construit). Contre-épreuve faite sur le produit : le Builder rendu sourd à
`forceUnitTests` → 4 rouges ; `jenga test` ne relayant plus `--force-tests` →
1 rouge.

## v2.4.0

### Retiré

- **Le sous-module `Jenga/Exemples/Nkentseu` est retiré du dépôt.** Ce n'est pas
  du ménage : **le dépôt n'était pas clonable.** Mesuré par le clone lui-même :

  ```
  git clone --recurse-submodules <jenga>
  Submodule path 'Jenga/Exemples/Nkentseu': checked out '05f25e39...'
  fatal: No url found for submodule path
         'Jenga/Exemples/Nkentseu/Externals/Libs/NKSPIRVCross' in .gitmodules
  fatal: Failed to recurse into submodule path 'Jenga/Exemples/Nkentseu'
  EXIT = 128
  ```

  La cause est **un cran plus bas que le sous-module lui-même**. Le commit
  épinglé `05f25e39` (28/03/2026) se récupère très bien ; il est peuplé
  (2 351 fichiers). Mais l'instantané de Nkentseu de mars 2026 porte
  **deux gitlinks orphelins** — `Externals/Libs/NKSPIRVCross` et
  `Externals/Libs/NKShaderc`, enregistrés en mode `160000` dans son arbre —
  **sans aucun fichier `.gitmodules` pour leur donner une URL**. Git ne peut donc
  pas descendre d'un niveau, et abandonne le clone entier.

  Jenga ne peut pas réparer ça depuis son côté : le défaut est dans le contenu
  du commit épinglé, pas dans sa déclaration.
  - Retrait complet, pas un `rm` : `.gitmodules` (supprimé, la déclaration y
    était unique), gitlink de l'index, page wiki `Docs/wiki/Exemples.md` (FR+EN),
    exclusions de `scripts/build_examples_archive.py` et de `pyproject.toml`,
    mentions de `cri.sh` / `cri.bat` / `.github/workflows/release.yml`, et le
    garde-fou « ne jamais committer le pointeur » devenu sans objet dans
    `gitcommit.sh`, `gitpush.sh`, `gitpush.bat`.
  - **Le catalogue de `jenga examples` n'est pas touché** : vérifié, son
    dictionnaire `EXAMPLES` (28 entrées) ne contenait aucun identifiant
    `Nkentseu` — l'exemple n'a jamais été listé ni documenté par la commande. Il
    n'était atteignable que par coïncidence de chemin
    (`jenga examples copy Nkentseu` dans un clone), ce qui retourne désormais
    l'erreur « exemple introuvable » habituelle.

### Changement de comportement

- **Jenga ne crée plus de `.vscode/` quand aucun éditeur n'est détecté.**
  Signalé par un utilisateur de NKCode : *« je croyais que le `.vscode` ne devait
  être là que quand on code sur VSCode »*. Il avait raison — `DetectEditors`
  finissait par :

  ```python
  # Si rien detecte, on assume VSCode (le plus repandu) [...]
  if not any(e in found for e in ("vscode", "jetbrains", "sublime", "neovim")):
      found.insert(0, "vscode")
  ```

  Trois défauts, et **le deuxième est celui qui rendait la chose durable** :

  1. un dossier apparaissait pour un éditeur que l'utilisateur n'ouvre jamais ;
  2. ce dossier était ensuite **détecté** par le test `(root / ".vscode").exists()`
     dix lignes plus haut — donc une *supposition* du premier passage devenait un
     *fait* au second, définitivement. Un défaut qui se confirme lui-même ne se
     corrige jamais tout seul, et il devient indiscernable d'un choix de
     l'utilisateur ;
  3. il écrivait dans un fichier versionné que l'utilisateur partage avec ses
     propres réglages.

  **Ce qui remplace** : Jenga n'écrit que pour un éditeur **dont la trace
  existe**. Sans trace, seul `pyrightconfig.json` est produit — il n'appartient à
  aucun éditeur, tout client LSP le consomme (NKCode compris), et il n'engage
  rien.

  **`.nkcode/` est désormais reconnu** comme marqueur d'espace de travail. Ce
  n'est pas décoratif : NKCode y écrit réellement `compile_commands.json`,
  `session.nk`, `ui.cfg` et `last_build_fail.log`.

  **Rien n'est retiré à VSCode.** Un espace qui a déjà un `.vscode/` continue
  d'être configuré ; celui qui n'en a pas encore le demande une fois, par
  `jenga ide-setup --editor vscode`. *Un opt-in explicite vaut mieux qu'un
  dossier apparu tout seul.*

  Vérifié par quatre cas, dont un d'anti-régression — sans lui on prouverait
  seulement qu'on a désactivé quelque chose :

  | cas | `.vscode/` | `pyrightconfig.json` |
  |---|---|---|
  | espace vierge, aucun marqueur | non | oui |
  | espace avec `.nkcode/` | non | oui |
  | espace avec `.vscode/` déjà là | **oui** | oui |
  | `ide-setup --editor vscode` | **oui** | — |

  ⚠️ **Et la contre-épreuve a été faite** : le défaut réinjecté, le premier cas
  repasse à `.vscode/` créé. Un banc qui n'a jamais rougi est une intention, pas
  un contrôle.

### Limites connues

- **Jenga perd ici son seul exemple à grande échelle**, et c'est mesuré :
  l'exemple retiré comptait **35 fichiers `.jenga` et 1 226 fichiers source** ;
  le plus gros restant, `27_nk_window`, en compte **2 et 135**. Aucun exemple
  restant ne démontre la composition multi-`.jenga` par `include()` à cette
  échelle. Le remplacer — ou pointer vers le dépôt Nkentseu public — reste à
  décider.
- Le contenu retiré (arborescence de mars 2026, `Modules/Runtime/`, plus 431
  entrées modifiées non commitées) a été **archivé avant la coupe**, hors dépôt.
- **Ré-ajouter un jour un exemple Nkentseu suppose de vérifier d'abord que le
  commit visé déclare ses propres sous-modules.** C'est exactement ce qui
  manquait ici, et un `.gitmodules` correct côté Jenga ne suffit pas à s'en
  prémunir.

## v2.3.0

> ⚠️ Ce fichier saute de `v2.0.5` à `v2.3.0` : les versions intermédiaires n'y
> ont pas été consignées. L'entrée ci-dessous ne couvre donc **que** ce qui est
> décrit, pas l'écart.

### Ajouté

- **`jenga build --keep-going` / `-k`** — construit tout ce qui peut l'être au
  lieu de s'arrêter à la première cible en échec, et distingue **quatre états**
  dans le compte-rendu final : *réussie*, *échouée* (avec son nom), **sautée**
  (non tentée, une dépendance a échoué) et *non atteinte*.
  - **« Sautée » est la catégorie utile** : elle sépare « cassé » de « bloqué
    par autre chose ». Une cible bloquée n'est **pas tentée** — la tenter
    produit une erreur *dérivée* (`no such file or directory` sur une archive
    absente) qui ressemble à un second défaut et fait réparer deux fois le même.
  - Relayé jusqu'au bout : `jenga rebuild -k`, chemin **daemon**, et événement
    structuré `OnProjectSkipped(project, blocker)` pour les hôtes embarqués.
- **`jenga build --tests`** — inclut les cibles de test dans le build du
  workspace, d'où elles sont désormais exclues par défaut (voir ci-dessous).

### Modifié

- **Une cible de test est une RACINE, jamais une dépendance.** Les cibles de
  test sont **exclues du build sans `--target`** : mesuré sur un workspace réel
  de 272 cibles, 66 étaient des tests — **24 %** de travail non demandé. Les
  nommer explicitement (`--target X_Tests`, `jenga test`) les construit
  toujours. Le cadre `__Unitest__` devenu orphelin est élagué avec elles
  (condition « plus aucun dépendant » vérifiée, pas supposée).
- **`Projects Built` ne compte plus que les réussites.** Le compteur
  s'incrémentait **même en échec** : le pied de page annonçait « 1/5 » là où
  zéro cible avait abouti. Les chiffres d'avancement lus dans ce pied de page
  **surestimaient**. Nouvelle ligne `Not reached` pour les cibles jamais
  atteintes après un arrêt.

### Corrigé

- **`dependson()` vers une cible de test lève désormais une erreur** nommant
  l'arête fautive. La propriété était vraie par accident d'usage — rien ne
  l'imposait.

### Changement de comportement

- **`--verbose` ne poursuit plus après un échec.** C'était un `--keep-going`
  accidentel (`if not self.verbose: break`), non documenté et à la mauvaise
  sémantique : il *tentait* les cibles bloquées. Un drapeau de verbosité ne
  décide pas de la politique d'échec. Utiliser `--keep-going`.

### Limites connues

- L'empaquetage **APK (Android)** et **HAP (HarmonyOS)** n'honore pas
  `--keep-going` : ces builders redéfinissent `Build()` et ne délèguent à la
  boucle générique que la phase de compilation. Constat de **lecture du code**,
  non mesuré sur émulateur.

## v2.0.5

### Ajouté

- **`useconfig(*chemins)`** — config partagée au niveau workspace. Charge un ou
  plusieurs fichiers de config (de simples `.jenga` ne contenant que des
  définitions : constantes, classes, fonctions) et **propage leurs symboles** au
  workspace **et à tous les `.jenga` inclus via `include(...)`**, sans aucun
  `import`. Permet des fichiers `.jenga` de module beaucoup plus propres (plus de
  `from Jenga import *` ni `from config import *` répétés dans chaque module).
  - Le fichier de config peut vivre dans un **sous-dossier** (chemin explicite) et
    n'a **pas besoin** de `from Jenga import *` (l'API Jenga y est injectée).
  - **Multi-fichiers** : `useconfig("a.jenga", "b.jenga")` (les derniers
    surchargent). Constantes, classes et fonctions sont toutes propagées.
  - Additif et rétro-compatible : l'ancien `from config import *` continue de
    fonctionner. Implémentation : `Jenga/Core/Api.py` (`useconfig`) au-dessus de
    la propagation `_workspaceGlobals` (`Jenga/Core/Loader.py`).
  - Doc : [DSL-Reference](https://github.com/RihenUniverse/Jenga/wiki/DSL-Reference#config-partagée--useconfig) ·
    exemple : `Jenga/Exemples/12_external_includes`.

## v2.0.4

### Ajouté

- **Installateur self-extracting MAISON** (`Jenga/Tools/Installer/`) — alternative
  intégrée à Inno Setup / WiX, sans dépendance externe :
  - Stub C portable (`Stub/Installer.c`) + payload (manifeste + archive) + trailer
    80 octets avec **SHA-256 anti-tampering** (vérifié AVANT extraction).
  - Builder Python (`Builder.py`) : compile le stub, assemble le payload.
  - **Anti-faux-positifs antivirus** (`Resource.py`) : VERSIONINFO (éditeur
    Rihen, version, description, copyright) + **manifeste UAC `asInvoker`**
    (compatibilité OS Win7→Win11, DPI aware) embarqués dans le PE Windows.
  - **Signature de code multi-plateforme** (`Signing.py`) : Authenticode
    (`signtool`) sur Windows, `codesign` sur macOS, signature détachée GPG
    sur Linux. Skip propre sans certificat (warning, pas erreur).
  - **Icône composée** (`Branding.py`) : icône user + petit "Jenga" incrusté
    en bas à droite sur le stub Setup.exe (les raccourcis user gardent l'icône
    propre). Pillow soft-dep avec dégradation gracieuse.
  - Raccourcis Windows (`.lnk` via COM/IShellLink), Linux (`.desktop`),
    entrée Programmes et fonctionnalités (registre Uninstall HKCU),
    règles pare-feu via `FirewallSpec`.
  - Intégré à `jenga package --type jng` (Windows/Linux/macOS) sans
    remplacer msi/exe/zip/deb/pkg.
- **DSL signature** (8 fonctions, `Jenga/Core/Api.py`) : `signingcertificate(path)`,
  `signingpassword(pwd)`, `signingthumbprint(hex)`, `signingidentity(name)`,
  `signingtimestampurl(url)`, `signinggpgkey(id)`, `signingentitlements(path)`,
  `signingrequireadmin(bool)`.
- **Résumé final des warnings/erreurs de build** (`Jenga/Utils/Reporter.py`) :
  `Reporter.PrintCollectedSummary()` affiche un encadré rouge/jaune après
  "BUILD COMPLETED" listant **tous** les warnings et erreurs émis pendant
  le build — fini les warnings critiques noyés dans 1000 lignes de logs.
  Nouveau flag `Reporter.Warning(..., critical=True)` pour les warnings
  bloquants fonctionnellement (ex. APK non signable).

### Corrigé

- **Sessions Windows aveugles aux `setx`** (`Jenga/_envbackfill.py`) : à
  `import Jenga`, hydrate `os.environ` depuis `HKCU\\Environment` puis
  `HKLM\\…\\Environment` pour `ANDROID_*`, `JAVA_HOME`, `EMSDK`, `OHOS_SDK`,
  `GameDK`, `ZIG_ROOT`. Plus besoin de redémarrer le terminal après un
  `setx`/Paramètres Système. No-op sur Unix.
- **`AndroidBuilder` retournait 0 silencieusement pour une cible lib**
  (`Jenga/Core/Builders/Android.py`) : cibler une `StaticLib`/`SharedLib`
  pour Android (`jenga build --platform android --target NKWindow`) ne
  faisait rien et sortait avec succès. Le builder délègue maintenant à
  `super().Build()` pour compiler la lib + sa chaîne de deps via
  `DependencyResolver`, avec message clair. Idem sans target et sans app
  déclaré dans le workspace.
- **Target introuvable peu visible** (`Jenga/Core/Builder.py`) : `Build()`
  attrape maintenant `ValueError` (en plus de `RuntimeError`) levé par
  `DependencyResolver.ResolveBuildOrder` et affiche la liste des projets
  disponibles.
- **Warning keystore Android escalé en `critical=True`** : remonte dans le
  résumé final en rouge (impossible à manquer même au milieu de logs).

## v2.0.3

### Corrigé
- **Génération des `.jenga` cassée** : `jenga project` écrivait le bloc
  `with project(...)` **sans indentation** (donc hors du `with workspace(...)`)
  et répétait le shebang `#!/usr/bin/env python3` à chaque projet. Le workspace
  généré était sémantiquement invalide (projets non rattachés). Le bloc est
  désormais correctement indenté **dans** le workspace, sans shebang dupliqué.
- Mode interactif : la bannière s'affichait **deux fois** → une seule.
- Mode interactif : l'aperçu de structure reflète la **vraie** arborescence
  (le projet vit dans `<workspace>/<projet>/`, plus de `src/`/`include/` à la racine).

### Ajouté
- `jenga workspace <nom>` crée le workspace dans un **dossier à son nom**
  (`<nom>/<nom>.jenga`), pour que les projets créés ensuite tombent dans
  `<workspace>/<projet>` (ex. `lou/bob`). `--path` devient le dossier parent.
- **Projet inline ou fichier `.jenga` séparé** : `jenga project <nom> --separate`
  (ou la question en mode interactif) crée le projet dans son propre `.jenga`,
  rattaché au workspace via `with include(...)`. Par défaut, le projet reste
  inline dans le `.jenga` du workspace.
- Fichiers de **coloration IDE** (`.vscode/settings.json`, `pyrightconfig.json`)
  générés **dès la création** du workspace (comme au premier `jenga build`).
- **`.gitignore`** généré à la création : exclut les fichiers IDE (qui
  contiennent un `extraPaths` absolu, machine-spécifique), `Build/` et les caches.

### Notes
- Le projet n'est créable **que dans un workspace** ; `jenga project` peut être
  lancé depuis la racine du workspace **ou un sous-dossier** (remontée auto vers
  le `.jenga`).

## v2.0.2

- Réseau/pare-feu **multi-plateforme** à l'installation (Windows `netsh`,
  macOS `socketfilterfw`, Linux `ufw`/`firewalld`/`iptables`, Android, iOS,
  HarmonyOS) via `Core/FirewallSpec.py` + DSL (`networkenabled`, `firewallrule`,
  `bonjourservices`, …).
- **Version centralisée** dans `Jenga/_version.py` (source unique).
- **Éditeur = Rihen** par défaut (installeurs MSI/Inno/DEB, métadonnées).
- HarmonyOS, documentation/wiki bilingue, nettoyage du dépôt.

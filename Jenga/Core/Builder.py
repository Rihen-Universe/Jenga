#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Builder – Classe de base pour tous les builders de plateforme.
Coordonne le build : résolution des dépendances, compilation, link.
AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
"""

import abc
import hashlib
import json
import time
import glob
import re
import fnmatch
import os
import sys
import shutil
import multiprocessing
import concurrent.futures
from typing import List, Dict, Optional, Any, Tuple, Set
from pathlib import Path

from Jenga.Core import Api
from Jenga.Core.Api import Workspace, Project, Toolchain, ProjectKind, TargetOS, TargetArch, TargetEnv, CompilerFamily
from ..Utils import FileSystem, Process, Colored, Reporter, BuildLogger, ProcessResult
from .State import BuildState
from . import Cancel as _Cancel  # (2.10.2) annulation cooperative (voir Core/Cancel.py)
from .DependencyResolver import DependencyResolver
from .Toolchains import ToolchainManager
from .Platform import Platform
 
 
# ---------------------------------------------------------------------------
# Extensions de fichiers — constantes partagées entre tous les builders
# ---------------------------------------------------------------------------
 
# Extensions compilables par le compilateur natif C/C++/ObjC/ASM
NATIVE_COMPILABLE_EXTENSIONS: Set[str] = {
    '.c',
    '.cpp', '.cc', '.cxx', '.c++',
    '.cppm', '.ixx', '.mpp', '.c++m',   # C++20 modules
    '.m',                                 # Objective-C
    '.mm',                                # Objective-C++
    '.s', '.asm', '.S',                   # Assembleur
    '.rs',                                # Rust
    '.zig',                               # Zig
}
 
# Extensions gérées par des builders platform-spécifiques (pas par le compilateur natif)
# Ces fichiers sont déclarables dans files() mais ne passent pas dans Compile().
PLATFORM_SPECIFIC_EXTENSIONS: Dict[str, str] = {
    # HarmonyOS ArkTS — copiés dans entry/src/main/ets/ par HarmonyOsBuilder
    '.ts':   'harmonyos',
    '.ets':  'harmonyos',
    # Swift — compilé par XcodeBuilder (jamais par clang++ direct)
    '.swift': 'xcode',
    # Kotlin/Java Android — compilés par AndroidBuilder (javac + d8)
    '.kt':   'android',
    '.java': 'android',
    # Shaders — compilés par un shader compiler dédié (futur)
    '.hlsl': 'shader',
    '.glsl': 'shader',
    '.metal': 'xcode',
}


class Builder(abc.ABC):
    """
    Classe abstraite de base pour un builder spécifique à une plateforme/cible.
    Chaque sous-classe doit implémenter :
      - Compile()
      - Link()
      - GetOutputExtension()
    """

    def __init__(self,
                 workspace: Workspace,
                 config: str,
                 platform: str,
                 targetOs: TargetOS,
                 targetArch: TargetArch,
                 targetEnv: Optional[TargetEnv] = None,
                 verbose: bool = False,
                 action: str = "build",
                 options: Optional[List[str]] = None):
        self.workspace = workspace
        self.config = config
        self.platform = platform
        self.targetOs = targetOs
        self.targetArch = targetArch
        # Keep target env optional: when unspecified, toolchain resolution can
        # pick the best available ABI/environment for the target OS.
        self.targetEnv = targetEnv
        self.verbose = verbose
        self.action = (action or "build").strip().lower()
        self.options = sorted({str(opt).strip().lower() for opt in (options or []) if str(opt).strip()})

        self._expander = None
        if workspace:
            from .Variables import VariableExpander
            self._expander = VariableExpander(workspace=workspace)
            platform_value = platform if platform else targetOs.value
            target_env_value = targetEnv.value if targetEnv else ""
            self._expander.SetConfig({
                'name': config,
                'buildcfg': config,
                'configuration': config,
                'platform': platform_value,
                'system': targetOs.value,
                'os': targetOs.value,
                'arch': targetArch.value,
                'architecture': targetArch.value,
                'targetos': targetOs.value,
                'targetarch': targetArch.value,
                'env': target_env_value,
                'targetenv': target_env_value,
                'action': self.action,
                'options': " ".join(self.options),
            })

        # Create BuildState with platform/arch context for multi-ABI builds
        self.state = BuildState(workspace, platform=platform, targetArch=targetArch.value if targetArch else "")
        self.toolchainManager = ToolchainManager(workspace)
        self.toolchain: Optional[Toolchain] = None
        self._lastResult = None  # Last ProcessResult from compile/link

        # Parallel compilation: 0 = auto-detect, 1 = sequential, N = N jobs
        self.jobs = 0  # Will be set by BuildCommand.CreateBuilder()

        # ── Poursuivre apres un echec (--keep-going) ─────────────────────────
        #
        # False = arret a la premiere cible en echec (comportement historique).
        # True  = on construit TOUT ce qui peut l'etre, et le compte-rendu final
        #         separe « echouee » (cassee) de « sautee » (bloquee par une
        #         autre) — c'est cette distinction qui dit ou est le travail.
        #
        # ATTENTION, changement de comportement assume : jusqu'a la v2.2.0,
        # `--verbose` faisait office de keep-going ACCIDENTEL (`if not
        # self.verbose: break`). Un drapeau de VERBOSITE ne doit pas decider de
        # la politique d'echec, et cet effet de bord n'etait ni documente ni
        # correct : il TENTAIT les cibles bloquees au lieu de les sauter, et
        # produisait des erreurs derivees qui masquaient la panne d'origine.
        # La verbosite ne regle plus que la sortie ; l'arret se pilote ici.
        self.keepGoing = False  # Will be set by BuildCommand.CreateBuilder()

        # ── Construire aussi les racines de test (--tests) ───────────────────
        #
        # False = le build SANS cible ignore les racines de test. Une suite de
        # tests n'est pas ce qu'on demande quand on demande « construis le
        # projet » : sur Nkentseu, elle representait 66 des 272 cibles
        # ordonnancees (24 %). Demander explicitement une racine de test
        # (`--target X_Tests`, ou `jenga test`) la construit toujours, quel que
        # soit ce drapeau.
        self.buildTests = False  # Will be set by BuildCommand.CreateBuilder()
        # True = `jenga test --force` / `jenga run --force` / `jenga build
        # --force-tests` : la politique disableunittestcompilation est levee
        # POUR CETTE INVOCATION. Avant 2.5.0, les commandes levaient leurs
        # propres controles mais ne transmettaient rien ici, et le Builder
        # rebloquait : --force etait accepte et sans effet.
        self.forceUnitTests = False  # Will be set by BuildCommand.CreateBuilder()

        self._ValidateHostTarget()
        self._ResolveToolchain()
        # (2.8.8) Le toolchain PAR DEFAUT de ce build, garde a part : un projet
        # dont usetoolchain(nom) ne se resout pas y revient, au lieu d'heriter
        # du toolchain qu'a laisse le projet precedent.
        self._defaultToolchain = self.toolchain

    # Les builders qui cross-compilent depuis un hote non-natif (ex.
    # MacosZigBuilder : macOS depuis Windows/Linux via Zig) mettent cet attribut
    # a True pour lever les gardes host->target ci-dessous. Defaut False : aucun
    # builder existant n'est affecte.
    allowsCrossCompileFromNonHost = False

    def _ValidateHostTarget(self):
        if getattr(self, "allowsCrossCompileFromNonHost", False):
            return
        host_os = Platform.GetHostOS()
        if self.targetOs == TargetOS.MACOS and host_os != TargetOS.MACOS:
            raise RuntimeError(f"Cannot build for macOS from {host_os.value}. macOS builds require macOS with Apple toolchain.")
        if self.targetOs == TargetOS.IOS and host_os != TargetOS.MACOS:
            raise RuntimeError(f"Cannot build for iOS from {host_os.value}. iOS builds require macOS with Xcode.")
        if self.targetOs in (TargetOS.XBOX_ONE, TargetOS.XBOX_SERIES) and host_os != TargetOS.WINDOWS:
            raise RuntimeError(f"Cannot build for Xbox from {host_os.value}. Xbox builds require Windows with Microsoft GDK.")
        if self.targetOs == TargetOS.TVOS and host_os != TargetOS.MACOS:
            raise RuntimeError("tvOS builds require macOS.")
        if self.targetOs == TargetOS.WATCHOS and host_os != TargetOS.MACOS:
            raise RuntimeError("watchOS builds require macOS.")
        if self.targetOs == TargetOS.VISIONOS and host_os != TargetOS.MACOS:
            raise RuntimeError("visionOS builds require macOS with Xcode 15+.")

    # ------------------------------------------------------------------
    # (2.8.17) Refus de construire, et explication d'un lien manque
    # ------------------------------------------------------------------
    @staticmethod
    def DiagnostiquerLien(sortie: str) -> Optional[Dict[str, Any]]:
        # Des symboles introuvables qui n'existent QUE dans une bibliotheque C++ disent laquelle
        # les archives attendaient : « std::__cxx11:: » / « __glibcxx » = libstdc++ ;
        # « std::__1:: » = libc++. Rend {'attendue': ..., 'archives': [...]} ou None.
        import re
        if not sortie:
            return None
        n_gnu = n_llvm = 0
        archives: List[str] = []
        courant_manque = False
        for ligne in sortie.splitlines():
            manque = ("undefined symbol" in ligne) or ("undefined reference" in ligne)
            if manque:
                courant_manque = True
                if re.search(r"std::__cxx11::|__glibcxx|_ZNK?St7__cxx11|std::__throw_|std::__detail::", ligne):
                    n_gnu += 1
                if re.search(r"std::__1::|_ZNK?St3__1", ligne):
                    n_llvm += 1
            double = ("multiple definition" in ligne) or ("duplicate symbol" in ligne)
            if manque or double or (courant_manque and "referenced" in ligne):
                for nom in re.findall(r"([A-Za-z0-9_.+\-]+\.(?:lib|a))\(", ligne):
                    if nom not in archives:
                        archives.append(nom)
        if n_gnu and not n_llvm:
            return {"attendue": "libstdc++", "archives": archives[:8]}
        if n_llvm and not n_gnu:
            return {"attendue": "libc++", "archives": archives[:8]}
        if not n_gnu and not n_llvm and re.search(
                r"multiple definition of [`'\"]?guard variable|duplicate symbol: guard variable", sortie):
            # clang et gcc ne rangent pas de la meme facon les variables statiques des fonctions
            # inline : les memes en-tetes, compiles par les deux, se definissent deux fois.
            return {"attendue": "", "melange": "compilateurs", "archives": archives[:8]}
        return None

    def _FamilleDe(self, tc) -> str:
        f = getattr(tc, "compilerFamily", None)
        if f in (CompilerFamily.CLANG, CompilerFamily.APPLE_CLANG):
            return "clang"
        return "gcc" if f == CompilerFamily.GCC else ""

    def _ChainesPourStdlib(self, stdlib: str, famille: str = "") -> List[str]:
        # Les chaines de CETTE machine qui visent le meme systeme et lient cette bibliotheque C++
        # (et, si `famille` est dite, sont de cette famille de compilateur).
        noms: List[str] = []
        try:
            if not self.toolchainManager._detected:
                self.toolchainManager.DetectAll(self.workspace)
            actuel = os.path.normcase(str(getattr(self.toolchain, "cxxPath", "") or ""))
            for nom, tc in self.toolchainManager._detected.items():
                if getattr(tc, "targetOs", None) != self.targetOs:
                    continue
                cxx, lib = ToolchainManager.DescribeCompiler(tc)
                if famille and self._FamilleDe(tc) != famille:
                    continue
                if (not stdlib or lib == stdlib) and cxx and os.path.normcase(cxx) != actuel and nom not in noms:
                    noms.append(nom)
        except Exception:
            pass
        return noms

    def _PhraseDeLaChaine(self) -> Tuple[str, str]:
        nom = str(getattr(self.toolchain, "name", "") or "")
        cxx, lib = ("", "")
        try:
            cxx, lib = ToolchainManager.DescribeCompiler(self.toolchain)
        except Exception:
            pass
        return (f"« {nom} » ({cxx})" if cxx else f"« {nom} »"), lib

    def _MettreLeCompilateurEnTete(self) -> None:
        # Sous Windows, le compilateur de la chaine travaille avec SON dossier en tete du
        # PATH (voir ToolchainManager.PathAvecLeCompilateurEnTete). Pose avant chaque projet :
        # plusieurs chaines peuvent se suivre dans le meme processus.
        if sys.platform != "win32" or self.toolchain is None:
            return
        cxx = str(getattr(self.toolchain, "cxxPath", "") or getattr(self.toolchain, "ccPath", "") or "")
        if cxx and not os.path.isabs(cxx):
            cxx = ToolchainManager._FindExecutable(cxx) or ""
        if cxx:
            os.environ["PATH"] = ToolchainManager.PathAvecLeCompilateurEnTete(cxx)

    def _RefusDeConstruire(self, project: Project) -> List[str]:
        messages: List[str] = list(getattr(project, "buildErrors", []) or [])
        exigences = getattr(project, "kitRequirements", None) or []
        if exigences and project.kind in (ProjectKind.CONSOLE_APP, ProjectKind.WINDOWED_APP,
                                          ProjectKind.SHARED_LIB, ProjectKind.TEST_SUITE):
            chaine, lib = self._PhraseDeLaChaine()
            for e in exigences:
                voulue = str(e.get("stdlib", "") or "")
                systeme = str(e.get("system", "") or "")
                if systeme and self._NormalizeSystemName(systeme) != self._NormalizeSystemName(self.targetOs.value):
                    continue  # l'exigence vaut pour un autre systeme que celui que l'on construit
                famille_kit = str(e.get("compiler", "") or "")
                famille_ici = self._FamilleDe(self.toolchain)
                if (not voulue or not lib or voulue == lib):
                    # meme bibliotheque C++ (ou inconnue) : reste la FAMILLE du compilateur. Un
                    # avertissement, pas un refus -- ce melange echoue souvent, pas toujours.
                    if (famille_kit and famille_ici and famille_kit != famille_ici
                            and self.targetOs == TargetOS.WINDOWS):
                        memes = self._ChainesPourStdlib(voulue, famille_kit)
                        Colored.PrintWarning(
                            f"Le kit {e.get('name', '')} a ete compile par {famille_kit} ; la chaine {chaine} est "
                            f"{famille_ici}. Sous MinGW ce melange echoue souvent au lien (definitions multiples)."
                            + (f" Preferez : --toolchain {' | '.join(memes)}" if memes else ""))
                    continue
                autres = self._ChainesPourStdlib(voulue, famille_kit) or self._ChainesPourStdlib(voulue)
                messages.append(
                    f"Le kit {e.get('name', '')} a ete compile avec {voulue} ; la chaine {chaine} lie {lib}. "
                    "Ces deux bibliotheques C++ ne se melangent pas : le lien echouerait sur des centaines de symboles.")
                if autres:
                    messages.append("  Choisissez une chaine qui lie " + voulue + " : --toolchain " + " | ".join(autres))
                else:
                    messages.extend(self._IssuesSansChaine(voulue))  # (2.8.19) le refus dit quoi faire
                messages.append("  Ou refaites le kit avec le compilateur de cette chaine.")
        return messages

    @staticmethod
    def _EchecDepuisException(exc: BaseException) -> ProcessResult:
        # (2.8.19) Une exception pendant la compilation d'un fichier devient le resultat d'un echec :
        # 127 quand le programme est introuvable (le code qu'un shell rend), 1 sinon.
        code = 127 if isinstance(exc, FileNotFoundError) else 1
        message = str(exc).strip() or type(exc).__name__
        return ProcessResult(code, "", message, "")

    def _IssuesSansChaine(self, voulue: str) -> List[str]:
        # (2.8.19) Aucune chaine de cette machine ne lie la bibliotheque C++ du kit. Le refus etait
        # juste, mais il laissait devant un mur : « Ou refaites le kit », que celui qui RECOIT un kit
        # ne peut pas faire. Il dit maintenant ou trouver le compilateur qui convient.
        lignes = [f"  Aucune chaine de cette machine ne lie {voulue} (`jenga info` liste celles qui sont la)."]
        if self.targetOs != TargetOS.WINDOWS:
            return lignes
        if voulue == "libc++":
            lignes += [
                "  NKCode embarque un compilateur qui la lie (llvm-mingw). Trois facons de s'en servir :",
                "    - construire depuis NKCode ;",
                "    - dans ce dossier, lancer <dossier de NKCode>\\tools\\jenga.cmd build ;",
                "    - dire a ce Jenga ou il est : JENGA_NKCODE_DIR=<dossier de NKCode>, puis --toolchain llvm-mingw.",
            ]
        elif voulue == "libstdc++":
            lignes += [
                "  MSYS2 fournit des compilateurs qui la lient (https://www.msys2.org, environnement ucrt64 :",
                "  gcc ou clang). Une fois installe : --toolchain msys2-ucrt64-gcc ou msys2-ucrt64-clang.",
            ]
        return lignes

    def _ExpliquerEchecDeLien(self, result) -> None:
        try:
            sortie = ((getattr(result, "stderr", "") or "") + "\n" + (getattr(result, "stdout", "") or "")) if result else ""
            d = Builder.DiagnostiquerLien(sortie)
            if not d:
                return
            voulue = d["attendue"]
            chaine, lib = self._PhraseDeLaChaine()
            qui = ", ".join(d["archives"]) if d["archives"] else "des bibliotheques liees"
            if d.get("melange") == "compilateurs":
                ici = self._FamilleDe(self.toolchain)
                autre = "clang" if ici == "gcc" else ("gcc" if ici == "clang" else "")
                print()
                Colored.PrintWarning("CAUSE PROBABLE : des objets de clang et de gcc melanges.")
                Colored.PrintInfo(f"  {qui} : compilees par un autre compilateur que la chaine {chaine}.")
                Colored.PrintInfo("  Sous MinGW, clang et gcc ne rangent pas de la meme facon les variables statiques")
                Colored.PrintInfo("  des fonctions inline : les memes en-tetes se definissent deux fois.")
                memes = self._ChainesPourStdlib(lib, autre) if autre else []
                if memes:
                    Colored.PrintInfo("  -> choisir une chaine " + autre + " : --toolchain " + " | ".join(memes))
                Colored.PrintInfo("  -> ou recompiler ces bibliotheques avec le compilateur de cette chaine.")
                print()
                return
            origine = ("GCC, ou le clang de MSYS2 ucrt64/mingw64" if voulue == "libstdc++"
                       else "llvm-mingw, ou le clang de MSYS2 clang64")
            print()
            Colored.PrintWarning("CAUSE PROBABLE : deux bibliotheques C++ melangees.")
            Colored.PrintInfo(f"  {qui} : compilees avec {voulue} ({origine}).")
            Colored.PrintInfo(f"  Ce lien se fait avec la chaine {chaine}" + (f", qui lie {lib}." if lib else "."))
            autres = self._ChainesPourStdlib(voulue)
            if autres:
                Colored.PrintInfo(f"  -> choisir une chaine qui lie {voulue} : --toolchain " + " | ".join(autres))
            Colored.PrintInfo("  -> ou recompiler ces bibliotheques avec le compilateur de cette chaine.")
            print()
        except Exception:
            pass

    def _ForcedToolchainName(self) -> Optional[str]:
        """Nom de toolchain imposé via `--toolchain` (token `toolchain:<name>` dans
        les options). None si absent. Comparaison insensible à la casse en aval."""
        for opt in (getattr(self, "options", None) or []):
            o = str(opt).strip()
            if o.lower().startswith("toolchain:"):
                name = o.split(":", 1)[1].strip()
                if name:
                    return name
        return None

    def _ResolveToolchain(self) -> None:
        # Override explicite (CLI `--toolchain`) : priorité sur defaultToolchain et
        # sur la résolution automatique. Cherche parmi les toolchains DÉTECTÉES et
        # ENREGISTRÉES (insensible à la casse). Introuvable -> repli automatique.
        forced = self._ForcedToolchainName()
        if forced:
            self.toolchainManager.DetectAll(self.workspace)
            for _tc_name, _tc in self.workspace.toolchains.items():
                if _tc_name not in self.toolchainManager._detected:
                    self.toolchainManager.AddToolchain(_tc)
            chosen = self.toolchainManager.GetToolchain(forced)
            if chosen is None:
                low = forced.lower()
                for _name, _tc in self.toolchainManager._detected.items():
                    if str(_name).lower() == low:
                        chosen = _tc
                        break
            if chosen is not None:
                self.toolchain = chosen
                self._DetectCompilerCache()
                return
            Colored.PrintWarning(
                f"Toolchain '{forced}' demandée introuvable — résolution automatique."
            )

        if self.workspace.defaultToolchain:
            tc_name = self.workspace.defaultToolchain
            tc = self.workspace.toolchains.get(tc_name)
            if tc:
                self.toolchain = tc
                return
        self.toolchainManager.DetectAll(self.workspace)
        # Merge workspace-registered toolchains (global registry) into detected set
        for tc_name, tc in self.workspace.toolchains.items():
            if tc_name not in self.toolchainManager._detected:
                self.toolchainManager.AddToolchain(tc)
        prefer = []
        if self.targetOs == TargetOS.WINDOWS:
            if Platform.GetHostOS() != TargetOS.WINDOWS:
                # Cross-compile from Linux/macOS: prefer mingw (has full STL headers)
                prefer = ['mingw', 'clang-mingw', 'clang-cl', 'msvc', 'zig-windows-x64', 'host-clang', 'host-gcc']
            else:
                prefer = ['clang-mingw', 'mingw', 'clang-cl', 'msvc', 'zig-windows-x64', 'host-clang', 'host-gcc']
        elif self.targetOs == TargetOS.LINUX:
            if Platform.GetHostOS() == TargetOS.LINUX:
                # Linux natif : zig D'ABORD, comme sur Windows ou le clang
                # embarque est prefixe volontairement.
                #
                # L'ordre precedent mettait host-clang/host-gcc en tete : le
                # compilateur SYSTEME de chaque machine l'emportait sur celui
                # qu'on embarque. Deux consequences : un resultat qui varie d'un
                # poste a l'autre (version de gcc, options par defaut, libstdc++),
                # et surtout RIEN du tout chez un utilisateur qui n'a aucun
                # compilateur installe — alors qu'on lui en fournit un.
                #
                # Un utilisateur qui prefere le sien force --toolchain host-clang
                # ou retire tools/compilers.
                prefer = ['zig-linux-x64', 'zig-linux-x86_64', 'host-clang', 'host-gcc', 'clang-cross-linux', 'gcc-cross-linux']
            else:
                # Cross-compile from Windows/macOS: prefer zig
                prefer = ['zig-linux-x64', 'zig-linux-x86_64', 'clang-cross-linux', 'gcc-cross-linux', 'host-clang', 'host-gcc']
        elif self.targetOs == TargetOS.MACOS:
            prefer = ['host-apple-clang', 'host-clang', 'zig-macos-arm64', 'zig-macos-x86_64', 'host-gcc']
        elif self.targetOs == TargetOS.ANDROID:
            prefer = ['android-ndk', 'zig-android-arm64']
        elif self.targetOs == TargetOS.IOS:
            prefer = ['host-apple-clang']
        elif self.targetOs == TargetOS.TVOS:
            prefer = ['host-apple-clang']
        elif self.targetOs == TargetOS.WATCHOS:
            prefer = ['host-apple-clang']
        elif self.targetOs == TargetOS.VISIONOS:
            prefer = ['host-apple-clang']
        elif self.targetOs == TargetOS.WEB:
            prefer = ['emscripten', 'zig-web-wasm32']
        elif self.targetOs == TargetOS.HARMONYOS:
            prefer = ['ohos-ndk']
        prefer = self._OrdreSelonPreference(prefer)
        tc_name = self.toolchainManager.ResolveForTarget(self.targetOs, self.targetArch, self.targetEnv, prefer=prefer)
        # Apple mobile targets (iOS/tvOS/watchOS) are compiled with host Apple Clang.
        # Detected host toolchain is usually tagged as macOS; fallback to macOS lookup.
        if not tc_name and self.targetOs in (TargetOS.IOS, TargetOS.TVOS, TargetOS.WATCHOS, TargetOS.VISIONOS):
            tc_name = self.toolchainManager.ResolveForTarget(TargetOS.MACOS, self.targetArch, None, prefer=prefer)
        if tc_name:
            self.toolchain = self.toolchainManager.GetToolchain(tc_name)
        if not self.toolchain:
            # Le refus dit ce qui a ete cherche et pourquoi chaque candidat a
            # ete ecarte : sans ca, « aucun toolchain » ne distingue pas un
            # compilateur absent d'un PATH faux ou d'un compilateur qui plante.
            from .Toolchains import ToolchainManager as _TM
            raise RuntimeError(
                f"No suitable toolchain found for {self.targetOs.value} {self.targetArch.value}.\n"
                "What Jenga looked for:\n" + _TM.DescribeDetection())

        # Auto-detect and enable ccache/sccache for faster builds
        self._DetectCompilerCache()

    # (2.11.0) prefercompiler(...) : famille -> CompilerFamily des chaines qui la portent. Zig se
    # reconnait a son nom (ses chaines sont de famille CLANG) ; « clang » ne retient donc pas zig.
    _FAMILLES_PREFERABLES = {
        "gcc": (CompilerFamily.GCC,),
        "clang": (CompilerFamily.CLANG, CompilerFamily.APPLE_CLANG),
        "msvc": (CompilerFamily.MSVC,),
    }

    def _OrdreSelonPreference(self, prefer: List[str]) -> List[str]:
        """L'ordre automatique `prefer`, les chaines DETECTEES de la famille preferee du workspace
        (prefercompiler) en tete. Sans preference, ou sans chaine de cette famille pour la cible,
        l'ordre ne change pas : ResolveForTarget ne retient que les chaines de la cible."""
        voulu = str(getattr(self.workspace, "preferredCompiler", "") or "").strip().lower()
        if not voulu:
            return prefer
        detectees = getattr(self.toolchainManager, "_detected", None) or {}

        def convient(nom, tc) -> bool:
            zig = str(nom).lower().startswith("zig")
            if voulu == "zig":
                return zig
            return (not zig) and getattr(tc, "compilerFamily", None) in self._FAMILLES_PREFERABLES.get(voulu, ())

        en_tete = [n for n in prefer if n in detectees and convient(n, detectees[n])]
        en_tete += [n for n, tc in detectees.items() if n not in en_tete and convient(n, tc)]
        return en_tete + [n for n in prefer if n not in en_tete]

    def _DetectCompilerCache(self) -> None:
        """
        Détecte et active ccache/sccache automatiquement.

        ccache/sccache accélèrent drastiquement les recompilations:
        - Stocke les fichiers .o compilés dans un cache global basé sur le hash du source
        - Si le même .cpp est compilé 2x avec les mêmes flags → réutilise le .o existant
        - Gain: 10-100x plus rapide pour les rebuilds (après clean par exemple)

        Priorité: sccache (plus moderne, multi-plateforme) > ccache
        """
        import shutil

        # Check if user disabled compiler cache via environment variable
        if os.environ.get('JENGA_DISABLE_CCACHE', '').lower() in ('1', 'true', 'yes'):
            return

        # Detect available compiler cache (sccache preferred over ccache)
        cache_wrapper = None
        if shutil.which("sccache"):
            cache_wrapper = "sccache"
        elif shutil.which("ccache"):
            cache_wrapper = "ccache"

        if not cache_wrapper:
            return

        # Le cache se place DEVANT le compilateur (`ccache g++ -c ...`), il ne
        # le remplace pas : ccPath/cxxPath gardent le vrai compilateur. Les
        # remplacer par `ccache` seul faisait lire les drapeaux du compilateur
        # à ccache (« ccache: unknown option -- g ») — CCACHE_CC/CCACHE_CXX
        # n'existent pas dans ccache. Seulement GCC/Clang (pas MSVC).
        if self.toolchain.compilerFamily in (CompilerFamily.GCC, CompilerFamily.CLANG, CompilerFamily.APPLE_CLANG):
            self._compilerLauncher = cache_wrapper
            if self.verbose:
                Reporter.Info(f"Using {cache_wrapper} for faster builds")

    def _WithCompilerLauncher(self, args: List[str]) -> List[str]:
        """Préfixe une commande de COMPILATION par ccache/sccache s'il est actif (jamais l'édition de liens)."""
        launcher = getattr(self, "_compilerLauncher", None)
        return [launcher] + list(args) if launcher else args

    def _GetEffectiveJobs(self) -> int:
        """
        Calcule le nombre effectif de jobs de compilation parallèle.

        Returns:
            - self.jobs si > 0 (défini explicitement)
            - (CPU cores - 1) si self.jobs == 0 (auto-detect)
            - 1 minimum (compilation séquentielle)
        """
        if self.jobs > 0:
            return self.jobs

        # Auto-detect: utiliser (N cores - 1) pour laisser de la marge au système
        try:
            cpu_count = multiprocessing.cpu_count()
            return max(1, cpu_count - 1)
        except Exception:
            # Fallback si multiprocessing.cpu_count() échoue
            return 1

    # -----------------------------------------------------------------------
    # Méthodes abstraites
    # -----------------------------------------------------------------------

    @abc.abstractmethod
    def Compile(self, project: Project, sourceFile: str, objectFile: str) -> ProcessResult:
        """
        Compile un fichier source.
        Retourne un ProcessResult contenant le code de retour, stdout et stderr.
        """
        pass

    @abc.abstractmethod
    def Link(self, project: Project, objectFiles: List[str], outputFile: str) -> bool:
        pass

    def _CibleDejaAJour(self, target_path, object_files, dep_outputs) -> bool:
        """La sortie est-elle plus recente que TOUTES ses entrees ?

        Evite de re-lier — et surtout de re-archiver — ce qui n'a pas bouge.
        Entrees prises en compte : les objets du projet, et les sorties des
        projets dont il depend (une bibliotheque rebattie doit faire relier ses
        consommateurs).

        En cas de doute — cible absente, aucune entree connue, erreur d'acces —
        on renvoie False : relier inutilement coute du temps, ne PAS relier ce
        qu'il fallait produit un binaire faux. Le doute profite a la correction.
        """
        try:
            from pathlib import Path as _P
            cible = _P(str(target_path))
            if not cible.exists():
                return False
            t_cible = cible.stat().st_mtime

            entrees = [str(o) for o in (object_files or [])]
            entrees += [str(d) for d in (dep_outputs or [])]
            if not entrees:
                return False  # rien a comparer : on ne prend pas le risque

            for e in entrees:
                p = _P(e)
                if not p.exists():
                    return False  # entree manquante : laisser l'editeur de liens trancher
                if p.stat().st_mtime > t_cible:
                    return False  # une entree est plus recente -> relier
            return True
        except Exception:
            return False

    # Combien attendre un verrou, et a quel rythme.
    #
    # ⚠️ CE PLAFOND NE DEPEND PAS DE LA DUREE DU VERROU, MAIS DE QUI LE TIENT.
    #    Premiere version : 12 s pour tout le monde. Mesure : un tenant de 26 s
    #    faisait echouer la construction alors qu'il allait relacher, et un
    #    tenant reel observe le 26/09 a tenu QUARANTE MINUTES -- aucun plafond
    #    ne sert les deux cas. La difference utile est ailleurs :
    #
    #      - si le tenant est une EXECUTION DE LA CIBLE, attendre est inutile :
    #        elle ne se fermera pas toute seule. On echoue TOUT DE SUITE en
    #        disant de la fermer.
    #      - si le tenant est un TIERS (antivirus, indexeur, assistant d'IDE),
    #        il relache generalement seul. On attend, en le NOMMANT pour que
    #        l'attente soit comprehensible.
    _ATTENTE_VERROU_S = 90.0
    _PAS_ATTENTE_VERROU_S = 0.75

    @classmethod
    def _PlafondAttenteVerrou(cls) -> float:
        """Le plafond, surchargeable par `JENGA_ATTENTE_VERROU` (en secondes).

        Une integration continue veut echouer vite (`0`) ; un poste de travail
        veut attendre. Le nombre est donc VISIBLE et reglable, pas enfoui.
        """
        v = os.environ.get("JENGA_ATTENTE_VERROU")
        if v is None or v.strip() == "":
            return cls._ATTENTE_VERROU_S
        try:
            n = float(v)
            return n if n >= 0.0 else cls._ATTENTE_VERROU_S
        except ValueError:
            return cls._ATTENTE_VERROU_S

    @staticmethod
    def _TenantsDuFichier(chemin) -> list:
        """Qui tient ce fichier ? Le Restart Manager de Windows repond.

        Rend une liste de chaines « PID nom », ou [] si on ne sait pas. Ne leve
        jamais : un diagnostic qui plante vaut moins qu'un diagnostic absent.
        """
        if os.name != 'nt':
            return []
        try:
            import ctypes
            from ctypes import wintypes

            class FILETIME(ctypes.Structure):
                _fields_ = [("dwLowDateTime", wintypes.DWORD),
                            ("dwHighDateTime", wintypes.DWORD)]

            class RM_UNIQUE_PROCESS(ctypes.Structure):
                _fields_ = [("dwProcessId", wintypes.DWORD),
                            ("ProcessStartTime", FILETIME)]

            class RM_PROCESS_INFO(ctypes.Structure):
                _fields_ = [("Process", RM_UNIQUE_PROCESS),
                            ("strAppName", wintypes.WCHAR * 256),
                            ("strServiceShortName", wintypes.WCHAR * 64),
                            ("ApplicationType", ctypes.c_int),
                            ("AppStatus", wintypes.DWORD),
                            ("TSSessionId", wintypes.DWORD),
                            ("bRestartable", wintypes.BOOL)]

            rm = ctypes.WinDLL("rstrtmgr.dll")
            session = wintypes.DWORD()
            cle = ctypes.create_unicode_buffer(256)
            if rm.RmStartSession(ctypes.byref(session), 0, cle) != 0:
                return []
            try:
                fichiers = (ctypes.c_wchar_p * 1)(str(chemin))
                if rm.RmRegisterResources(session, 1, fichiers, 0, None, 0, None) != 0:
                    return []
                besoin = wintypes.UINT(0)
                nb = wintypes.UINT(0)
                raison = wintypes.DWORD(0)
                r = rm.RmGetList(session, ctypes.byref(besoin), ctypes.byref(nb),
                                 None, ctypes.byref(raison))
                # 234 = ERROR_MORE_DATA : `besoin` porte le compte reel.
                if r != 234 or besoin.value == 0:
                    return []
                infos = (RM_PROCESS_INFO * besoin.value)()
                nb = wintypes.UINT(besoin.value)
                if rm.RmGetList(session, ctypes.byref(besoin), ctypes.byref(nb),
                                infos, ctypes.byref(raison)) != 0:
                    return []
                return [f"{infos[i].Process.dwProcessId} {infos[i].strAppName}"
                        for i in range(nb.value)]
            finally:
                rm.RmEndSession(session)
        except Exception:
            return []

    def _VerifierCibleEcrivable(self, target_path) -> bool:
        """Le binaire de sortie peut-il etre remplace ? Sinon, dire POURQUOI.

        Un fichier verrouille par un processus vivant fait echouer l'edition de
        liens avec un message qui ne mentionne ni la cause ni le remede. On
        renvoie False APRES avoir explique, plutot que de laisser l'utilisateur
        face a « cannot open output file ».

        🔴 CE QUE CETTE FONCTION AFFIRMAIT SANS L'AVOIR MESURE (corrige le
           27/09/2026). Elle ecrivait « une execution precedente tourne encore »
           et conseillait `taskkill /IM <cible>` — sur un verrou qui ne venait
           PAS de la cible. Cas reel : aucun processus du binaire n'existait, le
           tenant etait un assistant d'IDE, et le message a envoye chercher
           pendant quarante minutes un processus qui n'a jamais existe.

           *Un diagnostic qui NOMME une cause qu'il n'a pas mesuree coute plus
           cher qu'un diagnostic muet* : on lui fait confiance.

           Deux changements, donc :
             1. ON ATTEND. Un verrou de scanner (antivirus, indexeur, assistant)
                dure quelques secondes. Echouer a la premiere tentative
                transformait un passage en panne.
             2. ON NOMME. Le Restart Manager de Windows dit QUI tient le
                fichier. Quand il repond, on affiche le PID et le nom ; quand il
                ne repond pas, on dit qu'on ne sait pas — jamais une hypothese
                deguisee en fait.
        """
        from pathlib import Path as _P
        p = _P(str(target_path))

        def _libre() -> Optional[bool]:
            """Vrai = remplacable, Faux = verrouille, None = autre souci."""
            try:
                if not p.exists():
                    return True  # rien a remplacer
                # Ouvrir en ajout demande le meme droit d'ecriture exclusif que
                # l'editeur de liens, sans modifier le contenu.
                with open(p, "ab"):
                    pass
                return True
            except PermissionError:
                return False
            except Exception:
                # Tout autre souci (chemin exotique, systeme de fichiers) ne doit
                # PAS empecher de tenter l'edition de liens.
                return None

        etat = _libre()
        if etat is not False:
            return True

        # ── VERROUILLE. La premiere question n'est pas « combien de temps » ──
        #    mais « QUI ». La reponse decide s'il faut attendre.
        nom = p.name
        tenants = self._TenantsDuFichier(p)
        soi_meme = [t for t in tenants if nom.lower() in t.lower()]
        plafond = self._PlafondAttenteVerrou()

        if soi_meme:
            # Une execution de la cible ne se fermera pas toute seule : attendre
            # ne ferait que retarder le meme echec.
            Reporter.Error(
                f"'{nom}' est VERROUILLE par sa propre execution :\n"
                + "".join(f"    - {t}\n" for t in soi_meme)
                + "  Fichier : "
                + f"{target_path}\n"
                + "  Fermer la fenetre ne suffit pas toujours — le processus peut survivre.\n"
                + f"  Windows : taskkill /IM {nom} /F     (ou via le Gestionnaire des taches)\n"
                + f"  Linux/macOS : pkill -f {nom}"
            )
            return False

        if plafond > 0.0:
            if tenants:
                Reporter.Warning(
                    f"'{nom}' est verrouille par un tiers ; j'attends jusqu'a "
                    f"{plafond:.0f}s :\n" + "".join(f"    - {t}\n" for t in tenants).rstrip()
                )
            else:
                Reporter.Warning(
                    f"'{nom}' est verrouille (tenant non nomme) ; j'attends jusqu'a "
                    f"{plafond:.0f}s."
                )
            debut = time.time()
            while time.time() - debut < plafond:
                time.sleep(self._PAS_ATTENTE_VERROU_S)
                etat = _libre()
                if etat is not False:
                    Reporter.Info(
                        f"'{nom}' libere apres {time.time() - debut:.1f}s : je continue."
                    )
                    return True
            # Le tenant a pu changer pendant l'attente : on redemande.
            tenants = self._TenantsDuFichier(p) or tenants

        lignes = [
            f"'{nom}' est VERROUILLE : impossible de le remplacer.",
            f"  Fichier : {target_path}",
        ]
        if plafond > 0.0:
            lignes.append(f"  Attendu {plafond:.0f}s sans qu'il se libere.")
        if tenants:
            lignes.append("  Tenu par :")
            lignes.extend(f"    - {t}" for t in tenants)
            lignes.append("  ⚠️ N'arretez un processus qui n'est pas le votre qu'en connaissance")
            lignes.append("     de cause : un antivirus, un indexeur ou un assistant d'editeur")
            lignes.append("     relache seul, parfois apres de longues minutes.")
        else:
            # ⚠️ NE PAS DEVINER. C'est precisement ce que l'ancien message
            #    faisait, et il se trompait.
            lignes.append("  Tenant : inconnu (le Restart Manager n'a nomme personne).")
            lignes.append("  Cherchez un scanner (antivirus, indexeur, extension d'editeur).")
        lignes.append("  Contournement immediat : l'autre configuration")
        lignes.append("  (--config Debug / Release) ecrit dans un AUTRE fichier.")
        lignes.append("  Reglage : JENGA_ATTENTE_VERROU=<secondes> (0 = echouer tout de suite).")
        Reporter.Error("\n".join(lignes))
        return False

    @abc.abstractmethod
    def GetOutputExtension(self, project: Project) -> str:
        pass

    @abc.abstractmethod
    def GetObjectExtension(self) -> str:
        pass

    @abc.abstractmethod
    def GetModuleFlags(self, project: Project, sourceFile: str) -> List[str]:
        """Retourne les flags de compilation pour un fichier module C++20."""
        pass

    def PreparePCH(self, project: Project, objDir: Path) -> bool:
        """
        Optional PCH preparation hook.
        Builders may set:
          - project._jengaPchFile
          - project._jengaPchHeaderResolved
          - project._jengaPchSourceResolved
        """
        return True

    # -----------------------------------------------------------------------
    # Hook : copie des bibliothèques dynamiques dans le dossier de l'application
    # -----------------------------------------------------------------------


    # -----------------------------------------------------------------------
    # API pour les fichiers platform-spécifiques (.ts/.ets/.swift/.java...)
    # -----------------------------------------------------------------------

    @staticmethod
    def IsPlatformSpecificFile(sourceFile: str) -> bool:
        """
        Retourne True si le fichier est géré par un builder platform-spécifique
        et NE DOIT PAS être compilé par le compilateur natif C/C++.

        Fichiers reconnus :
          .ts / .ets  → HarmonyOS ArkTS (copié dans HAP par HarmonyOsBuilder)
          .swift      → Swift (XcodeBuilder)
          .kt / .java → Kotlin/Java (AndroidBuilder)
          .hlsl/.glsl → Shaders (ShaderBuilder)
          .metal      → Metal (XcodeBuilder)
        """
        return Path(sourceFile).suffix.lower() in PLATFORM_SPECIFIC_EXTENSIONS

    @staticmethod
    def IsNativeCompilable(sourceFile: str) -> bool:
        """
        Retourne True si le fichier est compilable par le compilateur natif.
        Exclut les fichiers platform-spécifiques (.ts, .ets, .swift, etc.).
        """
        ext = Path(sourceFile).suffix.lower()
        return ext in NATIVE_COMPILABLE_EXTENSIONS and ext not in PLATFORM_SPECIFIC_EXTENSIONS

    def GetPlatformSpecificFiles(self, project: Project,
                                  extensions: Optional[List[str]] = None) -> List[str]:
        """
        Retourne les fichiers platform-spécifiques déclarés dans files() du projet.

        C'est la méthode que les builders platform utilisent pour récupérer
        leurs fichiers depuis files() — même logique que .mm pour Cocoa.

        Usage dans HarmonyOsBuilder :
          arkts = self.GetPlatformSpecificFiles(project, ['.ts', '.ets'])
          # → ["harmony/ets/NkHarmonyBridge.ts", "harmony/ets/EntryAbility.ets"]

        Usage dans AndroidBuilder :
          java_files = self.GetPlatformSpecificFiles(project, ['.java', '.kt'])

        Args:
          project    : projet à analyser
          extensions : liste d'extensions à filtrer (None = toutes les platform-spécifiques)
        """
        if extensions is None:
            target_exts = set(PLATFORM_SPECIFIC_EXTENSIONS.keys())
        else:
            target_exts = {e.lower() for e in extensions}

        result = []
        all_files = self._CollectAllDeclaredFiles(project)
        for f in all_files:
            p = Path(f)
            if p.suffix.lower() in target_exts and p.exists():
                result.append(str(p))
        return result

    def _CollectAllDeclaredFiles(self, project: Project) -> List[str]:
        """
        Résout TOUS les fichiers déclarés dans files() du projet, quelle que soit
        leur extension. Utilisé pour extraire les fichiers platform-spécifiques.

        Contrairement à _CollectSourceFiles(), ne filtre PAS par extension —
        retourne tout ce que files() et les filtres actifs déclarent.
        """
        result = []
        workspace_base = Path(self.workspace.location).resolve() \
            if self.workspace and self.workspace.location else Path.cwd()

        if project.location:
            base_dir_str = project.location
            if self._expander:
                self._expander.SetProject(project)
                base_dir_str = self._expander.Expand(base_dir_str, recursive=True)
            base_dir_path = Path(base_dir_str)
            if not base_dir_path.is_absolute():
                base_dir_path = workspace_base / base_dir_path
            base_dir = base_dir_path.resolve()
        else:
            base_dir = workspace_base

        # Patterns depuis files() + filtres actifs
        all_patterns = list(project.files)
        for filter_name, ffiles in getattr(project, '_filteredFiles', {}).items():
            if self._FilterMatches(filter_name, project):
                all_patterns.extend(ffiles)

        for pattern in all_patterns:
            expanded = pattern
            if self._expander:
                self._expander.SetProject(project)
                expanded = self._expander.Expand(pattern, recursive=True)
            p = Path(expanded)
            if p.is_absolute():
                if any(ch in expanded for ch in ('*', '?', '[')):
                    result.extend(m for m in glob.glob(expanded, recursive=True)
                                  if Path(m).is_file())
                elif p.exists():
                    result.append(str(p))
            else:
                matched = FileSystem.ListFiles(base_dir, pattern=expanded,
                                               recursive=True, fullPath=True)
                result.extend(matched)

        return result

    def GetSharedLibExtensions(self) -> List[str]:
        """
        Retourne la liste des extensions de bibliothèques dynamiques
        pour le système cible courant.
        Peut être surchargée par les sous-classes (ex: EmscriptenBuilder → .wasm).
        """
        if self.targetOs == TargetOS.WINDOWS:
            return [".dll"]
        elif self.targetOs == TargetOS.MACOS:
            return [".dylib"]
        elif self.targetOs == TargetOS.IOS:
            return [".dylib"]
        elif self.targetOs == TargetOS.ANDROID:
            return [".so"]
        elif self.targetOs == TargetOS.WEB:
            return [".wasm"]
        else:
            # Linux, et tous les autres Unix-like
            return [".so"]

    def CopyRuntimeDependencies(self, project: Project, appOutputPath: Path) -> None:
        """
        Copie toutes les bibliothèques dynamiques (SHARED_LIB) dont dépend
        un projet CONSOLE_APP / WINDOWED_APP / TEST_SUITE dans le même dossier
        que l'exécutable/application généré.

        Appelé systématiquement après chaque build de projet application,
        y compris en build incrémental (quand le link est skipé), afin de
        garantir que les fichiers runtime sont toujours présents.

        IMPORTANT : on itère sur project.dependsOn et non project.links, car
        project.links est réécrit avec des chemins absolus par dep_link_map
        dans BuildProject — workspace.projects.get(chemin_absolu) retourne None.

        Les sous-classes peuvent surcharger cette méthode pour un comportement
        spécifique (ex: EmscriptenBuilder pour les side modules WASM).
        """
        if project.kind not in (ProjectKind.CONSOLE_APP, ProjectKind.WINDOWED_APP, ProjectKind.TEST_SUITE):
            return

        dest_dir = appOutputPath.parent
        shared_exts = self.GetSharedLibExtensions()

        # Utiliser dependsOn (noms symboliques stables) plutôt que links
        # (qui peut contenir des chemins absolus après résolution par dep_link_map)
        dep_names_to_check = list(project.dependsOn)

        # Fallback : inclure aussi les links originaux (snapshot avant réécriture)
        base_links = list(getattr(project, "_jenga_filter_base_state", {}).get("links", []))
        for name in base_links:
            if name not in dep_names_to_check:
                dep_names_to_check.append(name)

        for dep_name in dep_names_to_check:
            dep_proj = self.workspace.projects.get(dep_name)
            if not dep_proj or dep_proj.kind != ProjectKind.SHARED_LIB:
                continue

            dep_out = self.GetTargetPath(dep_proj)

            # Chercher le fichier avec l'extension attendue pour cette plateforme
            candidate = dep_out
            if not candidate.exists():
                # Essayer toutes les extensions connues pour ce système
                found = False
                for ext in shared_exts:
                    alt = dep_out.with_suffix(ext)
                    if alt.exists():
                        candidate = alt
                        found = True
                        break
                if not found:
                    print(f"[WARNING] Shared lib not found for '{dep_name}': {dep_out}")
                    continue

            dest = dest_dir / candidate.name

            # Copie seulement si absent ou source plus récent
            if not dest.exists() or candidate.stat().st_mtime > dest.stat().st_mtime:
                try:
                    shutil.copy2(candidate, dest)
                    print(f"[INFO] Copied {candidate} → {dest}")
                except Exception as e:
                    print(f"[WARNING] Could not copy {candidate} to {dest}: {e}")
            else:
                if self.verbose:
                    print(f"[INFO] Up to date: {dest}")

    # -----------------------------------------------------------------------
    # Méthodes communes
    # -----------------------------------------------------------------------

    def MaybeResponseFile(self, args: List[str], workDir: Path, tag: str = "link") -> List[str]:
        """Replie une ligne de commande trop longue dans un FICHIER DE REPONSE.

        Sous Windows, une commande lancee via cmd.exe est plafonnee a ~8191
        caracteres — et les lanceurs des chaines de compilation (emcc.bat,
        emar.bat...) passent forcement par lui. Un projet de quelques centaines
        d'objets depasse ce plafond, et l'echec est particulierement opaque :

            La ligne de commande est trop longue.

        Aucun compilateur n'est cite, aucun fichier, aucun symbole ; on croit a
        une erreur de lien alors que la commande n'a jamais ete executee.

        Tous les outils concernes (clang, lld, gcc, emcc, ar/emar, link.exe)
        acceptent la forme `@fichier` : un argument par ligne. On ne replie que
        les arguments APRES l'executable, et seulement au-dela du seuil — en
        deca, garder la ligne en clair rend les journaux lisibles et le
        diagnostic direct.
        """
        if len(args) < 2:
            return args
        longueur = sum(len(a) + 3 for a in args)  # +3 : espace et guillemets eventuels
        if longueur < 6000:  # marge sous les 8191, le shell ajoute son propre prefixe
            return args
        try:
            FileSystem.MakeDirectory(workDir)
            rsp = Path(workDir) / f"{tag}.rsp"
            with open(rsp, "w", encoding="utf-8") as f:
                for a in args[1:]:
                    a = str(a).replace("\\", "/")  # le backslash echappe DANS un fichier de reponse
                    ligne = f'"{a}"' if " " in a else a
                    f.write(ligne + "\n")
            return [args[0], f"@{rsp}"]
        except Exception:
            # Impossible d'ecrire le fichier : on rend la commande telle quelle
            # plutot que d'echouer ici — l'erreur d'origine reste plus parlante.
            return args

    def GetObjectName(self, project: Project, srcPath: Path) -> str:
        """Nom du fichier objet d'une source, UNIQUE au sein du projet.

        Les objets etaient nommes d'apres le seul nom de fichier et deposes a
        plat : deux sources homonymes dans des dossiers differents (`src/main.cpp`
        et `src/App/main.cpp`, cas tres courant) produisaient donc le MEME objet,
        le second ecrasant le premier. Le lien echouait ensuite sur un symbole
        manquant sans aucun rapport apparent avec la cause — `undefined reference
        to 'WinMain'` alors que le point d'entree etait bien present.

        On derive donc le nom du CHEMIN de la source, relatif a la racine du
        projet, en remplacant les separateurs par des tirets bas. Le resultat
        reste plat (aucun sous-dossier a creer, aucun code appelant a adapter),
        lisible, et surtout stable : le meme fichier donne toujours le meme nom,
        ce dont depend le cache incremental.

        Les chemins tres profonds sont raccourcis en conservant la fin (la partie
        qui distingue) et en prefixant une empreinte courte du chemin complet, ce
        qui borne la longueur sans reintroduire d'ambiguite.
        """
        ext = self.GetObjectExtension()
        try:
            base = Path(self.workspace.location) / project.location
            rel = srcPath.resolve().relative_to(base.resolve())
        except (ValueError, OSError):
            # Source hors de l'arborescence du projet (chemin genere, absolu,
            # autre volume...) : le nom seul redevient ambigu, on desambigue
            # alors par une empreinte du chemin complet.
            digest = hashlib.sha1(str(srcPath).encode("utf-8", "replace")).hexdigest()[:8]
            return f"{srcPath.stem}-{digest}{ext}"

        parts = list(rel.with_suffix("").parts)
        flat = "_".join(parts)
        if len(flat) > 96:
            digest = hashlib.sha1(str(rel).encode("utf-8", "replace")).hexdigest()[:8]
            flat = f"{digest}_{flat[-80:]}"
        return f"{flat}{ext}"

    # (07/11, 2.10.3) Android et HarmonyOS : un dossier de sortie qui s'ecrit <config>-<systeme> (le cas de tous les modules de Nkentseu :
    # targetdir("%{wks.location}/Build/Lib/%{cfg.buildcfg}-%{cfg.system}")) recevait TOUTES les architectures : la construction x86_64
    # ecrasait les .a arm64 (constate le 05/11). Hors arm64 (l'architecture par defaut, dont le dossier ne bouge pas : les kits
    # publies et `jenga kit` en dependent), l'architecture s'ajoute au nom du dossier : Release-Android-x86_64.
    def _SuffixeArchitecture(self) -> str:
        systeme = (self.platform or "").lower().split("-")[0]
        if systeme not in ("android", "harmonyos"):
            return ""
        arch = getattr(self.targetArch, "value", "")
        return "" if arch in ("", "arm64") else "-" + arch

    def _DirArchitecture(self, chemin: Path) -> Path:
        suffixe = self._SuffixeArchitecture()
        if not suffixe:
            return chemin
        for niveau, reste in ((chemin, None), (chemin.parent, chemin.name)):
            if niveau.name.endswith("-Android") or niveau.name.endswith("-HarmonyOS"):
                neuf = niveau.with_name(niveau.name + suffixe)
                return neuf if reste is None else neuf / reste
        return chemin

    def GetObjectDir(self, project: Project) -> Path:
        if project.objDir:
            if self._expander:
                self._expander.SetProject(project)
                expanded = self._expander.Expand(project.objDir, recursive=True)
                return self._DirArchitecture(Path(expanded).resolve())
            else:
                return self._DirArchitecture(Path(project.objDir).resolve())
        else:
            base = Path(self.workspace.location) / "Build" / "Obj" / self.config
            if self.platform:
                base = base / self.platform
            return (base / project.name).resolve()

    def GetTargetDir(self, project: Project) -> Path:
        if project.targetDir:
            if self._expander:
                self._expander.SetProject(project)
                expanded = self._expander.Expand(project.targetDir, recursive=True)
                return self._DirArchitecture(Path(expanded).resolve())
            else:
                return self._DirArchitecture(Path(project.targetDir).resolve())
        else:
            base = Path(self.workspace.location) / "Build"
            if project.kind in (ProjectKind.STATIC_LIB, ProjectKind.SHARED_LIB):
                base = base / "Lib"
            else:
                base = base / "Bin"
            base = base / self.config
            if self.platform:
                base = base / self.platform
            return (base / project.name).resolve()

    def GetBinDir(self, project: Project) -> Path:
        """Repertoire des binaires finaux. Vide => identique a GetTargetDir."""
        binDir = getattr(project, "binDir", "")
        if binDir:
            if self._expander:
                self._expander.SetProject(project)
                return Path(self._expander.Expand(binDir, recursive=True)).resolve()
            return Path(binDir).resolve()
        return self.GetTargetDir(project)

    # ------------------------------------------------------------------
    # Execution d'une cible : ce qu'il faut sur le PATH pour qu'elle DEMARRE
    # ------------------------------------------------------------------

    def ResolveProjectToolchain(self, project: Project) -> Toolchain:
        """La chaine qui construit CE projet (filtres appliques), sans
        toucher a self.toolchain — meme regle que BuildProject()."""
        self._ApplyProjectFilters(project)
        if getattr(project, "_explicitToolchain", False) and project.toolchain:
            tc = self.workspace.toolchains.get(project.toolchain)
            if not tc:
                tc = self.toolchainManager.GetToolchain(project.toolchain)
            if tc:
                return tc
        return self.toolchain

    def RuntimeSearchPaths(self, project: Project) -> List[str]:
        """Repertoires a mettre EN TETE du PATH pour executer la cible.

        Mesure sur Nkentseu le 2026-09-04 : `NKMath_Tests.exe`, lie contre
        libstdc++-6.dll de la chaine clang-mingw, sortait en 127 sans un mot
        des que ucrt64/bin n'etait pas sur le PATH — la suite etait verte, le
        verdict n'arrivait pas. Le runner prepend donc :
          - le repertoire des executables de la chaine du projet (celui de
            cxx/cc/ld/ar, puis toolchainDir et toolchainDir/bin) ;
          - le dossier de sortie de chaque SharedLib dont la cible depend,
            transitivement (une DLL de l'espace de travail manque autant
            qu'une DLL de la chaine).
        Rien de tout cela ne remplace un lien statique du runtime : c'est ce
        qu'il faut pour que le test PARLE, pas pour que le binaire soit livrable.
        """
        dirs: List[str] = []

        def add(p) -> None:
            if not p:
                return
            try:
                s = str(Path(p).resolve())
            except OSError:
                return
            if s not in dirs and Path(s).is_dir():
                dirs.append(s)

        tc = self.ResolveProjectToolchain(project)
        for attr in ("cxxPath", "ccPath", "ldPath", "arPath"):
            v = getattr(tc, attr, None)
            if not v:
                continue
            pv = Path(str(v))
            if pv.parent != Path("."):
                add(pv.parent)
            else:
                w = shutil.which(str(v))
                if w:
                    add(Path(w).parent)
        td = getattr(tc, "toolchainDir", None)
        if td:
            add(Path(td) / "bin")
            add(td)

        seen: Set[str] = set()
        stack = list(getattr(project, "dependsOn", []) or [])
        while stack:
            name = stack.pop()
            if name in seen:
                continue
            seen.add(name)
            dep = self.workspace.projects.get(name)
            if dep is None:
                continue
            self._ApplyProjectFilters(dep)
            if dep.kind == ProjectKind.SHARED_LIB:
                add(self.GetTargetPath(dep).parent)
            stack.extend(getattr(dep, "dependsOn", []) or [])
        return dirs

    # ------------------------------------------------------------------
    # Un seul main() par suite de tests
    # ------------------------------------------------------------------

    _MAIN_DEF_RE = re.compile(
        r'^[ \t]*(?:extern\s+"C"\s+)?(?:int|auto|void)\s+(?:w?main|w?WinMain)\s*\(', re.M)
    _COMMENT_RE = re.compile(r'/\*.*?\*/|//[^\n]*', re.S)
    _MAIN_SUFFIXES = {".c", ".cc", ".cpp", ".cxx", ".c++", ".m", ".mm"}

    @classmethod
    def FilesDefiningMain(cls, sources: List[str]) -> List[str]:
        """Fichiers sources qui DEFINISSENT un point d'entree (main, wmain,
        WinMain, wWinMain) — une accolade avant le point-virgule qui suit la
        signature ; une simple declaration ne compte pas, un commentaire non
        plus. Heuristique textuelle : un main() sous `#if 0` compte encore.
        Elle est bruyante quand elle se trompe (une erreur, pas un silence) ;
        dans l'autre sens, l'editeur de liens rattrape le doublon."""
        found: List[str] = []
        for src in sources:
            p = Path(src)
            if p.suffix.lower() not in cls._MAIN_SUFFIXES:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            text = cls._COMMENT_RE.sub(" ", text)
            for m in cls._MAIN_DEF_RE.finditer(text):
                rest = text[m.end():]
                brace, semi = rest.find("{"), rest.find(";")
                if brace != -1 and (semi == -1 or brace < semi):
                    found.append(str(src))
                    break
        return found

    def _CheckTestSuiteMain(self, project: Project, sources: List[str]) -> bool:
        """Refuse, en le disant, une suite a zero ou deux main() (2.6.0).

        - testownmain() et aucun main() dans ses sources -> erreur ;
        - deux main() ou plus, quelle que soit la forme -> erreur qui nomme
          les fichiers (NKSerialization en a 6 : six sous-suites, pas une) ;
        - un main() sans testownmain() alors que Jenga en genere un -> erreur
          qui dit le mot a ecrire — sauf si testmaintemplate() a ete pose a
          la main (l'ancien contournement au fichier vide reste valide).
        """
        # Le gabarit automatique est pose par le DSL sous forme de variable,
        # puis EXPANSE par le Loader en chemin absolu vers Unitest/Entry/Entry.cpp :
        # les deux formes designent le gabarit de Jenga, pas celui de l'utilisateur.
        own = bool(getattr(project, "testOwnMain", False))
        tpl = str(getattr(project, "testMainTemplate", "") or "")
        is_auto = (tpl == "%{Jenga.Unitest.AutoMainTemplate}"
                   or (Path(tpl).name == "Entry.cpp" and "unitest" in tpl.lower()))
        user_template = bool(tpl) and not is_auto
        candidates = [s for s in sources
                      if not (Path(s).name == "Entry.cpp" and "unitest" in str(s).lower())]
        mains = self.FilesDefiningMain(candidates)

        def rel(p: str) -> str:
            try:
                return os.path.relpath(p, self.workspace.location)
            except ValueError:
                return p

        if len(mains) >= 2:
            Reporter.Error(
                f"Test suite '{project.name}' defines main() in {len(mains)} files: "
                + ", ".join(rel(m) for m in mains)
                + ". One suite, one main: declare one sub-suite per program "
                  "(with test(\"Sub\"): testfiles([...]); testownmain()) "
                  "or exclude the extra programs (excludefiles)."
            )
            return False
        if own and not mains:
            Reporter.Error(
                f"Test suite '{project.name}' declares testownmain() but none of its "
                f"{len(candidates)} source file(s) defines main()."
            )
            return False
        if mains and not own and not user_template:
            Reporter.Error(
                f"Test suite '{project.name}' defines main() in {rel(mains[0])} while Jenga "
                f"generates one (Unitest AutoMain): declare testownmain() in its test() block, "
                f"or exclude the file (excludefiles)."
            )
            return False
        return True

    def GetTargetPath(self, project: Project) -> Path:
        target_dir = self.GetTargetDir(project)
        target_name = project.targetName or project.name
        ext = self.GetOutputExtension(project)
        return target_dir / f"{target_name}{ext}"

    def ResolveProjectPath(self, project: Project, value: str) -> str:
        """Resolve a project-relative path against project.location."""
        if not value:
            return value
        if '%{' in value:
            # Expanser AVANT de renoncer : une variable qui ne se resout qu'a
            # la construction (`%{cfg.*}`), ou une forme filtree qu'un
            # chargement sans Loader n'a pas expansee, se lit ici. Avant
            # 2.6.2 la chaine repartait telle quelle et le compilateur
            # recevait `-I%{NKMath.location}/src`, litteral.
            if self._expander is not None:
                self._expander.SetProject(project)
                value = self._expander.Expand(value, recursive=True)
            if '%{' in value:
                return value
        p = Path(value)
        if p.is_absolute():
            return str(p)

        workspace_base = Path(self.workspace.location).resolve() if self.workspace and self.workspace.location else Path.cwd()
        if project.location:
            base_dir_str = project.location
            if self._expander:
                self._expander.SetProject(project)
                base_dir_str = self._expander.Expand(base_dir_str, recursive=True)
            base_dir_path = Path(base_dir_str)
            if not base_dir_path.is_absolute():
                base_dir_path = workspace_base / base_dir_path
            base_dir = base_dir_path.resolve()
        else:
            base_dir = workspace_base
        return str((base_dir / p).resolve())

    # -----------------------------------------------------------------------
    # Filter application (system/config)
    # -----------------------------------------------------------------------

    @staticmethod
    def _NormalizeSystemName(system_name: str) -> str:
        raw = (system_name or "").strip().lower()
        aliases = {
            "win": "windows",
            "win32": "windows",
            "win64": "windows",
            "linux": "linux",
            "gnu/linux": "linux",
            "mac": "macos",
            "osx": "macos",
            "darwin": "macos",
            "maccatalyst": "macos",
            "catalyst": "macos",
            "web": "web",
            "emscripten": "web",
            "ios": "ios",
            "iphoneos": "ios",
            "iphonesimulator": "ios",
            "ipados": "ios",
            "visionos": "ios",
            "xros": "ios",
            "xrsimulator": "ios",
            "tvos": "tvos",
            "appletv": "tvos",
            "apple_tv": "tvos",
            "watchos": "watchos",
            "applewatch": "watchos",
            "apple_watch": "watchos",
            "android": "android",
            "xbox": "xboxseries",
            "xboxone": "xboxone",
            "xboxseries": "xboxseries",
            "xbox_uwp": "xboxseries",
            "harmony": "harmonyos",
            "harmonyos": "harmonyos",
        }
        return aliases.get(raw, raw)

    def _FilterMatches(self, filter_name: Any, project: Optional[Project] = None) -> bool:
        """Return True if a filter expression matches current build context."""
        if filter_name is None:
            return False

        if isinstance(filter_name, (list, tuple, set)):
            terms = [str(term).strip() for term in filter_name if str(term).strip()]
            if not terms:
                return False
            return all(self._FilterMatches(term, project) for term in terms)

        raw = str(filter_name).strip()
        if not raw:
            return False

        try:
            tokens = self._TokenizeFilterExpr(raw)
            result, _ = self._ParseFilterOr(tokens, 0, project)
            return result
        except Exception:
            return False

    def _TokenizeFilterExpr(self, expr: str) -> List[str]:
        """Tokenize a filter expression: handles ||, &&, !, (), and/or/not keywords."""
        tokens: List[str] = []
        i = 0
        n = len(expr)
        while i < n:
            c = expr[i]
            if c in ' \t\r\n':
                i += 1
                continue
            if expr[i:i+2] == '||':
                tokens.append('||')
                i += 2
                continue
            if expr[i:i+2] == '&&':
                tokens.append('&&')
                i += 2
                continue
            if c == '(':
                tokens.append('(')
                i += 1
                continue
            if c == ')':
                tokens.append(')')
                i += 1
                continue
            if c == '!':
                tokens.append('!')
                i += 1
                continue
            # Read atom/keyword until delimiter
            j = i
            while j < n and expr[j] not in ' \t\r\n()!':
                if expr[j:j+2] in ('||', '&&'):
                    break
                j += 1
            atom = expr[i:j]
            i = j
            if not atom:
                i += 1
                continue
            al = atom.lower()
            if al == 'or':
                tokens.append('||')
            elif al == 'and':
                tokens.append('&&')
            elif al == 'not':
                tokens.append('!')
            else:
                tokens.append(atom)
        return tokens

    def _ParseFilterOr(self, tokens: List[str], pos: int, project) -> Tuple[bool, int]:
        """or_expr = and_expr ('||' and_expr)*"""
        result, pos = self._ParseFilterAnd(tokens, pos, project)
        while pos < len(tokens) and tokens[pos] == '||':
            pos += 1
            right, pos = self._ParseFilterAnd(tokens, pos, project)
            result = result or right
        return result, pos

    def _ParseFilterAnd(self, tokens: List[str], pos: int, project) -> Tuple[bool, int]:
        """and_expr = not_expr ('&&' not_expr)*"""
        result, pos = self._ParseFilterNot(tokens, pos, project)
        while pos < len(tokens) and tokens[pos] == '&&':
            pos += 1
            right, pos = self._ParseFilterNot(tokens, pos, project)
            result = result and right
        return result, pos

    def _ParseFilterNot(self, tokens: List[str], pos: int, project) -> Tuple[bool, int]:
        """not_expr = '!' not_expr | atom_expr"""
        if pos < len(tokens) and tokens[pos] == '!':
            pos += 1
            val, pos = self._ParseFilterNot(tokens, pos, project)
            return not val, pos
        return self._ParseFilterAtom(tokens, pos, project)

    def _ParseFilterAtom(self, tokens: List[str], pos: int, project) -> Tuple[bool, int]:
        """atom_expr = '(' or_expr ')' | term"""
        if pos < len(tokens) and tokens[pos] == '(':
            pos += 1
            val, pos = self._ParseFilterOr(tokens, pos, project)
            if pos < len(tokens) and tokens[pos] == ')':
                pos += 1
            return val, pos
        if pos < len(tokens) and tokens[pos] not in ('||', '&&', '!', '(', ')'):
            atom = tokens[pos]
            pos += 1
            return self._EvalFilterAtom(atom, project), pos
        return False, pos

    def _EvalFilterAtom(self, raw: str, project) -> bool:
        """Evaluate a single leaf filter term."""
        if not raw:
            return False
        lowered = raw.lower()

        # "filter({a,b})" canonicalized fallback: "a,b" means "a && b"
        if "," in raw and ":" in raw:
            parts = [p.strip() for p in raw.split(",") if p.strip()]
            if len(parts) > 1:
                return all(self._EvalFilterAtom(p, project) for p in parts)

        # system:Windows
        if lowered.startswith("system:"):
            system_value = raw.split(":", 1)[1].strip()
            expected_pattern = self._NormalizeSystemName(system_value)
            active_os = self._NormalizeSystemName(self.targetOs.value)
            active_platform = ""
            if self.platform:
                active_platform = self._NormalizeSystemName(self.platform.split("-", 1)[0])
            for active in {active_os, active_platform}:
                if active and fnmatch.fnmatch(active, expected_pattern):
                    return True
            return False

        # configurations:Debug, configuration:Release, config:Debug
        for prefix in ("configurations:", "configuration:", "config:", "cfg:"):
            if lowered.startswith(prefix):
                cfg_pattern = raw.split(":", 1)[1].strip().lower()
                return fnmatch.fnmatch(self.config.lower(), cfg_pattern)

        # architecture:x86_64 / arch:arm64
        for prefix in ("architecture:", "arch:", "targetarch:"):
            if lowered.startswith(prefix):
                arch_pattern = raw.split(":", 1)[1].strip().lower()
                return fnmatch.fnmatch(self.targetArch.value.lower(), arch_pattern)

        # platform:Windows-x86_64 / platforms:Windows
        for prefix in ("platform:", "platforms:"):
            if lowered.startswith(prefix):
                platform_pattern = raw.split(":", 1)[1].strip().lower()
                active_platform = (self.platform or "").strip().lower()
                if active_platform:
                    return fnmatch.fnmatch(active_platform, platform_pattern)
                return fnmatch.fnmatch(self.targetOs.value.lower(), platform_pattern)

        # action:build / action:gen-cmake
        if lowered.startswith("action:"):
            action_pattern = raw.split(":", 1)[1].strip().lower()
            return fnmatch.fnmatch(self.action, action_pattern)

        # options:foo
        if lowered.startswith("options:") or lowered.startswith("option:"):
            _, value = raw.split(":", 1)
            opt_pattern = value.strip().lower()
            if not self.options:
                return False
            return any(fnmatch.fnmatch(opt, opt_pattern) for opt in self.options)

        # kind:StaticLib / kind:ConsoleApp
        if lowered.startswith("kind:") and project is not None:
            kind_pattern = raw.split(":", 1)[1].strip().lower()
            kind_tokens = {project.kind.value.lower(), project.kind.name.lower()}
            return any(fnmatch.fnmatch(token, kind_pattern) for token in kind_tokens)

        # language:C++ / language:C
        if lowered.startswith("language:") and project is not None:
            lang_pattern = raw.split(":", 1)[1].strip().lower()
            lang_tokens = {project.language.value.lower(), project.language.name.lower()}
            return any(fnmatch.fnmatch(token, lang_pattern) for token in lang_tokens)

        # toolset:clang / toolset:gcc
        if lowered.startswith("toolset:") and self.toolchain is not None:
            toolset_pattern = raw.split(":", 1)[1].strip().lower()
            tool_tokens = {
                str(getattr(self.toolchain, "name", "")).lower(),
                str(getattr(self.toolchain, "compilerFamily", "")).lower(),
                str(getattr(getattr(self.toolchain, "compilerFamily", None), "value", "")).lower(),
            }
            return any(token and fnmatch.fnmatch(token, toolset_pattern) for token in tool_tokens)

        # Premake-style shorthand tokens: "windows", "Debug", "x86_64"
        token = lowered
        active_os = self._NormalizeSystemName(self.targetOs.value)
        if token == self.config.lower() or fnmatch.fnmatch(self.config.lower(), token):
            return True
        if token == self.targetArch.value.lower() or fnmatch.fnmatch(self.targetArch.value.lower(), token):
            return True
        if token == active_os or fnmatch.fnmatch(active_os, token):
            return True

        return False

    @staticmethod
    def _AppendUnique(items: List[str], values: List[str]) -> None:
        for value in values:
            if value not in items:
                items.append(value)

    @staticmethod
    def _RemoveMatching(items: List[str], patterns: List[str]) -> List[str]:
        if not items or not patterns:
            return items

        def _matches(value: str) -> bool:
            for pattern in patterns:
                if value == pattern or fnmatch.fnmatch(value, pattern):
                    return True
            return False

        return [value for value in items if not _matches(value)]

    def _ApplyProjectFilters(self, project: Project) -> None:
        """
        Materialize filtered properties onto project for the active target/config.
        Called once per project/build context.
        """
        context_key = (
            f"{self.targetOs.value}|{self.targetArch.value}|{self.config}|{self.platform or ''}"
            f"|{self.action}|{','.join(self.options)}"
        )
        if getattr(project, "_jenga_applied_filter_context", None) == context_key:
            return

        # Snapshot project base values once, then re-materialize on each context.
        base = getattr(project, "_jenga_filter_base_state", None)
        if base is None:
            base = {
                "files": list(project.files),
                "excludeFiles": list(project.excludeFiles),
                "excludeMainFiles": list(project.excludeMainFiles),
                "includeDirs": list(project.includeDirs),
                "libDirs": list(project.libDirs),
                "dependsOn": list(project.dependsOn),
                "dependFiles": list(project.dependFiles),
                "embedResources": list(project.embedResources),
                "links": list(project.links),
                "defines": list(project.defines),
                "cflags": list(project.cflags),
                "cxxflags": list(project.cxxflags),
                "ldflags": list(project.ldflags),
                "preBuildCommands": list(project.preBuildCommands),
                "postBuildCommands": list(project.postBuildCommands),
                "preLinkCommands": list(project.preLinkCommands),
                "postLinkCommands": list(project.postLinkCommands),
                "objDir": project.objDir,
                "targetDir": project.targetDir,
                "binDir": getattr(project, "binDir", ""),
                "targetName": project.targetName,
                "pchHeader": project.pchHeader,
                "pchSource": project.pchSource,
                "optimize": project.optimize,
                "symbols": project.symbols,
                "warnings": project.warnings,
                "objcArc": getattr(project, "objcArc", False),
                "buildErrors": list(getattr(project, "buildErrors", []) or []),
            }
            project._jenga_filter_base_state = base

        project.files = list(base["files"])
        project.excludeFiles = list(base["excludeFiles"])
        project.excludeMainFiles = list(base["excludeMainFiles"])
        project.includeDirs = list(base["includeDirs"])
        project.libDirs = list(base["libDirs"])
        project.dependsOn = list(base["dependsOn"])
        project.dependFiles = list(base["dependFiles"])
        project.embedResources = list(base["embedResources"])
        project.links = list(base["links"])
        project.defines = list(base["defines"])
        project.cflags = list(base["cflags"])
        project.cxxflags = list(base["cxxflags"])
        project.ldflags = list(base["ldflags"])
        project.preBuildCommands = list(base["preBuildCommands"])
        project.postBuildCommands = list(base["postBuildCommands"])
        project.preLinkCommands = list(base["preLinkCommands"])
        project.postLinkCommands = list(base["postLinkCommands"])
        project.objDir = base["objDir"]
        project.targetDir = base["targetDir"]
        project.binDir = base.get("binDir", "")
        project.targetName = base["targetName"]
        project.pchHeader = base["pchHeader"]
        project.pchSource = base["pchSource"]
        project.optimize = base["optimize"]
        project.symbols = base["symbols"]
        project.warnings = base["warnings"]
        project.objcArc = base.get("objcArc", False)
        project.buildErrors = list(base.get("buildErrors", []))
        for filter_name, messages in getattr(project, "_filteredBuildErrors", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.buildErrors, list(messages))

        # 1) system links collected via links() inside filter("system:...")
        active_system = self._NormalizeSystemName(self.targetOs.value)
        for system_name, libs in project.systemLinks.items():
            if self._NormalizeSystemName(system_name) == active_system:
                self._AppendUnique(project.links, list(libs))
        for system_name, defs in project.systemDefines.items():
            if self._NormalizeSystemName(system_name) == active_system:
                self._AppendUnique(project.defines, list(defs))

        # 2) generic filtered properties captured by API
        for filter_name, files in getattr(project, "_filteredFiles", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.files, list(files))
        for filter_name, files in getattr(project, "_filteredExcludeFiles", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.excludeFiles, list(files))
        for filter_name, files in getattr(project, "_filteredExcludeMainFiles", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.excludeMainFiles, list(files))
        for filter_name, dirs in getattr(project, "_filteredIncludeDirs", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.includeDirs, list(dirs))
        for filter_name, dirs in getattr(project, "_filteredLibDirs", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.libDirs, list(dirs))
        for filter_name, deps in getattr(project, "_filteredDependsOn", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.dependsOn, list(deps))
        for filter_name, depfiles in getattr(project, "_filteredDependFiles", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.dependFiles, list(depfiles))
        for filter_name, resources in getattr(project, "_filteredEmbedResources", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.embedResources, list(resources))

        for filter_name, defs in project._filteredDefines.items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.defines, list(defs))
        for filter_name, links in getattr(project, "_filteredLinks", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.links, list(links))
        for filter_name, flags in getattr(project, "_filteredCFlags", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.cflags, list(flags))
        for filter_name, flags in getattr(project, "_filteredCxxFlags", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.cxxflags, list(flags))
        for filter_name, flags in getattr(project, "_filteredLdFlags", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.ldflags, list(flags))
        for filter_name, fws in getattr(project, "_filteredFrameworks", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.frameworks, list(fws))
        for filter_name, cmds in getattr(project, "_filteredPreBuildCommands", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.preBuildCommands, list(cmds))
        for filter_name, cmds in getattr(project, "_filteredPostBuildCommands", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.postBuildCommands, list(cmds))
        for filter_name, cmds in getattr(project, "_filteredPreLinkCommands", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.preLinkCommands, list(cmds))
        for filter_name, cmds in getattr(project, "_filteredPostLinkCommands", {}).items():
            if self._FilterMatches(filter_name, project):
                self._AppendUnique(project.postLinkCommands, list(cmds))
        for filter_name, obj_dir in getattr(project, "_filteredObjDir", {}).items():
            if self._FilterMatches(filter_name, project):
                project.objDir = obj_dir
        for filter_name, target_dir in getattr(project, "_filteredTargetDir", {}).items():
            if self._FilterMatches(filter_name, project):
                project.targetDir = target_dir
        for filter_name, bin_dir in getattr(project, "_filteredBinDir", {}).items():
            if self._FilterMatches(filter_name, project):
                project.binDir = bin_dir
        for filter_name, target_name in getattr(project, "_filteredTargetName", {}).items():
            if self._FilterMatches(filter_name, project):
                project.targetName = target_name
        for filter_name, pch_header in getattr(project, "_filteredPchHeader", {}).items():
            if self._FilterMatches(filter_name, project):
                project.pchHeader = pch_header
        for filter_name, pch_source in getattr(project, "_filteredPchSource", {}).items():
            if self._FilterMatches(filter_name, project):
                project.pchSource = pch_source

        for filter_name, k in getattr(project, "_filteredKind", {}).items():
            if self._FilterMatches(filter_name, project):
                project.kind = k

        for filter_name, tc_name in getattr(project, "_filteredToolchain", {}).items():
            if self._FilterMatches(filter_name, project):
                project.toolchain = tc_name
                project._explicitToolchain = True

        for filter_name, opt in project._filteredOptimize.items():
            if self._FilterMatches(filter_name, project):
                project.optimize = opt

        for filter_name, sym in project._filteredSymbols.items():
            if self._FilterMatches(filter_name, project):
                project.symbols = sym

        for filter_name, warn in project._filteredWarnings.items():
            if self._FilterMatches(filter_name, project):
                project.warnings = warn

        # (2.8.8) objcarc() pose sous un filtre (« system:macOS »)
        for filter_name, arc in getattr(project, "_filteredObjcArc", {}).items():
            if self._FilterMatches(filter_name, project):
                project.objcArc = arc

        # 3) explicit remove* directives (Premake-compatible behavior)
        for filter_name, dirs in getattr(project, "_filteredRemoveIncludeDirs", {}).items():
            if self._FilterMatches(filter_name, project):
                project.includeDirs = self._RemoveMatching(project.includeDirs, list(dirs))
        for filter_name, dirs in getattr(project, "_filteredRemoveLibDirs", {}).items():
            if self._FilterMatches(filter_name, project):
                project.libDirs = self._RemoveMatching(project.libDirs, list(dirs))
        for filter_name, libs in getattr(project, "_filteredRemoveLinks", {}).items():
            if self._FilterMatches(filter_name, project):
                project.links = self._RemoveMatching(project.links, list(libs))
        for filter_name, deps in getattr(project, "_filteredRemoveDependsOn", {}).items():
            if self._FilterMatches(filter_name, project):
                project.dependsOn = self._RemoveMatching(project.dependsOn, list(deps))
        for filter_name, defs in getattr(project, "_filteredRemoveDefines", {}).items():
            if self._FilterMatches(filter_name, project):
                project.defines = self._RemoveMatching(project.defines, list(defs))

        project._jenga_applied_filter_context = context_key

    # -----------------------------------------------------------------------
    # Incremental compilation helpers
    # -----------------------------------------------------------------------

    def GetDependencyFilePath(self, objectFile: str) -> Path:
        """Dependency sidecar path used by GCC/Clang style compilers."""
        return Path(f"{objectFile}.d")

    def GetDependencyFlags(self, objectFile: str) -> List[str]:
        """
        Dependency emission flags for GCC/Clang:
        -MMD (user headers), -MF (output), -MT (target).
        """
        dep_file = self.GetDependencyFilePath(objectFile)
        return ["-MMD", "-MF", str(dep_file), "-MT", str(objectFile)]

    # -----------------------------------------------------------------------
    # Temoin de chaine (11/12/2026)
    # -----------------------------------------------------------------------
    # Le defaut : un meme arbre construit tour a tour avec clang-mingw, msys2-gcc, msys2-clang, host-clang
    # dans le MEME dossier d'objets. Le PCH d'une chaine est illisible par une autre (« PCH file uses an older
    # format that is no longer supported ») ; PchIsFresh ne comparait que des dates. Chaque dossier d'objets
    # porte donc un temoin (nom de la chaine, chemin du compilateur, identite = sortie de --version, a defaut
    # taille et date de l'exe) ; s'il differe de la chaine courante, le PCH ET les objets de CE projet sont purges.
    _NOM_TEMOIN_CHAINE = "chaine.jenga_chaine"
    _SUFFIXES_PRODUITS_CHAINE = (".o", ".obj", ".d", ".jenga_sig", ".jenga_tmp", ".pch", ".gch", ".pcm", ".ifc", ".bmi")
    _identites_chaine: Dict[str, str] = {}

    def _IdentiteCompilateur(self, exe: str) -> str:
        """Identite du compilateur : sortie de `--version` (cachee par chemin), sinon taille et date de l'exe.
        JENGA_CHAINE_IDENTITE (banc) injecte une fausse identite."""
        faux = os.environ.get("JENGA_CHAINE_IDENTITE", "")
        if faux:
            return faux
        if not exe:
            return ""
        if exe in Builder._identites_chaine:
            return Builder._identites_chaine[exe]
        ident = ""
        try:
            import subprocess
            drapeaux = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30,
                               creationflags=drapeaux, errors="ignore")
            ident = ((r.stdout or "") + (r.stderr or "")).strip() if r.returncode == 0 else ""
        except Exception:  # noqa: BLE001
            ident = ""
        if not ident:
            try:
                st = Path(exe).stat()
                ident = f"exe:{st.st_size}:{int(st.st_mtime)}"
            except OSError:
                ident = ""
        Builder._identites_chaine[exe] = ident
        return ident

    def _TemoinChaineCourant(self) -> Dict[str, str]:
        exe = str(getattr(self.toolchain, "cxxPath", "") or getattr(self.toolchain, "ccPath", "") or "")
        return {"name": str(getattr(self.toolchain, "name", "") or ""), "compiler": exe,
                "identity": self._IdentiteCompilateur(exe)}

    def _VerifierTemoinChaine(self, project: Project, objDir: Path) -> bool:
        """Purge le PCH et les objets de `project` si le temoin du dossier differe de la chaine courante, puis
        ecrit le temoin. Retourne True si une purge a eu lieu. Les autres projets ne sont pas touches.
        Sans temoin (dossier d'avant ce correctif) : seul le PCH est purge (les objets ont une signature qui
        porte deja le nom et les chemins de la chaine), pour ne pas tout recompiler a la mise a jour.
        Contre-epreuve : JENGA_MUTATION=chaine-ignoree desactive le temoin."""
        if os.environ.get("JENGA_MUTATION", "") == "chaine-ignoree":
            return False
        try:
            courant = self._TemoinChaineCourant()
            fichier = Path(objDir) / self._NOM_TEMOIN_CHAINE
            ancien = None
            if fichier.exists():
                try:
                    ancien = json.loads(fichier.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    ancien = {}
            if ancien == courant:
                return False
            purge = False
            if ancien is None:
                pch_seul = True
            else:
                pch_seul = False
            for f in Path(objDir).rglob("*"):
                if not f.is_file():
                    continue
                nom = f.name
                if nom.endswith(self._SUFFIXES_PRODUITS_CHAINE) or ".pch" in nom or ".gch" in nom:
                    est_pch = (".pch" in nom) or (".gch" in nom)
                    if pch_seul and not est_pch:
                        continue
                    try:
                        f.unlink()
                        purge = True
                    except OSError:
                        pass
            if purge:
                Colored.PrintWarning(f"[chaine] {project.name}: le dossier d'objets venait d'une autre chaine "
                                     f"({(ancien or {}).get('name', 'inconnue')} -> {courant['name']}) : "
                                     f"{'PCH' if pch_seul else 'PCH et objets'} refaits")
            tmp = Path(str(fichier) + self._SUFFIXE_PROVISOIRE)
            tmp.write_text(json.dumps(courant, sort_keys=True), encoding="utf-8")
            os.replace(tmp, fichier)
            return purge
        except Exception:  # noqa: BLE001
            return False  # le temoin est une garde : ne jamais faire echouer la construction

    def PchIsFresh(self, project: Project, pchFile: Path, entrees: List[Path]) -> bool:
        """Le PCH est-il encore valable ?

        La verification ne comparait que l'en-tete precompile et son source.
        Or un PCH englobe TOUT ce que cet en-tete inclut : modifier un en-tete
        bas niveau (un NkPlatformDetect.h, un Config.h) le laissait donc passer
        pour frais, et le compilateur rejetait ensuite chaque source avec un
        message deroutant qui accuse un fichier parfaitement innocent :

            fatal error: file 'X.h' has been modified since the precompiled
            header 'Y.pch' was built

        On relit donc le fichier de dependances emis a la construction du PCH
        (meme format Make que pour les objets, meme analyseur) et on compare
        TOUTES les entrees. Sans ce fichier — premier build, compilateur qui ne
        sait pas les emettre — on refuse la fraicheur : reconstruire un PCH
        coute quelques secondes, un PCH perime coute une session a comprendre.
        """
        try:
            if not pchFile.exists():
                return False
            t_pch = pchFile.stat().st_mtime
            for e in entrees:
                e = Path(e)
                if not e.exists() or e.stat().st_mtime > t_pch:
                    return False
            dep_file = self.GetDependencyFilePath(str(pchFile))
            if not dep_file.exists():
                return False  # dans le doute, on reconstruit
            for d in self._ParseDependencyFile(dep_file, project):
                # Un en-tete disparu invalide aussi : la source qui l'incluait
                # ne compilera plus de la meme facon.
                if not d.exists() or d.stat().st_mtime > t_pch:
                    return False
            return True
        except Exception:
            return False  # le doute profite a la correction, jamais a la vitesse

    def _ParseDependencyFile(self, depFile: Path, project: Project) -> List[Path]:
        """
        Parse a Make-style .d dependency file and return normalized paths.
        This parser is tolerant to Windows drive letters and escaped colons.
        """
        if not depFile.exists():
            return []
        try:
            content = depFile.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return []

        content = content.replace("\\\r\n", " ").replace("\\\n", " ")
        tokens = content.split()
        deps: List[Path] = []
        after_target = False

        for token in tokens:
            if token == "\\":
                continue
            if not after_target:
                if token.endswith(":"):
                    after_target = True
                continue

            cleaned = token.strip().rstrip("\\")
            cleaned = cleaned.replace("\\ ", " ").replace("\\:", ":")
            if not cleaned:
                continue

            p = Path(cleaned)
            if not p.is_absolute():
                p = Path(self.ResolveProjectPath(project, cleaned))
            else:
                p = p.resolve()
            deps.append(p)

        return deps

    def _NeedsCompileSource(self, project: Project, sourceFile: str, objectFile: str) -> bool:
        """
        Return True if source must be recompiled:
          - object missing
          - source newer than object
          - dependency file missing
          - any dependency newer than object
          - compile signature changed (defines/includes/flags/context/toolchain)
        """
        src = Path(sourceFile)
        obj = Path(objectFile)
        if not src.exists():
            return False
        if not obj.exists():
            return True

        obj_mtime = obj.stat().st_mtime
        if src.stat().st_mtime > obj_mtime:
            return True

        dep_file = self.GetDependencyFilePath(objectFile)
        if not dep_file.exists():
            return True

        deps = self._ParseDependencyFile(dep_file, project)
        if not deps:
            return True

        for dep in deps:
            try:
                if not dep.exists():
                    return True
                if dep.stat().st_mtime > obj_mtime:
                    return True
            except OSError:
                return True

        expected_signature = self._ComputeCompileSignature(project, sourceFile, objectFile)
        current_signature = self._ReadCompileSignature(objectFile)
        if current_signature != expected_signature:
            return True

        return False

    def _RetirerSortiesPartielles(self, sortie: str) -> None:
        """(2.10.2) Retire une sortie que l'annulation a pu laisser A MOITIE ECRITE, avec son .d et sa signature :
        sans cela, un objet plus recent que sa source et dont la signature n'a pas change passerait pour a jour."""
        if not sortie:
            return
        candidats = [Path(sortie), Path(f"{sortie}.jenga_sig")]
        try:
            candidats.append(self.GetDependencyFilePath(sortie))
        except Exception:  # noqa: BLE001
            pass
        for c in candidats:
            try:
                if c.exists():
                    c.unlink()
            except OSError:
                pass

    # (02/12/2026, tout ou rien) Le suffixe de l'objet PROVISOIRE : il ne finit ni par .o ni par .obj, aucun outil ne le
    # prend pour un objet (ni l'editeur de liens, ni le menage des sorties orphelines, ni un banc qui cherche « *.obj »).
    _SUFFIXE_PROVISOIRE = ".jenga_tmp"

    def _CompileGuarded(self, project: Project, sourceFile: str, objectFile: str) -> ProcessResult:
        """(2.10.2) Compile() sous annulation : rien de lance si c'est deja annule, et l'objet que l'annulation
        interrompt est retire (il serait sinon pris pour bon).

        (02/12/2026) TOUT OU RIEN : le compilateur ecrit un objet PROVISOIRE (<objet>.jenga_tmp, et son .d) ;
        la publication (_PublierObjet) ne montre l'objet qu'avec sa signature. Avant, le fil de travail ecrivait
        l'objet, puis le fil principal sa signature (deux temps) : un arret entre les deux laissait un objet sans
        signature, et un arret brutal pendant la compilation un objet a moitie ecrit a sa place definitive. La
        signature est maintenant ecrite ici ; les deux appels du fil principal sont gardes en commentaire."""
        _Cancel.Check()
        provisoire = objectFile + self._SUFFIXE_PROVISOIRE
        self._RetirerSortiesPartielles(provisoire)  # le reste d'un arret brutal precedent
        try:
            result = self.Compile(project, sourceFile, provisoire)
        except _Cancel.BuildCancelled:
            # l'objet definitif n'a pas ete touche : l'ancien (s'il existe) reste avec SA signature
            self._RetirerSortiesPartielles(provisoire)
            raise
        except Exception:
            self._RetirerSortiesPartielles(provisoire)
            raise
        if result.returnCode != 0:
            self._RetirerSortiesPartielles(provisoire)
            return result
        try:
            self._PublierObjet(project, sourceFile, objectFile, provisoire)
        except OSError as exc:
            self._RetirerSortiesPartielles(provisoire)
            return self._EchecDepuisException(exc)
        return result

    def _PublierObjet(self, project: Project, sourceFile: str, objectFile: str, provisoire: str) -> None:
        """(02/12/2026, tout ou rien) Montre l'objet compile dans `provisoire`. A CHAQUE instant, un objet visible a
        sa place definitive a la signature de SA compilation :
          1. l'ancien objet part (un arret ici : pas d'objet, il sera recompile) ;
          2. le .d prend sa place ;
          3. la signature s'ecrit (fichier provisoire, puis renommage) ;
          4. l'objet prend sa place (renommage, atomique sur un meme volume).
        Contre-epreuve (banc_arreter.sh) : JENGA_MUTATION=signature-apres-objet remet l'ancien ordre : l'objet d'abord,
        puis une pause de 4 s au plus (la fenetre de l'ancien ordre, rendue visible), puis la signature SAUF si un
        arret est venu pendant la pause (comme le fil principal d'avant, que l'annulation coupait avant d'ecrire la
        signature) : l'objet reste sans signature et (b3) rougit."""
        objet = Path(objectFile)
        signature = self._ComputeCompileSignature(project, sourceFile, objectFile)
        if os.environ.get("JENGA_MUTATION", "") == "signature-apres-objet":
            self._GetCompileSignaturePath(objectFile).unlink(missing_ok=True)
            os.replace(provisoire, objet)
            dep_p = self.GetDependencyFilePath(provisoire)
            if dep_p.exists():
                os.replace(dep_p, self.GetDependencyFilePath(objectFile))
            for _ in range(40):
                if _Cancel.IsRequested():
                    break
                time.sleep(0.1)
            if not _Cancel.IsRequested():
                self._WriteCompileSignature(objectFile, signature)
            return
        objet.unlink(missing_ok=True)
        dep_p = self.GetDependencyFilePath(provisoire)
        if dep_p.exists():
            os.replace(dep_p, self.GetDependencyFilePath(objectFile))
        self._WriteCompileSignature(objectFile, signature)
        if self._ReadCompileSignature(objectFile) != signature.strip():
            raise OSError(f"signature non ecrite : {self._GetCompileSignaturePath(objectFile)}")
        os.replace(provisoire, objet)

    def _GetCompileSignaturePath(self, objectFile: str) -> Path:
        """Sidecar file storing the compile signature for an object file."""
        return Path(f"{objectFile}.jenga_sig")

    def _ReadCompileSignature(self, objectFile: str) -> str:
        sig_path = self._GetCompileSignaturePath(objectFile)
        if not sig_path.exists():
            return ""
        try:
            return sig_path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _WriteCompileSignature(self, objectFile: str, signature: str) -> None:
        sig_path = self._GetCompileSignaturePath(objectFile)
        # (02/12/2026, tout ou rien) un fichier provisoire, puis le renommage : un arret pendant l'ecriture ne laisse
        # jamais une signature a moitie ecrite. Avant : sig_path.write_text(signature + "\n", encoding="utf-8").
        provisoire = Path(str(sig_path) + self._SUFFIXE_PROVISOIRE)
        try:
            sig_path.parent.mkdir(parents=True, exist_ok=True)
            provisoire.write_text(signature + "\n", encoding="utf-8")
            os.replace(provisoire, sig_path)
        except OSError:
            # Signature sidecar is best effort; build outputs remain valid.
            # (02/12/2026) _PublierObjet relit la signature : sans elle, l'objet n'est pas montre.
            try:
                provisoire.unlink(missing_ok=True)
            except OSError:
                pass

    # Les jetons d'option qui disent COMMENT jenga a ete appele, pas comment un fichier
    # se compile (voir _ComputeCompileSignature).
    _INVOCATION_OPTION_PREFIXES = ("target:", "action:")
    _INVOCATION_OPTION_FLAGS = ("verbose", "no-cache", "no-daemon")

    @classmethod
    def _IsInvocationOption(cls, token: str) -> bool:
        tok = str(token).strip().lower()
        return tok in cls._INVOCATION_OPTION_FLAGS or tok.startswith(cls._INVOCATION_OPTION_PREFIXES)

    def _ComputeCompileSignature(self, project: Project, sourceFile: str, objectFile: str) -> str:
        """
        Build a deterministic signature for one compile unit.
        Any change in compile-relevant context should invalidate cached objects.

        ⚠️ CE QUI DECRIT L'APPEL NE DECRIT PAS L'OBJET (2.8.15). La signature portait
        l'action (`build`, `run`, `test`) et tous les jetons d'option, dont
        `target:<cible demandee>`, `verbose`, `no-daemon`. Demander une autre cible
        changeait donc la signature de CHAQUE objet de CHAQUE projet dont elle depend :
        tout se recompilait. Mesure sur le workspace Nkentseu : passer de
        `--target PV3DE` a `--target NKCode` recompilait 380 fichiers, dont les 6 de
        NKCore, sans qu'une ligne ait change ; de meme `jenga run --build` ou
        `jenga test` apres `jenga build`, ou l'ajout de `--verbose`.

        Ces jetons n'agissent sur la compilation que par les filtres
        (`filter("options:...")`, `filter("action:...")`). Or `_ApplyProjectFilters` a
        deja pose leurs effets sur le projet -- definitions, dossiers d'en-tetes,
        drapeaux, PCH, optimisation -- et ces effets-la SONT dans la signature. Un
        filtre qui change vraiment la compilation l'invalide donc toujours, par ce
        qu'il change et non par le nom de celui qui le declenche.
        """
        try:
            module_flags = [str(f) for f in self.GetModuleFlags(project, sourceFile)]
        except Exception:
            module_flags = []

        include_dirs = [
            str(Path(self.ResolveProjectPath(project, inc)).resolve())
            for inc in project.includeDirs
        ]

        toolchain_payload = {
            "name": str(getattr(self.toolchain, "name", "") or ""),
            "family": str(getattr(getattr(self.toolchain, "compilerFamily", None), "value", "") or ""),
            "triple": str(getattr(self.toolchain, "targetTriple", "") or ""),
            "sysroot": str(getattr(self.toolchain, "sysroot", "") or ""),
            "cc": str(getattr(self.toolchain, "ccPath", "") or ""),
            "cxx": str(getattr(self.toolchain, "cxxPath", "") or ""),
            "defines": [str(d) for d in getattr(self.toolchain, "defines", [])],
            "cflags": [str(f) for f in getattr(self.toolchain, "cflags", [])],
            "cxxflags": [str(f) for f in getattr(self.toolchain, "cxxflags", [])],
        }

        payload = {
            "builder": self.__class__.__name__,
            "context": {
                "config": self.config,
                "platform": self.platform or "",
                "target_os": self.targetOs.value,
                "target_arch": self.targetArch.value,
                "target_env": self.targetEnv.value if self.targetEnv else "",
                "options": [o for o in self.options if not self._IsInvocationOption(o)],
            },
            "toolchain": toolchain_payload,
            "project": {
                "name": project.name,
                "language": project.language.value if project.language else "",
                "cppdialect": project.cppdialect,
                "cdialect": project.cdialect,
                "optimize": project.optimize.value if hasattr(project.optimize, "value") else str(project.optimize),
                "symbols": bool(project.symbols),
                "warnings": project.warnings.value if hasattr(project.warnings, "value") else str(project.warnings),
                "defines": [str(d) for d in project.defines],
                "include_dirs": include_dirs,
                "cflags": [str(f) for f in project.cflags],
                "cxxflags": [str(f) for f in project.cxxflags],
                "pch_header": str(getattr(project, "_jengaPchHeaderResolved", project.pchHeader or "")),
                "pch_source": str(getattr(project, "_jengaPchSourceResolved", project.pchSource or "")),
                "pch_binary": str(getattr(project, "_jengaPchFile", "")),
                # le dernier reglage de compilation que les filtres posent sur le projet
                # et que la signature ne voyait que par le jeton qui le declenchait
                "objc_arc": bool(getattr(project, "objcArc", False)),
            },
            "source": str(Path(sourceFile).resolve()),
            "object": str(Path(objectFile).resolve()),
            "module_flags": module_flags,
        }
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    # ============================================================
    # Support modules C++20
    # ============================================================

    def _ExtractModuleName(self, moduleFile: str) -> str:
        """
        Extrait le nom du module depuis 'export module <name>;'

        Args:
            moduleFile: Chemin du fichier module (.cppm, .ixx, etc.)

        Returns:
            Nom du module ou nom du fichier sans extension si non trouvé
        """
        try:
            with open(moduleFile, 'r', encoding='utf-8') as f:
                for line in f:
                    # Chercher 'export module <name>;'
                    line_stripped = line.strip()
                    if line_stripped.startswith('export') and 'module' in line_stripped:
                        # export module math;
                        # export module utils.string;
                        parts = line_stripped.split()
                        if len(parts) >= 3 and parts[0] == 'export' and parts[1] == 'module':
                            module_name = parts[2].rstrip(';')
                            return module_name
        except Exception as e:
            Colored.PrintWarning(f"Could not extract module name from {moduleFile}: {e}")

        # Fallback : utiliser le nom du fichier
        return Path(moduleFile).stem

    def _GetBMIExtension(self) -> str:
        """Retourne l'extension BMI selon le compilateur."""
        if self.toolchain.compilerFamily == CompilerFamily.MSVC:
            return ".ifc"
        else:  # Clang/GCC
            return ".pcm"

    def _PrecompileModules(self, project: Project, module_files: List[str], obj_dir: Path) -> bool:
        """
        Précompile tous les modules C++20 pour générer les BMI.

        Args:
            project: Projet en cours
            module_files: Liste des fichiers modules
            obj_dir: Répertoire des fichiers objets

        Returns:
            True si succès, False sinon
        """
        bmi_dir = obj_dir / "modules"
        FileSystem.MakeDirectory(bmi_dir)

        for mod_file in module_files:
            src = Path(mod_file)
            mod_name = self._ExtractModuleName(str(src))
            bmi_ext = self._GetBMIExtension()
            bmi_path = bmi_dir / f"{src.stem}{bmi_ext}"

            # Commande de précompilation selon le compilateur
            if self.toolchain.compilerFamily == CompilerFamily.MSVC:
                # MSVC: cl /std:c++20 /interface module.cppm /Fo module.ifc
                args = [str(self.toolchain.cxxPath), "/std:c++20", "/interface",
                        str(src), "/Fo", str(bmi_path)]
                args.extend(self._GetModulePCHIncludes(project))
            elif self.toolchain.compilerFamily == CompilerFamily.GCC:
                # GCC: g++ -std=c++20 -fmodules-ts -c module.cppm -o module.o
                # Note: GCC génère directement un .o, pas de BMI séparé
                args = [str(self.toolchain.cxxPath), "-std=c++20", "-fmodules-ts",
                        "-c", str(src), "-o", str(bmi_path.with_suffix('.o'))]
                args.extend(self._GetCompilerFlagsForModules(project))
            else:  # Clang (défaut)
                # Clang: clang++ -std=c++20 --precompile module.cppm -o module.pcm
                args = [str(self.toolchain.cxxPath), "-std=c++20", "--precompile",
                        str(src), "-o", str(bmi_path)]
                args.extend(self._GetCompilerFlagsForModules(project))

            # Exécuter la précompilation
            result = Process.ExecuteCommand(args, captureOutput=True, silent=False)
            self._lastResult = result
            if result.returnCode != 0:
                Colored.PrintError(f"Failed to precompile module: {mod_file}")
                return False

            # Stocker le BMI pour utilisation ultérieure
            project._jengaModuleBMIs[mod_name] = str(bmi_path)
            Reporter.Success(f"Module '{mod_name}' precompiled -> {bmi_path.name}")

        return True

    def _CompileModuleToObject(self, project: Project, moduleFile: str, objectFile: str, obj_dir: Path) -> bool:
        """
        Compile un BMI de module en fichier objet.

        Pour Clang/MSVC: compile le .pcm/.ifc en .o
        Pour GCC: le .o est déjà généré par _PrecompileModules

        Args:
            project: Projet en cours
            moduleFile: Fichier module source
            objectFile: Fichier objet destination
            obj_dir: Répertoire objets

        Returns:
            True si succès, False sinon
        """
        # GCC génère directement un .o, donc on copie juste
        if self.toolchain.compilerFamily == CompilerFamily.GCC:
            mod_name = self._ExtractModuleName(moduleFile)
            bmi_path = project._jengaModuleBMIs.get(mod_name)
            if bmi_path and Path(bmi_path).exists():
                # Le .o existe déjà depuis la précompilation
                import shutil
                shutil.copy2(bmi_path, objectFile)
                return True
            return False

        # Pour Clang/MSVC: compiler le BMI en objet
        mod_name = self._ExtractModuleName(moduleFile)
        bmi_path = project._jengaModuleBMIs.get(mod_name)

        if not bmi_path or not Path(bmi_path).exists():
            Colored.PrintError(f"BMI not found for module {mod_name}")
            return False

        if self.toolchain.compilerFamily == CompilerFamily.MSVC:
            # MSVC: cl /c /Fo output.o module.ifc
            args = [str(self.toolchain.cxxPath), "/c", "/Fo", objectFile, bmi_path]
        else:  # Clang
            # Clang: clang++ -c -o output.o module.pcm
            args = [str(self.toolchain.cxxPath), "-c", "-o", objectFile, bmi_path]
            args.extend(self._GetCompilerFlagsForModules(project))

        result = Process.ExecuteCommand(args, captureOutput=True, silent=False)
        self._lastResult = result
        return result.returnCode == 0

    def _GetCompilerFlagsForModules(self, project: Project) -> List[str]:
        """Retourne les flags de compilation pour les modules."""
        flags = []

        # Includes
        for inc in project.includeDirs:
            flags.append(f"-I{self.ResolveProjectPath(project, inc)}")

        # Defines
        for define in project.defines:
            flags.append(f"-D{define}")

        # Debug
        if project.symbols:
            flags.append("-g")

        # Optimization
        opt = project.optimize.value if hasattr(project.optimize, 'value') else project.optimize
        if opt == "Off":
            flags.append("-O0")
        elif opt == "Size":
            flags.append("-Os")
        elif opt == "Speed":
            flags.append("-O2")
        elif opt == "Full":
            flags.append("-O3")

        return flags

    def _GetModulePCHIncludes(self, project: Project) -> List[str]:
        """Retourne les flags pour MSVC."""
        flags = []

        # Includes
        for inc in project.includeDirs:
            flags.append(f"/I{self.ResolveProjectPath(project, inc)}")

        # Defines
        for define in project.defines:
            flags.append(f"/D{define}")

        return flags

    def _GetModuleImportFlags(self, project: Project) -> List[str]:
        """
        Retourne les flags nécessaires pour importer les modules C++20 précompilés.

        Returns:
            Liste de flags à ajouter lors de la compilation
        """
        flags = []
        module_bmis = getattr(project, '_jengaModuleBMIs', {})

        if not module_bmis:
            return flags

        for mod_name, bmi_path in module_bmis.items():
            if self.toolchain.compilerFamily == CompilerFamily.MSVC:
                # MSVC: /reference:module_name=path/to/module.ifc
                flags.append(f"/reference:{mod_name}={bmi_path}")
            else:  # Clang/GCC
                # Clang: -fmodule-file=module_name=path/to/module.pcm
                flags.append(f"-fmodule-file={mod_name}={bmi_path}")

        return flags

    # def BuildProject(self, project: Project) -> bool:
    #     # Check if project is already compiled for this platform/arch context
    #     if self.state.IsProjectCompiled(project.name, self.platform, self.targetArch.value if self.targetArch else ""):
    #         return True

    #     # Apply filter(system/config) materialization before any build decision.
    #     self._ApplyProjectFilters(project)

    #     # Re-resolve toolchain if filter changed project.toolchain
    #     if project._explicitToolchain and project.toolchain:
    #         tc = self.workspace.toolchains.get(project.toolchain)
    #         if not tc:
    #             tc = self.toolchainManager.GetToolchain(project.toolchain)
    #         if tc:
    #             self.toolchain = tc
    #             # Re-run platform-specific toolchain preparation if available
    #             if hasattr(self, '_PrepareNDKToolchain'):
    #                 self._PrepareNDKToolchain()

    #     # Create logger with project info
    #     kind_str = project.kind.name if hasattr(project.kind, 'name') else str(project.kind)
    #     workspace_root = self.workspace.location if self.workspace else None
    #     logger = BuildLogger(project.name, kind_str, workspace_root)

    #     # Print beautiful project header
    #     logger.PrintProjectHeader()

    #     obj_dir = self.GetObjectDir(project)
    #     FileSystem.MakeDirectory(obj_dir)
    #     sources = self._CollectSourceFiles(project)
    #     if not sources:
    #         Colored.PrintWarning(f"No source files found for project {project.name}")
    #         self.state.MarkProjectCompiled(project.name, success=True, platform=self.platform,
    #                                       targetArch=self.targetArch.value if self.targetArch else "")
    #         return True
    #     if not self.PreparePCH(project, obj_dir):
    #         self.state.MarkProjectCompiled(project.name, success=False, platform=self.platform,
    #                                       targetArch=self.targetArch.value if self.targetArch else "")
    #         return False
    #     pch_source = getattr(project, "_jengaPchSourceResolved", "")
    #     if pch_source:
    #         pch_src_norm = str(Path(pch_source).resolve())
    #         sources = [s for s in sources if str(Path(s).resolve()) != pch_src_norm]

    #     # ===== Support modules C++20 =====
    #     module_files = [s for s in sources if self.IsModuleFile(s)]
    #     regular_files = [s for s in sources if not self.IsModuleFile(s)]

    #     project._jengaModuleBMIs = {}

    #     # Set total for logger
    #     logger.SetTotal(len(module_files) + len(regular_files))

    #     # Precompile modules
    #     if module_files:
    #         Reporter.Info(f"Precompiling {len(module_files)} C++20 module(s)...")
    #         if not self._PrecompileModules(project, module_files, obj_dir):
    #             self.state.MarkProjectCompiled(project.name, success=False, platform=self.platform,
    #                                           targetArch=self.targetArch.value if self.targetArch else "")
    #             logger.PrintResultBox(False)
    #             return False

    #     object_files = []
    #     success = True

    #     # Compile modules to object files
    #     for mod_file in module_files:
    #         src_path = Path(mod_file)
    #         obj_name = src_path.with_suffix(self.GetObjectExtension()).name
    #         obj_path = obj_dir / obj_name

    #         self._lastResult = None
    #         if self._CompileModuleToObject(project, str(src_path), str(obj_path), obj_dir):
    #             object_files.append(str(obj_path))
    #             self.state.AddProjectOutput(project.name, str(obj_path))
    #             logger.LogCompile(str(src_path), self._lastResult)
    #         else:
    #             logger.LogCompile(str(src_path), self._lastResult)
    #             success = False
    #             break

    #     if not success:
    #         self.state.MarkProjectCompiled(project.name, success=False, platform=self.platform,
    #                                       targetArch=self.targetArch.value if self.targetArch else "")
    #         logger.PrintStats()
    #         return False

    #     # Compile regular sources (with parallel compilation support)
    #     num_jobs = self._GetEffectiveJobs()

    #     # Sequential compilation (jobs == 1) or parallel compilation (jobs > 1)
    #     if num_jobs == 1:
    #         for src in regular_files:
    #             src_path = Path(src)
    #             obj_name = src_path.with_suffix(self.GetObjectExtension()).name
    #             obj_path = obj_dir / obj_name

    #             if not self._NeedsCompileSource(project, str(src_path), str(obj_path)):
    #                 object_files.append(str(obj_path))
    #                 self.state.AddProjectOutput(project.name, str(obj_path))
    #                 logger.LogCached(str(src_path))
    #                 continue

    #             self._lastResult = None
    #             if self.Compile(project, str(src_path), str(obj_path)):
    #                 signature = self._ComputeCompileSignature(project, str(src_path), str(obj_path))
    #                 self._WriteCompileSignature(str(obj_path), signature)
    #                 object_files.append(str(obj_path))
    #                 self.state.AddProjectOutput(project.name, str(obj_path))
    #                 logger.LogCompile(str(src_path), self._lastResult)
    #             else:
    #                 logger.LogCompile(str(src_path), self._lastResult)
    #                 # Afficher l'erreur détaillée
    #                 if self._lastResult and self._lastResult.stderr:
    #                     Reporter.Error(self._lastResult.stderr.strip())
    #                 elif self._lastResult and self._lastResult.stdout:
    #                     Reporter.Error(self._lastResult.stdout.strip())
    #                 else:
    #                     Reporter.Error(f"Compilation failed for {src_path}")
    #                 success = False
    #                 break
    #     else:
    #         # Parallel compilation using ThreadPoolExecutor
    #         with concurrent.futures.ThreadPoolExecutor(max_workers=num_jobs) as executor:
    #             # Prepare compilation tasks
    #             compile_tasks = []
    #             cached_files = []

    #             for src in regular_files:
    #                 src_path = Path(src)
    #                 obj_name = src_path.with_suffix(self.GetObjectExtension()).name
    #                 obj_path = obj_dir / obj_name

    #                 # Check if compilation needed
    #                 if not self._NeedsCompileSource(project, str(src_path), str(obj_path)):
    #                     cached_files.append((str(src_path), str(obj_path)))
    #                     continue

    #                 # Submit compilation task
    #                 future = executor.submit(self.Compile, project, str(src_path), str(obj_path))
    #                 compile_tasks.append((future, str(src_path), str(obj_path)))

    #             # Log cached files immediately
    #             for src_path, obj_path in cached_files:
    #                 object_files.append(obj_path)
    #                 self.state.AddProjectOutput(project.name, obj_path)
    #                 logger.LogCached(src_path)

    #             # Wait for parallel compilations and collect results
    #             for future, src_path, obj_path in compile_tasks:
    #                 try:
    #                     compile_success = future.result()
    #                     if compile_success:
    #                         signature = self._ComputeCompileSignature(project, src_path, obj_path)
    #                         self._WriteCompileSignature(obj_path, signature)
    #                         object_files.append(obj_path)
    #                         self.state.AddProjectOutput(project.name, obj_path)
    #                         logger.LogCompile(src_path, None)
    #                     else:
    #                         logger.LogCompile(src_path, None)
    #                         # Récupérer l'erreur (difficile avec ThreadPoolExecutor, on peut stocker l'erreur dans un attribut)
    #                         if self._lastResult and self._lastResult.stderr:
    #                             Reporter.Error(self._lastResult.stderr.strip())
    #                         elif self._lastResult and self._lastResult.stdout:
    #                             Reporter.Error(self._lastResult.stdout.strip())
    #                         else:
    #                             Reporter.Error(f"Compilation failed for {src_path}")
    #                         success = False
    #                 except Exception as e:
    #                     logger.LogCompile(src_path, None)
    #                     Reporter.Error(f"Compilation exception for {src_path}: {e}")
    #                     success = False

    #     if not success:
    #         self.state.MarkProjectCompiled(project.name, success=False, platform=self.platform,
    #                                       targetArch=self.targetArch.value if self.targetArch else "")
    #         logger.PrintStats()
    #         return False

    #     # Helpful visibility for incremental builds: all regular sources were
    #     # cache hits, so no compile command was executed for this project.
    #     if regular_files and logger.cached == len(regular_files):
    #         logger.LogUpToDate()

    #     # Auto-wire local library dependencies for link phase while preserving
    #     # the user-declared link order (important for GNU-like linkers).
    #     dep_link_map: Dict[str, str] = {}
    #     for dep_name in project.dependsOn:
    #         dep_proj = self.workspace.projects.get(dep_name)
    #         if not dep_proj:
    #             continue
    #         if dep_proj.kind not in (ProjectKind.STATIC_LIB, ProjectKind.SHARED_LIB):
    #             continue
    #         dep_dir = str(self.GetTargetDir(dep_proj))
    #         dep_out = str(self.GetTargetPath(dep_proj))
    #         if dep_dir not in project.libDirs:
    #             project.libDirs.append(dep_dir)
    #         dep_link_map[dep_name] = dep_out

    #     if dep_link_map:
    #         new_links: List[str] = []
    #         seen: set[str] = set()

    #         for link in project.links:
    #             resolved = dep_link_map.get(link, link)
    #             if resolved not in seen:
    #                 new_links.append(resolved)
    #                 seen.add(resolved)

    #         # Ensure dependencies are present even if not explicitly listed in links().
    #         missing_dep_outputs: List[str] = []
    #         for dep_out in dep_link_map.values():
    #             if dep_out not in seen:
    #                 missing_dep_outputs.append(dep_out)
    #                 seen.add(dep_out)

    #         # Missing auto-wired dependency archives are prepended so that
    #         # GNU-like linkers resolve their symbols before system/provider libs.
    #         project.links = missing_dep_outputs + new_links

    #     if project.kind in (ProjectKind.CONSOLE_APP, ProjectKind.WINDOWED_APP,
    #                         ProjectKind.SHARED_LIB, ProjectKind.STATIC_LIB,
    #                         ProjectKind.TEST_SUITE):
    #         target_path = self.GetTargetPath(project)
    #         FileSystem.MakeDirectory(target_path.parent)

    #         self._lastResult = None
    #         link_ok = self.Link(project, object_files, str(target_path))
    #         logger.LogLink(str(target_path), self._lastResult)

    #         # Copier les bibliothèques dynamiques dans le dossier de l'application.
    #         # Appelé SYSTEMATIQUEMENT (pas seulement si link effectué) pour garantir
    #         # que les fichiers runtime sont présents même en build incrémental.
    #         self.CopyRuntimeDependencies(project, target_path)

    #         if link_ok:
    #             self.state.AddProjectOutput(project.name, str(target_path))
    #             self.state.MarkProjectCompiled(project.name, success=True, platform=self.platform,
    #                                           targetArch=self.targetArch.value if self.targetArch else "")
    #             logger.PrintResultBox(True)
    #             return True
    #         else:
    #             self.state.MarkProjectCompiled(project.name, success=False, platform=self.platform,
    #                                       targetArch=self.targetArch.value if self.targetArch else "")
    #             logger.PrintResultBox(False)
    #             return False
    #     else:
    #         self.state.MarkProjectCompiled(project.name, success=True)
    #         logger.PrintResultBox(True)
    #         return True

    def _TransitiveDeps(self, project) -> List[str]:
        """Toutes les dependances de `project`, directes ET indirectes.

        Necessaire pour les usage requirements : si A depend de B qui depend de
        NKNetwork, c'est bien A — l'executable — qui doit passer -lws2_32 au
        linker. Un parcours a un seul niveau raterait ce cas, qui est le plus
        courant des qu'un projet a plus de deux etages de modules.

        Parcours en largeur avec ensemble de visites : un graphe de modules
        contient des losanges (deux chemins vers la meme base) et les visiter
        deux fois n'apporterait rien.
        """
        vus = set()
        ordre: List[str] = []
        file: List[str] = list(getattr(project, "dependsOn", []) or [])
        while file:
            nom = str(file.pop(0))
            if nom in vus:
                continue
            vus.add(nom)
            ordre.append(nom)
            dep = self.workspace.projects.get(nom)
            if dep:
                file.extend(str(d) for d in (getattr(dep, "dependsOn", []) or []))
        return ordre

    def PrepareProjectForCompile(self, project: Project) -> None:
        """Met le builder dans l'etat ou il compile `project` : filtres, toolchain.

        Partage par BuildProject et par `jenga gen --compile-commands`, qui
        capture les commandes de compilation au lieu de les executer : les deux
        doivent voir le MEME projet et le MEME toolchain, sinon la base de
        compilation decrit un build qui n'existe pas.
        """
        # Apply filter(system/config) materialization before any build decision.
        self._ApplyProjectFilters(project)

        # Le toolchain par defaut, capture avant que le premier projet ne le
        # change (un builder construit sans __init__ n'a pas _defaultToolchain).
        if getattr(self, "_defaultToolchain", None) is None:
            self._defaultToolchain = self.toolchain

        # Re-resolve toolchain if filter changed project.toolchain
        if project._explicitToolchain and project.toolchain:
            tc = self._TrouverToolchain(project.toolchain)
            if tc:
                self.toolchain = tc
                # Re-run platform-specific toolchain preparation if available
                if hasattr(self, '_PrepareNDKToolchain'):
                    self._PrepareNDKToolchain()
            else:
                # (2.8.8) Avant : silence total, et le projet heritait du
                # toolchain qu'avait laisse le PROJET PRECEDENT -- son
                # compilateur dependait donc de l'ordre de construction. Il
                # revient maintenant au toolchain par defaut du build, et on
                # le dit, une fois par projet et par nom.
                defaut = self._defaultToolchain
                if defaut is not None and defaut is not self.toolchain:
                    self.toolchain = defaut
                    if hasattr(self, '_PrepareNDKToolchain'):
                        self._PrepareNDKToolchain()
                deja = getattr(self, "_toolchainsIntrouvables", None)
                if deja is None:
                    deja = self._toolchainsIntrouvables = set()
                cle = (project.name, project.toolchain)
                if cle not in deja:
                    deja.add(cle)
                    courant = getattr(self.toolchain, "name", "?")
                    connus = sorted(self.workspace.toolchains.keys()) if self.workspace.toolchains else []
                    Reporter.Warning(
                        f"[{project.name}] usetoolchain(\"{project.toolchain}\") : toolchain inconnu, "
                        f"le projet prend le toolchain par defaut \"{courant}\". Toolchains declares : "
                        f"{', '.join(connus) if connus else '(aucun)'}")

        # (11/12/2026) Les arguments vides ou faits de seuls guillemets ne vont jamais au compilateur.
        self._RetirerArgumentsVides(project)

    # (11/12/2026, kits-correctifs-1) ARGUMENT VIDE. Un apprenant a vu, au lien du projet de tests d'un
    # espace (clang-mingw, Debug) : « clang-18: error: no such file or directory: "" ». Mesure : le clang
    # de llvm-mingw ignore un argument vide (''), mais il prend un argument fait de SEULS guillemets
    # ('""', "''") ou d'espaces pour un NOM DE FICHIER, a la compilation comme au lien. Un tel argument
    # n'a de sens pour aucun compilateur ni editeur de liens : on le retire des listes du projet et du
    # toolchain, et on le DIT (projet, liste, valeur), pour que l'auteur corrige la source.
    # Contre-epreuve : JENGA_MUTATION=arguments-vides laisse ces arguments en place.
    _LISTES_PROJET_ARGUMENTS = ("links", "libDirs", "ldflags", "cflags", "cxxflags", "includeDirs", "frameworks")
    _LISTES_TOOLCHAIN_ARGUMENTS = ("cflags", "cxxflags", "ldflags")

    @staticmethod
    def _EstArgumentVide(valeur) -> bool:
        """Vrai pour '', '  ', '""', "''", '" "' : rien qu'un compilateur puisse lire."""
        return str(valeur).strip().strip("\"'").strip() == ""

    def _RetirerArgumentsVides(self, project: Project) -> None:
        if os.environ.get("JENGA_MUTATION", "") == "arguments-vides":
            return
        cibles = [(f"[{project.name}] {nom}", project, nom) for nom in self._LISTES_PROJET_ARGUMENTS]
        tc = getattr(self, "toolchain", None)
        if tc is not None:
            cibles += [(f"[{project.name}] toolchain \"{getattr(tc, 'name', '?')}\" {nom}", tc, nom)
                       for nom in self._LISTES_TOOLCHAIN_ARGUMENTS]
        for origine, porteur, nom in cibles:
            valeurs = getattr(porteur, nom, None)
            if not isinstance(valeurs, list) or not valeurs:
                continue
            vides = [v for v in valeurs if self._EstArgumentVide(v)]
            if not vides:
                continue
            setattr(porteur, nom, [v for v in valeurs if not self._EstArgumentVide(v)])
            Reporter.Warning(
                f"{origine} : argument vide retire ({', '.join(repr(str(v)) for v in vides)}). "
                f"clang le prendrait pour un fichier (« no such file or directory »). "
                f"Corrigez la ligne qui l'ajoute dans votre .jenga.")

    # (2.8.8) Alias de toolchain : un NOM qui designe « le clang de cet hote »,
    # quel que soit le nom sous lequel Jenga l'a enregistre. Nkentseu ecrit
    # usetoolchain("clang-native") sous ses filtres macOS/Linux ; aucun
    # toolchain ne s'appelle ainsi, et le projet heritait en silence de celui
    # du projet precedent. Un toolchain DECLARE sous ce nom l'emporte toujours
    # sur l'alias. Candidats dans l'ordre, par OS HOTE ; un candidat qui ne
    # vise pas l'OS cible du build est ecarte (build croise : « clang-native »
    # sous un filtre Linux, construit depuis Windows, ne doit pas donner le
    # clang Windows).
    _ALIAS_TOOLCHAIN_HOTE = {
        "clang-native": {
            TargetOS.MACOS: ("host-apple-clang", "host-clang"),
            TargetOS.LINUX: ("host-clang",),
            TargetOS.WINDOWS: ("host-clang", "clang-mingw", "clang-cl"),
        },
    }

    def _ChercherToolchainParNom(self, nom: str) -> Optional[Toolchain]:
        """Toolchain declare dans le workspace, sinon detecte ; None sinon."""
        tc = (self.workspace.toolchains or {}).get(nom) if self.workspace else None
        if tc:
            return tc
        manager = getattr(self, "toolchainManager", None)
        return manager.GetToolchain(nom) if manager is not None else None

    def _TrouverToolchain(self, nom: str) -> Optional[Toolchain]:
        """Le toolchain que designe `nom` : son nom exact d'abord, puis l'alias
        d'hote (_ALIAS_TOOLCHAIN_HOTE). None s'il ne designe rien ici."""
        if not nom:
            return None
        tc = self._ChercherToolchainParNom(nom)
        if tc:
            return tc
        alias = self._ALIAS_TOOLCHAIN_HOTE.get(str(nom).strip().lower())
        if not alias:
            return None
        for candidat in alias.get(Platform.GetHostOS(), ()):
            tc = self._ChercherToolchainParNom(candidat)
            if tc is None:
                continue
            cible = getattr(tc, "targetOs", None)
            if cible is not None and cible != self.targetOs:
                continue
            return tc
        return None

    def BuildProject(self, project: Project) -> bool:
        # Check if project is already compiled for this platform/arch context
        if self.state.IsProjectCompiled(project.name, self.platform, self.targetArch.value if self.targetArch else ""):
            return True

        self.PrepareProjectForCompile(project)

        # Create logger with project info
        kind_str = project.kind.name if hasattr(project.kind, 'name') else str(project.kind)
        workspace_root = self.workspace.location if self.workspace else None
        logger = BuildLogger(project.name, kind_str, workspace_root)
        self._last_logger = logger  # Expose to Build() for global stats accumulation

        # Print beautiful project header
        logger.PrintProjectHeader()

        self._MettreLeCompilateurEnTete()  # (2.8.17) le compilateur de la chaine, avec ses propres DLL

        # (2.8.17) Ce projet refuse-t-il de se construire dans ce contexte ? builderror() sous un
        # filtre, ou un kit dont la bibliotheque C++ n'est pas celle de la chaine choisie. Dit
        # AVANT de compiler, une fois, au lieu de centaines de symboles introuvables au lien.
        refus = self._RefusDeConstruire(project)
        if refus:
            logger.LogRefus("Build Refused", "\n".join(refus))
            self.state.MarkProjectCompiled(project.name, success=False, platform=self.platform,
                                        targetArch=self.targetArch.value if self.targetArch else "")
            logger.PrintResultBox(False)
            return False

        obj_dir = self.GetObjectDir(project)
        FileSystem.MakeDirectory(obj_dir)
        sources = self._CollectSourceFiles(project)
        if not sources:
            Colored.PrintWarning(f"No source files found for project {project.name}")
            self.state.MarkProjectCompiled(project.name, success=True, platform=self.platform,
                                        targetArch=self.targetArch.value if self.targetArch else "")
            return True
        if (project.isTest or project.kind == ProjectKind.TEST_SUITE) \
                and not self._CheckTestSuiteMain(project, sources):
            self.state.MarkProjectCompiled(project.name, success=False, platform=self.platform,
                                        targetArch=self.targetArch.value if self.targetArch else "")
            logger.PrintResultBox(False)
            return False
        # (11/12/2026) Le temoin de chaine : un dossier d'objets fait par une AUTRE chaine est purge (PCH et objets)
        self._VerifierTemoinChaine(project, obj_dir)
        try:
            pch_ok = self.PreparePCH(project, obj_dir)
        except _Cancel.BuildCancelled:
            # (2.10.2) annule en plein en-tete precompile : le .pch (et son .d) a moitie ecrit serait pris pour frais
            self._RetirerSortiesPartielles(getattr(project, "_jengaPchFile", ""))
            raise
        if not pch_ok:
            self.state.MarkProjectCompiled(project.name, success=False, platform=self.platform,
                                        targetArch=self.targetArch.value if self.targetArch else "")
            return False
        pch_source = getattr(project, "_jengaPchSourceResolved", "")
        if pch_source:
            pch_src_norm = str(Path(pch_source).resolve())
            sources = [s for s in sources if str(Path(s).resolve()) != pch_src_norm]

        # ===== Support modules C++20 =====
        module_files = [s for s in sources if self.IsModuleFile(s)]
        regular_files = [s for s in sources if not self.IsModuleFile(s)]

        project._jengaModuleBMIs = {}

        # Set total for logger
        logger.SetTotal(len(module_files) + len(regular_files))

        # Precompile modules
        if module_files:
            Reporter.Info(f"Precompiling {len(module_files)} C++20 module(s)...")
            if not self._PrecompileModules(project, module_files, obj_dir):
                self.state.MarkProjectCompiled(project.name, success=False, platform=self.platform,
                                            targetArch=self.targetArch.value if self.targetArch else "")
                logger.PrintResultBox(False)
                return False

        object_files = []
        success = True

        # Compile modules to object files
        for mod_file in module_files:
            src_path = Path(mod_file)
            obj_name = self.GetObjectName(project, src_path)
            obj_path = obj_dir / obj_name

            # _CompileModuleToObject retourne bool pour l'instant, on garde
            if self._CompileModuleToObject(project, str(src_path), str(obj_path), obj_dir):
                object_files.append(str(obj_path))
                self.state.AddProjectOutput(project.name, str(obj_path))
                logger.LogCompile(str(src_path), None)  # Pas de ProcessResult pour module
            else:
                logger.LogCompile(str(src_path), None)
                success = False
                break

        if not success:
            self.state.MarkProjectCompiled(project.name, success=False, platform=self.platform,
                                        targetArch=self.targetArch.value if self.targetArch else "")
            logger.PrintResultBox(False)
            return False

        # Compile regular sources (with parallel compilation support)
        num_jobs = self._GetEffectiveJobs()

        if num_jobs == 1:
            # Sequential compilation
            for src in regular_files:
                _Cancel.Check()  # (2.10.2) entre deux unites de compilation
                src_path = Path(src)
                obj_name = self.GetObjectName(project, src_path)
                obj_path = obj_dir / obj_name

                if not self._NeedsCompileSource(project, str(src_path), str(obj_path)):
                    object_files.append(str(obj_path))
                    self.state.AddProjectOutput(project.name, str(obj_path))
                    logger.LogCached(str(src_path))
                    continue

                # (2.8.19) Une exception (compilateur introuvable, delai depasse) est un ECHEC DIT de ce
                # fichier, pas une trace Python qui coupe la construction.
                try:
                    result = self._CompileGuarded(project, str(src_path), str(obj_path))
                except Exception as exc:
                    result = self._EchecDepuisException(exc)
                if result.returnCode == 0:
                    # (02/12/2026, tout ou rien) la signature est ecrite par _CompileGuarded (_PublierObjet), AVANT que
                    # l'objet soit montre ; ici, apres coup, un arret entre les deux laissait un objet sans signature :
                    # signature = self._ComputeCompileSignature(project, str(src_path), str(obj_path))
                    # self._WriteCompileSignature(str(obj_path), signature)
                    object_files.append(str(obj_path))
                    self.state.AddProjectOutput(project.name, str(obj_path))
                    logger.LogCompile(str(src_path), result)
                else:
                    logger.LogCompile(str(src_path), result)
                    success = False
                    break
        else:
            # Parallel compilation using ThreadPoolExecutor
            with concurrent.futures.ThreadPoolExecutor(max_workers=num_jobs) as executor:
                future_to_paths: Dict[concurrent.futures.Future, tuple] = {}
                cached_files = []

                for src in regular_files:
                    _Cancel.Check()  # (2.10.2) entre deux unites de compilation
                    src_path = Path(src)
                    obj_name = self.GetObjectName(project, src_path)
                    obj_path = obj_dir / obj_name

                    if not self._NeedsCompileSource(project, str(src_path), str(obj_path)):
                        cached_files.append((str(src_path), str(obj_path)))
                        continue

                    future = executor.submit(self._CompileGuarded, project, str(src_path), str(obj_path))
                    future_to_paths[future] = (str(src_path), str(obj_path))

                # Log cached files immediately
                for src_path, obj_path in cached_files:
                    object_files.append(obj_path)
                    self.state.AddProjectOutput(project.name, obj_path)
                    logger.LogCached(src_path)

                # Wait for parallel compilations in completion order (as_completed = real-time errors)
                for future in concurrent.futures.as_completed(future_to_paths):
                    src_path, obj_path = future_to_paths[future]
                    try:
                        result = future.result()
                        if result.returnCode == 0:
                            # (02/12/2026, tout ou rien) ecrite par _CompileGuarded (_PublierObjet), avant l'objet :
                            # signature = self._ComputeCompileSignature(project, src_path, obj_path)
                            # self._WriteCompileSignature(obj_path, signature)
                            object_files.append(obj_path)
                            self.state.AddProjectOutput(project.name, obj_path)
                            logger.LogCompile(src_path, result)
                        else:
                            logger.LogCompile(src_path, result)
                            success = False
                    except Exception as exc:
                        # (2.8.19) Avant : `logger.LogCompile(src_path, None)` -- qui affichait
                        # « Compiled module » en VERT pour un fichier jamais compile -- puis
                        # `Reporter.Error(f"Compilation exception for {src_path}: {exc}")`.
                        # Le fichier est maintenant compte comme un echec, l'exception est son message.
                        logger.LogCompile(src_path, self._EchecDepuisException(exc))
                        success = False

        _Cancel.Check()  # (2.10.2) annulee pendant la derniere unite : on ne lie pas

        if not success:
            self.state.MarkProjectCompiled(project.name, success=False, platform=self.platform,
                                        targetArch=self.targetArch.value if self.targetArch else "")
            logger.PrintResultBox(False)
            return False

        # Helpful visibility for incremental builds: all regular sources were cache hits
        if regular_files and logger.cached == len(regular_files):
            logger.LogUpToDate()

        # Auto-wire local library dependencies for link phase
        dep_link_map: Dict[str, str] = {}
        for dep_name in project.dependsOn:
            dep_proj = self.workspace.projects.get(dep_name)
            if not dep_proj:
                continue
            if dep_proj.kind not in (ProjectKind.STATIC_LIB, ProjectKind.SHARED_LIB):
                continue
            dep_dir = str(self.GetTargetDir(dep_proj))
            dep_out = str(self.GetTargetPath(dep_proj))
            if dep_dir not in project.libDirs:
                project.libDirs.append(dep_dir)
            dep_link_map[dep_name] = dep_out

        if dep_link_map:
            new_links: List[str] = []
            seen: set[str] = set()

            for link in project.links:
                # Skip WINDOWED_APP/CONSOLE_APP deps — they produce executables, not linkable libraries
                dep_for_link = self.workspace.projects.get(link)
                if dep_for_link and dep_for_link.kind in (ProjectKind.CONSOLE_APP, ProjectKind.WINDOWED_APP):
                    continue
                resolved = dep_link_map.get(link, link)
                if resolved not in seen:
                    new_links.append(resolved)
                    seen.add(resolved)

            missing_dep_outputs: List[str] = []
            for dep_out in dep_link_map.values():
                if dep_out not in seen:
                    missing_dep_outputs.append(dep_out)
                    seen.add(dep_out)

            # Preserve explicit project link order first (important for GNU-like
            # one-pass linkers). Only append missing dependency outputs.
            project.links = new_links + missing_dep_outputs

        # ── USAGE REQUIREMENTS : bibliotheques SYSTEME des dependances ────────
        # Une bibliotheque statique qui declare links(["ws2_32"]) enregistre un
        # besoin qu'elle ne peut PAS satisfaire elle-meme : une archive .a/.lib
        # ne lie rien, elle se contente d'empiler des objets. C'est l'executable
        # final qui doit passer -lws2_32 au linker.
        #
        # Sans cette propagation, le module compilait, l'archive se creait, et
        # l'echec ne surgissait qu'au tout premier executable a en dependre —
        # avec un message (« undefined reference to __imp_ntohs ») qui ne
        # designe ni le module fautif ni la bibliotheque manquante.
        #
        # On ne propage QUE les noms de bibliotheques systeme : les entrees qui
        # designent un projet du workspace sont deja gerees par dependsOn, et
        # les remonter creerait des doublons voire des cycles.
        if project.kind in (ProjectKind.CONSOLE_APP, ProjectKind.WINDOWED_APP,
                            ProjectKind.SHARED_LIB, ProjectKind.TEST_SUITE):
            herites: List[str] = []
            vus = set(str(x) for x in project.links)
            for dep_name in self._TransitiveDeps(project):
                dep_proj = self.workspace.projects.get(dep_name)
                if not dep_proj or dep_proj.kind != ProjectKind.STATIC_LIB:
                    continue
                # Etat RESOLU (filtres appliques) : `links(["ws2_32"])` est declare
                # DANS un filtre `system:Windows`, donc absent de l'etat de base.
                # Lire la base raterait precisement ce qu'on cherche. Les chemins
                # absolus introduits par la resolution sont ecartes plus bas.
                dep_links = list(dep_proj.links)
                for lib in dep_links:
                    nom = str(lib)
                    if nom in vus:
                        continue
                    if self.workspace.projects.get(nom):
                        continue  # projet du workspace : dependsOn s'en charge
                    if Path(nom).is_absolute() or "/" in nom or "\\" in nom:
                        continue  # chemin explicite : deja resolu
                    herites.append(nom)
                    vus.add(nom)
                for d in list(dep_proj.libDirs):
                    if d not in project.libDirs:
                        project.libDirs.append(d)
            if herites:
                # EN DERNIER : les linkers GNU resolvent en une passe, les
                # bibliotheques systeme doivent suivre ce qui les utilise.
                project.links = list(project.links) + herites

        if project.kind in (ProjectKind.CONSOLE_APP, ProjectKind.WINDOWED_APP,
                            ProjectKind.SHARED_LIB, ProjectKind.STATIC_LIB,
                            ProjectKind.TEST_SUITE):
            target_path = self.GetTargetPath(project)
            FileSystem.MakeDirectory(target_path.parent)

            # ── Sortie DEJA A JOUR : ne pas relier pour rien ─────────────────
            #
            # La compilation etait bien sautee quand rien n'avait change, mais
            # l'edition de liens, elle, etait TOUJOURS refaite. Mesure sur un
            # build a vide de 22 projets : 27 s et 77 sous-processus, dont 21
            # appels a `ar` qui re-archivaient des bibliotheques identiques.
            # Le journal l'avouait — « All files up to date » suivi de
            # « Linking... ».
            #
            # On compare donc la date de la cible a celle de ses entrees :
            # objets, et sorties des dependances (une bibliotheque rebattie doit
            # faire relier ce qui en depend).
            #
            # (2.10.0) ... sauf s'il reste des OBJETS ORPHELINS : une source retiree ou renommee laisse son
            # objet dans le dossier, et la cible (plus recente que les objets restants) passait pour a jour
            # alors qu'elle contient encore le code retire. Il faut alors relier (sans rien recompiler).
            orphelins = self._ObjetsOrphelins(project, obj_dir, object_files)
            if not orphelins and self._CibleDejaAJour(target_path, object_files, dep_link_map.values()):
                # Pas de message supplementaire : « All files up to date » est
                # deja affiche plus haut. Le gain est invisible, sauf en temps.
                self.state.MarkProjectCompiled(project.name, success=True, platform=self.platform,
                                               targetArch=self.targetArch.value if self.targetArch else "")
                logger.PrintResultBox(True)
                return True

            # ── Binaire VERROUILLE par une execution encore vivante ──────────
            #
            # Sous Windows, un fichier ouvert par un processus ne peut etre ni
            # remplace ni supprime. Si l'application lancee precedemment tourne
            # toujours — fenetre fermee mais processus survivant, cas frequent
            # d'une application console restee en attente de saisie —
            # l'editeur de liens echoue avec un message OBSCUR (« cannot open
            # output file », « Permission denied ») qui ne dit ni pourquoi ni
            # quoi faire.
            #
            # Retour d'un utilisateur : « lorsqu'une instance de jeu est fermee,
            # elle ne disparait pas completement et le projet ne se build plus ».
            # Il avait raison sur les faits, sans pouvoir relier les deux.
            #
            # On teste donc l'ecriture AVANT de lier, et on nomme le vrai
            # probleme.
            if not self._VerifierCibleEcrivable(target_path):
                return False

            # (2.10.0) Une ARCHIVE statique se refait de zero : `ar rcs` sur une archive existante remplace
            # et ajoute des membres, mais n'en retire aucun ; l'objet d'une source retiree ou renommee y
            # restait (code mort, ou symbole en double avec son remplacant).
            if project.kind == ProjectKind.STATIC_LIB and target_path.exists():
                try:
                    target_path.unlink()
                except OSError:
                    pass

            # Link - capture ProcessResult pour afficher les erreurs
            try:
                link_ok = self.Link(project, object_files, str(target_path))
            except _Cancel.BuildCancelled:
                # (2.10.2) annule en plein lien : la cible a moitie ecrite serait prise pour a jour a la construction suivante
                self._RetirerSortiesPartielles(str(target_path))
                raise
            if link_ok and orphelins:
                self._RetirerObjetsOrphelins(project, orphelins)
            logger.LogLink(str(target_path), self._lastResult)  # Affiche les erreurs de linking si le linking échoue
            if not link_ok:
                self._ExpliquerEchecDeLien(self._lastResult)  # (2.8.17) deux bibliotheques C++ melangees ?

            self.CopyRuntimeDependencies(project, target_path)

            if link_ok:
                self.state.AddProjectOutput(project.name, str(target_path))
                self.state.MarkProjectCompiled(project.name, success=True, platform=self.platform,
                                            targetArch=self.targetArch.value if self.targetArch else "")
                logger.PrintResultBox(True)
                return True
            else:
                self.state.MarkProjectCompiled(project.name, success=False, platform=self.platform,
                                            targetArch=self.targetArch.value if self.targetArch else "")
                logger.PrintResultBox(False)
                return False
        else:
            self.state.MarkProjectCompiled(project.name, success=True)
            logger.PrintResultBox(True)
            return True

    # ------------------------------------------------------------------
    # (2.10.0) Objets orphelins : le menage apres une construction reussie
    # ------------------------------------------------------------------
    #
    # Une source retiree ou renommee laissait son objet (et ses fichiers .d et .jenga_sig) dans le dossier
    # des objets, pour toujours : de la place perdue a chaque renommage, et une cible qui passait pour a jour.
    # Un fichier n'est ORPHELIN que s'il remplit TOUT :
    #   - il est au premier niveau du dossier des objets DE CE PROJET, avec l'extension objet du builder ;
    #   - Jenga l'a compile (son .jenga_sig existe) : un fichier pose par l'utilisateur n'est jamais touche ;
    #   - il n'est pas dans la liste des objets de cette construction ;
    #   - son nom ne commence pas par « __jenga » (objets internes, PCH de MSVC) ;
    #   - et le dossier n'est pas PARTAGE : un objdir() propre au projet doit nommer le projet
    #     (%{prj.name}...), et aucun autre projet du workspace ne doit tomber sur le meme dossier. Au moindre
    #     doute, rien n'est retire.

    def _DossierObjetsPartage(self, project: Project, obj_dir: Path) -> bool:
        brut = str(project.objDir or "")
        if brut and not any(m in brut for m in ("%{prj.name}", "%{project.name}", "%{prj.Name}", project.name)):
            return True
        try:
            cle = os.path.normcase(str(Path(obj_dir).resolve()))
            for autre in self.workspace.projects.values():
                if autre is project or autre.name == project.name:
                    continue
                if os.path.normcase(str(self.GetObjectDir(autre))) == cle:
                    return True
            return False
        except Exception:
            return True
        finally:
            try:
                self.GetObjectDir(project)  # rend au developpeur de variables le projet en cours
            except Exception:
                pass

    def _ObjetsOrphelins(self, project: Project, obj_dir: Path, object_files: List[str]) -> List[Path]:
        try:
            dossier = Path(obj_dir)
            if not dossier.is_dir():
                return []
            ext = (self.GetObjectExtension() or "").lower()
            if not ext:
                return []
            gardes = {os.path.normcase(str(Path(o).resolve())) for o in object_files}
            candidats = []
            for f in dossier.iterdir():
                if not f.is_file() or f.suffix.lower() != ext or f.name.startswith("__jenga"):
                    continue
                if os.path.normcase(str(f.resolve())) in gardes:
                    continue
                if not self._GetCompileSignaturePath(str(f)).is_file():
                    continue
                candidats.append(f)
            if candidats and self._DossierObjetsPartage(project, dossier):
                return []
            return candidats
        except OSError:
            return []

    def _RetirerObjetsOrphelins(self, project: Project, orphelins: List[Path]) -> int:
        retires = 0
        for f in orphelins:
            for g in (f, Path(str(f) + ".d"), self._GetCompileSignaturePath(str(f))):
                try:
                    g.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    continue
            retires += 1
        if retires:
            Colored.PrintInfo(f"{project.name} : {retires} objet(s) orphelin(s) retire(s) "
                              f"(source(s) retiree(s) ou renommee(s)) : " + ", ".join(sorted(p.name for p in orphelins)[:5])
                              + (" ..." if retires > 5 else ""))
        return retires

    @staticmethod
    def GetSourceFileExtensions(language: Api.Language) -> List[str]:
        extensions = {
            Api.Language.C:        ['.c'],
            # Keep `.mm` for Apple entry points/backends that are selected via filters
            # while the project language remains C++.
            Api.Language.CPP:      ['.cpp', '.cc', '.cxx', '.c++', '.cppm', '.ixx', '.mpp', '.c++m', '.mm'],
            Api.Language.OBJC:     ['.m'],
            Api.Language.OBJCPP:   ['.mm'],
            Api.Language.ASM:      ['.s', '.asm', '.S'],
            Api.Language.RUST:     ['.rs'],
            Api.Language.ZIG:      ['.zig'],
        }
        return extensions.get(language, ['.c', '.cpp', '.cc', '.cxx', '.m', '.mm'])

    @staticmethod
    def IsModuleFile(filepath: str) -> bool:
        ext = Path(filepath).suffix.lower()
        return ext in ('.cppm', '.ixx', '.mpp', '.c++m')

    @staticmethod
    def GetHeaderFileExtensions() -> List[str]:
        return ['.h', '.hpp', '.hxx', '.h++', '.inl', '.inc', '.tpp', '.ipp']

    @staticmethod
    def GetObjectExtensionForPlatform(platform: str) -> str:
        if platform.lower() in ('windows', 'win32', 'win64', 'msvc'):
            return '.obj'
        else:
            return '.o'

    @staticmethod
    def GetOutputExtensionsForProject(project: Project) -> List[str]:
        exts = []
        if project.kind in (ProjectKind.CONSOLE_APP, ProjectKind.WINDOWED_APP, ProjectKind.TEST_SUITE):
            exts.append('.exe')
            exts.append('')
        elif project.kind == ProjectKind.SHARED_LIB:
            exts.extend(['.dll', '.so', '.dylib'])
            exts.append('.lib')
        elif project.kind == ProjectKind.STATIC_LIB:
            exts.extend(['.lib', '.a'])
        return exts

    def _CollectSourceFiles(self, project: Project) -> List[str]:
        files = []
        workspace_base = Path(self.workspace.location).resolve() if self.workspace and self.workspace.location else Path.cwd()
        if project.location:
            base_dir_str = project.location
            if self._expander:
                self._expander.SetProject(project)
                base_dir_str = self._expander.Expand(base_dir_str, recursive=True)
            base_dir_path = Path(base_dir_str)
            if not base_dir_path.is_absolute():
                base_dir_path = workspace_base / base_dir_path
            base_dir = base_dir_path.resolve()
        else:
            base_dir = workspace_base
        src_exts = self.GetSourceFileExtensions(project.language)
        for pattern in project.files:
            expanded_pattern = pattern
            if self._expander:
                self._expander.SetProject(project)
                expanded_pattern = self._expander.Expand(pattern, recursive=True)
            p = Path(expanded_pattern)
            if p.is_absolute():
                if any(ch in expanded_pattern for ch in ("*", "?", "[")):
                    matched = [m for m in glob.glob(expanded_pattern, recursive=True) if Path(m).is_file()]
                elif p.exists():
                    matched = [str(p)]
                else:
                    matched = []
            else:
                matched = FileSystem.ListFiles(base_dir, pattern=expanded_pattern, recursive=True, fullPath=True)
            for f in matched:
                # Exclure silencieusement les fichiers platform-spécifiques
                # (.ts, .ets, .swift, .java, .kt...) — ils sont gérés par
                # GetPlatformSpecificFiles() dans les builders platform.
                # Même logique que .mm pour Cocoa : déclaré dans files(),
                # ignoré par le compilateur natif si le builder ne le supporte pas.
                if Path(f).suffix.lower() in PLATFORM_SPECIFIC_EXTENSIONS:
                    continue
                if any(f.lower().endswith(ext) for ext in src_exts):
                    files.append(f)
        exclude = set()
        for pattern in project.excludeFiles:
            expanded_pattern = pattern
            if self._expander:
                self._expander.SetProject(project)
                expanded_pattern = self._expander.Expand(pattern, recursive=True)
            p = Path(expanded_pattern)
            if p.is_absolute():
                if any(ch in expanded_pattern for ch in ("*", "?", "[")):
                    matched = [m for m in glob.glob(expanded_pattern, recursive=True) if Path(m).is_file()]
                elif p.exists():
                    matched = [str(p)]
                else:
                    matched = []
            else:
                matched = FileSystem.ListFiles(base_dir, pattern=expanded_pattern, recursive=True, fullPath=True)
            exclude.update(matched)
        files = [f for f in files if f not in exclude]
        # (11/12/2026, kits-correctifs-1) UN SOURCE, UNE COMPILATION. Deux motifs qui se recouvrent
        # (« src/**.cpp » et « src/NKSL/**.cpp » dans NKSL.jenga) listaient le meme fichier deux fois : deux
        # travaux paralleles compilaient le MEME objet, dans le MEME provisoire <objet>.jenga_tmp (tout ou rien,
        # 02/12). Le premier publie (renomme) le provisoire, le second ne le trouve plus : « [WinError 2] The
        # system cannot find the file specified: ...obj.jenga_tmp -> ...obj », sur une construction NEUVE
        # seulement (un objet frais n'est pas recompile). Mesure : 7 sources de NKSL en echec, deux fois de
        # suite, dans un arbre neuf. Le doublon s'ecarte ici par chemin normalise (casse et separateurs).
        # Contre-epreuve : JENGA_MUTATION=sources-en-double garde les doublons.
        if os.environ.get("JENGA_MUTATION", "") != "sources-en-double":
            vus = set()
            uniques = []
            for f in files:
                cle = os.path.normcase(os.path.normpath(os.path.abspath(f)))
                if cle in vus:
                    continue
                vus.add(cle)
                uniques.append(f)
            files = uniques
        files.sort()
        return files

    def _IsUnitTestProject(self, projectName: str, project: Optional[Project]) -> bool:
        if project is None:
            return False
        if projectName == "__Unitest__" or project.name == "__Unitest__":
            return True
        return bool(project.isTest or project.kind == ProjectKind.TEST_SUITE)

    def _ApplyUnitTestCompilationPolicy(self,
                                        order: List[str],
                                        targetProject: Optional[str]) -> Optional[List[str]]:
        """Applique `disableunittestcompilation` a l'ordre de construction.

        Trois portes de sortie, dans cet ordre :
          1. la politique n'est pas posee                  -> ordre inchange ;
          2. `forceUnitTests` (--force / --force-tests)    -> ordre inchange,
             dit une fois ;
          3. la liste blanche `unitTestCompilationAllow`   -> les suites
             nommees ne sont pas bloquees ; les autres le restent.
        `__Unitest__` (la bibliotheque du cadre de test) suit les suites : elle
        n'est bloquee que si aucune suite non bloquee de l'ordre n'en depend.
        Sans liste blanche ni --force, le resultat est celui d'avant 2.5.0.
        """
        if not bool(getattr(self.workspace, "disableUnitTestCompilation", False)):
            return order
        if bool(getattr(self, "forceUnitTests", False)):
            Reporter.Info(
                "Workspace policy disableunittestcompilation lifted for this "
                "invocation (--force)."
            )
            return order

        allowed = set(getattr(self.workspace, "unitTestCompilationAllow", []) or [])
        blocked = []
        for proj_name in order:
            if proj_name == "__Unitest__":
                continue  # decide ci-dessous, d'apres les suites qui restent
            proj = self.workspace.projects.get(proj_name)
            if self._IsUnitTestProject(proj_name, proj) and proj_name not in allowed:
                blocked.append(proj_name)

        if "__Unitest__" in order:
            needed = any(
                "__Unitest__" in (getattr(self.workspace.projects.get(name), "dependsOn", []) or [])
                for name in order
                if name != "__Unitest__" and name not in blocked
            )
            if not needed:
                blocked.append("__Unitest__")

        if not blocked:
            return order

        blocked_set = set(blocked)
        if targetProject and targetProject in blocked_set:
            Reporter.Error(
                f"Unit-test compilation is disabled by workspace policy. "
                f"Blocked target: '{targetProject}'. "
                f"Allow it with dutc(True, allow=['{targetProject}']) in the workspace, "
                f"or lift the policy for this invocation with --force "
                f"(jenga test/run) / --force-tests (jenga build)."
            )
            return None

        for proj_name in order:
            if proj_name in blocked_set:
                continue
            proj = self.workspace.projects.get(proj_name)
            if not proj:
                continue
            blocked_deps = [dep for dep in proj.dependsOn if dep in blocked_set]
            if blocked_deps:
                Reporter.Error(
                    f"Project '{proj_name}' depends on blocked unit-test project(s): "
                    f"{', '.join(blocked_deps)}."
                )
                return None

        Reporter.Info(
            "Skipping unit-test compilation due to workspace policy: "
            + ", ".join(blocked)
        )
        return [proj_name for proj_name in order if proj_name not in blocked_set]

    def Build(self, targetProject: Optional[str] = None) -> int:
        """Construit les cibles, dans l'ordre topologique des dependances.

        ⚠️ CONTRAT POUR TOUTE SOUS-CLASSE QUI REDEFINIT `Build()`.
        Deux le font aujourd'hui — `AndroidBuilder` et `HarmonyOsBuilder` — et
        il y en aura une troisieme. Elles delegent la phase de COMPILATION a
        `super().Build()`, donc `self.keepGoing` y est honore ; mais leurs
        boucles d'empaquetage (APK / HAP) leur sont propres et **ne le sont
        pas** : une application dont l'empaquetage echoue y interrompt encore
        les suivantes. Ce n'est pas verifie sur emulateur, c'est une lecture du
        code — a mesurer avant de l'annoncer corrige.

        Qui ajoute un `Build()` doit donc soit deleguer a `super()`, soit
        reproduire les trois etats du compte-rendu (reussie / echouee /
        SAUTEE-car-une-dependance-a-echoue). Un mode qui ne compte pas est un
        mode qui rend compte de plus qu'il n'a fait.
        """
        from ..Utils.Reporter import BuildCoordinator

        # Materialize all context-dependent filters before dependency resolution.
        for proj in self.workspace.projects.values():
            self._ApplyProjectFilters(proj)

        # Resolve build order
        try:
            order = DependencyResolver.ResolveBuildOrder(
                self.workspace, targetProject, includeTests=self.buildTests)
        except ValueError as e:
            # Target introuvable : message actionnable listant les projets connus.
            available = sorted(self.workspace.projects.keys())
            Reporter.Error(str(e))
            if available:
                Reporter.Info("Available projects: " + ", ".join(available))
            else:
                Reporter.Info("This workspace declares no project.")
            return 1
        except RuntimeError as e:
            Reporter.Error(f"Dependency resolution failed: {e}")
            return 1
        order = self._ApplyUnitTestCompilationPolicy(order, targetProject)
        if order is None:
            return 1
        if not order:
            Reporter.Info("No projects to build after applying workspace policy.")
            return 0

        # Prepare build order information for header
        build_order_info = []
        for proj_name in order:
            proj = self.workspace.projects.get(proj_name)
            if not proj:
                continue
            kind_str = proj.kind.name if hasattr(proj.kind, 'name') else str(proj.kind)
            deps = [d for d in proj.dependsOn if d in self.workspace.projects]
            build_order_info.append((proj_name, kind_str, deps))

        # Create build coordinator and print header
        toolchain_name = self.toolchain.name if self.toolchain else ""
        cache_status = getattr(self.workspace, '_cache_status', None)
        coordinator = BuildCoordinator(
            workspace_name=self.workspace.name,
            config=self.config,
            target_os=self.targetOs.value,
            target_arch=self.targetArch.value,
            toolchain=toolchain_name
        )
        coordinator.PrintHeader(build_order_info, cache_status)

        # Build each project
        success_count = 0
        fail_count = 0
        # ── Cibles INATTEIGNABLES parce qu'une dependance a echoue ────────────
        #
        # `order` est un tri topologique : une cible n'y apparait qu'apres
        # toutes ses dependances. Il SUFFIT donc de regarder les dependances
        # DIRECTES pour savoir si une cible est bloquee — si une dependance
        # indirecte avait echoue, l'intermediaire serait deja dans `hors_jeu`.
        # C'est ce qui evite de recalculer une fermeture transitive a chaque
        # echec.
        hors_jeu: Dict[str, str] = {}   # cible -> nom de la cible fautive
        dans_le_lot = set(order)

        for proj_name in order:
            _Cancel.Check()  # (2.10.2) entre deux projets
            proj = self.workspace.projects.get(proj_name)
            if not proj:
                continue

            # Bloquee par une dependance cassee : on ne la TENTE pas. La tenter
            # produirait une erreur DERIVEE ("no such file or directory" sur une
            # archive absente) qui masque la vraie panne — mesure du banc :
            # sous l'ancien mode `--verbose`, une application dependant d'une
            # bibliotheque cassee comptait pour un second echec.
            if self.keepGoing:
                cassees = [d for d in proj.dependsOn
                           if d in dans_le_lot and d in hors_jeu]
                if cassees:
                    coupable = hors_jeu.get(cassees[0], cassees[0])
                    hors_jeu[proj_name] = coupable
                    coordinator.MarkProjectSkipped(proj_name, coupable)
                    continue

            run_cwd = proj.location or self.workspace.location

            # Le code de retour d'une commande prebuild/postbuild DECIDE.
            # Avant 2.8.2 il etait jete : un prebuild qui echouait laissait le
            # projet se construire, un postbuild qui echouait laissait le build
            # vert. Une garde ecrite en prebuild ne pouvait donc rien garder.
            def _run_hooks(cmds, phase):
                for cmd in cmds:
                    expanded_cmd = cmd
                    if self._expander:
                        self._expander.SetProject(proj)
                        expanded_cmd = self._expander.Expand(cmd, recursive=True)
                    rc = Process.Run(expanded_cmd, shell=True, cwd=run_cwd)
                    if rc != 0:
                        Reporter.Error(f"{proj_name}: {phase} command failed (exit {rc}): {expanded_cmd}")
                        return False
                return True

            ok = _run_hooks(proj.preBuildCommands, "prebuild")
            if ok:
                ok = self.BuildProject(proj)
            coordinator.MarkProjectBuilt(ok, proj_name)
            # Accumulate per-project error/warning counts for global footer summary
            last_logger = getattr(self, '_last_logger', None)
            if last_logger:
                coordinator.AccumulateStats(last_logger.errors_count, last_logger.warnings_count)
            if ok:
                ok = _run_hooks(proj.postBuildCommands, "postbuild")
            if ok:
                success_count += 1
            else:
                fail_count += 1
                hors_jeu[proj_name] = proj_name   # fautive d'elle-meme
                if not self.keepGoing:
                    break

        # Print footer
        coordinator.PrintFooter()

        if fail_count == 0:
            return 0
        else:
            return 1

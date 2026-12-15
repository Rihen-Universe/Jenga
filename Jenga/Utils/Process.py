#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Process – Execute external commands and capture output.
All public methods are PascalCase; private helpers are module‑level functions.
"""

import subprocess
import shlex
import os
import signal
import sys
import shutil
import tempfile
from .FastWhich import Which as _FastWhich
from typing import List, Optional, Union, Dict, Any, Tuple
from pathlib import Path
from threading import Timer

# (2.10.2) L'annulation cooperative d'une construction : chaque enfant est ENREGISTRE (jamais un autre processus).
from ..Core import Cancel as _Cancel

# ---------------------------------------------------------------------------
# Private helpers (module level) – _PascalCase
# ---------------------------------------------------------------------------

def _FormatCommand(args: Union[str, List[str]]) -> str:
    """Convert command to a single string for logging."""
    if isinstance(args, str):
        return args
    return " ".join(shlex.quote(str(a)) for a in args)

# (15/12/2026) LA LIGNE DE COMMANDE TROP LONGUE. Windows n'en accepte que 32 767 caracteres (CreateProcess), et 8 191 par
# `cmd /c`. Une bibliotheque de quelques centaines de fichiers, dans un dossier au chemin long, les depasse : `ar.exe rcs`
# echouait alors avec « Command not found », un message faux (l'erreur 206 de Windows arrive en FileNotFoundError).
# ar, llvm-ar, gcc, clang, lld, lib, link, cl et zig lisent tous des arguments dans un fichier, donne par « @fichier ».
_LIMITE_EXE = 32000
_LIMITE_CMD = 8000
_OBJETS = (".o", ".obj", ".a", ".lib")


def _EstObjet(arg: str) -> bool:
    return arg.lower().endswith(_OBJETS) and not arg.startswith(("-", "/", "@"))


def _EncodageReponse(outil: str) -> str:
    """L'encodage que l'outil attend dans son fichier de reponse (un chemin peut porter des accents)."""
    nom = os.path.basename(outil).lower()
    if any(m in nom for m in ("clang", "llvm", "lld", "zig", "emcc", "em++", "emar")):
        return "utf-8"
    if os.path.splitext(nom)[0] in ("cl", "lib", "link"):
        return "utf-16"
    return "mbcs"  # GNU (ar, gcc, g++, ld) : la page de code du systeme


def _RaccourcirParFichierReponse(args: List[str]) -> Tuple[List[str], List[str]]:
    """Windows : si la commande est trop longue, chaque suite de fichiers objets ou d'archives passe par un fichier de
    reponse, A SA PLACE (l'ordre des bibliotheques compte au lien). Rend (arguments, fichiers a effacer ensuite) ; une
    commande assez courte ressort telle quelle, sans fichier."""
    textes = [str(a) for a in args]
    if not textes:
        return args, []
    par_cmd = textes[0].lower().endswith((".cmd", ".bat"))
    if len(subprocess.list2cmdline(textes)) < (_LIMITE_CMD if par_cmd else _LIMITE_EXE):
        return args, []
    sortie: List[str] = []
    fichiers: List[str] = []
    encodage = _EncodageReponse(textes[0])
    i = 0
    while i < len(textes):
        j = i
        while i > 0 and j < len(textes) and _EstObjet(textes[j]):
            j += 1
        if j - i < 2:
            sortie.append(textes[i])
            i += 1
            continue
        # Barres obliques et guillemets : lus pareil par tous ces outils (une barre inverse est un echappement pour GNU).
        lignes = "".join('"%s"\n' % a.replace("\\", "/") for a in textes[i:j])
        try:
            octets = lignes.encode(encodage)
        except UnicodeEncodeError:
            octets = lignes.encode("utf-8")
        fd, chemin = tempfile.mkstemp(prefix="jenga_", suffix=".rsp")
        with os.fdopen(fd, "wb") as f:
            f.write(octets)
        fichiers.append(chemin)
        sortie.append("@" + chemin.replace("\\", "/"))
        i = j
    return sortie, fichiers


def _KillProcess(proc: subprocess.Popen) -> None:
    """Kill process and its children."""
    if sys.platform == "win32":
        proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except AttributeError:
            proc.kill()

# ---------------------------------------------------------------------------
# ProcessResult – Dataclass (camelCase fields)
# ---------------------------------------------------------------------------

class ProcessResult:
    """Result of a command execution."""
    def __init__(self, returnCode: int, stdout: str, stderr: str, command: str):
        self.returnCode = returnCode
        self.stdout = stdout
        self.stderr = stderr
        self.command = command

    @property
    def succeeded(self) -> bool:
        return self.returnCode == 0

    @property
    def failed(self) -> bool:
        return self.returnCode != 0

    def __repr__(self) -> str:
        return f"<ProcessResult cmd='{self.command}' return={self.returnCode}>"

# ---------------------------------------------------------------------------
# Process class – all methods static
# ---------------------------------------------------------------------------

class Process:

    @staticmethod
    def ExecuteCommand(
        args: Union[str, List[str]],
        cwd: Optional[Union[str, Path]] = None,
        env: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
        captureOutput: bool = True,
        shell: bool = False,
        check: bool = False,
        input: Optional[str] = None,
        silent: bool = False,
    ) -> ProcessResult:
        """
        Execute a command and return result.
        - captureOutput: if True, capture stdout/stderr; else inherit from parent.
        - shell: use system shell (not recommended for security).
        - check: raise exception if return code != 0.
        - input: string to pass to stdin.
        - silent: if captureOutput=False, suppress output to parent streams.
        """
        # (15/12/2026) Trop longue pour Windows : les fichiers objets passent par un fichier de reponse.
        if sys.platform == "win32" and not shell and isinstance(args, list):
            courts, fichiers = _RaccourcirParFichierReponse(args)
            if fichiers:
                try:
                    return Process.ExecuteCommand(courts, cwd=cwd, env=env, timeout=timeout, captureOutput=captureOutput,
                                                  check=check, input=input, silent=silent)
                finally:
                    for chemin in fichiers:
                        try:
                            os.remove(chemin)
                        except OSError:
                            pass

        cmd_str = _FormatCommand(args)
        _Cancel.Check()  # (2.10.2) construction annulee : on ne lance plus rien

        # Windows : un .cmd/.bat n'est PAS un exécutable natif — CreateProcess ne sait
        # pas le lancer directement (subprocess sans shell échoue). On le route via
        # `cmd /c`. Utilisé notamment par les shims zig (zig-cc.cmd -> `zig cc %*`).
        if (sys.platform == "win32" and not shell and isinstance(args, list) and args
                and str(args[0]).lower().endswith((".cmd", ".bat"))):
            args = ["cmd", "/c"] + [str(a) for a in args]

        env_dict = os.environ.copy()
        if env:
            env_dict.update(env)

        cwd_path = str(Path(cwd).resolve()) if cwd else None

        stdout_dest = subprocess.PIPE if captureOutput else (subprocess.DEVNULL if silent else None)
        stderr_dest = subprocess.PIPE if captureOutput else (subprocess.DEVNULL if silent else None)
        stdin_dest = subprocess.PIPE if input is not None else None

        preexec_fn = None
        if sys.platform != "win32" and not shell:
            preexec_fn = os.setsid

        # Cache la fenetre console des sous-processes sur Windows. Quand
        # jenga est lance depuis un parent non-console (VSCode debugger,
        # IDE jenga GUI, etc.), chaque sous-process console ouvre sinon
        # une fenetre cmd.exe visible 1-2s — pollution visuelle. Le flag
        # CREATE_NO_WINDOW (0x08000000) supprime cette fenetre tout en
        # preservant la capture d'output normale.
        #
        # ATTENTION : uniquement quand la sortie est CAPTUREE (tubes) ou mise au
        # silence. Un processus qui HERITE des flux du parent herite aussi de sa
        # console ; avec CREATE_NO_WINDOW il n'en a plus AUCUNE, et tout ce qu'il
        # ecrit part dans le vide. C'est ce qui rendait `jenga run` muet pour
        # toute application console sous Windows : le programme s'executait, code
        # de sortie 0, et pas une ligne affichee.
        creation_flags = 0
        if sys.platform == "win32" and not shell and (captureOutput or silent):
            creation_flags = 0x08000000   # CREATE_NO_WINDOW

        try:
            proc = subprocess.Popen(
                args if isinstance(args, list) else args,
                cwd=cwd_path,
                env=env_dict,
                stdout=stdout_dest,
                stderr=stderr_dest,
                stdin=stdin_dest,
                shell=shell,
                preexec_fn=preexec_fn,
                creationflags=creation_flags,
                text=True,
                encoding="utf-8",
                errors="replace"
            )
        except FileNotFoundError as e:
            if getattr(e, "winerror", None) == 206:  # ERROR_FILENAME_EXCED_RANGE : l'outil existe, la ligne est trop longue
                raise OSError(f"Command line too long for Windows ({len(cmd_str)} characters, limit 32767): "
                              f"{cmd_str[:300]}...") from e
            raise FileNotFoundError(f"Command not found: {cmd_str}") from e

        _Cancel.Register(proc)  # (2.10.2) Request() termine cet enfant et ses descendants
        timer = None
        if timeout is not None:
            timer = Timer(timeout, _KillProcess, [proc])
            timer.daemon = True
            timer.start()

        try:
            stdout_data, stderr_data = proc.communicate(input=input, timeout=timeout)
        except subprocess.TimeoutExpired:
            _KillProcess(proc)
            proc.wait()
            raise TimeoutError(f"Command timed out after {timeout}s: {cmd_str}")
        finally:
            if timer is not None:
                timer.cancel()
            _Cancel.Unregister(proc)

        # (2.10.2) Un processus termine PAR l'annulation rend un code d'echec : ce n'est pas une erreur de compilation.
        if proc.returncode != 0 and _Cancel.IsRequested():
            raise _Cancel.BuildCancelled()

        result = ProcessResult(proc.returncode, stdout_data or "", stderr_data or "", cmd_str)

        if check and result.failed:
            raise subprocess.CalledProcessError(
                result.returnCode,
                cmd_str,
                output=result.stdout,
                stderr=result.stderr
            )

        return result

    @staticmethod
    def Run(args: Union[str, List[str]], **kwargs) -> int:
        """
        Simple run, return return code. Outputs to parent streams.
        Equivalent to ExecuteCommand(..., captureOutput=False, silent=False).returnCode.
        """
        result = Process.ExecuteCommand(args, captureOutput=False, silent=False, **kwargs)
        return result.returnCode

    @staticmethod
    def Capture(args: Union[str, List[str]], **kwargs) -> str:
        """
        Run command and capture stdout as string.
        Raises exception on non-zero return.
        """
        result = Process.ExecuteCommand(args, captureOutput=True, check=True, **kwargs)
        return result.stdout

    @staticmethod
    def CaptureLines(args: Union[str, List[str]], **kwargs) -> List[str]:
        """Run command, capture stdout, split into lines."""
        output = Process.Capture(args, **kwargs)
        return [line.rstrip("\n\r") for line in output.splitlines()]

    @staticmethod
    def RunBackground(
        args: Union[str, List[str]],
        cwd: Optional[Union[str, Path]] = None,
        env: Optional[Dict[str, str]] = None,
        shell: bool = False,
    ) -> subprocess.Popen:
        """Start a process in background, return Popen object."""
        env_dict = os.environ.copy()
        if env:
            env_dict.update(env)
        cwd_path = str(Path(cwd).resolve()) if cwd else None

        return subprocess.Popen(
            args if isinstance(args, list) else args,
            cwd=cwd_path,
            env=env_dict,
            shell=shell,
            stdout=None,
            stderr=None,
            stdin=subprocess.DEVNULL,
            preexec_fn=os.setsid if sys.platform != "win32" else None,
        )

    @staticmethod
    def Which(executable: str, path: Optional[str] = None) -> Optional[str]:
        """Find executable in PATH (or custom path)."""
        return _FastWhich(executable, path=path)

    @staticmethod
    def SetEnvironmentVariable(key: str, value: str) -> None:
        """Set environment variable in current process."""
        os.environ[key] = value

    @staticmethod
    def GetEnvironmentVariable(key: str, default: str = "") -> str:
        """Get environment variable."""
        return os.environ.get(key, default)

    @staticmethod
    def UnsetEnvironmentVariable(key: str) -> None:
        """Remove environment variable."""
        os.environ.pop(key, None)
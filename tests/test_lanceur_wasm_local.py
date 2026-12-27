# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
# test_lanceur_wasm_local.py (27/12/2026) : le lanceur d'une application WebAssembly (.bat et .sh écrits à côté
# du .html) démarre un petit serveur HTTP. Il ne doit écouter que la machine elle-même (127.0.0.1) : sans
# « --bind 127.0.0.1 », python -m http.server écoute toutes les adresses réseau du poste.
# Contre-épreuve : ce test échoue sur le lanceur d'avant (http.server sans --bind, adresse « localhost »).
import re
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Jenga.Core.Api import ProjectKind  # noqa: E402
from Jenga.Core.Builders.Emscripten import EmscriptenBuilder  # noqa: E402


def _ecrire_lanceurs(dossier: Path):
    projet = SimpleNamespace(kind=ProjectKind.CONSOLE_APP, name="Essai")
    EmscriptenBuilder._GenerateRunnerScripts(SimpleNamespace(), projet, dossier / "Essai.html")
    return (dossier / "Essai.bat").read_text(encoding="utf-8"), (dossier / "Essai.sh").read_text(encoding="utf-8")


def test_le_serveur_n_ecoute_que_la_machine(tmp_path):
    bat, sh = _ecrire_lanceurs(tmp_path)
    for nom, texte in (("bat", bat), ("sh", sh)):
        serveurs = [ligne for ligne in texte.splitlines() if "http.server" in ligne]
        assert serveurs, f"{nom} : aucun serveur http.server écrit"
        for ligne in serveurs:
            assert re.search(r"--bind 127\.0\.0\.1\b", ligne), f"{nom} : serveur sans --bind 127.0.0.1 : {ligne.strip()}"
        assert "localhost" not in texte, f"{nom} : l'adresse affichée ou ouverte doit être 127.0.0.1"

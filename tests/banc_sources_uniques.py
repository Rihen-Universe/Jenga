# AUTEUR : TEUGUIA TADJUIDJE Rodolf Séderis — Rihen
# banc_sources_uniques.py (13/12/2026) : deux motifs files() qui se recouvrent ("src/**.cpp" et "src/NKSL/**.cpp",
# comme NKSL.jenga et NKRHI.jenga) ne doivent pas rendre deux fois le meme fichier. Sinon, avec --jobs 8, deux
# compilations du meme .cpp ecrivent le meme .obj.jenga_tmp et l'une echoue au renommage (WinError 2) : 4 objets
# de NKSL perdus le 13/12 a 13 h 54.
# Le dedoublonnage vit dans Builder._CollectSourceFiles (11/12/2026) ; ce banc le tient (27/12/2026).
# Usage : py -3 -X utf8 tests/banc_sources_uniques.py           VERT attendu (code 0)
#         NK_BANC_SANS_DEDOUBLONNAGE=1 py ... (contre-epreuve) : ROUGE attendu (code 1). Elle pose la mutation
#         du constructeur, JENGA_MUTATION=sources-en-double, qui garde les doublons.
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

import importlib  # noqa: E402
module_builder = importlib.import_module("Jenga.Core.Builder")


def collecter(dossier):
    soi = SimpleNamespace(workspace=None, _expander=None,
                          GetSourceFileExtensions=lambda langage: [".cpp"])
    projet = SimpleNamespace(location=str(dossier), language=None,
                             files=["src/**.cpp", "src/NKSL/**.cpp", "src/NKSL/ShaderConvert/**.cpp"],
                             excludeFiles=[])
    return module_builder.Builder._CollectSourceFiles(soi, projet)


def main():
    if os.environ.get("NK_BANC_SANS_DEDOUBLONNAGE") == "1":
        # contre-epreuve : la collecte sans dedoublonnage, par la mutation du constructeur
        os.environ["JENGA_MUTATION"] = "sources-en-double"
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        for rel in ("src/a.cpp", "src/NKSL/b.cpp", "src/NKSL/ShaderConvert/c.cpp"):
            p = base / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("int f(){return 0;}\n", encoding="utf-8")
        fichiers = collecter(base)
        cles = [os.path.normcase(os.path.normpath(f)) for f in fichiers]
        print("[banc-sources] %d fichier(s) rendus, %d distinct(s)" % (len(cles), len(set(cles))))
        ok = len(cles) == 3 and len(set(cles)) == 3
        print("[banc-sources] VERDICT : %s" % ("VERT" if ok else "ROUGE"))
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

"""bindestrich.py (26.11.2026): Python-Module mit Bindestrich im Dateinamen laden.

Regel von psyko: Datei- und Ordnernamen nur klein mit Bindestrich, keine Unterstriche – auch für Code.
Python kann `import chat-store` nicht schreiben, darum heißt der Import weiter `import chat_store`;
dieser Finder sucht dann `chat-store.py` im Hub-Ordner (tests/, pastefix/) und in allen Ordnern aus sys.path.
Einbinden: vor dem ersten solchen Import `import bindestrich` (der Hub-Ordner muss in sys.path stehen)."""
import importlib.abc
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORTE = (HERE, HERE / "tests", HERE / "pastefix")


class Bindestrich(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if "." in name or "_" not in name:
            return None
        datei = name.replace("_", "-") + ".py"
        orte = list(ORTE) + [Path(p or ".") for p in sys.path if isinstance(p, str)]   # auch nightlab/, id-keeper/ … (was in sys.path steht)
        for ort in orte:
            f = ort / datei
            if f.is_file():
                return importlib.util.spec_from_file_location(name, f)
        return None


if not any(isinstance(x, Bindestrich) for x in sys.meta_path):
    sys.meta_path.append(Bindestrich())

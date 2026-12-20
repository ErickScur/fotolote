"""Where bundled files live: next to the source, or inside the PyInstaller folder."""

import sys
from pathlib import Path


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def bundle_dir():
    """Folder that holds the `fotolote` package files (source tree or frozen bundle)."""
    if is_frozen():
        base = getattr(sys, "_MEIPASS", None)
        if base:
            return Path(base) / "fotolote"
        return Path(sys.executable).resolve().parent / "fotolote"
    return Path(__file__).resolve().parent


def static_dir():
    return bundle_dir() / "static"

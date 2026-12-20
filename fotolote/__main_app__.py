"""Entry point of the installed program (PyInstaller): no console, never a silent failure."""

import multiprocessing
import os
import sys

FATAL_TEXT = (
    "Não foi possível abrir o Fotolote. Feche outras janelas do programa e tente de novo.\n\n"
    "Se continuar, instale o programa de novo pelo instalador mais recente."
)


def ensure_streams():
    """A windowed Windows program has no stdout/stderr; give them a harmless sink."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115


def show_fatal(text=FATAL_TEXT, platform=None):
    """Last resort when even the launcher cannot be loaded: a plain system window."""
    platform = sys.platform if platform is None else platform
    if platform == "win32" and not os.environ.get("FOTOLOTE_SEM_JANELA"):
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, "Fotolote", 0x10)
            return
        except Exception:  # noqa: BLE001, S110 - no window available: fall back to stderr
            pass
    if sys.stderr is not None:
        print(text, file=sys.stderr)


def run():
    multiprocessing.freeze_support()
    ensure_streams()
    try:
        from fotolote import launcher
    except Exception:  # noqa: BLE001 - a broken install must still say something
        show_fatal()
        return 1
    return launcher.main()


if __name__ == "__main__":
    sys.exit(run())

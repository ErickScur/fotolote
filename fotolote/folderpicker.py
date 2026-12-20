"""Native folder chooser, run in a child process so a stuck dialog never blocks the server."""

import os
import subprocess
import sys

WINDOWS_SCRIPT = (
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    "Add-Type -AssemblyName System.Windows.Forms; "
    "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
    "$d.Description = 'Escolha a pasta'; "
    "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) "
    "{ [Console]::Out.Write($d.SelectedPath) }"
)
MAC_SCRIPT = 'POSIX path of (choose folder with prompt "Escolha a pasta")'
TK_SCRIPT = (
    "import sys\n"
    "try:\n"
    "    import tkinter\n"
    "    from tkinter import filedialog\n"
    "except ImportError:\n"
    "    sys.exit(3)\n"
    "root = tkinter.Tk()\n"
    "root.withdraw()\n"
    "root.attributes('-topmost', True)\n"
    "sys.stdout.write(filedialog.askdirectory(title='Escolha a pasta') or '')\n"
)
TK_UNAVAILABLE = 3


class PickerUnavailable(Exception):
    """No native chooser could be started on this computer."""


def _candidates(platform):
    tk = [sys.executable, "-c", TK_SCRIPT]
    if getattr(sys, "frozen", False):
        tk = None  # F27: `sys.executable` is the program itself, never a Python to run a script
    if platform == "win32":
        shell = ["powershell", "-NoProfile", "-STA", "-Command", WINDOWS_SCRIPT]
        return [shell, tk] if tk else [shell]
    if platform == "darwin":
        return [["osascript", "-e", MAC_SCRIPT]] + ([tk] if tk else [])
    return [tk] if tk else []


def _clean(output):
    text = (output or "").strip()
    if len(text) > 1 and text[-1] in "/\\" and not text.endswith(":\\"):
        text = text[:-1]
    return text


def pick_folder(*, platform=sys.platform, run=subprocess.run, timeout=300):
    """Return the chosen existing directory, or None if cancelled or nothing valid came back."""
    for args in _candidates(platform):
        try:
            done = run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
                shell=False,
            )
        except subprocess.TimeoutExpired:
            return None
        except OSError:
            continue
        if args[0] == sys.executable and done.returncode == TK_UNAVAILABLE:
            continue
        if done.returncode != 0:
            return None
        chosen = _clean(done.stdout)
        return chosen if chosen and os.path.isdir(chosen) else None
    raise PickerUnavailable("Nenhum seletor de pastas disponível")

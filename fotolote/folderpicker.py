"""Native folder chooser, run in a child process so a stuck dialog never blocks the server."""

import os
import subprocess
import sys

# The Explorer-style folder dialog (IFileOpenDialog with FOS_PICKFOLDERS): address bar, quick
# access, recent folders and search. Compiled by PowerShell at each use (under a second).
MODERN_DIALOG_CS = r"""
using System;
using System.Runtime.InteropServices;
public static class FotolotePasta {
  [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")] class Dialogo {}
  [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IShellItem {
    void BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
    void GetParent(out IShellItem item);
    void GetDisplayName(uint sigdn, [MarshalAs(UnmanagedType.LPWStr)] out string name);
  }
  [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IFileOpenDialog {
    [PreserveSig] int Show(IntPtr parent);
    void SetFileTypes(uint count, IntPtr specs);
    void SetFileTypeIndex(uint index);
    void GetFileTypeIndex(out uint index);
    void Advise(IntPtr events, out uint cookie);
    void Unadvise(uint cookie);
    void SetOptions(uint options);
    void GetOptions(out uint options);
    void SetDefaultFolder(IShellItem item);
    void SetFolder(IShellItem item);
    void GetFolder(out IShellItem item);
    void GetCurrentSelection(out IShellItem item);
    void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name);
    void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string name);
    void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
    void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string text);
    void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string text);
    void GetResult(out IShellItem item);
  }
  const uint PICK_FOLDERS = 0x20, FILE_SYSTEM = 0x40, NO_CHANGE_DIR = 0x8, PATH_MUST_EXIST = 0x800;
  const uint FILE_SYSTEM_PATH = 0x80058000;
  const int CANCELLED = unchecked((int)0x800704C7);
  public static string Escolher(IntPtr dono) {
    IFileOpenDialog d = (IFileOpenDialog)new Dialogo();
    try {
      uint options;
      d.GetOptions(out options);
      d.SetOptions(options | PICK_FOLDERS | FILE_SYSTEM | NO_CHANGE_DIR | PATH_MUST_EXIST);
      d.SetTitle("Escolha a pasta com as fotos");
      d.SetOkButtonLabel("Escolher esta pasta");
      int shown = d.Show(dono);
      if (shown != 0 && shown != CANCELLED && dono != IntPtr.Zero) shown = d.Show(IntPtr.Zero);
      if (shown != 0) return "";
      IShellItem item;
      d.GetResult(out item);
      string path;
      item.GetDisplayName(FILE_SYSTEM_PATH, out path);
      return path ?? "";
    } finally {
      Marshal.ReleaseComObject(d);
    }
  }
}
"""
# The old tree dialog stays as the fallback when the modern one cannot be built.
OLD_DIALOG = (
    "Add-Type -AssemblyName System.Windows.Forms; "
    "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
    "$d.Description = 'Escolha a pasta'; "
    "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) "
    "{ [Console]::Out.Write($d.SelectedPath) }"
)
WINDOWS_SCRIPT = (
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    "$ErrorActionPreference = 'Stop'; "
    "try { "
    "Add-Type -TypeDefinition '" + MODERN_DIALOG_CS + "'; "
    # The program window she clicked on owns the dialog, so it opens on top of it (SELETOR).
    "$dono = [IntPtr][long]$env:FOTOLOTE_DONO; "
    "[Console]::Out.Write([FotolotePasta]::Escolher($dono)) "
    "} catch { " + OLD_DIALOG + " }"
)
# The installed program has no console: without this flag Windows gives PowerShell a terminal
# window of its own (SEM-CONSOLE).
NO_WINDOW = 0x08000000  # subprocess.CREATE_NO_WINDOW, a name that exists only on Windows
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


def _foreground_window():
    """The window in front right now: the program, since she has just clicked in it."""
    import ctypes

    windll = getattr(ctypes, "windll", None)  # only on Windows
    return int(windll.user32.GetForegroundWindow() or 0) if windll else 0


def _give_back(hwnd):
    """A dialog shown over a window turns it off until it closes; if the chooser was killed,
    the program window would stay off. Turn it on again whatever happened."""
    import ctypes

    windll = getattr(ctypes, "windll", None)
    if windll:
        windll.user32.EnableWindow(hwnd, True)


def pick_folder(
    *, platform=sys.platform, run=subprocess.run, timeout=300, owner=None, release=None
):
    """Return the chosen existing directory, or None if cancelled or nothing valid came back."""
    return _owned(platform, owner, release, _candidates, os.path.isdir, run, timeout)


def _owned(platform, owner, release, candidates, accept, run, timeout):
    """Run a chooser owned by the window in front, which is turned on again afterwards."""
    extra, hwnd = {}, 0
    if platform == "win32":
        hwnd = (owner or _foreground_window)()
        env = {**os.environ, "FOTOLOTE_DONO": str(hwnd)}
        extra = {"creationflags": NO_WINDOW, "env": env}
    try:
        return _run_chooser(candidates(platform), accept, run, timeout, extra)
    finally:
        if hwnd:
            (release or _give_back)(hwnd)


def _run_chooser(candidates, accept, run, timeout, extra):
    for args in candidates:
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
                **extra,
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
        return chosen if chosen and accept(chosen) else None
    raise PickerUnavailable("Nenhum seletor de pastas disponível")


# F34-BEGIN: the chooser of one copy of the adjustments, in the mold of pick_folder
ARCHIVE_WINDOWS_SCRIPT = (
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    "Add-Type -AssemblyName System.Windows.Forms; "
    "Add-Type -ReferencedAssemblies System.Windows.Forms -TypeDefinition '"
    "public class FotoloteDono : System.Windows.Forms.IWin32Window { "
    "System.IntPtr h; public FotoloteDono(long v) { h = new System.IntPtr(v); } "
    "public System.IntPtr Handle { get { return h; } } }'; "
    "$d = New-Object System.Windows.Forms.OpenFileDialog; "
    "$d.Title = 'Escolha a cópia dos ajustes'; "
    "$d.Filter = 'Cópia dos ajustes (*.json)|*.json'; "
    "$dono = [long]$env:FOTOLOTE_DONO; "
    "$r = if ($dono) { $d.ShowDialog((New-Object FotoloteDono $dono)) } "
    "else { $d.ShowDialog() }; "
    "if ($r -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Out.Write($d.FileName) }"
)
ARCHIVE_MAC_SCRIPT = (
    'POSIX path of (choose file with prompt "Escolha a cópia dos ajustes" of type {"public.json"})'
)
ARCHIVE_TK_SCRIPT = TK_SCRIPT.replace(
    "filedialog.askdirectory(title='Escolha a pasta')",
    "filedialog.askopenfilename(title='Escolha a cópia dos ajustes', "
    "filetypes=[('Cópia dos ajustes', '*.json')])",
)


def _archive_candidates(platform):
    tk = [] if getattr(sys, "frozen", False) else [[sys.executable, "-c", ARCHIVE_TK_SCRIPT]]
    if platform == "win32":
        return [["powershell", "-NoProfile", "-STA", "-Command", ARCHIVE_WINDOWS_SCRIPT], *tk]
    if platform == "darwin":
        return [["osascript", "-e", ARCHIVE_MAC_SCRIPT], *tk]
    return tk


def _is_copy_file(path):
    return path.lower().endswith(".json") and os.path.isfile(path)


def pick_archive(*, platform=sys.platform, run=None, timeout=300, owner=None, release=None):
    """Return the chosen existing `.json` file, or None if cancelled or nothing valid."""
    if run is None:
        if os.environ.get("FOTOLOTE_SEM_JANELA"):  # automated runs never block on a window
            raise PickerUnavailable("Janelas desligadas")
        run = subprocess.run
    return _owned(platform, owner, release, _archive_candidates, _is_copy_file, run, timeout)


# F34-END


# F32-BEGIN
FILES_SCRIPT = """
import json
import tkinter as tk
from tkinter import filedialog
root = tk.Tk()
root.withdraw()
try:
    files = filedialog.askopenfilenames(title="Escolher fotos", parent=root,
        filetypes=[("Fotos", "*.jpg *.jpeg *.JPG *.JPEG *.nef *.NEF *.mpo"), ("Todos", "*")])
    print(json.dumps(list(files), ensure_ascii=False))
finally:
    root.destroy()
"""


def pick_files(*, platform=sys.platform, run=subprocess.run, timeout=300):
    """Native multiple selection on macOS and Windows; injectable process boundary."""
    import json
    from pathlib import Path

    if platform not in ("darwin", "win32", "linux"):
        return []
    extra = {"creationflags": NO_WINDOW} if platform == "win32" else {}  # SEM-CONSOLE
    try:
        command = [sys.executable, "-c", FILES_SCRIPT]
        if platform == "darwin":
            script = (
                "const a = Application.currentApplication(); a.includeStandardAdditions = true; "
                'JSON.stringify(a.chooseFile({withPrompt: "Escolher fotos", '
                "multipleSelectionsAllowed: true}).map(String));"
            )
            command = ["osascript", "-l", "JavaScript", "-e", script]
        elif platform == "win32":
            script = (
                # Without this the names come back in the console code page and accents are lost.
                "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$d = New-Object System.Windows.Forms.OpenFileDialog; "
                '$d.Multiselect = $true; $d.Title = "Escolher fotos"; '
                'if ($d.ShowDialog() -eq "OK") { '
                'ConvertTo-Json -Compress -InputObject @($d.FileNames) } else { "[]" }'
            )
            command = ["powershell.exe", "-NoProfile", "-STA", "-Command", script]
        done = run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            shell=False,
            **extra,
        )
        if done.returncode:
            return []
        values = json.loads(done.stdout)
        if not isinstance(values, list) or not all(isinstance(p, str) for p in values):
            return []
        paths = [Path(p) for p in values]
        if any(not p.is_absolute() or not p.is_file() for p in paths):
            return []
        return paths
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []


# F32-END

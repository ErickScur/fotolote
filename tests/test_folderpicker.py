import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from fotolote import folderpicker


def fake_run(stdout="", returncode=0, record=None, raises=None):
    def run(args, **kwargs):
        if record is not None:
            record.append((args, kwargs))
        if raises is not None:
            raise raises
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")

    return run


def test_windows_uses_fixed_powershell_script_without_shell(tmp_path):
    calls = []
    out = folderpicker.pick_folder(
        platform="win32", run=fake_run(f"{tmp_path}\r\n", record=calls), timeout=7
    )
    assert out == str(tmp_path)
    args, kwargs = calls[0]
    assert args[0] == "powershell" and "-STA" in args and "-NoProfile" in args
    assert "FolderBrowserDialog" in args[-1]
    assert isinstance(args, list) and not kwargs.get("shell")
    assert kwargs["timeout"] == 7


def test_macos_uses_osascript_and_strips_trailing_slash(tmp_path):
    calls = []
    out = folderpicker.pick_folder(platform="darwin", run=fake_run(f"{tmp_path}/\n", record=calls))
    assert out == str(tmp_path)
    args = calls[0][0]
    assert args[:2] == ["osascript", "-e"] and "choose folder" in args[2]


def test_other_platforms_use_tkinter_subprocess_with_current_python(tmp_path):
    calls = []
    out = folderpicker.pick_folder(platform="linux", run=fake_run(str(tmp_path), record=calls))
    assert out == str(tmp_path)
    args = calls[0][0]
    assert args[0] == sys.executable and args[1] == "-c" and "askdirectory" in args[2]


def test_accented_folder_with_spaces_is_returned_intact(tmp_path):
    folder = tmp_path / "Fotos do Casamento é ção"
    folder.mkdir()
    assert folderpicker.pick_folder(platform="win32", run=fake_run(str(folder))) == str(folder)


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_cancel_empty_output_and_not_a_directory_give_none(platform, tmp_path):
    assert folderpicker.pick_folder(platform=platform, run=fake_run("", 0)) is None
    assert folderpicker.pick_folder(platform=platform, run=fake_run("", 1)) is None
    assert folderpicker.pick_folder(platform=platform, run=fake_run("/nao/existe/mesmo")) is None
    arquivo = tmp_path / "a.txt"
    arquivo.write_text("x")
    assert folderpicker.pick_folder(platform=platform, run=fake_run(str(arquivo))) is None


def test_timeout_gives_none():
    run = fake_run(raises=subprocess.TimeoutExpired(cmd="x", timeout=1))
    assert folderpicker.pick_folder(platform="win32", run=run) is None


def test_missing_primary_binary_falls_back_to_tkinter(tmp_path):
    calls = []

    def run(args, **kwargs):
        calls.append(args[0])
        if args[0] == "osascript":
            raise FileNotFoundError("osascript")
        return SimpleNamespace(returncode=0, stdout=str(tmp_path), stderr="")

    assert folderpicker.pick_folder(platform="darwin", run=run) == str(tmp_path)
    assert calls == ["osascript", sys.executable]


def test_nothing_runnable_raises_picker_unavailable():
    run = fake_run(raises=FileNotFoundError("nada"))
    with pytest.raises(folderpicker.PickerUnavailable):
        folderpicker.pick_folder(platform="darwin", run=run)


def test_tkinter_missing_is_unavailable_not_cancel():
    with pytest.raises(folderpicker.PickerUnavailable):
        folderpicker.pick_folder(platform="linux", run=fake_run("", returncode=3))


# SEM-CONSOLE-BEGIN
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW


def test_windows_chooser_never_opens_a_terminal_window(tmp_path):
    """The installed program has no console: PowerShell would get a new terminal window
    of its own, open behind the chooser, unless it is started without one."""
    calls = []
    folderpicker.pick_folder(platform="win32", run=fake_run(str(tmp_path), record=calls))
    _, kwargs = calls[0]
    assert kwargs.get("creationflags", 0) & NO_WINDOW


def test_windows_chooser_is_the_modern_one_with_the_old_one_as_fallback():
    script = folderpicker.WINDOWS_SCRIPT
    assert "IFileOpenDialog" in script and "0x20" in script  # folders, Explorer-style dialog
    assert "catch" in script and "FolderBrowserDialog" in script  # if it cannot be built
    assert "'" not in folderpicker.MODERN_DIALOG_CS  # it travels inside a quoted string


def test_windows_chooser_opens_on_top_of_the_program_window(tmp_path):
    """The window in front when she clicked is the program: the chooser hangs from it."""
    calls, released = [], []
    folderpicker.pick_folder(
        platform="win32",
        run=fake_run(str(tmp_path), record=calls),
        owner=lambda: 4242,
        release=released.append,
    )
    assert calls[0][1]["env"]["FOTOLOTE_DONO"] == "4242"
    assert released == [4242]


def test_the_program_window_is_never_left_locked(tmp_path):
    """A chooser stuck past the limit is killed: the program window it held is given back."""
    released = []

    def stuck(args, **kwargs):
        raise subprocess.TimeoutExpired(args, 1)

    out = folderpicker.pick_folder(
        platform="win32", run=stuck, owner=lambda: 77, release=released.append
    )
    assert out is None and released == [77]


def test_without_a_window_in_front_the_chooser_still_opens(tmp_path):
    calls, released = [], []
    folderpicker.pick_folder(
        platform="win32",
        run=fake_run(str(tmp_path), record=calls),
        owner=lambda: 0,
        release=released.append,
    )
    assert calls[0][1]["env"]["FOTOLOTE_DONO"] == "0" and released == []


def test_other_platforms_ask_for_no_window_flag(tmp_path):
    calls = []
    folderpicker.pick_folder(platform="darwin", run=fake_run(str(tmp_path), record=calls))
    assert "creationflags" not in calls[0][1]


# SEM-CONSOLE-END


def test_window_helpers_are_harmless_where_windows_is_missing(monkeypatch):
    import ctypes

    monkeypatch.delattr(ctypes, "windll", raising=False)
    assert folderpicker._foreground_window() == 0
    folderpicker._give_back(123)  # nothing to do, no error


def test_windows_file_chooser_opens_no_terminal_window(tmp_path):
    photo = tmp_path / "a.jpg"
    photo.write_bytes(b"x")
    calls = []
    run = fake_run(json.dumps([str(photo)]), record=calls)
    assert folderpicker.pick_files(platform="win32", run=run) == [photo]
    assert calls[0][1].get("creationflags", 0) & NO_WINDOW
    folderpicker.pick_files(platform="darwin", run=run)
    assert "creationflags" not in calls[1][1]


@pytest.mark.skipif(sys.platform != "win32", reason="needs the real Windows PowerShell")
def test_windows_file_chooser_returns_accented_names_intact(tmp_path):
    """The real script and pipe; only the dialog itself is answered by the test."""
    folder = tmp_path / "Gestação João"
    folder.mkdir()
    photo = folder / "foto da mãe é ção.jpg"
    photo.write_bytes(b"x")

    def run(args, *, check, **kwargs):
        asked = '$d.ShowDialog() -eq "OK"'
        assert args[-1].count(asked) == 1
        answered = args[-1].replace(asked, "$true")
        answered = answered.replace("$d.Multiselect", f"$d.FileName = '{photo}'; $d.Multiselect", 1)
        return subprocess.run([*args[:-1], answered], check=check, **kwargs)

    assert folderpicker.pick_files(platform="win32", run=run) == [photo]


# F34-BEGIN: the chooser of the copy of the adjustments
def _copy_file(tmp_path, name="cópia dos ajustes.json"):
    path = tmp_path / name
    path.write_text("{}", encoding="utf-8")
    return path


def test_pick_archive_on_windows_owns_the_dialog_and_filters_json(tmp_path):
    chosen, calls, released = _copy_file(tmp_path), [], []
    out = folderpicker.pick_archive(
        platform="win32",
        run=fake_run(f"{chosen}\r\n", record=calls),
        owner=lambda: 4321,
        release=released.append,
    )
    assert out == str(chosen) and released == [4321]
    args, kwargs = calls[0]
    assert args[0] == "powershell" and "-STA" in args and "*.json" in args[-1]
    assert kwargs["env"]["FOTOLOTE_DONO"] == "4321" and not kwargs.get("shell")
    assert kwargs["creationflags"] == folderpicker.NO_WINDOW


def test_pick_archive_on_macos_asks_for_a_file(tmp_path):
    chosen, calls = _copy_file(tmp_path), []
    out = folderpicker.pick_archive(platform="darwin", run=fake_run(f"{chosen}\n", record=calls))
    assert out == str(chosen) and "choose file" in calls[0][0][2]


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_pick_archive_cancelled_or_not_a_json_file_gives_none(platform, tmp_path):
    other = _copy_file(tmp_path, "foto.jpg")
    for run in (
        fake_run("", 0),
        fake_run("", 1),
        fake_run(str(tmp_path)),
        fake_run(str(other)),
        fake_run(str(tmp_path / "nao.json")),
        fake_run(raises=subprocess.TimeoutExpired("x", 1)),
    ):
        assert folderpicker.pick_archive(platform=platform, run=run, owner=lambda: 0) is None


def test_pick_archive_unavailable(tmp_path):
    with pytest.raises(folderpicker.PickerUnavailable):
        folderpicker.pick_archive(platform="darwin", run=fake_run(raises=OSError("x")))


def test_pick_archive_opens_no_window_when_told_not_to(monkeypatch):
    monkeypatch.setenv("FOTOLOTE_SEM_JANELA", "1")
    monkeypatch.setattr(
        folderpicker.subprocess, "run", lambda *a, **k: pytest.fail("abriria uma janela")
    )
    with pytest.raises(folderpicker.PickerUnavailable):
        folderpicker.pick_archive(owner=lambda: 0)


# F34-END

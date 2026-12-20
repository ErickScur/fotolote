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

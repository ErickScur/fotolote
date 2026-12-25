"""F50: on Windows, folders of the same name on different drives are told apart by the letter."""

from pathlib import PureWindowsPath

import pytest

from fotolote import export


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(export, "Path", PureWindowsPath)


@pytest.mark.parametrize("folder", ["prontas", "fotos\\prontas"])
def test_equal_names_on_different_drives_get_the_letter(windows, folder):
    labels = export._folder_labels([f"E:\\{folder}", f"F:\\{folder}"])
    assert labels == ["“prontas” em E:", "“prontas” em F:"]


def test_same_drive_is_still_told_apart_by_the_folder_above(windows):
    labels = export._folder_labels(["E:\\ana\\prontas", "E:\\bia\\prontas", "F:\\prontas"])
    assert labels == ["“prontas” (dentro de ana)", "“prontas” (dentro de bia)", "“prontas” em F:"]


def test_a_network_share_name_is_never_shown(windows):
    labels = export._folder_labels(["\\\\servidor\\a\\prontas", "E:\\prontas"])
    assert "servidor" not in " ".join(labels) and labels[1] == "“prontas” em E:"

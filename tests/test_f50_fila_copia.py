"""F50: the copy of the decisions gets its name only when whole, without an empty file first."""

import sys

import pytest

from fotolote import archive, export


@pytest.mark.skipif(
    sys.platform not in ("darwin", "win32"), reason="só Windows e macOS renomeiam sem substituir"
)
def test_copy_name_never_exists_empty(tmp_path, monkeypatch):
    seen = []
    real = export._rename_exclusive

    def rename(tmp, final):
        seen.append(final.exists())
        return real(tmp, final)

    def reserve(tmp, final):
        raise AssertionError("reservou o nome vazio")

    monkeypatch.setattr(export, "_rename_exclusive", rename)
    monkeypatch.setattr(export, "_promote", reserve)
    made = archive._write_new(tmp_path, "nome", b"meu")
    assert seen == [False] and made.read_bytes() == b"meu"
    assert [p.name for p in tmp_path.iterdir()] == ["nome.json"]


@pytest.mark.parametrize("method", ["renomeia", "reserva"])
def test_copy_takes_the_next_name_and_keeps_the_foreign_file(tmp_path, monkeypatch, method):
    if method == "reserva":
        monkeypatch.setattr(export, "_rename_exclusive", lambda tmp, final: False)
    (tmp_path / "nome.json").write_bytes(b"")
    made = archive._write_new(tmp_path, "nome", b"meu")
    assert made.name == "nome-2.json" and made.read_bytes() == b"meu"
    assert (tmp_path / "nome.json").read_bytes() == b""
    assert sorted(p.name for p in tmp_path.iterdir()) == ["nome-2.json", "nome.json"]

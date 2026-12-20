"""F08 sanitised local log: no path, photo name, user, token or e-mail ever reaches the file."""

import getpass
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest

from fotolote import applog

SECRETS = [
    "/Users/Maria José/Fotos Évento/DSC_5507.NEF",
    "C:\\Users\\Maria\\Pictures\\Casamento Ana\\DSC_0001.JPG",
    "\\\\servidor\\fotos\\a.nef",
    "Maria",
    "DSC_5507",
    "Casamento",
    "abcdef0123456789abcdef0123456789",
    "maria@exemplo.com.br",
]


@pytest.fixture(autouse=True)
def _reset_logger():
    logger = logging.getLogger("fotolote")
    yield
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


def test_sanitize_hides_paths_names_tokens_and_emails():
    text = (
        'abrindo "/Users/Maria José/Fotos Évento/DSC_5507.NEF" e '
        "C:\\Users\\Maria\\Pictures\\Casamento Ana\\DSC_0001.JPG e \\\\servidor\\fotos\\a.nef "
        "em http://127.0.0.1:8000/?token=abcdef0123456789abcdef0123456789 "
        "de maria@exemplo.com.br"
    )
    out = applog.sanitize(text)
    for secret in SECRETS:
        assert secret not in out, secret
    assert "<caminho>" in out and "token=<oculto>" in out and "<email>" in out


def test_sanitize_photo_names_any_case_and_extensions():
    out = applog.sanitize("falhou IMG_0001.Cr3, x.xmp, y.Tiff e banco revisao.sqlite")
    assert "IMG_0001" not in out and "revisao" not in out and out.count("<arquivo>") == 4


def test_sanitize_hides_login_and_home():
    login = getpass.getuser()
    home = str(Path.home())
    out = applog.sanitize(f"login {login} home {home}")
    assert login not in out and home not in out and "<usuaria>" in out


def test_sanitize_long_url_secret_and_plain_text_kept():
    out = applog.sanitize("GET /api/x/0123456789abcdef0123456789abcdef0123 ok sessao 3")
    assert "0123456789abcdef0123456789abcdef0123" not in out
    assert applog.sanitize("sessao 3 aberta") == "sessao 3 aberta"


def test_setup_logging_writes_sanitised_file_and_hides_exception_trace(tmp_path):
    log_dir = tmp_path / "logs"
    logger = applog.setup_logging(log_dir)
    logger.info("abrindo %s", SECRETS[0])
    logger.warning("token=%s email %s", SECRETS[6], SECRETS[7])
    logger.info("outro %s", SECRETS[1] + " e " + SECRETS[2])
    try:
        raise ValueError(f"nao achei {SECRETS[0]}")
    except ValueError:
        logger.exception("falha %s", SECRETS[2])
    for handler in logger.handlers:
        handler.flush()
    content = (log_dir / "fotolote.log").read_text(encoding="utf-8")
    for secret in SECRETS:
        assert secret not in content, secret
    assert "ValueError" in content and "Traceback" not in content
    assert logger.propagate is False
    if sys.platform != "win32" and log_dir.stat().st_mode & 0o777:  # POSIX permissions only
        assert log_dir.stat().st_mode & 0o077 == 0


def test_setup_logging_is_idempotent(tmp_path):
    first = applog.setup_logging(tmp_path / "l")
    second = applog.setup_logging(tmp_path / "l")
    assert (
        first is second
        and len([h for h in first.handlers if isinstance(h, RotatingFileHandler)]) == 1
    )


def test_rotation_keeps_three_copies(tmp_path):
    logger = applog.setup_logging(tmp_path / "l")
    for i in range(15000):
        logger.info("linha %d %s", i, "ab cd " * 20)
    names = sorted(p.name for p in (tmp_path / "l").iterdir())
    assert names == ["fotolote.log", "fotolote.log.1", "fotolote.log.2", "fotolote.log.3"]


def test_log_event_structured_and_safe(tmp_path):
    applog.setup_logging(tmp_path / "l")
    applog.log_event("exportacao", fotos=12, ok=True, perfil="pen_drive", tempo=1.5)
    applog.log_event("falha", motivo="erro em /Users/Maria/DSC_5507.NEF", lista=[1], x=None)
    for handler in logging.getLogger("fotolote").handlers:
        handler.flush()
    content = (tmp_path / "l" / "fotolote.log").read_text(encoding="utf-8")
    assert "exportacao fotos=12 ok=true perfil=pen_drive tempo=1.5" in content
    assert "Maria" not in content and "DSC_5507" not in content
    assert "lista" not in content


def test_log_event_long_text_truncated(tmp_path):
    applog.setup_logging(tmp_path / "l")
    applog.log_event("x", motivo="a" * 500)
    for handler in logging.getLogger("fotolote").handlers:
        handler.flush()
    content = (tmp_path / "l" / "fotolote.log").read_text(encoding="utf-8")
    assert "a" * 200 not in content

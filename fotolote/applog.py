"""Local rotating log that never stores paths, photo names, user names, tokens or e-mails."""

import getpass
import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER_NAME = "fotolote"
LOG_NAME = "fotolote.log"
MAX_BYTES = 512 * 1024
BACKUPS = 3
MAX_VALUE_CHARS = 80

_EXT = (
    r"(?:nef|nrw|jpe?g|jfif|mpo|tiff?|png|dng|cr[23]|arw|raf|orf|rw2|heic|heif|hif|webp|avif|gif|bmp"
    r"|psd|mov|mp4|m4v|avi|xmp|sqlite)"
)
# A name may have spaces, so it is hidden from the last punctuation on. `key=12 ` stays.
_WORD = r"""(?:[^\s:;,="'<>|\[\]\\/]|(?<=\w)'(?=\w))"""
_RUN = rf"""(?<![^\s:;,="'|\[\]>])(?!(?<==)\d+[ \t])(?:{_WORD}+[ \t]+){{0,20}}?"""
# A slash next to a letter; "1/3", a date and the "//" of an address are not folders.
_SEP = r"(?:(?<=[^\d\s/\\:])[\\/](?![\\/])|(?<![/\\:])[\\/](?=[^\d\s/\\?]))"
_TOKEN = re.compile(r"(?i)token=[^\s&\"'<>]+")
_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
_QUOTED = re.compile(r"""(["'])(?=[^"'\n]*[\\/])[^"'\n]*\1""")
_WIN_EXT = re.compile(rf"(?i)(?:(?<![A-Za-z0-9])[A-Za-z]:[\\/]|\\\\)[^\n\"'<>|]*?\.{_EXT}\b")
_WIN_REST = re.compile(r"(?:(?<![A-Za-z0-9])[A-Za-z]:[\\/]|\\\\)[^\n]*")
_POSIX_HOME = re.compile(r"(?<![\w/:.<])(?:~[\\/]|/(?:Users|home|root|Volumes|mnt|media)/)[^\n]*")
_POSIX_EXT = re.compile(rf"(?i)(?<![\w/:.<])/[^\n\"'<>|]*?\.{_EXT}\b")
_POSIX_DEEP = re.compile(r"(?<![\w/:.<])/(?:[^\s/]+/)+[^\n]*")
_RELATIVE = re.compile(rf"{_RUN}{_WORD}*{_SEP}[^\n]*")
_PHOTO = re.compile(rf"(?i){_RUN}{_WORD}*\.{_EXT}\b")
_LONG = re.compile(r"[A-Za-z0-9_\-]{24,}")


def _identity_words():
    words = {}
    try:
        words["home"] = str(Path.home())
    except (RuntimeError, OSError):  # pragma: no cover - no home directory
        pass
    try:
        words["login"] = getpass.getuser()
    except (KeyError, OSError, ImportError):  # pragma: no cover - no login name
        pass
    return words


def sanitize(text):
    """Replace every private trace in `text`; when in doubt, hide."""
    out = str(text)
    out = _TOKEN.sub("token=<oculto>", out)
    out = _EMAIL.sub("<email>", out)
    for pattern in (
        _QUOTED,
        _WIN_EXT,
        _WIN_REST,
        _POSIX_HOME,
        _POSIX_EXT,
        _POSIX_DEEP,
        _RELATIVE,
    ):
        out = pattern.sub("<caminho>", out)
    out = _PHOTO.sub("<arquivo>", out)
    out = _LONG.sub("<oculto>", out)
    words = _identity_words()
    home = words.get("home")
    if home and len(home) > 3:
        out = out.replace(home, "<usuaria>")
    login = words.get("login")
    if login and len(login) >= 2:
        out = re.sub(rf"(?i)(?<![\w]){re.escape(login)}(?![\w])", "<usuaria>", out)
    return out


class SanitizingFilter(logging.Filter):
    """Sanitise the formatted message and keep only the exception type, never its trace."""

    def filter(self, record):
        message = sanitize(record.getMessage())
        if record.exc_info and record.exc_info[0] is not None:
            message += f" [{record.exc_info[0].__name__}]"
        record.msg, record.args = message, ()
        record.exc_info = record.exc_text = None
        record.stack_info = None
        return True


def setup_logging(log_dir):
    """Attach one rotating, sanitising file handler to the "fotolote" logger (idempotent)."""
    directory = Path(log_dir)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        directory.chmod(0o700)
    except OSError:  # pragma: no cover - filesystems without permission bits
        pass
    target = str((directory / LOG_NAME).absolute())
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        if isinstance(handler, RotatingFileHandler):
            if handler.baseFilename == target:
                return logger
            logger.removeHandler(handler)
            handler.close()
    handler = RotatingFileHandler(target, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    handler.addFilter(SanitizingFilter())
    logger.addHandler(handler)
    return logger


def _render(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        text = sanitize(value)[:MAX_VALUE_CHARS]
        return f'"{text}"' if re.search(r"\s", text) else text
    return None


def log_event(name, **fields):
    """Log `name key=value ...` keeping only numbers, booleans and short sanitised texts."""
    parts = [sanitize(str(name))[:MAX_VALUE_CHARS]]
    for key, value in fields.items():
        rendered = _render(value)
        if rendered is not None and re.fullmatch(r"\w+", str(key)):
            parts.append(f"{key}={rendered}")
    logging.getLogger(LOGGER_NAME).info(" ".join(parts))

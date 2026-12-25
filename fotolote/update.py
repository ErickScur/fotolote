"""Update check and apply (F27).

The only network use of the program: one anonymous read of the latest public Release of the
repository. Nothing about the computer, the trial or the photos is ever sent. The pure parts
(version comparison, host rules, Release parsing) take a `transport` so tests never touch the
network: `transport(url, timeout, headers) -> Response`.
"""

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlparse

from .version import __version__

LOG = logging.getLogger("fotolote.update")

# Owner/repository of the public Releases: used for texts and links only.
UPDATE_REPO = "ErickScur/fotolote"
# The query goes by the numeric id, so a renamed or recreated repository name never redirects it.
UPDATE_REPO_ID = 1504634760
# The installer and its hash file are accepted only from this exact place.
DOWNLOAD_PREFIX = f"https://github.com/{UPDATE_REPO}/releases/download/"
ALLOWED_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        # GitHub now serves release assets from this host after the github.com redirect.
        "release-assets.githubusercontent.com",
    }
)
CHECK_TIMEOUT = 4.0
DOWNLOAD_TIMEOUT = 30.0
MAX_REDIRECTS = 5
MAX_JSON_BYTES = 1_000_000
MAX_HASH_BYTES = 4096
MAX_INSTALLER_BYTES = 500 * 1024 * 1024
MAX_NOTES_CHARS = 400
KEEP_INSTALLERS = 2
CONFIG_NAME = "configuracao.json"
FOLDER_NAME = "atualizacoes"
INSTALLER_RE = re.compile(r"Fotolote-Setup-(\d+\.\d+\.\d+)\.exe")
_VERSION_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
PART_GLOB = "Fotolote-Setup-*.part"
SILENT_ARGS = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/UPDATE=1"]


class UpdateRefused(Exception):
    """The update was not done; the message is plain text for the photographer."""


class FetchError(Exception):
    """A request failed or broke the rules (never shown as is)."""


class Response:
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = {str(k).lower(): v for k, v in (headers or {}).items()}
        self.body = body

    def close(self):
        close = getattr(self.body, "close", None)
        if close:
            close()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects are followed by `_open`, which checks the host of every hop."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def urllib_transport(url, timeout, headers):
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        resp = opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as err:  # 3xx/4xx/5xx arrive as responses
        resp = err
    status = getattr(resp, "status", None) or resp.code
    return Response(status, dict(resp.headers.items()), resp)


# ------------------------------------------------------------------ pure rules


def parse_version(text):
    """`(x, y, z)` for a plain `x.y.z` / `vx.y.z`; None for pre-releases and junk."""
    if not isinstance(text, str):
        return None
    match = _VERSION_RE.fullmatch(text.strip())
    return tuple(int(part) for part in match.groups()) if match else None


def is_newer(candidate, current):
    new, old = parse_version(candidate), parse_version(current)
    return bool(new and old and new > old)


def allowed_url(url):
    try:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.username or parsed.password:
            return False
        return parsed.hostname in ALLOWED_HOSTS and parsed.port in (None, 443)
    except ValueError:
        return False


def _headers():
    return {"User-Agent": f"Fotolote/{__version__}"}


def _open(url, transport, timeout):
    """Open `url` following redirects only between allowed hosts; returns a 200 Response."""
    for _ in range(MAX_REDIRECTS + 1):
        if not allowed_url(url):
            raise FetchError("host not allowed")
        resp = transport(url, timeout, _headers())
        if resp.status in (301, 302, 303, 307, 308):
            target = resp.headers.get("location")
            resp.close()
            if not target:
                raise FetchError("redirect without target")
            url = urljoin(url, target)
            continue
        if resp.status != 200:
            resp.close()
            raise FetchError(f"http {resp.status}")
        return resp
    raise FetchError("too many redirects")


def _read_limited(url, transport, timeout, limit):
    resp = _open(url, transport, timeout)
    try:
        data = resp.body.read(limit + 1)
    finally:
        resp.close()
    if len(data) > limit:
        raise FetchError("answer too large")
    return data


def _plain_notes(text):
    if not isinstance(text, str):
        return ""
    text = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n")).strip()
    return text if len(text) <= MAX_NOTES_CHARS else text[: MAX_NOTES_CHARS - 1].rstrip() + "…"


def _parse_release(data, current, prefix=DOWNLOAD_PREFIX):
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    tag = data.get("tag_name")
    parsed = parse_version(tag)
    if parsed is None:
        if isinstance(tag, str) and tag.strip():
            LOG.info("Versão ignorada (formato não é x.y.z)")
        else:
            LOG.warning("Resposta de versão inválida")
        return None
    version = ".".join(str(n) for n in parsed)
    if not is_newer(version, current):
        return None
    assets = data.get("assets")
    if not isinstance(assets, list):
        LOG.warning("Resposta de versão inválida")
        return None
    wanted = f"Fotolote-Setup-{version}.exe"
    urls = {}
    for asset in assets:
        if isinstance(asset, dict) and asset.get("name") in (wanted, wanted + ".sha256"):
            link = asset.get("browser_download_url")
            if isinstance(link, str) and link.startswith(prefix) and allowed_url(link):
                urls[asset["name"]] = link
    if wanted not in urls or wanted + ".sha256" not in urls:
        LOG.warning("Versão nova sem instalador conferível")
        return None
    return {
        "version": version,
        "notes": _plain_notes(data.get("body")),
        "installer_url": urls[wanted],
        "hash_url": urls[wanted + ".sha256"],
    }


def latest_release(
    current, transport, repo_id=UPDATE_REPO_ID, timeout=CHECK_TIMEOUT, prefix=DOWNLOAD_PREFIX
):
    """The newer public Release as a dict, or None. Never raises: silence is the answer."""
    url = f"https://api.github.com/repositories/{repo_id}/releases/latest"
    try:
        raw = _read_limited(url, transport, timeout, MAX_JSON_BYTES)
        return _parse_release(json.loads(raw.decode("utf-8")), current, prefix)
    except ValueError:  # includes UnicodeDecodeError and bad JSON
        LOG.warning("Resposta de versão inválida")
    except Exception as exc:  # noqa: BLE001 - IncompleteRead, RecursionError, anything odd
        LOG.info("Consulta de versão sem resposta (%s)", type(exc).__name__)
    return None


# ------------------------------------------------------------------ preference


def load_preference(home):
    try:
        data = json.loads((Path(home) / CONFIG_NAME).read_text(encoding="utf-8"))
        value = data.get("procurar_atualizacao", True) if isinstance(data, dict) else True
    except (OSError, ValueError):
        return True
    return value if isinstance(value, bool) else True


def save_preference(home, enabled):
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    tmp = home / (CONFIG_NAME + ".tmp")
    tmp.write_text(json.dumps({"procurar_atualizacao": bool(enabled)}), encoding="utf-8")
    os.replace(tmp, home / CONFIG_NAME)


# ------------------------------------------------------------------ the updater


def launch_installer(path, platform=None):
    """Start the installer detached and silent; the caller then ends the program."""
    platform = sys.platform if platform is None else platform
    flags = 0
    if platform == "win32":
        flags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED | NEW_GROUP | NO_WINDOW
    subprocess.Popen(
        [str(path), *SILENT_ARGS],
        shell=False,
        close_fds=True,
        creationflags=flags,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class Updater:
    def __init__(
        self,
        home,
        current_version=__version__,
        *,
        transport=None,
        repo=UPDATE_REPO,
        repo_id=UPDATE_REPO_ID,
        download_prefix=DOWNLOAD_PREFIX,
        platform=None,
        frozen=None,
        busy=None,
        launch=None,
        stop=None,
    ):
        self.home = Path(home)
        self.current = current_version
        self.transport = transport
        self.repo = repo
        self.repo_id = repo_id
        self.download_prefix = download_prefix
        self.platform = sys.platform if platform is None else platform
        self.frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
        self._busy = busy or (lambda: None)
        self._launch = launch or launch_installer
        self._stop = stop or (lambda: None)
        self._lock = threading.Lock()
        self._apply_lock = threading.Lock()
        self._latest = None
        self._generation = 0

    @property
    def folder(self):
        return self.home / FOLDER_NAME

    def _manual_text(self):
        return (
            "Para atualizar, baixe o instalador novo em "
            f"https://github.com/{self.repo}/releases/latest e abra por cima do programa."
        )

    def _can_install(self):
        return self.platform == "win32" and self.frozen

    def start_check(self):
        """One background look at the latest Release; None when it must not touch the network."""
        if self.transport is None or not load_preference(self.home):
            return None
        with self._lock:
            self._generation += 1
            generation = self._generation

        def work():
            try:
                found = latest_release(
                    self.current, self.transport, self.repo_id, prefix=self.download_prefix
                )
            except Exception as exc:  # noqa: BLE001 - the check must never end loudly
                LOG.info("Consulta de versão sem resposta (%s)", type(exc).__name__)
                found = None
            with self._lock:
                if generation == self._generation:
                    self._latest = found

        thread = threading.Thread(target=work, name="fotolote-update-check", daemon=True)
        thread.start()
        return thread

    def set_preference(self, enabled):
        save_preference(self.home, enabled)
        if enabled:
            return self.start_check()
        with self._lock:
            self._generation += 1
            self._latest = None
        return None

    def _previous(self):
        found = []
        try:
            for item in self.folder.iterdir():
                match = INSTALLER_RE.fullmatch(item.name)
                if match and parse_version(match.group(1)) and item.is_file():
                    found.append(match.group(1))
        except OSError:
            return None
        older = [v for v in found if is_newer(self.current, v)]
        return max(older, key=parse_version, default=None)

    def state(self):
        with self._lock:
            latest = self._latest
        reason = None
        can = False
        if latest is not None:
            if not self._can_install():
                reason = self._manual_text()
            else:
                reason = self._busy()
                can = reason is None
        return {
            "versao_atual": self.current,
            "procurar": load_preference(self.home),
            "nova": {"versao": latest["version"], "notas": latest["notes"]} if latest else None,
            "pode_atualizar": can,
            "motivo": reason,
            "anterior": self._previous(),
        }

    # -- apply
    def _download(self, url, target):
        part = target.with_name(target.name + ".part")
        digest = hashlib.sha256()
        total = 0
        too_big = "O arquivo da versão nova é grande demais. Nada foi instalado."
        try:
            resp = _open(url, self.transport, DOWNLOAD_TIMEOUT)
        except (FetchError, OSError) as exc:
            raise UpdateRefused(
                "Não foi possível baixar a versão nova. Confira a internet e tente de novo."
            ) from exc
        try:
            declared = resp.headers.get("content-length")
            declared = int(declared) if declared and declared.isdigit() else None
            if declared is not None and declared > MAX_INSTALLER_BYTES:
                raise UpdateRefused(too_big)
            with open(part, "wb") as out:
                while True:
                    chunk = resp.body.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_INSTALLER_BYTES:
                        raise UpdateRefused(too_big)
                    digest.update(chunk)
                    out.write(chunk)
            if declared is not None and declared != total:
                raise UpdateRefused(
                    "O download da versão nova veio incompleto. Tente de novo mais tarde."
                )
            return part, digest.hexdigest()
        except UpdateRefused:
            part.unlink(missing_ok=True)
            raise
        except Exception as exc:
            part.unlink(missing_ok=True)
            LOG.info("Download interrompido (%s)", type(exc).__name__)
            raise UpdateRefused(
                "Não foi possível baixar a versão nova. Confira a internet e o espaço no disco."
            ) from exc
        finally:
            resp.close()

    def _expected_hash(self, url, name):
        # The whole file must be "<64 hex>" optionally followed by this installer's own name.
        shape = re.compile(rf"(?i:[0-9a-f]{{64}})(?:[ \t]+\*?{re.escape(name)})?\s*")
        try:
            raw = _read_limited(url, self.transport, DOWNLOAD_TIMEOUT, MAX_HASH_BYTES)
            text = raw.decode("utf-8-sig", "replace")
            match = shape.fullmatch(text.lstrip())
        except Exception as exc:  # noqa: BLE001
            LOG.info("Arquivo de conferência sem resposta (%s)", type(exc).__name__)
            match = None
        if not match:
            raise UpdateRefused(
                "Não foi possível conferir a versão nova (arquivo de conferência ausente). "
                "Nada foi instalado."
            )
        return match.group(0)[:64].lower()

    def _prune(self, keep_name):
        files = []
        for item in self.folder.glob("Fotolote-Setup-*.exe"):
            match = INSTALLER_RE.fullmatch(item.name)
            if match and parse_version(match.group(1)):
                files.append((parse_version(match.group(1)), item))
        files.sort(reverse=True)
        for _version, item in files[KEEP_INSTALLERS:]:
            if item.name != keep_name:
                item.unlink(missing_ok=True)
        self._erase_part_files()

    def _erase_part_files(self):
        for item in self.folder.glob(PART_GLOB):
            item.unlink(missing_ok=True)

    def _refuse_if_unavailable(self, latest):
        if not self._can_install():
            raise UpdateRefused(self._manual_text())
        if latest is None:
            raise UpdateRefused("Você já usa a versão mais nova.")
        reason = self._busy()
        if reason:
            raise UpdateRefused(reason)

    def apply(self):
        if not self._apply_lock.acquire(blocking=False):
            raise UpdateRefused("A atualização já está em andamento.")
        try:
            with self._lock:
                latest = self._latest
            self._refuse_if_unavailable(latest)
            self.folder.mkdir(parents=True, exist_ok=True)
            self._erase_part_files()
            name = f"Fotolote-Setup-{latest['version']}.exe"
            target = self.folder / name
            expected = self._expected_hash(latest["hash_url"], name)
            part, got = self._download(latest["installer_url"], target)
            if got != expected:
                part.unlink(missing_ok=True)
                raise UpdateRefused(
                    "Não foi possível conferir o arquivo baixado. Por segurança, nada foi instalado."
                )
            self._refuse_after_download(part)
            try:
                os.replace(part, target)
            except OSError as exc:
                part.unlink(missing_ok=True)
                raise UpdateRefused(
                    "Não foi possível guardar a versão nova. Feche o instalador antigo e tente de novo."
                ) from exc
            self._prune(target.name)
            self._refuse_if_busy()  # last look: a recording may have started during the download
            try:
                self._launch(target)
            except OSError as exc:
                raise UpdateRefused(
                    "O instalador não abriu. Ele ficou guardado na pasta do programa."
                ) from exc
            self._stop()
            return {"texto": "Versão nova pronta. O programa vai fechar e abrir de novo."}
        finally:
            self._apply_lock.release()

    def _refuse_if_busy(self):
        reason = self._busy()
        if reason:
            raise UpdateRefused(reason)

    def _refuse_after_download(self, part):
        try:
            self._refuse_if_busy()
        except UpdateRefused:
            part.unlink(missing_ok=True)
            raise


# ------------------------------------------------------------------ routes


def handle(updater, method, path, payload):
    """`(status, body)` for the /api/update* routes, or None when the path is not ours."""
    if path == "/api/update" and method == "GET":
        if updater is None:
            return 200, {
                "versao_atual": __version__,
                "procurar": False,
                "nova": None,
                "pode_atualizar": False,
                "motivo": None,
                "anterior": None,
            }
        return 200, updater.state()
    if method != "POST" or path not in ("/api/update/apply", "/api/update/preference"):
        return None
    if updater is None:
        return 409, {"erro": "A atualização automática não está disponível."}
    if path == "/api/update/preference":
        value = payload.get("procurar")
        if not isinstance(value, bool):
            return 400, {"erro": "Escolha ligar ou desligar."}
        updater.set_preference(value)
        return 200, updater.state()
    try:
        return 200, updater.apply()
    except UpdateRefused as refused:
        return 409, {"erro": str(refused)}
    except Exception as exc:  # noqa: BLE001 - the page must always get an answer
        LOG.error("Atualização falhou (%s)", type(exc).__name__)
        return 409, {"erro": "Não foi possível atualizar agora. Nada foi instalado."}

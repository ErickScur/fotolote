"""Double-click launcher: private data folder, single instance, Edge app window, clean exit."""

import argparse
import errno
import http.client
import io
import json
import logging
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

from . import frozen, update
from .version import __version__

# `web` and `queue` bring numpy, Pillow and OpenCV: they are imported inside the functions that
# need them, so that the Edge window can be launched before they load (JANELA-CEDO).

LOCK_NAME = "fotolote.lock"
ALIVE_NAME = "fotolote.vivo"  # held by the running program; only the end of the process frees it
PAGE_TITLE = b"<title>Fotolote</title>"  # how a program on the port is recognised
PAGE_HEAD_BYTES = 4096
EXIT_GRACE_SECONDS = 15.0  # for reading threads, once every recording has ended
MUTEX_NAME = "FotoloteInstanceMutex"  # also read by the installer to know the program is open
LOCK_WAIT_SECONDS = 10.0  # a second double click waits this long for a starting instance
LOCK_FRESH_SECONDS = 30.0  # an older lock of a silent process is not trusted (pid reuse)
IDLE_SECONDS = 600.0  # default browser only: leave when the page has been silent this long
IDLE_POLL_SECONDS = 15.0
# Edge handed the window to another of its processes: leave when the page has been silent this
# long. The page gives a sign of life every 30 s (once a minute at most when hidden).
HANDOFF_IDLE_SECONDS = 180.0
_AUTO = object()
EDGE_SUFFIX = os.path.join("Microsoft", "Edge", "Application", "msedge.exe")
START_ERROR_TEXT = (
    "Não foi possível abrir o Fotolote. Feche outras janelas do programa e tente de novo.\n\n"
    "Se continuar, o registro do que aconteceu está na pasta Fotolote\\logs, dentro da pasta "
    "de dados do Windows (%LOCALAPPDATA%). Mande esse registro para quem cuida do programa."
)
BROKEN_INSTALL_TEXT = (
    "Falta uma parte do programa. Instale o Fotolote de novo pelo instalador mais recente.\n\n"
    "Suas fotos e escolhas continuam guardadas."
)
BUSY_TEXT = (
    "O Fotolote já está aberto e ainda não respondeu, ou está terminando de gravar e fechar. "
    "Espere um minuto e abra de novo.\n\nSe continuar assim, reinicie o computador."
)
ADDRESS_TEXT = (
    "O Fotolote está aberto, mas o navegador não abriu sozinho.\n\n"
    "Copie o endereço abaixo (Ctrl+C nesta janela) e cole na barra de endereços de um "
    "navegador:\n\n{url}"
)
LOG = logging.getLogger("fotolote.launcher")
_HELD = []  # keeps the instance holder of a closing program from being collected


def __getattr__(name):
    """`launcher.web` still works, loading it only when asked for."""
    if name == "web":
        from . import web

        return web
    raise AttributeError(name)


def resolve_home(env=None, platform=None, home=None):
    """Per-user data folder; `FOTOLOTE_HOME` overrides the system default."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    home = Path.home() if home is None else Path(home)
    if env.get("FOTOLOTE_HOME"):
        return Path(env["FOTOLOTE_HOME"])
    if platform == "win32":
        local = env.get("LOCALAPPDATA")
        base = Path(local) if local else home / "AppData" / "Local"
        return base / "Fotolote"
    if platform == "darwin":
        return home / "Library" / "Application Support" / "Fotolote"
    xdg = env.get("XDG_DATA_HOME")
    return (Path(xdg) if xdg else home / ".local" / "share") / "fotolote"


def layout(home):
    home = Path(home)
    return {
        "db": home / "sessoes.sqlite",
        "cache": home / "previas",
        "logs": home / "logs",
        "diagnostics": home / "diagnosticos",
        "profile": home / "edge-perfil",
        "lock": home / LOCK_NAME,
    }


def find_edge(env, exists=os.path.exists):
    for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = env.get(key)
        if base:
            candidate = os.path.join(base, EDGE_SUFFIX)
            if exists(candidate):
                return candidate
    return None


def browser_command(url, platform, edge_path, profile_dir):
    if platform == "win32" and edge_path:
        return [edge_path, f"--app={url}", f"--user-data-dir={profile_dir}", "--no-first-run"]
    return None


def acquire_lock(lock_path, url, **extra):
    """Create the private lock file with its content, atomically; False if one already exists.

    It is written aside and then given its name, so nobody ever reads it half made.
    """
    lock_path = Path(lock_path)
    data = {"pid": os.getpid(), "url": url, **extra}
    fd, temp = tempfile.mkstemp(prefix=lock_path.name + ".", dir=lock_path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        try:
            if os.name == "nt":
                os.rename(temp, lock_path)  # Windows never renames over a file
            else:
                os.link(temp, lock_path)
        except FileExistsError:
            return False
        except OSError:  # a disk that cannot do it: exclusive, filled right after
            return _create_in_place(lock_path, data)
        return True
    finally:
        Path(temp).unlink(missing_ok=True)


def _create_in_place(lock_path, data):
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(data))
    return True


def _system_lock(handle):
    """Exclusive lock of the system on an open file; OSError when another process has it."""
    if os.name == "nt":  # pragma: no cover - needs Windows
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def hold_instance(home):
    """A system lock kept while this process lives; None when another process has it.

    The system frees it when the process ends, however it ends. A disk that cannot lock gives
    a holder that guards nothing (`_guards` is False): that must never keep her out.
    """
    handle = None
    try:
        handle = open(Path(home) / ALIVE_NAME, "a+b")  # noqa: SIM115 - kept open
        _system_lock(handle)
        return handle
    except OSError as exc:
        busy = {errno.EACCES, errno.EAGAIN, errno.EDEADLK, getattr(errno, "EDEADLOCK", None)}
        refused = handle is not None and exc.errno in busy
        if handle is not None:
            handle.close()
        if refused:
            return None
        LOG.error("Trava do programa indisponível (%s)", type(exc).__name__)
        return io.BytesIO()


def _guards(holder):
    """True when the holder really keeps other processes out."""
    return not isinstance(holder, io.BytesIO)


def read_lock(lock_path):
    try:
        data = json.loads(Path(lock_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def release_lock(lock_path, url):
    """Remove the lock only if it is still ours."""
    data = read_lock(lock_path)
    if data is not None and data.get("url") == url:
        _remove_if_same(lock_path, data)


def _remove_if_same(lock_path, seen, wait_seconds=LOCK_WAIT_SECONDS):
    """Remove a lock only if nobody replaced it since we read it.

    Windows refuses while another click is reading it: try again, and leave it after the limit.
    """
    deadline = time.monotonic() + wait_seconds
    while read_lock(lock_path) == seen:
        try:
            Path(lock_path).unlink(missing_ok=True)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                LOG.error("A trava do programa continua em uso")
                return
            time.sleep(0.05)


def pid_running(pid):
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform == "win32":  # pragma: no cover - needs Windows
        try:
            import ctypes

            kernel = ctypes.windll.kernel32
            handle = kernel.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
            if not handle:
                return kernel.GetLastError() == 5  # access denied: the process exists
            code = ctypes.c_ulong()
            ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
            kernel.CloseHandle(handle)
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def take_instance_mutex(platform=None, kernel=None):
    """Named mutex that tells the installer the program is open (Windows only)."""
    platform = sys.platform if platform is None else platform
    if platform != "win32":
        return None
    try:
        if kernel is None:
            import ctypes

            kernel = ctypes.windll.kernel32
        return kernel.CreateMutexW(None, False, MUTEX_NAME)
    except Exception as exc:  # noqa: BLE001 - the mutex is a courtesy to the installer
        LOG.error("Marca de programa aberto indisponível (%s)", type(exc).__name__)
        return None


_LOCAL_ONLY = urllib.request.build_opener(urllib.request.ProxyHandler({}), update._NoRedirect).open


def instance_alive(url, timeout=1.5, opener=_LOCAL_ONLY):
    """True when Fotolote itself answers there: another program may have reused the port."""
    try:
        parsed = urlparse(url)
        if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port:
            return False
    except ValueError:
        return False
    found = []

    def ask():
        try:
            with opener(url, timeout=timeout) as resp:
                found.append(resp.status == 200 and PAGE_TITLE in resp.read(PAGE_HEAD_BYTES))
        except (OSError, ValueError, http.client.HTTPException):
            pass

    # The socket limit is per read; the thread bounds an answer that only trickles.
    thread = threading.Thread(target=ask, daemon=True)
    thread.start()
    thread.join(timeout)
    return bool(found) and found[0]


def _default_message_box(title, text):
    # FOTOLOTE_SEM_JANELA: automated runs must never block on a modal window
    if sys.platform == "win32" and not os.environ.get("FOTOLOTE_SEM_JANELA"):
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
            return
        except Exception as exc:  # noqa: BLE001 - a dialog must never raise
            LOG.error("Janela de aviso indisponível (%s)", type(exc).__name__)
    if sys.stderr is not None:
        print(text, file=sys.stderr)


def _default_logging_setup(log_dir):
    try:
        from . import applog
    except ImportError:
        return None
    return applog.setup_logging(log_dir)


def _stale_or_alive(
    lock_path,
    alive,
    *,
    pid_running=pid_running,
    wait_seconds=LOCK_WAIT_SECONDS,
    sleep=time.sleep,
):
    """Return the live instance URL if another copy answers; remove a dead lock.

    A lock whose process is still running and is young is a copy that is starting: wait for it
    instead of tearing its lock down (two double clicks in a row). A silent process that stays
    silent keeps its lock; the caller then reports it.
    """
    data = read_lock(lock_path)
    url = data.get("url") if data else None
    if isinstance(url, str) and alive(url):
        return url
    if isinstance(url, str) and pid_running(data.get("pid")) and _is_fresh(lock_path):
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            sleep(0.25)
            if alive(url):
                return url
            if not pid_running(data.get("pid")):
                break
        else:
            return None
    _remove_if_same(lock_path, data, wait_seconds)
    return None


def _is_fresh(lock_path):
    try:
        return 0 <= time.time() - Path(lock_path).stat().st_mtime < LOCK_FRESH_SECONDS
    except OSError:
        return False


def _hard_exit(code):  # pragma: no cover - ends the real process
    logging.shutdown()
    os._exit(code)


def _missing_screen_parts():
    """Parts of the screen that are not where the program was installed."""
    from . import web

    wanted = [web.STATIC_DIR / "index.html"]
    for folder, names in web.SCREEN_PARTS.values():
        wanted += [web.STATIC_DIR / folder / name for name in names]
    return [part for part in wanted if not part.is_file()]


def _wait_for_recordings():
    """Work that writes and did not stop in time ends by itself: ending would cut it."""
    from . import queue, web

    names = (
        web.EXPORT_THREAD_PREFIX,
        queue.THREAD_NAME,
        "fotolote-restore",  # archive: decisions being restored
        "fotolote-relink-",  # archive: photos being looked for in another folder
    )
    for thread in threading.enumerate():
        if thread is not threading.current_thread() and thread.name.startswith(names):
            thread.join()


def _end_if_stuck(seconds, hard_exit):
    """A read stuck on a disk that stopped answering must not keep the closed program alive."""
    timer = threading.Timer(seconds, hard_exit, args=(0,))
    timer.daemon = True  # an exit that goes well takes the timer with it
    timer.start()


def _watch_idle(server, idle_seconds, poll, done, clock=time.monotonic):
    """Stop the server when the page has not asked anything for `idle_seconds`.

    Without Edge the window is a plain browser tab the program cannot see closing; the page asks
    /api/update every 30 s while open, so silence means it is gone. Never while work is running.
    """
    while not done.wait(poll):
        if clock() - server.last_page_seen < idle_seconds:
            continue
        if server.busy_reason() is None:
            LOG.info("Página fechada: encerrando o programa")
            server.shutdown()
            return


def _start_idle_watch(server, idle_seconds, poll, done):
    server.last_page_seen = time.monotonic()
    threading.Thread(
        target=_watch_idle, args=(server, idle_seconds, poll, done), daemon=True
    ).start()


def _show_in_default_browser(url, open_browser, message_box):
    try:
        opened = open_browser(url)
    except Exception as exc:  # noqa: BLE001
        LOG.error("Navegador padrão não abriu (%s)", type(exc).__name__)
        opened = False
    if opened is False:
        # Never block the server on a modal window: show the address from a helper thread.
        threading.Thread(
            target=lambda: message_box("Fotolote", ADDRESS_TEXT.format(url=url)), daemon=True
        ).start()


def _open_existing(url, platform, env, paths, popen, open_browser, edge_exists, message_box):
    """A second double click: bring up a window for the copy that already runs."""
    command = browser_command(url, platform, find_edge(env, edge_exists), paths["profile"])
    if command is not None:
        try:
            popen(command)
            return
        except Exception as exc:  # noqa: BLE001
            LOG.error("Edge não abriu (%s)", type(exc).__name__)
    _show_in_default_browser(url, open_browser, message_box)


# JANELA-CEDO-BEGIN
def _launch_window(command, popen, min_seconds):
    """Start the Edge window and watch it, even while the server is not ready yet.

    Returns the process and `attach(server, on_handoff)`, to be called once the server exists.
    """
    process = popen(command)
    started = time.monotonic()
    ready = threading.Event()
    target = {}

    def watch():
        try:
            process.wait()
        except Exception:  # noqa: BLE001 - never let the watcher die loudly
            return
        lived = time.monotonic() - started  # measured before waiting for the server
        ready.wait()
        # A very quick exit means Edge handed the window to another process: keep serving,
        # and leave once the page goes quiet (JANELA-ENTREGUE).
        if lived >= min_seconds:
            target["server"].shutdown()  # before serve_forever it only makes it return at once
        else:
            target["on_handoff"]()

    def attach(server, on_handoff):
        target.update(server=server, on_handoff=on_handoff)
        ready.set()

    threading.Thread(target=watch, daemon=True).start()
    return process, attach


def _listen(port):
    """A socket already listening: the window's request waits there while the program loads."""
    listener = socket.socket()
    try:
        listener.bind(("127.0.0.1", port))
        listener.listen(128)
    except BaseException:
        listener.close()
        raise
    return listener


def _close_window(window):
    """The program will not serve this window: do not leave it waiting for ever."""
    if window is not None:
        try:
            window[0].terminate()
        except Exception as exc:  # noqa: BLE001 - the explanation still has to be shown
            LOG.error("Janela não fechou (%s)", type(exc).__name__)


# JANELA-CEDO-END


def _open_window(
    url,
    platform,
    env,
    paths,
    popen,
    open_browser,
    edge_exists,
    min_seconds,
    server,
    message_box,
    window=None,
    on_handoff=lambda: None,
):
    """`window` is the one already launched; without it, one is opened now."""
    if window is None:
        command = browser_command(url, platform, find_edge(env, edge_exists), paths["profile"])
        if command is None:
            _show_in_default_browser(url, open_browser, message_box)
            return True
        try:
            window = _launch_window(command, popen, min_seconds)
        except Exception as exc:  # noqa: BLE001 - Edge missing or blocked: use the default browser
            LOG.error("Edge não abriu (%s)", type(exc).__name__)
            _show_in_default_browser(url, open_browser, message_box)
            return True
    window[1](server, on_handoff)
    return False  # Edge window: closing it ends the program


def _leave(server, leaving):
    """The installer is running: end this process, for real, once it has closed cleanly."""
    leaving.set()
    threading.Thread(target=server.shutdown, daemon=True).start()


def _start_updater(server, paths, transport, leaving):
    """Wire the update check; only an installed (frozen) program ever uses the network."""
    try:
        if transport is _AUTO:
            transport = update.urllib_transport if frozen.is_frozen() else None
        updater = update.Updater(
            paths["lock"].parent,
            __version__,
            transport=transport,
            busy=server.busy_reason,
            stop=lambda: _leave(server, leaving),
        )
        server.updater = updater
        updater.start_check()
    except Exception as exc:  # noqa: BLE001 - updating is optional, opening is not
        LOG.error("Atualização automática indisponível (%s)", type(exc).__name__)


def main(
    argv=None,
    *,
    env=None,
    platform=None,
    home=None,
    open_browser=webbrowser.open,
    popen=None,
    message_box=_default_message_box,
    logging_setup=_default_logging_setup,
    create_server=None,
    alive=instance_alive,
    edge_exists=os.path.exists,
    edge_min_seconds=2.0,
    handoff_idle_seconds=HANDOFF_IDLE_SECONDS,
    update_transport=_AUTO,
    hard_exit=_hard_exit,
    idle_seconds=IDLE_SECONDS,
    idle_poll=IDLE_POLL_SECONDS,
    lock_wait=LOCK_WAIT_SECONDS,
):
    real_program = argv is None  # the double click, not a test or a tool calling main
    parser = argparse.ArgumentParser(prog="fotolote.launcher")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--selftest", metavar="PASTA", help="teste de fumaça sem janela")
    args = parser.parse_args(argv)
    if args.selftest:
        from . import selftest

        return selftest.run(args.selftest)
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if popen is None:
        import subprocess

        def popen(command):
            return subprocess.Popen(command, shell=False)

    paths = layout(resolve_home(env, platform, home))
    server = None
    url = None
    owns_lock = False
    holder = None
    window = None  # the Edge window launched before the server exists
    listener = None
    leaving = threading.Event()  # set once the installer was launched
    done = threading.Event()  # set when this run ends: stops the idle watcher
    try:
        for key in ("logs", "diagnostics", "cache"):
            paths[key].mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            logging_setup(paths["logs"])
        except Exception as exc:  # noqa: BLE001 - logging is optional for the photographer
            LOG.error("Registro em arquivo indisponível (%s)", type(exc).__name__)
        home_dir = paths["lock"].parent
        running = None
        deadline = time.monotonic() + lock_wait
        while holder is None:
            seen = read_lock(paths["lock"]) or {}
            if isinstance(seen.get("url"), str) and alive(seen["url"]):
                running = seen["url"]
                break
            holder = hold_instance(home_dir)
            if holder is None:  # another process: starting, recording or closing
                if time.monotonic() >= deadline:
                    message_box("Fotolote", BUSY_TEXT)
                    return 1
                time.sleep(0.25)
        if running is None and paths["lock"].exists():
            seen = read_lock(paths["lock"])
            if _guards(holder) and seen and seen.get("trava"):
                _remove_if_same(paths["lock"], seen, lock_wait)  # its maker is gone
            else:  # no system lock to trust, the previous version, or an unreadable lock
                running = _stale_or_alive(paths["lock"], alive, wait_seconds=lock_wait)
            if running is None and paths["lock"].exists():  # silent but running, or still in use
                message_box("Fotolote", BUSY_TEXT)
                return 1
        if running is None and not args.no_browser and _guards(holder):
            # Only with the system lock: then no other copy can take our place afterwards.
            token = secrets.token_urlsafe(24)
            edge = find_edge(env, edge_exists)
            if browser_command("", platform, edge, paths["profile"]) is not None:
                listener = _listen(args.port)
                url = f"http://127.0.0.1:{listener.getsockname()[1]}/?token={token}"
                command = browser_command(url, platform, edge, paths["profile"])
                try:
                    window = _launch_window(command, popen, edge_min_seconds)
                except Exception as exc:  # noqa: BLE001 - tried again once the server is up
                    LOG.error("Edge não abriu (%s)", type(exc).__name__)
        if running is None:
            missing = _missing_screen_parts()
            if missing:
                for part in missing:
                    LOG.error(
                        "Tela incompleta: falta a parte %s (%s)",
                        part.stem.replace("-", " "),
                        part.suffix[1:],
                    )
                _close_window(window)
                message_box("Fotolote", BROKEN_INSTALL_TEXT)
                return 1
            if create_server is None:
                from . import web

                create_server = web.create_server
            early = {} if listener is None else {"listener": listener, "token": token}
            server = create_server(
                paths["db"],
                paths["cache"],
                port=args.port,
                log_dir=paths["logs"],
                diagnostics_dir=paths["diagnostics"],
                **early,
            )
            url = f"{server.base_url}/?token={server.token}"
            promise = {"trava": 1} if _guards(holder) else {}
            if not acquire_lock(paths["lock"], url, **promise):
                running = _stale_or_alive(paths["lock"], alive, wait_seconds=lock_wait)
                if not running and not acquire_lock(paths["lock"], url, **promise):
                    _close_window(window)
                    message_box("Fotolote", BUSY_TEXT)
                    return 1
        if running:
            _close_window(window)  # ours would wait on a port nobody is going to serve
            if not args.no_browser:
                _open_existing(
                    running, platform, env, paths, popen, open_browser, edge_exists, message_box
                )
            return 0
        owns_lock = True
        take_instance_mutex(platform)
        _start_updater(server, paths, update_transport, leaving)
        if not args.no_browser:
            default_browser = _open_window(
                url,
                platform,
                env,
                paths,
                popen,
                open_browser,
                edge_exists,
                edge_min_seconds,
                server,
                message_box,
                window=window,
                on_handoff=lambda: _start_idle_watch(server, handoff_idle_seconds, idle_poll, done),
            )
            if default_browser:
                _start_idle_watch(server, idle_seconds, idle_poll, done)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0
    except Exception as exc:  # noqa: BLE001 - user-facing message carries no paths or traces
        LOG.error("Falha ao iniciar o programa (%s)", type(exc).__name__)
        _close_window(window)
        text = BROKEN_INSTALL_TEXT if isinstance(exc, ImportError) else START_ERROR_TEXT
        try:
            message_box("Fotolote", text)
        except Exception as exc:  # noqa: BLE001
            LOG.error("Aviso de erro não exibido (%s)", type(exc).__name__)
        return 1
    finally:
        done.set()
        if server is not None:
            try:
                server.server_close()
            finally:
                _wait_for_recordings()
        elif listener is not None:
            listener.close()
        if owns_lock:
            release_lock(paths["lock"], url)
        if leaving.is_set():
            hard_exit(0)  # no leftover thread may hold the process open under the installer
        if real_program and server is not None:
            _end_if_stuck(EXIT_GRACE_SECONDS, hard_exit)
            _HELD.append(holder)  # stays held until the process is really gone
        elif holder is not None:
            holder.close()


if __name__ == "__main__":
    raise SystemExit(main())

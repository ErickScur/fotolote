"""Keep the computer awake while the write queue runs; always released afterwards.

Windows uses `SetThreadExecutionState`, whose state belongs to the calling thread: acquire and
release must happen on the same thread (the queue thread). macOS runs `caffeinate -i -w <pid>`
without a shell. Other systems are declared unsupported (a quiet no-op). A failure to acquire
never raises: the keeper simply becomes unavailable.
"""

import os
import shutil
import subprocess
import sys
import threading

from . import applog

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
STOP_WAIT_SECONDS = 5.0


def _load_windows_function():
    """`SetThreadExecutionState` from kernel32, or None when it cannot be loaded."""
    try:
        import ctypes

        function = ctypes.windll.kernel32.SetThreadExecutionState
        function.argtypes = [ctypes.c_uint]
        function.restype = ctypes.c_uint
        return function
    except (AttributeError, OSError, ImportError):
        return None


class KeepAwake:
    """Idempotent acquire/release, usable as a context manager."""

    def __init__(
        self,
        *,
        platform=None,
        popen=None,
        which=None,
        pid=None,
        win_set_state=None,
        win_loader=None,
    ):
        self._platform = sys.platform if platform is None else platform
        self._popen = popen or subprocess.Popen
        self._which = which or shutil.which
        self._pid = os.getpid() if pid is None else pid
        self._win_set_state = win_set_state
        self._win_loader = win_loader or _load_windows_function
        self._lock = threading.Lock()
        self._active = False
        self._broken = False
        self._proc = None
        self._thread_id = None

    # -- support
    def _windows_function(self):
        if self._win_set_state is None:
            self._win_set_state = self._win_loader()
        return self._win_set_state

    def available(self):
        if self._broken:
            return False
        if self._platform == "win32":
            return self._windows_function() is not None
        if self._platform == "darwin":
            return self._which("caffeinate") is not None
        return False

    @property
    def active(self):
        return self._active

    # -- acquire / release
    def acquire(self):
        with self._lock:
            if self._active or not self.available():
                return
            try:
                if self._platform == "win32":
                    self._acquire_windows()
                else:
                    self._proc = self._popen(
                        ["caffeinate", "-i", "-w", str(self._pid)],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
            except Exception as exc:  # noqa: BLE001 - never let this take the queue down
                self._broken = True
                applog.log_event("keep_awake_failed", error=type(exc).__name__)
                return
            self._thread_id = threading.get_ident()
            self._active = True
            applog.log_event("keep_awake_on", platform=self._platform)

    def _acquire_windows(self):
        if not self._windows_function()(ES_CONTINUOUS | ES_SYSTEM_REQUIRED):
            raise OSError("SetThreadExecutionState recusado")

    def release(self):
        with self._lock:
            if not self._active:
                return
            self._active = False
            if self._platform == "win32" and self._thread_id != threading.get_ident():
                applog.log_event("keep_awake_wrong_thread")
            try:
                if self._platform == "win32":
                    self._windows_function()(ES_CONTINUOUS)
                else:
                    self._stop_process()
            except Exception as exc:  # noqa: BLE001 - releasing is best effort
                applog.log_event("keep_awake_release_failed", error=type(exc).__name__)
            finally:
                self._proc = None
                self._thread_id = None
            applog.log_event("keep_awake_off")

    def _stop_process(self):
        proc = self._proc
        if proc is None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=STOP_WAIT_SECONDS)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=STOP_WAIT_SECONDS)

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()

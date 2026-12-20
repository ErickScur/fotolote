import subprocess
import threading

import pytest

from fotolote import power


class FakeProc:
    def __init__(self, args, **kwargs):
        self.args, self.kwargs = args, kwargs
        self.terminated = self.killed = False
        self.waited = []
        self.hang = False

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        self.waited.append(timeout)
        if self.hang and not self.killed:
            raise subprocess.TimeoutExpired("caffeinate", timeout)
        return 0


class Spawner:
    def __init__(self, hang=False):
        self.procs, self.hang = [], hang

    def __call__(self, args, **kwargs):
        proc = FakeProc(args, **kwargs)
        proc.hang = self.hang
        self.procs.append(proc)
        return proc


def mac(spawner=None, which=lambda name: "/usr/bin/caffeinate", pid=4242):
    return power.KeepAwake(platform="darwin", popen=spawner or Spawner(), which=which, pid=pid)


def test_windows_sets_both_flags_in_order_and_restores_on_release():
    calls = []
    keep = power.KeepAwake(platform="win32", win_set_state=lambda flags: calls.append(flags) or 1)
    assert keep.available() is True
    keep.acquire()
    assert keep.active
    keep.release()
    assert calls == [power.ES_CONTINUOUS | power.ES_SYSTEM_REQUIRED, power.ES_CONTINUOUS]
    assert not keep.active


def test_windows_function_missing_means_unavailable():
    keep = power.KeepAwake(platform="win32", win_set_state=None, win_loader=lambda: None)
    assert keep.available() is False
    keep.acquire()  # no-op, never raises
    assert not keep.active


def test_windows_call_returning_zero_is_unavailable_not_a_crash():
    keep = power.KeepAwake(platform="win32", win_set_state=lambda flags: 0)
    keep.acquire()
    assert not keep.active and keep.available() is False


def test_windows_release_from_another_thread_still_tries_and_logs(monkeypatch):
    calls, events = [], []
    monkeypatch.setattr(power.applog, "log_event", lambda name, **kw: events.append((name, kw)))
    keep = power.KeepAwake(platform="win32", win_set_state=lambda flags: calls.append(flags) or 1)
    keep.acquire()
    worker = threading.Thread(target=keep.release)
    worker.start()
    worker.join(5)
    assert calls[-1] == power.ES_CONTINUOUS
    assert any(name == "keep_awake_wrong_thread" for name, _ in events)


def test_macos_starts_caffeinate_with_argument_list_and_stops_it():
    spawner = Spawner()
    keep = mac(spawner)
    assert keep.available() is True
    keep.acquire()
    proc = spawner.procs[0]
    assert proc.args == ["caffeinate", "-i", "-w", "4242"]
    assert proc.kwargs.get("shell") in (None, False)
    keep.release()
    assert proc.terminated and not proc.killed and proc.waited


def test_macos_kills_a_process_that_will_not_stop():
    spawner = Spawner(hang=True)
    keep = mac(spawner)
    keep.acquire()
    keep.release()
    assert spawner.procs[0].terminated and spawner.procs[0].killed


def test_macos_missing_binary_is_unavailable():
    spawner = Spawner()
    keep = mac(spawner, which=lambda name: None)
    assert keep.available() is False
    keep.acquire()
    assert spawner.procs == [] and not keep.active


def test_macos_spawn_failure_never_raises_and_turns_unavailable():
    def broken(args, **kwargs):
        raise OSError("sem permissão")

    keep = mac(broken)
    keep.acquire()
    assert not keep.active and keep.available() is False


def test_other_systems_are_unavailable_noop():
    keep = power.KeepAwake(platform="linux")
    assert keep.available() is False
    keep.acquire()
    keep.release()
    assert not keep.active


def test_release_is_idempotent_and_release_without_acquire_does_nothing():
    spawner = Spawner()
    keep = mac(spawner)
    keep.release()
    keep.acquire()
    keep.acquire()  # second acquire does not start a second process
    assert len(spawner.procs) == 1
    keep.release()
    keep.release()
    assert spawner.procs[0].waited and len(spawner.procs[0].waited) == 1


def test_context_manager_releases_even_when_the_body_raises():
    spawner = Spawner()
    keep = mac(spawner)
    with pytest.raises(RuntimeError), keep:
        assert keep.active
        raise RuntimeError("falha")
    assert spawner.procs[0].terminated and not keep.active


def test_release_failure_is_swallowed():
    class Bad(FakeProc):
        def terminate(self):
            raise OSError("já saiu")

    keep = power.KeepAwake(
        platform="darwin", popen=lambda a, **k: Bad(a), which=lambda n: "/x", pid=1
    )
    keep.acquire()
    keep.release()
    assert not keep.active


def test_defaults_build_without_touching_the_system():
    keep = power.KeepAwake()
    assert isinstance(keep.available(), bool)

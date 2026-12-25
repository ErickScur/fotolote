"""F43: one locked warnings helper, and no test or tool depending on PYTHONUTF8."""

import os
import subprocess
import sys
import threading
import warnings
from pathlib import Path

import pytest
from PIL import Image, ImageCms

from fotolote import export, inventory
from harness import gate
from photoqa import adapter, core

ROOT = Path(__file__).resolve().parents[1]


def _jpeg(path):
    exif = Image.Exif()
    exif[272] = "Sintetica"
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new("RGB", (8, 8), "gray").save(path, "JPEG", icc_profile=profile, exif=exif)
    return path


def _decoded(path):
    with core.decoded(path):
        pass


SITES = {
    "core": _decoded,
    "export": lambda path: export._inspect_large(path, (8, 8)),
    "inventory": lambda path: inventory.describe(path, path.name),
    "adapter-jpeg": lambda path: adapter.adapt_reference(path.read_bytes(), "JPEG"),
    "adapter-nef": lambda path: adapter.adapt_reference(path.read_bytes(), "NEF"),
}


def test_threads_leaving_out_of_order_keep_the_warning_filters():
    before = list(warnings.filters)
    first_in, second_in, first_out = threading.Event(), threading.Event(), threading.Event()

    def first():
        with core.guarded_warnings():
            first_in.set()
            second_in.wait(0.5)  # with the lock the second one cannot get in
        first_out.set()

    def second():
        first_in.wait(5)
        with core.guarded_warnings("ignore"):
            second_in.set()
            first_out.wait(5)  # leaves after the first: the order that corrupts

    threads = [threading.Thread(target=first), threading.Thread(target=second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    after = list(warnings.filters)
    warnings.filters[:] = before
    assert second_in.is_set() and after == before


@pytest.mark.parametrize("site", SITES)
def test_every_site_waits_for_the_same_lock(site, tmp_path):
    path = _jpeg(tmp_path / "foto.jpg")
    done = threading.Event()

    def run():
        try:
            SITES[site](path)
        except core.QAError:
            pass  # a JPEG offered as NEF is refused, after waiting
        finally:
            done.set()

    with core.guarded_warnings():
        thread = threading.Thread(target=run)
        thread.start()
        waited = not done.wait(0.5)
    thread.join(10)
    assert waited and done.is_set()


@pytest.mark.parametrize("site", ["core", "export", "inventory", "adapter-jpeg"])
def test_suspicious_file_is_still_refused(site, tmp_path, monkeypatch):
    path = _jpeg(tmp_path / "foto.jpg")
    real = Image.open

    def suspicious(*args, **kwargs):
        warnings.warn("suspicious", UserWarning, stacklevel=2)
        return real(*args, **kwargs)

    monkeypatch.setattr(Image, "open", suspicious)
    expected = UserWarning if site in {"export", "inventory"} else core.QAError
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # the site itself must turn it into an error
        with pytest.raises(expected):
            SITES[site](path)


def test_decoded_releases_the_lock_before_the_caller_works(tmp_path):
    path = _jpeg(tmp_path / "foto.jpg")
    entered = threading.Event()

    def other():
        with core.guarded_warnings():
            entered.set()

    with core.decoded(path):
        thread = threading.Thread(target=other)
        thread.start()
        free = entered.wait(5)
    thread.join(10)
    assert free


def test_adversarial_intake_cases_pass_without_utf8_mode():
    env = {**os.environ, "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0", "LC_ALL": "C"}
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "tests/test_reference_intake.py",
            "-k",
            "xmp or oversized",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stdout.decode("utf8", errors="replace")[-2000:]


def test_gate_does_not_turn_utf8_mode_on(monkeypatch):
    monkeypatch.delenv("PYTHONUTF8", raising=False)
    script = "import os; print(os.environ.get('PYTHONUTF8', 'ausente'))"
    code, output = gate._run(ROOT, [sys.executable, "-c", script])
    assert (code, output.strip()) == (0, "ausente")


@pytest.mark.parametrize(
    "name", [".github/workflows/ci.yml", ".github/workflows/release.yml", ".claude/settings.json"]
)
def test_configuration_does_not_set_utf8_mode(name):
    assert "PYTHONUTF8" not in (ROOT / name).read_text(encoding="utf8")

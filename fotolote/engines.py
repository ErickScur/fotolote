"""Isolated CPU probes. Paths and profiles are fixed by the L01 experiment."""

import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from .inventory import digest

TOOLS = Path(__file__).resolve().parents[1] / "local/L01/tools"
BINARIES = {
    "darktable": (
        "darktable",
        "darktable-cli",
        "5.6.2",
        "e94cc9aada89b5aa3572aeb3781fd2fd30a0c7b7cb658f4eacd4ad0dea6f622e",
    ),
    "rawtherapee": (
        "RawTherapee",
        "rawtherapee-cli",
        "5.13",
        "48b3483d7cb9525973a2149876f6bedaac00c7fb6b42adfc1bf5930a6467c2f4",
    ),
}
PROFILE = """[Version]
AppVersion=5.13
Version=353
[White Balance]
Enabled=true
Setting=Camera
[Color Management]
OutputProfile=RTv4_sRGB
"""


def binary(engine):
    app, name, _, _ = BINARIES[engine]
    return TOOLS / f"{app}.app/Contents/MacOS" / name


def command(engine, source, output, work, recipe="neutral"):
    if source.suffix.lower() != ".nef":
        raise ValueError("Somente sensor NEF")
    if engine == "rawpy":
        return [
            sys.executable,
            "-I",
            str(Path(__file__).with_name("raw.py").resolve()),
            str(source),
            str(output),
            recipe,
        ]
    if engine == "rawtherapee":
        return [
            str(binary(engine)),
            "-O",
            str(output),
            "-p",
            str(work / "camera.pp3"),
            "-t",
            "-b16",
            "-c",
            str(source),
        ]
    if engine != "darktable":
        raise ValueError("Motor desconhecido")
    return [
        str(binary(engine)),
        str(source),
        str(output),
        "--icc-type",
        "SRGB",
        "--apply-custom-presets",
        "false",
        "--core",
        "--disable-opencl",
        "--configdir",
        str(work / "config"),
        "--cachedir",
        str(work / "cache"),
        "--tmpdir",
        str(work / "tmp"),
        "--library",
        ":memory:",
        "--conf",
        "write_sidecar_files=never",
        "--conf",
        "plugins/imageio/format/tiff/bpp=16",
        "--conf",
        "plugins/imageio/format/tiff/compress=0",
        "--conf",
        "plugins/darkroom/workflow=scene-referred (sigmoid)",
    ]


def environment(work):
    for sub in ("tmp", "config", "cache", "data"):
        (work / sub).mkdir(exist_ok=True)
    return {
        **{k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ},
        "PATH": os.defpath,
        "HOME": str(work),
        "USERPROFILE": str(work),
        "TMPDIR": str(work / "tmp"),
        "TMP": str(work / "tmp"),
        "TEMP": str(work / "tmp"),
        "XDG_CONFIG_HOME": str(work / "config"),
        "XDG_CACHE_HOME": str(work / "cache"),
        "XDG_DATA_HOME": str(work / "data"),
        "RT_SETTINGS": str(work / "config"),
        "RT_CACHE": str(work / "cache"),
        "OMP_NUM_THREADS": "4",
        "LC_ALL": "C",
    }


def measure(args, work):
    env = environment(work)
    rss = None
    stats = work / "memory.txt"
    if sys.platform == "darwin":
        args = ["/usr/bin/time", "-l", "-o", str(stats), *args]
    start = time.perf_counter()
    with subprocess.Popen(
        args,
        cwd=work,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=os.name == "posix",
    ) as process:
        try:
            code = process.wait(timeout=180)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
            raise
    seconds = time.perf_counter() - start
    if code:
        raise subprocess.CalledProcessError(code, args)
    if sys.platform == "darwin":
        matched = re.search(r"(\d+)\s+maximum resident set size", stats.read_text())
        if not matched:
            raise ValueError("RSS ausente")
        rss = int(matched[1])
    return {"seconds": round(seconds, 4), "rss_bytes": rss}


def render(engine, source, work, recipe):
    work.mkdir(mode=0o700)
    if engine in BINARIES and digest(binary(engine)) != BINARIES[engine][3]:
        raise ValueError("Versão do motor divergente")
    if engine == "rawtherapee":
        (work / "camera.pp3").write_text(PROFILE, encoding="utf8")
    runs = []
    for index in (1, 2):
        output = work / f"render{index}.tif"
        args = command(engine, source, output, work, recipe)
        runs.append(measure(args, work))
        if not output.is_file() or output.is_symlink():
            raise ValueError("Saída ausente")
    return runs

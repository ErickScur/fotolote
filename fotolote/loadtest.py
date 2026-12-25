"""Synthetic load rehearsal for F08 and F43.

Measures coordination, database, writes, time per export stage and peak memory with generated
JPEGs (small, or 24 MP with --24mp). It does not measure RAW development nor the target machine.
Usage:
    uv run --frozen python -m fotolote.loadtest --sizes 50 500 2000 --out NEW_FOLDER
    uv run --frozen python -m fotolote.loadtest --sizes 20 --24mp --out NEW_FOLDER
"""

import argparse
import ctypes
import hashlib
import json
import platform
import re
import sys
import time
from contextlib import closing, contextmanager
from pathlib import Path

import numpy as np
from PIL import Image

from fotolote import export, preview, session, tone

try:
    import resource
except ImportError:  # pragma: no cover - Windows has no resource module
    resource = None

NATURE = (
    "sintetico: mede coordenacao, banco e escrita; nao mede revelacao de RAW nem a maquina alvo"
)
PREVIEW_SAMPLE = 20
HASH_SAMPLE = 20
SIZE = (480, 320)
LARGE_SIZE = (6000, 4000)  # 24 MP
STRIP_ROWS = 256  # the generator must not set the memory peak we are measuring
STAGES = ("ler", "filtros", "codificar", "conferir", "gravar")
CAMERAS = (
    ("NIKON CORPORATION", "NIKON D7000", "SERIAL-A"),
    ("NIKON CORPORATION", "NIKON D750", "SERIAL-B"),
)
TEMP_PATTERN = re.compile(r"^\.fotolote-[0-9a-f]{32}\.part$")


class _NoFaces:
    available = True

    def detect(self, linear):
        return []


class _MemoryCounters(ctypes.Structure):
    """PROCESS_MEMORY_COUNTERS of the Windows API."""

    _fields_ = [("cb", ctypes.c_uint32), ("PageFaultCount", ctypes.c_uint32)] + [
        (name, ctypes.c_size_t)
        for name in (
            "PeakWorkingSetSize",
            "WorkingSetSize",
            "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage",
            "QuotaNonPagedPoolUsage",
            "PagefileUsage",
            "PeakPagefileUsage",
        )
    ]


def _windows_peak_bytes():
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        current, info = kernel.GetCurrentProcess, kernel.K32GetProcessMemoryInfo
        current.argtypes, current.restype = [], ctypes.c_void_p
        info.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MemoryCounters), ctypes.c_uint32]
        info.restype = ctypes.c_int
        counters = _MemoryCounters(cb=ctypes.sizeof(_MemoryCounters))
        if not info(current(), ctypes.byref(counters), counters.cb):
            return None
    except (OSError, AttributeError):
        return None
    return int(counters.PeakWorkingSetSize)


def peak_memory_bytes():
    """Peak resident memory of this process in bytes, or None where unavailable."""
    if sys.platform == "win32":
        return _windows_peak_bytes()
    if resource is None:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak if sys.platform == "darwin" else peak * 1024)


def _write_photo(path, index, total, seed, size):
    """One JPEG; light level changes by block so a few groups form."""
    rng = np.random.default_rng(seed * 1_000_003 + index)
    width, height = size
    block = index * 5 // max(total, 1)
    level = 50 + block * 30
    xs = np.arange(width)
    pixels = np.empty((height, width, 3), dtype=np.uint8)
    for top in range(0, height, STRIP_ROWS):
        ys = np.arange(top, min(top + STRIP_ROWS, height))[:, None]
        red = np.broadcast_to(level + xs * 90 // width, (len(ys), width))
        green = np.broadcast_to(level + ys * 70 // height, (len(ys), width))
        blue = np.broadcast_to(level + 40 - xs * 30 // width, (len(ys), width))
        base = np.stack([red, green, blue], axis=-1)
        noise = rng.integers(-6, 7, size=base.shape)
        pixels[top : top + len(ys)] = np.clip(base + noise, 0, 255)
    make, model, serial = CAMERAS[index % 2]
    exif = Image.Exif()
    exif[271], exif[272] = make, model
    seconds = index * 3
    stamp = f"2026:06:15 {18 + seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
    exif.get_ifd(34665).update({36867: stamp, 34855: 400, 40961: 1, 42033: serial})
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=90, subsampling=0)


def _timed(times, name, func, *args, **kwargs):
    started = time.perf_counter()
    try:
        return func(*args, **kwargs)
    finally:
        times[name] = round(time.perf_counter() - started, 4)


@contextmanager
def _stage_meter(samples):
    """Time export stages from outside, one sample per finished photo; restores on exit."""
    open_photo = {"ler": 0.0, "conferir": 0.0}
    originals = {}

    def wrap(name, done, start=None):
        original = originals[name] = getattr(export, name)

        def timed(*args, **kwargs):
            if start is not None:
                start()
            started = time.perf_counter()
            result = original(*args, **kwargs)
            done(time.perf_counter() - started)
            return result

        setattr(export, name, timed)

    def add(stage):
        return lambda seconds: open_photo.__setitem__(stage, open_photo[stage] + seconds)

    def rendered(seconds):
        samples["ler"].append(open_photo["ler"])
        samples["filtros"].append(seconds - open_photo["ler"])
        open_photo["ler"] = 0.0

    def encoded(seconds):
        samples["codificar"].append(seconds)

    def writing():
        open_photo["conferir"] = 0.0  # a hash taken outside the write is not its check

    def written(seconds):
        samples["conferir"].append(open_photo["conferir"])
        samples["gravar"].append(seconds - open_photo["conferir"])

    try:
        wrap("load_full_linear", add("ler"))
        wrap("render_linear", rendered)
        wrap("encode_jpeg", encoded)
        wrap("validate_output", add("conferir"))
        wrap("_sha256_file", add("conferir"))
        wrap("_write_safely", written, writing)
        yield
    finally:
        for name, original in originals.items():
            setattr(export, name, original)


def _stage_stats(values):
    """Median, 95th percentile and total, in seconds, of one stage over the photos."""
    if not values:
        return {"fotos": 0, "mediana": None, "p95": None, "total": 0}
    median, p95 = np.percentile(values, [50, 95])
    return {
        "fotos": len(values),
        "mediana": round(float(median), 4),
        "p95": round(float(p95), 4),
        "total": round(float(sum(values)), 4),
    }


def _sample_hashes(folder):
    files = sorted(p for p in folder.iterdir() if p.is_file())
    step = max(1, len(files) // HASH_SAMPLE)
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files[::step]}


def _tree_bytes(folder):
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file()) if folder.exists() else 0


def _snapshot(folder):
    return {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in folder.iterdir()}


class _CountingRender:
    def __init__(self, on_call=None):
        self.calls = 0
        self.on_call = on_call

    def __call__(self, path, kind, controls):
        self.calls += 1
        if self.on_call is not None:
            self.on_call(self.calls)
        return export.render_linear(path, kind, controls)


def _generate(source, n, seed, size):
    source.mkdir(parents=True)
    for index in range(n):
        _write_photo(source / f"IMG_{index:05d}.jpg", index, n, seed, size)


def _preview_sample(cache, source, photos, controls):
    step = max(1, len(photos) // PREVIEW_SAMPLE)
    for photo in photos[::step][:PREVIEW_SAMPLE]:
        path = source / photo["rel_path"]
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        cache.get_preview(source, photo["rel_path"], photo["kind"], sha, controls)


def _export_with_interruption(rev, dest, n, times):
    control = export.ExportControl()
    half = max(1, n // 2)
    first_render = _CountingRender(lambda calls: control.cancel() if calls == half else None)
    first = _timed(
        times,
        "exportar_parte_1",
        export.run_export,
        rev,
        dest,
        profile="pen_drive",
        control=control,
        render=first_render,
    )
    second_render = _CountingRender()
    final = _timed(
        times,
        "exportar_parte_2",
        export.run_export,
        rev,
        dest,
        profile="pen_drive",
        render=second_render,
    )
    return first, final


def _run_size(n, out_dir, seed, size):
    times = {}
    stages = {name: [] for name in STAGES}
    source = out_dir / f"origem-{n}"
    dest = out_dir / f"entrega-{n}"
    state_dir = out_dir / f"estado-{n}"
    _timed(times, "gerar", _generate, source, n, seed, size)
    dest.mkdir()
    before_hashes = _sample_hashes(source)
    db_path = state_dir / "revisao.sqlite"
    rev = _timed(
        times, "criar_sessao", session.create_session, db_path, source, detector=_NoFaces()
    )
    with closing(rev):
        state = _timed(times, "estado_1", rev.get_state)
        _timed(times, "estado_2", rev.get_state)
        biggest = max(state["groups"], key=lambda g: len(g["member_ids"]), default=None)
        controls = {**tone.neutral(), "exposure_ev": 0.3}
        if biggest is not None:
            _timed(times, "aplicar_grupo", rev.apply_group_controls, biggest["id"], controls)
        else:  # pragma: no cover - only without any readable photo
            times["aplicar_grupo"] = 0.0

        def approve_all():
            for photo in rev.get_state()["photos"]:
                if photo["readable"]:
                    rev.set_approval(photo["id"], "approved")

        _timed(times, "aprovar_todas", approve_all)
        final_state = rev.get_state()
        cache = preview.ProxyCache(state_dir / "previas", source_dir=source)
        _timed(
            times,
            "previas_amostra",
            _preview_sample,
            cache,
            source,
            final_state["photos"],
            controls,
        )
        with _stage_meter(stages):
            first, final = _export_with_interruption(rev, dest, n, times)
        rerun_render = _CountingRender()
        before = _snapshot(dest)
        _timed(
            times,
            "reexecucao",
            export.run_export,
            rev,
            dest,
            profile="pen_drive",
            render=rerun_render,
        )
        changed = sum(1 for name, meta in _snapshot(dest).items() if before.get(name) != meta)
        cache_bytes = cache.stats()["bytes"]
        summary = final_state["summary"]
        names = [p.name for p in dest.iterdir()]
    delivered = [name for name in names if not TEMP_PATTERN.match(name)]
    counts = {
        "fontes": summary["total_photos"],
        "aprovadas": summary["approved_photos"],
        "entregues": len([name for name in delivered if name.lower().endswith(".jpg")]),
        "duplicados": len(delivered) - len({name.casefold() for name in delivered}),
        "temporarios": len(names) - len(delivered),
        "regravados_na_reexecucao": rerun_render.calls + changed,
        "pendentes_apos_parte_1": n - first["summary"]["exported"],
        "estado_final": final["state"],
    }
    unchanged = _sample_hashes(source) == before_hashes
    reconciled = (
        counts["fontes"] == counts["aprovadas"] == counts["entregues"] == n
        and counts["duplicados"] == 0
        and counts["temporarios"] == 0
        and counts["regravados_na_reexecucao"] == 0
        and final["state"] == "concluida"
        and unchanged
    )
    export_seconds = times["exportar_parte_1"] + times["exportar_parte_2"]
    return {
        "n": n,
        "tempos_s": times,
        "etapas_por_foto_s": {name: _stage_stats(values) for name, values in stages.items()},
        "fotos_por_s_exportacao": round(n / export_seconds, 2) if export_seconds else 0.0,
        "pico_memoria_bytes": peak_memory_bytes(),
        "bytes": {
            "banco": _tree_bytes(state_dir) - cache_bytes,
            "cache": cache_bytes,
            "entrega": _tree_bytes(dest),
        },
        "contagens": counts,
        "origem_inalterada": unchanged,
        "conciliado": bool(reconciled),
    }


def _prepare_out(out_dir):
    out = Path(out_dir)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError("A pasta de saída precisa não existir ou estar vazia.")
    return out


def run(sizes, out_dir, *, seed=1, large=False):
    """Run the rehearsal for each size and write `relatorio.json` (exclusive creation)."""
    wanted = list(sizes)
    if not wanted or any(isinstance(n, bool) or not isinstance(n, int) or n < 1 for n in wanted):
        raise ValueError("Informe tamanhos inteiros maiores que zero.")
    out = _prepare_out(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    size = LARGE_SIZE if large else SIZE
    entries = []
    for n in wanted:
        print(f"ensaio com {n} fotos...", file=sys.stderr, flush=True)
        entries.append(_run_size(n, out, seed, size))
    report = {
        "natureza": NATURE,
        "semente": seed,
        "foto": {"largura": size[0], "altura": size[1]},
        "plataforma": {
            "sistema": platform.system(),
            "arquitetura": platform.machine(),
            "python": platform.python_version(),
        },
        "pico_memoria_nota": "pico acumulado do processo ate o fim de cada tamanho",
        "tamanhos": entries,
        "conciliado": all(entry["conciliado"] for entry in entries),
    }
    with open(out / "relatorio.json", "x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(prog="fotolote.loadtest", description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", required=True)
    parser.add_argument("--out", required=True, help="new or empty folder for the rehearsal")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--24mp", dest="large", action="store_true", help="24 MP photos")
    args = parser.parse_args(argv)
    try:
        report = run(args.sizes, args.out, seed=args.seed, large=args.large)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    brief = {
        "conciliado": report["conciliado"],
        "natureza": report["natureza"],
        "tamanhos": [
            {
                "n": e["n"],
                "conciliado": e["conciliado"],
                "fotos_por_s_exportacao": e["fotos_por_s_exportacao"],
                "pico_memoria_bytes": e["pico_memoria_bytes"],
                "etapas_por_foto_s": e["etapas_por_foto_s"],
            }
            for e in report["tamanhos"]
        ],
    }
    print(json.dumps(brief, ensure_ascii=False))
    return 0 if report["conciliado"] else 1


if __name__ == "__main__":
    sys.exit(main())

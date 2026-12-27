"""F80: how long she waits at each moment, measured on the real screen in Edge.

Usage:
    uv run --frozen python scripts/desempenho.py --saida NEW_FOLDER [--so CASE]... [--so-servidor]
    uv run --frozen python scripts/desempenho.py --saida NEW_FOLDER --programa PATH_OF_BUILT_EXE
    uv run --frozen python scripts/desempenho.py comparar BEFORE AFTER

Only synthetic photos, a new database and cache, a throwaway Edge profile. One measurement at a
time on the machine. The report holds no path, user name nor machine name (I13).
"""

import argparse
import base64
import contextlib
import io
import itertools
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

LARGE_SIZE = (6000, 4000)
REPORT_NAME = "desempenho.json"
LOCK_PATH = Path(tempfile.gettempdir()) / "fotolote-desempenho.lock"
VARIATION = 0.10  # two rounds of the same program differ by up to this
STAGE_NAMES = ("ler", "calcular", "codificar")


# ------------------------------------------------------------------ one measurement at a time
@contextlib.contextmanager
def trava(path=LOCK_PATH, wait=True):
    """An exclusive lock of the system: a second measurement waits; dying frees it."""
    with open(path, "a+b") as handle:
        while True:
            try:
                _lock(handle)
                break
            except OSError:
                if not wait:
                    raise
                time.sleep(0.1)
        try:
            yield
        finally:
            _unlock(handle)


def _lock(handle):
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(handle):
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


# ------------------------------------------------------------------ pure rules of the ruler
def percentile(values, q):
    ordered = sorted(values)
    at = (len(ordered) - 1) * q / 100
    low = int(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def stats(samples):
    if not samples:
        return {"mediana_ms": None, "p95_ms": None, "repeticoes": 0, "amostras_ms": []}
    return {
        "mediana_ms": round(percentile(samples, 50), 1),
        "p95_ms": round(percentile(samples, 95), 1),
        "repeticoes": len(samples),
        "amostras_ms": [round(value, 1) for value in samples],
    }


def median_of(values):
    values = [value for value in values if value is not None]
    return round(percentile(values, 50), 1) if values else None


def final_change(changes):
    """The picture that stays: the first sharp one among the last run of identical pixels."""
    if not changes:
        return None
    start = len(changes) - 1
    while start and changes[start - 1]["sig"] == changes[-1]["sig"]:
        start -= 1
    run = changes[start:]
    return next((change for change in run if not change.get("leve")), run[0])


def drag_delays(inputs, pictures):
    """For each picture, the time since the movement that asked for that position."""
    delays = []
    for shown_at, value in pictures:
        asked = [t for t, v in inputs if t <= shown_at and abs(v - value) < 1e-6]
        if asked:
            delays.append(shown_at - asked[-1])
    return delays


def comparar(before, after, variation=VARIATION):
    """One line per case in both; a difference inside the variation between rounds is "igual"."""
    lines = []
    for name, old in before.get("casos", {}).items():
        new = after.get("casos", {}).get(name)
        if not new or old.get("mediana_ms") is None or new.get("mediana_ms") is None:
            continue
        first, second = old["mediana_ms"], new["mediana_ms"]
        spread = sum(
            percentile(s, 75) - percentile(s, 25)
            for s in (old.get("amostras_ms"), new.get("amostras_ms"))
            if s
        )
        noise = max(first * variation, spread / 2)
        difference = second - first
        word = "igual" if abs(difference) <= noise else "perda" if difference > 0 else "ganho"
        lines.append(
            {
                "caso": name,
                "antes_ms": first,
                "depois_ms": second,
                "diferenca_pct": round(difference / first * 100, 1) if first else None,
                "resultado": word,
            }
        )
    return lines


# ------------------------------------------------------------------ minimal WebSocket (RFC 6455)
def encode_frame(opcode, payload, mask=None):
    mask = os.urandom(4) if mask is None else mask
    head = bytearray([0x80 | opcode])
    length = len(payload)
    if length < 126:
        head.append(0x80 | length)
    elif length < 65536:
        head.append(0x80 | 126)
        head += length.to_bytes(2, "big")
    else:
        head.append(0x80 | 127)
        head += length.to_bytes(8, "big")
    repeated = (mask * (length // 4 + 1))[:length]
    masked = int.from_bytes(payload, "little") ^ int.from_bytes(repeated, "little")
    return bytes(head) + mask + masked.to_bytes(length, "little")


def decode_frame(read):
    """(final, opcode, payload) of one frame; `read(n)` gives exactly n bytes."""
    first, second = read(2)
    length = second & 0x7F
    if length == 126:
        length = int.from_bytes(read(2), "big")
    elif length == 127:
        length = int.from_bytes(read(8), "big")
    mask = read(4) if second & 0x80 else None
    payload = read(length)
    if mask:
        repeated = (mask * (length // 4 + 1))[:length]
        value = int.from_bytes(payload, "little") ^ int.from_bytes(repeated, "little")
        payload = value.to_bytes(length, "little")
    return bool(first & 0x80), first & 0x0F, payload


# ------------------------------------------------------------------ the machine
def free_memory_mb():
    state = _memory_status()
    return None if state is None else state[1] // 2**20


def _memory_status():
    if sys.platform != "win32":
        return None
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
            (name, ctypes.c_uint64) for name in ("total", "free", "a", "b", "c", "d", "e")
        ]

    status = Status(length=ctypes.sizeof(Status))
    ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status))
    return status.total, status.free


def _processor():
    import platform

    if sys.platform == "win32":
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        ) as key:
            return winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    return platform.processor() or platform.machine()


POWER_PLANS = {  # only the standard names: a plan she named herself stays out of the report
    "381b4222-f694-41f0-9685-ff5bb260df2e": "Equilibrado",
    "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c": "Alto desempenho",
    "a1841308-3541-4fab-bc81-f71556f20b4a": "Economia",
    "e9a42b02-d5df-448d-aa00-03f14749eb61": "Desempenho máximo",
}


def _power_plan():
    if sys.platform != "win32":
        return None
    try:
        out = subprocess.run(
            ["powercfg", "/getactivescheme"], capture_output=True, check=False, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = out.stdout.decode("ascii", "ignore").lower()
    return next((name for guid, name in POWER_PLANS.items() if guid in text), "outro")


def environment(program):
    import platform

    from fotolote.version import __version__

    commit = None
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        out = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            check=False,
        )
        commit = out.stdout.decode("ascii", "ignore").strip() or None
    memory = _memory_status()
    return {
        "programa": {"versao": __version__, "commit": commit, "montado": bool(program)},
        "maquina": {
            "sistema": f"{platform.system()} {platform.release()}",
            "processador": _processor(),
            "nucleos_logicos": os.cpu_count(),
            "memoria_total_mb": None if memory is None else memory[0] // 2**20,
            "memoria_livre_mb": free_memory_mb(),
            "plano_de_energia": _power_plan(),
        },
    }


# ------------------------------------------------------------------ synthetic photos
def make_photos(folder, count, size, seed=80, first=0):
    from fotolote import loadtest

    folder.mkdir(parents=True, exist_ok=True)
    for index in range(first, first + count):
        loadtest._write_photo(folder / f"IMG_{index:05d}.jpg", index, first + count, seed, size)
    return folder


# ------------------------------------------------------------------ server only, by function
def _inner(module, name):
    """An internal function, or None once a later wave renames it (the stage goes empty)."""
    import importlib

    return getattr(importlib.import_module(f"fotolote.{module}"), name, None)


def _controls(rep, full):
    from fotolote import tone

    controls = tone.normalize_controls(
        {
            **tone.neutral(),
            "exposure_ev": round(0.15 + rep * 0.05, 2),
            "highlights": -0.3,
            "shadows": 0.3,
            "temperature": 0.1,
            "contrast": 0.2,
        }
    )
    if not full:  # the slider draft: no noise reduction nor sharpening
        controls = {**tone.without_detail(controls), "denoise": 0.0, "sharpen": 0.0}
    return controls


def _timed(times, name, call):
    started = time.perf_counter()
    result = call()
    times.setdefault(name, []).append((time.perf_counter() - started) * 1000)
    return result


def _develop(encode, apply, linear, controls):
    return encode(apply(linear, controls))


def _preview_case(context, reps, *, side, native, full, cold):
    """Read, develop and encode the screen picture (1024) or the zoom picture (2400)."""
    load, encode, apply = (
        _inner("preview", "_load_proxy_linear"),
        _inner("preview", "encode"),
        _inner("tone", "apply"),
    )
    if not (load and encode and apply):
        return [], {name: None for name in STAGE_NAMES}
    photo = context.one_photo()
    linear = None if cold else load(photo, "jpeg", side, native=native)
    samples, times = [], {}
    for rep in range(reps + 1):
        row = {}
        if cold:
            linear = _timed(row, "ler", partial(load, photo, "jpeg", side, native=native))
        controls = _controls(rep, full)
        image = _timed(row, "calcular", partial(_develop, encode, apply, linear, controls))
        buffer = io.BytesIO()
        _timed(row, "codificar", partial(image.save, buffer, "JPEG", quality=92, subsampling=0))
        if rep:  # the first one warms up
            samples.append(sum(values[0] for values in row.values()))
            for name, values in row.items():
                times.setdefault(name, []).extend(values)
    return samples, {name: median_of(times.get(name, [])) for name in STAGE_NAMES}


def _crop_case(context, reps, *, cold):
    """A 1200x800 piece at 100%: read the full photo (cold), develop the piece, encode PNG."""
    load, pack, unpack, strips, encode = (
        _inner("export", "load_full_linear"),
        _inner("preview", "_pack"),
        _inner("preview", "_unpack"),
        _inner("preview", "_apply_strips"),
        _inner("preview", "encode"),
    )
    if not (load and pack and unpack and strips and encode):
        return [], {name: None for name in STAGE_NAMES}
    photo = context.one_photo()

    def read():
        return pack(load(photo, "jpeg"))

    base = None if cold else read()
    samples, times = [], {}
    for rep in range(reps + 1):
        row = {}
        if cold:
            base = _timed(row, "ler", read)
        codes, top = base
        height, width = codes.shape[:2]
        piece = codes[height // 4 : height // 4 + 800, width // 4 : width // 4 + 1200]
        controls = _controls(rep, True)
        image = _timed(
            row, "calcular", partial(_develop, encode, strips, unpack(piece, top), controls)
        )
        buffer = io.BytesIO()
        _timed(row, "codificar", partial(image.save, buffer, "PNG", compress_level=0))
        if rep:
            samples.append(sum(values[0] for values in row.values()))
            for name, values in row.items():
                times.setdefault(name, []).extend(values)
    return samples, {name: median_of(times.get(name, [])) for name in STAGE_NAMES}


def _case(function, **kwargs):
    return lambda context, reps: function(context, reps, **kwargs)


SERVER_CASES = {
    "controle": _case(_preview_case, side=1024, native=False, full=False, cold=False),
    "soltar": _case(_preview_case, side=1024, native=False, full=True, cold=False),
    "zoom-frio": _case(_preview_case, side=2400, native=True, full=True, cold=True),
    "zoom-ajuste": _case(_preview_case, side=2400, native=True, full=True, cold=False),
    "cem-frio": _case(_crop_case, cold=True),
    "cem-ajuste": _case(_crop_case, cold=False),
    "foto-fria": _case(_preview_case, side=1024, native=False, full=True, cold=True),
}


class Context:
    """What one run creates: the work folder, the synthetic photos and what must be closed."""

    def __init__(self, work, size=LARGE_SIZE, program=None):
        self.work, self.size, self.program = work, size, program
        self.closers = []
        self._one = None

    def one_photo(self):
        if self._one is None:
            self._one = make_photos(self.work / "uma", 1, self.size) / "IMG_00000.jpg"
        return self._one

    def close(self):
        while self.closers:
            with contextlib.suppress(Exception):
                self.closers.pop()()


def measure_server(context, names, reps):
    cases = {}
    for name in names:
        print(f"servidor: {name}...", file=sys.stderr, flush=True)
        try:
            samples, stages = SERVER_CASES[name](context, reps)
            cases[name] = {"modo": "servidor", **stats(samples), "etapas": stages}
        except Exception as exc:  # noqa: BLE001 - one broken case never loses the others
            cases[name] = {"modo": "servidor", "erro": type(exc).__name__}
    return cases


# ------------------------------------------------------------------ the probe inside the page
# It uses only what she and the browser see (elements, requests, input events), never a
# function of the screen's code, and serves a picture in an <img> as well as one on a <canvas>.
PROBE = r"""
(function () {
  if (window.__regua) return;
  const R = window.__regua = {eventos: [], mudancas: [], quadros: null};
  const urls = new Map();
  const now = () => performance.now();
  let pending = 0, waiting = 0, lastActivity = now(), canvasId = 0;
  const PANES = {antes: '.pan-viewport[data-pane="before"]',
    depois: '.pan-viewport[data-pane="after"]', cem: '#loupe-view'};
  const seen = {};

  const realFetch = window.fetch;
  window.fetch = function (input, options) {
    const url = String(input && input.url || input);
    if (!/\/(preview|recorte)(\?|\/|$)/.test(url)) return realFetch.apply(this, arguments);
    let body = {};
    try { body = JSON.parse((options && options.body) || "{}"); } catch (_e) { }
    const found = url.match(/\/(?:preview|photos)\/([A-Za-z0-9_]+)/);
    const p = {t0: now(), leve: body.ultimo_vale === true && url.indexOf("/preview/") >= 0,
      controles: body.controls || null, foto: found ? found[1] : null};
    pending += 1;
    lastActivity = p.t0;
    const over = () => { pending -= 1; lastActivity = now(); };
    return realFetch.apply(this, arguments).then(function (answer) {
      p.t1 = now();
      const blob = answer.blob.bind(answer);
      answer.blob = () => blob().then(function (data) {
        p.t2 = now();
        data.__regua = p;
        return data;
      });
      over();
      return answer;
    }, function (error) { over(); throw error; });
  };
  const create = URL.createObjectURL;
  URL.createObjectURL = function (blob) {
    const url = create.apply(URL, arguments);
    if (blob && blob.__regua) urls.set(url, blob.__regua);
    return url;
  };
  const decode = HTMLImageElement.prototype.decode;
  HTMLImageElement.prototype.decode = function () {
    const src = this.src, start = now();
    return decode.apply(this, arguments).then(function (value) {
      const p = urls.get(src);
      if (p && p.d0 === undefined) { p.d0 = start; p.d1 = now(); }
      return value;
    });
  };

  /* canvas: keep what was drawn readable and count the drawings */
  const getContext = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (kind, options) {
    if (/webgl/.test(kind)) {
      options = Object.assign({}, options, {preserveDrawingBuffer: true});
    }
    return getContext.call(this, kind, options);
  };
  function counted(type, names) {
    if (!type) return;
    names.forEach(function (name) {
      const real = type.prototype[name];
      if (!real) return;
      type.prototype[name] = function () {
        if (this.canvas) this.canvas.__desenhos = (this.canvas.__desenhos || 0) + 1;
        return real.apply(this, arguments);
      };
    });
  }
  counted(window.WebGL2RenderingContext, ["drawArrays", "drawElements", "blitFramebuffer"]);
  counted(window.WebGLRenderingContext, ["drawArrays", "drawElements"]);
  counted(window.CanvasRenderingContext2D, ["drawImage", "putImageData"]);
  counted(window.ImageBitmapRenderingContext, ["transferFromImageBitmap"]);

  ["pointerdown", "pointerup", "keydown", "input", "wheel"].forEach(function (name) {
    window.addEventListener(name, function (ev) {
      const t = ev.target || {};
      R.eventos.push({t: ev.timeStamp, tipo: name, id: t.id || "",
        v: name === "input" ? parseFloat(t.value) : null});
      lastActivity = now();
    }, {capture: true, passive: true});
  });

  function visible(el) {
    if (!el) return false;
    const box = el.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && getComputedStyle(el).visibility !== "hidden";
  }
  R.visivel = (selector) => visible(document.querySelector(selector));

  function shown(port) {
    let found = null;
    port.querySelectorAll("img, canvas").forEach(function (el) {
      if (!visible(el)) return;
      if (el.tagName === "IMG") {
        if (el.getAttribute("src") && el.complete && el.naturalWidth > 0) found = el;
      } else if (el.__desenhos) {
        found = el;
      }
    });
    return found;
  }

  const sample = document.createElement("canvas");
  sample.width = sample.height = 64;
  let pen = null;
  /* a hash of four pieces at their own size: noise and sharpening change it */
  function signature(el, w, h) {
    if (!pen) pen = getContext.call(sample, "2d", {willReadFrequently: true});
    let hash = 2166136261;
    [[0.5, 0.5], [0.25, 0.25], [0.75, 0.35], [0.35, 0.75]].forEach(function (at) {
      pen.clearRect(0, 0, 64, 64);
      pen.drawImage(el, Math.max(0, Math.round(w * at[0] - 32)),
        Math.max(0, Math.round(h * at[1] - 32)), 64, 64, 0, 0, 64, 64);
      const data = pen.getImageData(0, 0, 64, 64).data;
      for (let i = 0; i < data.length; i += 1) hash = Math.imul(hash ^ data[i], 16777619);
    });
    return w + "x" + h + ":" + (hash >>> 0);
  }

  function afterPaint(run) {
    const channel = new MessageChannel();
    channel.port1.onmessage = run;
    channel.port2.postMessage(0);
  }

  function watch(stamp) {
    if (R.quadros) R.quadros.push(stamp);
    Object.keys(PANES).forEach(function (pane) {
      const port = document.querySelector(PANES[pane]);
      const el = port && visible(port) ? shown(port) : null;
      if (!el) { seen[pane] = null; return; }
      const img = el.tagName === "IMG";
      if (!img && !el.__id) el.__id = ++canvasId;
      const key = img ? el.src : el.__id + ":" + el.__desenhos;
      if (seen[pane] === key) return;
      seen[pane] = key;
      const p = img ? urls.get(el.src) : null;
      const slider = document.getElementById("ctrl-exposure");
      const change = {painel: pane, w: img ? el.naturalWidth : el.width,
        h: img ? el.naturalHeight : el.height, prov: el.classList.contains("provisional"),
        leve: p ? p.leve : false, pedido: p || null,
        valor: p ? (p.controles && p.controles.exposure_ev)
          : (slider ? parseFloat(slider.value) : null)};
      waiting += 1;
      lastActivity = now();
      afterPaint(function () {
        waiting -= 1;
        change.t = now();
        try { change.sig = signature(el, change.w, change.h); } catch (_e) { change.sig = key; }
        R.mudancas.push(change);
      });
    });
    requestAnimationFrame(watch);
  }
  requestAnimationFrame(watch);

  R.zerar = function () { R.eventos = []; R.mudancas = []; return now(); };
  /* resolves with the time of the first painted frame in which `test` holds */
  R.ate = function (test, limit) {
    const end = now() + limit;
    return new Promise(function (resolve, reject) {
      (function look() {
        let ok = false;
        try { ok = test(); } catch (_e) { }
        if (ok) { afterPaint(() => resolve(now())); return; }
        if (now() > end) { reject(new Error("tempo esgotado")); return; }
        requestAnimationFrame(look);
      })();
    });
  };
  R.quieto = function (still, limit) {
    const since = now();
    return R.ate(() => pending === 0 && waiting === 0
      && now() - Math.max(lastActivity, since) > still, limit);
  };
  R.gradePronta = function () {
    const grid = document.querySelector("#ov-grid");
    if (!visible(grid)) return false;
    const box = grid.getBoundingClientRect();
    const cells = Array.from(grid.querySelectorAll(".ov-cell")).filter(function (cell) {
      const r = cell.getBoundingClientRect();
      return r.bottom > box.top && r.top < box.bottom;
    });
    return cells.length > 0 && cells.every(function (cell) {
      const img = cell.querySelector("img");
      return img && img.getAttribute("src") && img.complete && img.naturalWidth > 0;
    });
  };
})();
"""


class Falha(Exception):
    """A case that could not be measured; the sentence is written here, never with a path."""


# ------------------------------------------------------------------ the debugging protocol
class Socket:
    def __init__(self, url, timeout=660):
        parts = urlsplit(url)
        self.sock = socket.create_connection((parts.hostname, parts.port), timeout=timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.stream = self.sock.makefile("rb")
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(
            (
                f"GET {parts.path} HTTP/1.1\r\nHost: {parts.netloc}\r\nUpgrade: websocket\r\n"
                f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode()
        )
        if b" 101 " not in self.stream.readline():
            raise Falha("o navegador recusou a ligação")
        while self.stream.readline() not in (b"\r\n", b""):
            pass

    def _read(self, length):
        data = self.stream.read(length)
        if len(data) != length:
            raise Falha("o navegador fechou a ligação")
        return data

    def send(self, text):
        self.sock.sendall(encode_frame(1, text.encode("utf-8")))

    def receive(self):
        pieces = []
        while True:
            final, opcode, payload = decode_frame(self._read)
            if opcode == 8:
                raise Falha("o navegador fechou a ligação")
            if opcode == 9:
                self.sock.sendall(encode_frame(10, payload))
            elif opcode in (0, 1, 2):
                pieces.append(payload)
                if final:
                    return b"".join(pieces).decode("utf-8")

    def close(self):
        with contextlib.suppress(OSError):
            self.stream.close()
            self.sock.close()


class Page:
    """One tab: commands, script and the gestures of the mouse and keyboard."""

    def __init__(self, url):
        self.socket = Socket(url)
        self.number = 0
        self.answers = {}

    def post(self, method, **params):
        self.number += 1
        self.socket.send(json.dumps({"id": self.number, "method": method, "params": params}))
        return self.number

    def call(self, method, **params):
        wanted = self.post(method, **params)
        while wanted not in self.answers:
            message = json.loads(self.socket.receive())
            if "id" in message:
                self.answers[message["id"]] = message
            elif message.get("method") == "Page.javascriptDialogOpening":
                self.post("Page.handleJavaScriptDialog", accept=True)  # "leave the page?"
        answer = self.answers.pop(wanted)
        self.answers.clear()
        if "error" in answer:
            raise Falha(f"o navegador recusou {method}")
        return answer.get("result", {})

    def run(self, expression):
        result = self.call(
            "Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True
        )
        if "exceptionDetails" in result:
            text = str(result["exceptionDetails"].get("exception", {}).get("description", ""))
            raise Falha("tempo esgotado" if "tempo esgotado" in text else "erro no roteiro")
        return result["result"].get("value")

    def until(self, expression, seconds=60):
        return self.run(f"__regua.ate(() => ({expression}), {int(seconds * 1000)})")

    def visible(self, selector, seconds=60):
        return self.until(f"__regua.visivel({json.dumps(selector)})", seconds)

    def quiet(self, still=700, seconds=90):
        return self.run(f"__regua.quieto({still}, {int(seconds * 1000)})")

    def reset(self):
        return self.run("__regua.zerar()")

    def events(self):
        return self.run("({eventos: __regua.eventos, mudancas: __regua.mudancas})")

    def box(self, selector):
        found = self.run(
            "(() => { const el = document.querySelector(" + json.dumps(selector) + ");"
            "if (!el) return null;"
            "for (let d = el.closest('details'); d; d = d.parentElement.closest('details'))"
            " d.open = true;"
            "el.scrollIntoView({block: 'nearest'}); const r = el.getBoundingClientRect();"
            "return r.width > 0 ? [r.left, r.top, r.width, r.height] : null; })()"
        )
        if not found:
            raise Falha(f"não achei na tela: {selector}")
        return found

    def centre(self, selector):
        """Middle of the element once the layout stops moving it: a click must not miss."""
        found = self.box(selector)
        for _ in range(40):
            time.sleep(0.25)
            again = self.box(selector)
            if again == found:
                break
            found = again
        left, top, width, height = found
        return left + width / 2, top + height / 2

    def mouse(self, kind, x, y, wait=True, **extra):
        params = {"type": kind, "x": x, "y": y, **extra}
        if kind in ("mousePressed", "mouseReleased"):
            params.setdefault("button", "left")
            params.setdefault("clickCount", 1)
        (self.call if wait else self.post)("Input.dispatchMouseEvent", **params)

    def click_at(self, x, y, count=1):
        self.mouse("mouseMoved", x, y)
        for number in range(1, count + 1):
            self.mouse("mousePressed", x, y, clickCount=number)
            self.mouse("mouseReleased", x, y, clickCount=number)

    def click(self, selector):
        self.visible(selector)
        self.click_at(*self.centre(selector))

    def key(self, name, code):
        for kind in ("rawKeyDown", "keyUp"):
            self.call(
                "Input.dispatchKeyEvent",
                type=kind,
                key=name,
                code=name,
                windowsVirtualKeyCode=code,
            )

    def type_into(self, selector, text):
        self.click(selector)
        self.run(f"document.querySelector({json.dumps(selector)}).select()")
        self.call("Input.insertText", text=text)


# ------------------------------------------------------------------ processes of this run only
def _process_tree(pid):
    """The process `pid` and its descendants (Windows); elsewhere just itself."""
    if sys.platform != "win32":
        return [pid]
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                    ("heap", ctypes.c_size_t), ("module", wintypes.DWORD),
                    ("threads", wintypes.DWORD), ("parent", wintypes.DWORD),
                    ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                    ("name", ctypes.c_char * 260)]  # fmt: skip

    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = wintypes.HANDLE(kernel.CreateToolhelp32Snapshot(2, 0))
    entry = Entry(size=ctypes.sizeof(Entry))
    children = {}
    more = kernel.Process32First(snapshot, ctypes.byref(entry))
    while more:
        children.setdefault(entry.parent, []).append(entry.pid)
        more = kernel.Process32Next(snapshot, ctypes.byref(entry))
    kernel.CloseHandle(snapshot)
    tree = [pid]
    for parent in tree:
        tree.extend(child for child in children.get(parent, []) if child not in tree)
    return tree


def _usage(pid):
    """(private bytes, processor seconds) of one process, or None."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    from fotolote import loadtest

    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    handle = wintypes.HANDLE(handle)
    try:
        counters = loadtest._MemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
        times = [wintypes.FILETIME() for _ in range(4)]
        kernel.GetProcessTimes(handle, *[ctypes.byref(t) for t in times])
        busy = sum((t.dwHighDateTime << 32) + t.dwLowDateTime for t in times[2:]) / 1e7
        return counters.PagefileUsage, busy
    finally:
        kernel.CloseHandle(handle)


def _kill_own(process):
    """Ends a process this run started, with what it started."""
    if sys.platform == "win32" and process.poll() is None:
        for pid in reversed(_process_tree(process.pid)):
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=False)
    with contextlib.suppress(Exception):
        process.kill()
        process.wait(10)


class Monitor:
    """Processor and peak memory of the program and of the window while a case runs."""

    def __init__(self, roots):
        self.roots = roots  # () -> {"programa": [pid], "janela": [pid]}
        self.peak = {"programa": 0, "janela": 0}
        self.free = None
        self.first, self.last = {}, {}
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def _sample(self):
        for name, pids in self.roots().items():
            total = 0
            for root in pids:
                for pid in _process_tree(root):
                    found = _usage(pid)
                    if found:
                        total += found[0]
                        self.first.setdefault(pid, found[1])
                        self.last[pid] = found[1]
            self.peak[name] = max(self.peak[name], total)
        free = free_memory_mb()
        if free is not None:
            self.free = free if self.free is None else min(self.free, free)

    def _loop(self):
        while not self.stop.wait(0.25):
            with contextlib.suppress(Exception):
                self._sample()

    def __enter__(self):
        self.started = time.perf_counter()
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(5)

    def result(self):
        if sys.platform != "win32":
            return None
        busy = sum(self.last[pid] - self.first[pid] for pid in self.last)
        wall = time.perf_counter() - self.started
        return {
            "processador_pct": round(busy / wall / os.cpu_count() * 100, 1),
            "pico_memoria_programa_mb": self.peak["programa"] // 2**20,
            "pico_memoria_janela_mb": self.peak["janela"] // 2**20,
            "memoria_livre_minima_mb": self.free,
        }


# ------------------------------------------------------------------ the program and the window
class Program:
    """One run of Fotolote with its own data folder."""

    def __init__(self, home, executable=None):
        from fotolote import update

        self.home = Path(home)
        update.save_preference(self.home, False)  # a measurement never goes to the network
        command = [executable] if executable else [sys.executable, "-m", "fotolote.launcher"]
        lock = self.home / "fotolote.lock"
        self.process = subprocess.Popen(
            [*command, "--no-browser"],
            cwd=None if executable else ROOT,
            env={**os.environ, "FOTOLOTE_HOME": str(self.home)},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 90
        self.url = None
        while self.url is None:
            with contextlib.suppress(OSError, ValueError, KeyError):
                self.url = json.loads(lock.read_text(encoding="utf8"))["url"]
            if self.url is None:
                if self.process.poll() is not None or time.monotonic() > deadline:
                    self.stop()
                    raise Falha("o programa não abriu")
                time.sleep(0.01)

    def stop(self):
        if self.process.poll() is None and getattr(self, "url", None):
            parts = urlsplit(self.url)
            request = urllib.request.Request(
                f"{parts.scheme}://{parts.netloc}/api/shutdown",
                data=b"{}",
                headers={"X-Fotolote-Token": parts.query.partition("=")[2]},
            )
            with contextlib.suppress(Exception):
                _local_open(request)
                self.process.wait(20)
        _kill_own(self.process)


def _local_open(request):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=20) as answer:
        return answer.read()


def find_edge():
    from fotolote import launcher

    return launcher.find_edge(os.environ) if sys.platform == "win32" else None


class Edge:
    """A visible Edge window of our own, 1366x768, with a throwaway profile."""

    def __init__(self, executable, profile, url="about:blank"):
        marker = Path(profile) / "DevToolsActivePort"
        marker.unlink(missing_ok=True)
        shown = None
        if sys.platform == "win32":  # a run started hidden would pass that on to the window
            shown = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=1)
        self.process = subprocess.Popen(
            [
                executable,
                f"--app={url}",
                f"--user-data-dir={profile}",
                "--no-first-run",
                "--remote-debugging-port=0",
                "--window-size=1366,768",
                "--window-position=0,0",
                "--no-default-browser-check",
                "--disable-sync",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=shown,
        )
        self.page = None
        deadline = time.monotonic() + 60
        while self.page is None:
            if time.monotonic() > deadline:
                self.close()
                raise Falha("o Edge não respondeu")
            time.sleep(0.01)
            try:
                lines = marker.read_text(encoding="utf8").split()
                self.port, self.browser_path = int(lines[0]), lines[1]
                request = urllib.request.Request(f"http://127.0.0.1:{self.port}/json/list")
                for target in json.loads(_local_open(request)):
                    # the tab we asked for, never another one Edge opened by itself
                    wanted = "" if url == "about:blank" else url.partition("?")[0]
                    if target.get("type") == "page" and target.get("url", "").startswith(wanted):
                        self.page = Page(target["webSocketDebuggerUrl"])
                        break
            except (OSError, ValueError, IndexError):
                pass

    def prepare(self):
        """Window of the agreed size, in front, with the probe on every page."""
        page = self.page
        window = page.call("Browser.getWindowForTarget")["windowId"]
        page.call(
            "Browser.setWindowBounds",
            windowId=window,
            bounds={"left": 0, "top": 0, "width": 1366, "height": 768},
        )
        page.call("Page.enable")
        page.call("Page.addScriptToEvaluateOnNewDocument", source=PROBE)
        page.call("Page.bringToFront")
        _bring_to_front(set(_process_tree(self.process.pid)))

    def open(self, url):
        self.page.call("Page.navigate", url=url)
        deadline = time.monotonic() + 60
        while True:
            with contextlib.suppress(Falha):
                if self.page.run("!!(window.__regua && document.readyState === 'complete')"):
                    return
            if time.monotonic() > deadline:
                raise Falha("a tela não abriu")
            time.sleep(0.05)

    def describe(self):
        found = self.page.run(
            "(() => { const gl = document.createElement('canvas').getContext('webgl2');"
            "const info = gl && gl.getExtension('WEBGL_debug_renderer_info');"
            "return {placa: info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : null,"
            " largura: innerWidth, altura: innerHeight, escala: devicePixelRatio,"
            " visivel: document.visibilityState === 'visible', com_foco: document.hasFocus()}; })()"
        )
        found["edge"] = self.page.call("Browser.getVersion").get("product")
        return found

    def close(self):
        with contextlib.suppress(Exception):
            browser = Socket(f"ws://127.0.0.1:{self.port}{self.browser_path}", timeout=10)
            browser.send(json.dumps({"id": 1, "method": "Browser.close"}))
            self.process.wait(10)
            browser.close()
        if self.page is not None:
            self.page.socket.close()
        _kill_own(self.process)


def _bring_to_front(pids):
    """Our window stays on top while measuring: a covered window paints more slowly."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    user = ctypes.WinDLL("user32")
    user.SetWindowPos.argtypes = (
        [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
    )
    user.SetForegroundWindow.argtypes = [wintypes.HWND]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]

    def each(window, _):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value in pids and user.IsWindowVisible(window):
            user.SetWindowPos(window, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002)
            user.SetForegroundWindow(window)
        return True

    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(each)
    user.EnumWindows(callback, 0)


# ------------------------------------------------------------------ what the cases share
class Screen:
    def __init__(self, context, edge_path):
        self.context, self.edge_path = context, edge_path
        self.edge = self.program = None
        self.kind = None
        self.homes = self.moves = 0
        self.ids = []
        context.closers.append(self.close)

    @property
    def page(self):
        return self.edge.page

    def window(self):
        if self.edge is None:
            self.edge = Edge(self.edge_path, self.context.work / "edge")
            self.edge.prepare()
        return self.edge

    def stop_program(self):
        if self.program is not None:
            self.program.stop()
        self.program, self.kind = None, None

    def close(self):
        self.stop_program()
        if self.edge is not None:
            self.edge.close()
            self.edge = None

    def pids(self):
        return {
            "programa": [self.program.process.pid] if self.program else [],
            "janela": [self.edge.process.pid] if self.edge else [],
        }

    def photos(self, name, count, size=None):
        folder = self.context.work / name
        if not folder.exists():
            print(f"  gerando {count} fotos...", file=sys.stderr, flush=True)
            make_photos(folder, count, size or self.context.size)
        return folder

    def start(self):
        """A new program (empty database and cache) shown in the window."""
        self.stop_program()
        self.window()
        self.homes += 1
        self.program = Program(self.context.work / f"dados-{self.homes}", self.context.program)
        self.edge.open(self.program.url)
        return self.page

    def open_folder(self, folder, seconds=300):
        """Her clicks to open a folder, up to the grid with its pictures; ms of each step."""
        page = self.page
        page.until("__regua.visivel('#folder-input') || __regua.visivel('#btn-library-new')")
        if not page.run("__regua.visivel('#folder-input')"):
            page.click("#btn-library-new")
        page.type_into("#folder-input", str(folder))
        times = {}
        for name, button, done in (
            (
                "listar",
                "#btn-open-folder",
                "__regua.visivel('#selection-all') || __regua.visivel('#btn-go-step2')",
            ),
            (
                "abrir",
                "#selection-all",
                "__regua.visivel('#btn-go-step2') || __regua.visivel('#ov-grid .ov-cell')",
            ),
        ):
            if name == "abrir" and page.run("__regua.visivel('#btn-go-step2')"):
                continue  # a built program older than the confirmation of the photos
            page.visible(button)
            at = page.centre(button)
            page.reset()
            page.click_at(*at)
            end = page.until(done, seconds)
            times[name] = end - _first(page.events(), "pointerup")
        if not page.run("__regua.visivel('#ov-grid')"):
            page.visible("#btn-go-step2")
            at = page.centre("#btn-go-step2")
            page.reset()
            page.click_at(*at)
        else:
            page.reset()
        end = page.until("__regua.gradePronta()", seconds)
        clicks = [e["t"] for e in page.events()["eventos"] if e["tipo"] == "pointerup"]
        times["grade"] = end - clicks[0] if clicks else 0.0
        return times

    def session(self, kind, count, size=None):
        """The program with one synthetic shoot open, kept while cases ask for the same one."""
        if self.kind != kind:
            folder = self.photos(kind, count, size)
            self.start()
            self.open_folder(folder)
            self.ids = self.page.run(
                "fetch('/api/sessions/latest', {headers: {'X-Fotolote-Token': document"
                ".querySelector('meta[name=\"fotolote-chave\"]').content}})"
                ".then(r => r.json()).then(s => s.photos.map(p => p.id))"
            )
            self.kind = kind
            self.page.quiet()
        return self.page

    def principal(self):
        return self.session("principal", 24)

    def grid(self):
        page = self.page
        if not page.run("__regua.visivel('#ov-grid')"):
            if page.run("__regua.visivel('#loupe-stage')"):
                page.click("#btn-loupe-close")
            if not page.run("__regua.visivel('#step-2')"):
                page.click('.step-btn[data-step="2"]')
            if not page.run("__regua.visivel('#ov-grid')"):
                page.click("#btn-bench-grid")
        page.visible("#ov-grid")

    def cell(self, index):
        """Scrolls the grid until the cell of this photo exists; its centre."""
        selector = "#ov-cell-" + self.ids[index % len(self.ids)]
        self.page.run(
            "(async () => { const g = document.querySelector('#ov-grid');"
            "const frame = () => new Promise(r => requestAnimationFrame(() => setTimeout(r, 30)));"
            "for (let top = 0; top <= g.scrollHeight; top += g.clientHeight / 2) {"
            f" if (document.querySelector('{selector}')) return true;"
            " g.scrollTop = top; await frame(); } return false; })()"
        )
        return self.page.centre(selector)

    def open_photo(self, index):
        """Double click in the grid; the events of that opening."""
        self.grid()
        page = self.page
        at = self.cell(index)
        page.quiet()
        page.reset()
        page.click_at(*at, count=2)
        page.quiet()
        return page.events()

    # ---- the slider of light
    def slider(self):
        left, top, width, height = self.page.box("#ctrl-exposure")
        return left, top + height / 2, width

    def slider_x(self, fraction):
        left, _, width = self.slider()
        return left + 8 + fraction * (width - 16)

    def thumb_x(self):
        fraction = self.page.run(
            "(() => { const s = document.querySelector('#ctrl-exposure');"
            "return (s.value - s.min) / (s.max - s.min); })()"
        )
        return self.slider_x(fraction)

    def move_and_release(self):
        """A short drag to a new position, let go at once, as she does."""
        page = self.page
        _, y, _ = self.slider()
        start = self.thumb_x()
        # never a position used before: the program keeps the pictures it already made
        end = start
        while abs(end - start) < 30:
            self.moves += 1
            end = self.slider_x(0.20 + 0.60 * (self.moves * 0.618034 % 1))
        page.mouse("mousePressed", start, y, buttons=1)
        for step in range(1, 9):
            page.mouse("mouseMoved", start + (end - start) * step / 8, y, button="left", buttons=1)
            time.sleep(0.03)
        page.mouse("mouseReleased", end, y)


def _first(data, kind):
    found = [event["t"] for event in data["eventos"] if event["tipo"] == kind]
    if not found:
        raise Falha("o gesto não chegou à tela")
    return found[0]


def _changes(data, pane):
    return [c for c in data["mudancas"] if c["painel"] == pane and not c["prov"]]


def _long_side(change):
    return max(change["w"], change["h"])


def _request_stages(change, gesture):
    """Where the time of one picture went, from the request that brought it."""
    p = (change or {}).get("pedido")
    if not p or p.get("t0") is None or p["t0"] < gesture:
        return {}  # no request (drawn in the page) or asked ahead, before her gesture
    stages = {"esperar_vez": p["t0"] - gesture}
    if p.get("t1") is not None:
        stages["servidor"] = p["t1"] - p["t0"]
    if p.get("t2") is not None:
        stages["enviar"] = p["t2"] - p["t1"]
    if p.get("d1") is not None and p["d1"] <= change["t"]:
        stages["decodificar"] = p["d1"] - p["d0"]
        stages["desenhar"] = change["t"] - p["d1"]
    elif p.get("t2") is not None:  # the picture was decoded while being painted
        stages["desenhar"] = change["t"] - p["t2"]
    return stages


def _collect(reps, one):
    """One warm-up, then `reps` measured: `one(rep)` gives (ms, stages, extra)."""
    samples, stages, extras, first = [], {}, {}, None
    for rep in range(reps + 1):
        ms, row, extra = one(rep)
        if not rep:
            first = round(ms, 1)
            continue
        samples.append(ms)
        for name, value in row.items():
            stages.setdefault(name, []).append(value)
        for name, value in extra.items():
            extras.setdefault(name, []).append(value)
    return {
        **stats(samples),
        "primeira_ms": first,
        "etapas": {name: median_of(values) for name, values in stages.items()},
        **{name: median_of(values) for name, values in extras.items()},
    }


def _settled_picture(data, gesture, panes):
    """When the last of the panes got the picture that stays."""
    ends = []
    for pane in panes:
        change = final_change(_changes(data, pane))
        if change:
            ends.append(change)
    if not ends:
        raise Falha("nenhuma imagem mudou")
    last = max(ends, key=lambda change: change["t"])
    return last["t"] - gesture, last


# ------------------------------------------------------------------ the cases on the screen
def case_start(screen, reps):
    """Double click to a usable first screen: program and window, with one shoot in the list."""
    screen.session("iniciar", 4, (1200, 800))
    home = screen.program.home
    screen.close()
    profile = screen.context.work / "edge-inicio"

    def one(rep):
        started = time.time() * 1000
        screen.program = Program(home, screen.context.program)
        ready = time.time() * 1000
        screen.edge = Edge(screen.edge_path, profile, url=screen.program.url)
        expression = (
            "(() => { const paint = performance.getEntriesByName('first-contentful-paint')[0];"
            "const list = performance.getEntriesByType('resource')"
            ".find(e => e.name.includes('/api/library'));"
            "const nav = performance.getEntriesByType('navigation')[0];"
            "return paint && list && list.responseEnd && nav && nav.loadEventEnd"
            " ? [performance.timeOrigin,"
            " Math.max(paint.startTime, list.responseEnd, nav.loadEventEnd)] : null; })()"
        )
        found, deadline = None, time.monotonic() + 60
        while found is None:
            if time.monotonic() > deadline:
                raise Falha("a primeira tela não apareceu")
            time.sleep(0.02)
            # as soon as the window exists it goes on top: a covered one never paints
            _bring_to_front(set(_process_tree(screen.edge.process.pid)))
            found = screen.edge.page.run(expression)
        origin, usable = found
        screen.close()
        total = origin + usable - started
        stages = {"servidor": ready - started, "janela": origin - ready, "tela": usable}
        return total, stages, {}

    result = _collect(reps, one)
    result["condicao"] = "primeira_ms é com o perfil do Edge novo; as outras, já usado"
    return result


def case_open_shoot(screen, reps):
    folder = screen.photos("doze", 12)

    def one(rep):
        screen.start()
        times = screen.open_folder(folder)
        return sum(times.values()), times, {}

    return {**_collect(reps, one), "condicao": "frio: banco e cache novos", "fotos": 12}


def case_cold_photo(screen, reps):
    screen.principal()
    screen.kind = None  # its photos are no longer cold: the next case opens the shoot again

    def one(rep):
        data = screen.open_photo(2 + 3 * rep)
        gesture = _first(data, "pointerdown")
        ms, _last = _settled_picture(data, gesture, ("antes", "depois"))
        change = final_change(_changes(data, "depois"))
        return ms, _request_stages(change, gesture), {}

    result = _collect(min(reps, 6), one)
    screen.kind = "principal"
    return {**result, "condicao": "frio"}


def case_next_photo(screen, reps):
    screen.principal()
    screen.open_photo(0)
    page = screen.page

    def one(rep):
        page.quiet()
        before = page.run("document.querySelector('#step2-photo-name').textContent")
        page.run("document.activeElement && document.activeElement.blur()")
        page.reset()
        page.key("ArrowRight", 39)
        page.quiet()
        if page.run("document.querySelector('#step2-photo-name').textContent") == before:
            raise Falha("a foto não trocou")
        data = page.events()
        gesture = _first(data, "keydown")
        ms, _ = _settled_picture(data, gesture, ("antes", "depois"))
        return ms, _request_stages(final_change(_changes(data, "depois")), gesture), {}

    # a few screen frames each: twice the repetitions for a steady median
    return {**_collect(reps * 2, one), "condicao": "quente: a próxima foto já foi pedida"}


def _asked_at(inputs, change):
    """When the movement that this picture answers was made."""
    value = change["valor"]
    if value is None:
        return None
    moved = [t for t, v in inputs if t <= change["t"] and abs(v - value) < 1e-6]
    return moved[-1] if moved else None


def _drag(screen, reps, seconds=3.0):
    """Continuous drag: delay of each picture, pictures per second and late frames."""
    page = screen.page
    medians, every, rates, late, stages = [], [], [], [], {}
    for rep in range(reps + 1):
        page.quiet()
        _, y, _ = screen.slider()
        start = screen.thumb_x()
        low, high = screen.slider_x(0.30), screen.slider_x(0.75)
        page.reset()
        page.run("__regua.quadros = []")
        page.mouse("mousePressed", start, y, buttons=1)
        began = time.perf_counter()
        while (passed := time.perf_counter() - began) < seconds:
            # a wave back and forth, one movement per frame of the mouse
            turn = abs((passed / 1.5 + rep * 0.13) % 2 - 1)
            x = low + (high - low) * turn
            page.mouse("mouseMoved", x, y, wait=False, button="left", buttons=1)
            time.sleep(0.016)
        page.mouse("mouseReleased", x, y)
        frames = page.run("(() => { const q = __regua.quadros; __regua.quadros = null;"
                          " return q; })()")  # fmt: skip
        page.quiet()
        data = page.events()
        down, up = _first(data, "pointerdown"), _first(data, "pointerup")
        inputs = [(e["t"], e["v"]) for e in data["eventos"] if e["tipo"] == "input"]
        shown = [c for c in _changes(data, "depois") if down < c["t"] <= up]
        pictures = [(c["t"], c["valor"]) for c in shown if c["valor"] is not None]
        delays = drag_delays(inputs, pictures)
        if not rep:
            continue
        distinct = sum(1 for i, c in enumerate(shown) if not i or c["sig"] != shown[i - 1]["sig"])
        rates.append(distinct / (up - down) * 1000)
        during = [t for t in frames if down < t <= up]
        gaps = [b - a for a, b in itertools.pairwise(during)]
        if gaps:
            normal = percentile(gaps, 50)
            late.append(sum(1 for gap in gaps if gap > normal * 1.5) / len(gaps) * 100)
        if delays:
            medians.append(percentile(delays, 50))
            every.extend(delays)
        for change in shown:
            moved = _asked_at(inputs, change)
            if moved is not None:
                for name, value in _request_stages(change, moved).items():
                    stages.setdefault(name, []).append(value)
    rate = median_of(rates)
    result = stats(medians)
    result["p95_ms"] = round(percentile(every, 95), 1) if every else None
    return {
        **result,
        "imagens_por_s": rate,
        "intervalo_entre_imagens_ms": round(1000 / rate, 1) if rate else None,
        "quadros_atrasados_pct": median_of(late),
        "etapas": {name: median_of(values) for name, values in stages.items()},
    }


def case_drag(screen, reps):
    screen.principal()
    screen.open_photo(0)
    return {**_drag(screen, reps), "condicao": "quente"}


def _start_export(screen, destination):
    page = screen.page
    destination.mkdir()
    page.click('.step-btn[data-step="4"]')
    page.type_into("#export-dest-input", str(destination))
    page.until("!document.querySelector('#btn-export-start').disabled")
    page.run("document.querySelector('#export-result').textContent = ''")
    at = page.centre("#btn-export-start")
    page.reset()
    page.click_at(*at)
    return page


def case_drag_recording(screen, reps):
    screen.principal()
    screen.open_photo(0)
    destination = screen.context.work / f"fundo-{screen.homes}"
    page = _start_export(screen, destination)
    page.visible("#btn-export-pause")
    page.click('.step-btn[data-step="2"]')
    screen.grid()
    screen.open_photo(0)
    result = _drag(screen, reps)
    result["gravadas_ao_fim"] = len(list(destination.rglob("*.jpg")))
    result["gravacao_ainda_rodava"] = result["gravadas_ao_fim"] < len(screen.ids)
    screen.stop_program()
    return result


def case_release(screen, reps):
    screen.principal()
    screen.open_photo(0)
    page = screen.page

    def one(rep):
        page.quiet()
        page.reset()
        screen.move_and_release()
        page.quiet()
        data = page.events()
        gesture = _first(data, "pointerup")
        ms, last = _settled_picture(data, gesture, ("depois",))
        if ms < 0:
            raise Falha("nada mudou depois de soltar")
        return ms, _request_stages(last, gesture), {}

    return {**_collect(reps, one), "condicao": "quente"}


def _zoom_in(screen):
    page = screen.page
    at = page.centre("#btn-zoom-actual")
    page.reset()
    page.click_at(*at)
    page.until(
        "['#img-before', '#img-after'].every(s => "
        "document.querySelector(s).naturalWidth >= 2000) || __regua.mudancas"
        ".filter(c => Math.max(c.w, c.h) >= 2000).length >= 2",
        90,
    )
    page.quiet()
    return page.events()


def case_zoom_cold(screen, reps):
    screen.principal()

    def one(rep):
        screen.open_photo(3 + 3 * rep)
        data = _zoom_in(screen)
        gesture = _first(data, "pointerup")
        sharp = []
        for pane in ("antes", "depois"):
            first = next((c for c in _changes(data, pane) if _long_side(c) >= 2000), None)
            if first:
                sharp.append(first)
        if not sharp:
            raise Falha("o zoom não ficou nítido")
        last = max(sharp, key=lambda change: change["t"])
        both = {"depois_pronta": next((c["t"] - gesture for c in sharp
                                       if c["painel"] == "depois"), None)}  # fmt: skip
        screen.page.click("#btn-zoom-reset")
        return last["t"] - gesture, _request_stages(last, gesture), both

    return {**_collect(min(reps, 6), one), "condicao": "frio: primeiro zoom da foto"}


def case_zoom_adjust(screen, reps):
    screen.principal()
    screen.open_photo(0)
    _zoom_in(screen)
    page = screen.page

    def one(rep):
        page.quiet()
        page.reset()
        screen.move_and_release()
        page.quiet(1500)
        data = page.events()
        gesture = _first(data, "pointerup")
        changes = _changes(data, "depois")
        ms, last = _settled_picture(data, gesture, ("depois",))
        if _long_side(last) < 2000:
            raise Falha("a foto com zoom não voltou a ficar nítida")
        blurred = sum(1 for c in changes if _long_side(c) < 2000 and c["t"] < last["t"])
        return ms, _request_stages(last, gesture), {"imagens_borradas_no_meio": blurred}

    result = _collect(reps, one)
    result["borrou"] = bool(result.get("imagens_borradas_no_meio"))
    return {**result, "condicao": "quente: zoom já aberto"}


def _open_loupe(screen):
    page = screen.page
    page.box("#btn-detail-view")
    page.quiet()
    at = page.centre("#btn-detail-view")
    page.reset()
    page.click_at(*at)
    page.until("__regua.mudancas.some(c => c.painel === 'cem')", 90)
    page.quiet()
    return page.events()


def case_full_cold(screen, reps):
    screen.principal()

    def one(rep):
        screen.open_photo((20, 21, 22, 23, 1, 4, 7)[rep])
        data = _open_loupe(screen)
        gesture = _first(data, "pointerup")
        shown = [c for c in data["mudancas"] if c["painel"] == "cem"]
        last = final_change(shown)
        extra = {"algo_na_tela_ms": shown[0]["t"] - gesture, "largura": last["w"],
                 "altura": last["h"]}  # fmt: skip
        screen.page.click("#btn-loupe-close")
        return last["t"] - gesture, _request_stages(last, gesture), extra

    return {**_collect(min(reps, 6), one), "condicao": "frio: primeira vez em 100%"}


def case_full_adjust(screen, reps):
    screen.principal()
    screen.open_photo(0)
    _open_loupe(screen)
    page = screen.page

    def one(rep):
        page.quiet()
        page.reset()
        screen.move_and_release()
        page.quiet()
        data = page.events()
        gesture = _first(data, "pointerup")
        ms, last = _settled_picture(data, gesture, ("cem",))
        return max(ms, 0.0), _request_stages(last, gesture), {
            "largura": last["w"], "altura": last["h"]
        }  # fmt: skip

    result = _collect(reps, one)
    page.click("#btn-loupe-close")
    return {**result, "condicao": "quente"}


def case_grid(screen, reps):
    """Scrolling down a shoot of 240 photos: until every visible cell has its picture."""
    page = screen.session("grade", 240, (1200, 800))
    screen.grid()
    page.run("document.querySelector('#ov-grid').scrollTop = 0")
    late = []

    def one(rep):
        page.quiet()
        left, top, width, height = page.box("#ov-grid")
        old = page.run("document.querySelector('#ov-grid').scrollTop")
        page.reset()
        page.run("__regua.quadros = []")
        page.mouse("mouseWheel", left + width / 2, top + height / 2, deltaX=0, deltaY=400)
        end = page.until(
            f"document.querySelector('#ov-grid').scrollTop > {old + 100} && __regua.gradePronta()",
            30,
        )
        frames = page.run("(() => { const q = __regua.quadros; __regua.quadros = null;"
                          " return q; })()")  # fmt: skip
        gaps = [b - a for a, b in itertools.pairwise(frames)]
        if gaps:
            late.append(sum(1 for gap in gaps if gap > 25) / len(gaps) * 100)
        return end - _first(page.events(), "wheel"), {}, {}

    result = _collect(min(reps * 2, 12), one)
    result["quadros_atrasados_pct"] = median_of(late)
    return {**result, "condicao": "rolando para fotos ainda não mostradas", "fotos": 240}


def case_record(screen, reps):
    screen.session("gravar", 3)
    count = len(screen.ids)

    def one(rep):
        destination = screen.context.work / f"entrega-{screen.homes}-{rep}"
        page = _start_export(screen, destination)
        page.visible("#btn-export-pause")  # it did start
        end = page.until(
            "!__regua.visivel('#btn-export-pause') && "
            "document.querySelector('#export-result').textContent.trim() !== ''",
            300,
        )
        if len(list(destination.rglob("*.jpg"))) != count:
            raise Falha("a gravação não terminou com todas as fotos")
        ms = end - _first(page.events(), "pointerup")
        return ms, {}, {"ms_por_foto": ms / count}

    return {**_collect(reps, one), "condicao": "destino novo", "fotos": count}


CASES = {
    "iniciar": case_start,
    "abrir-ensaio": case_open_shoot,
    "foto-fria": case_cold_photo,
    "trocar-foto": case_next_photo,
    "controle": case_drag,
    "soltar": case_release,
    "zoom-frio": case_zoom_cold,
    "zoom-ajuste": case_zoom_adjust,
    "cem-frio": case_full_cold,
    "cem-ajuste": case_full_adjust,
    "grade": case_grid,
    "gravar": case_record,
}
EXTRA_CASES = {"controle": ("controle-gravando", case_drag_recording)}


def measure_screen(context, edge_path, names, reps, report_window):
    """Every asked case on the real screen; one broken case never loses the others."""
    screen = Screen(context, edge_path)
    cases = {}
    screen.window()
    report_window.update(screen.edge.describe())
    todo = []
    for name in names:
        todo.append((name, CASES[name]))
        if name in EXTRA_CASES:
            todo.append(EXTRA_CASES[name])
    for name, function in todo:
        print(f"tela: {name}...", file=sys.stderr, flush=True)
        began = time.perf_counter()
        try:
            screen.window()
            with Monitor(screen.pids) as monitor:
                result = function(screen, reps)
            cases[name] = {"modo": "tela", **result, "maquina": monitor.result()}
        except Exception as exc:  # noqa: BLE001
            said = str(exc) if isinstance(exc, Falha) else None
            cases[name] = {"modo": "tela", "erro": type(exc).__name__, "motivo": said}
            screen.close()  # the next case starts clean
        cases[name]["duracao_s"] = round(time.perf_counter() - began, 1)
        print(f"  {cases[name].get('mediana_ms')} ms {cases[name].get('motivo') or ''}"
              f"{cases[name].get('erro', '')} ({cases[name]['duracao_s']} s)",
              file=sys.stderr, flush=True)  # fmt: skip
    screen.close()
    return cases


# ------------------------------------------------------------------ the run
def executar(out, measure, *, lock_path=LOCK_PATH, work_parent=None, size=LARGE_SIZE,
             program=None):  # fmt: skip
    """Run `measure(context)` alone on the machine and write its report into the new `out`."""
    out = Path(out)
    if os.path.lexists(out):
        raise ValueError("A pasta de saída já existe. Informe uma pasta nova.")
    with trava(lock_path):
        out.mkdir(parents=True)  # ours from here: removed again if nothing is written
        work = context = None
        try:
            work = Path(tempfile.mkdtemp(prefix="fotolote-regua-", dir=work_parent))
            context = Context(work, size, program)
            report = measure(context)
            with open(out / REPORT_NAME, "x", encoding="utf8") as handle:
                json.dump(report, handle, ensure_ascii=False, indent=1)
            return report
        finally:
            if context is not None:
                context.close()
            if work is not None:
                _remove_own(work)
            with contextlib.suppress(OSError):
                out.rmdir()  # only succeeds while empty


def _remove_own(folder):
    """Edge lets go of its profile a moment after closing."""
    for _ in range(50):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.2)


def _read_report(path):
    path = Path(path)
    if path.is_dir():
        path = path / REPORT_NAME
    return json.loads(path.read_text(encoding="utf8"))


def _print_comparison(lines):
    for line in lines:
        print(
            f"{line['caso']:18} {line['antes_ms']:>9} -> {line['depois_ms']:>9} ms"
            f"  {line['diferenca_pct']:>7}%  {line['resultado']}"
        )


def main(argv=None, *, size=LARGE_SIZE, lock_path=LOCK_PATH, work_parent=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "comparar":
        parser = argparse.ArgumentParser(prog="desempenho comparar")
        parser.add_argument("antes")
        parser.add_argument("depois")
        args = parser.parse_args(argv[1:])
        _print_comparison(comparar(_read_report(args.antes), _read_report(args.depois)))
        return 0
    every = list(CASES)
    parser = argparse.ArgumentParser(prog="desempenho", description=__doc__)
    parser.add_argument("--saida", required=True, help="pasta nova para o relatório")
    parser.add_argument("--so", action="append", choices=every, help="só este caso (repetível)")
    parser.add_argument("--so-servidor", action="store_true", help="sem abrir janela")
    parser.add_argument("--programa", help="caminho do executável montado")
    parser.add_argument("--repeticoes", type=int, default=5)
    args = parser.parse_args(argv)
    names = [name for name in every if not args.so or name in args.so]

    def measure(context):
        report = environment(context.program)
        edge = None if args.so_servidor else find_edge()
        if edge is None:
            if not args.so_servidor:
                print("Sem o Edge: mede só o servidor.", file=sys.stderr)
            report["janela"] = None
            report["casos"] = measure_server(
                context, [n for n in names if n in SERVER_CASES], args.repeticoes
            )
        else:
            report["janela"] = {}
            report["casos"] = measure_screen(
                context, edge, names, args.repeticoes, report["janela"]
            )
            server = measure_server(
                context, [n for n in names if n in SERVER_CASES], args.repeticoes
            )
            for name, case in server.items():
                report["casos"].setdefault(name, {})["servidor"] = case
        return report

    try:
        report = executar(
            args.saida,
            measure,
            lock_path=lock_path,
            work_parent=work_parent,
            size=size,
            program=args.programa,
        )
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    for name, case in report["casos"].items():
        print(f"{name:18} mediana {case.get('mediana_ms')} p95 {case.get('p95_ms')}"
              f" {case.get('erro', '')}")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

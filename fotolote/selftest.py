"""`Fotolote.exe --selftest PASTA`: proves the (frozen) program works, with no window.

Writes three synthetic JPEGs with sRGB EXIF into a work folder, opens a trial, makes a preview,
records three files and answers a local page request. The outcome goes to `resultado.json`
inside PASTA and to the exit code. Never reads or writes anything outside PASTA.
"""

import json
import shutil
import tempfile
import threading
import urllib.request
from pathlib import Path

from . import __version__

RESULT_NAME = "resultado.json"
STEPS = ("pagina", "estaticos", "rawpy", "rosto", "previa", "gravacao")


class _NoFaces:
    available = False

    def detect(self, linear):
        return []


def _write_photos(folder):
    import numpy as np
    from PIL import Image, ImageCms

    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    folder.mkdir(parents=True, exist_ok=True)
    for index in range(3):
        exif = Image.Exif()
        exif[271], exif[272] = "TESTE", "FOTOLOTE"
        exif.get_ifd(34665).update({36867: f"2026:01:0{index + 1} 10:00:00", 34855: 400})
        xs, ys = np.meshgrid(np.arange(160), np.arange(110))
        pixels = np.stack([60 + xs // 2 + index * 8, 90 + ys // 2, 150 - xs // 3], axis=-1)
        Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8), "RGB").save(
            folder / f"teste_{index}.jpg", "JPEG", exif=exif, icc_profile=icc, quality=92
        )


def draw_face(draw, x, y, width):
    """A plain drawn face, about `width` pixels wide, that the detector finds."""

    def oval(dx, dy, rx, ry, fill):
        left, top = x + (dx - rx) * width, y + (dy - ry) * width
        draw.ellipse([left, top, x + (dx + rx) * width, y + (dy + ry) * width], fill=fill)

    skin = (205, 160, 130)
    oval(0, -0.12, 0.58, 0.68, (50, 35, 25))  # hair
    oval(0, 0.02, 0.48, 0.63, skin)
    for side in (-0.2, 0.2):
        oval(side, -0.11, 0.14, 0.075, (170, 125, 100))
        oval(side, -0.1, 0.1, 0.05, (235, 230, 225))
        oval(side, -0.1, 0.048, 0.048, (40, 25, 20))
        oval(side, -0.22, 0.14, 0.03, (70, 45, 30))
    oval(0, 0.1, 0.055, 0.14, (180, 132, 105))
    oval(0, 0.2, 0.09, 0.04, (165, 115, 92))
    oval(0, 0.36, 0.17, 0.055, (150, 65, 65))
    oval(0, 0.35, 0.14, 0.012, (80, 30, 30))


def _check_faces():
    """The real detector, with the model that goes inside the program, finds a drawn face."""
    import numpy as np
    from PIL import Image, ImageDraw

    from . import alerts

    picture = Image.new("RGB", (1024, 683), (90, 110, 130))
    draw_face(ImageDraw.Draw(picture), 500, 340, 120)
    detector = alerts.YuNetFaceDetector(model_path=alerts.MODEL_FILE)
    found = alerts.find_faces(np.asarray(picture), detector)
    return detector.available and len(found["caixas"]) == 1


def _check_rawpy():
    import numpy
    import rawpy

    rawpy.RawPy()  # loads the native LibRaw library
    return bool(numpy.zeros(2).sum() == 0)


def _get(url, token=None):
    headers = {"X-Fotolote-Token": token} if token else {}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as resp:
        return resp.status, resp.read()


def _check_server(db_path, cache_dir):
    from . import web

    server = web.create_server(db_path, cache_dir)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = server.base_url
        status, page = _get(f"{base}/?token={server.token}")
        page_ok = status == 200 and b"</html>" in page.lower()
        status, script = _get(f"{base}/static/app.js", server.token)
        return page_ok, status == 200 and len(script) > 1000
    finally:
        server.shutdown()
        server.server_close()


def _run(work, out):
    from . import export, preview, session

    steps = dict.fromkeys(STEPS, False)
    source, state = work / "fotos", work / "estado"
    state.mkdir()
    _write_photos(source)
    steps["rawpy"] = _check_rawpy()
    steps["rosto"] = _check_faces()
    steps["pagina"], steps["estaticos"] = _check_server(state / "servidor.sqlite", state / "web")
    rev = session.create_session(state / "ensaio.sqlite", source, detector=_NoFaces())
    try:
        photos = rev.get_state()["photos"]
        cache = preview.ProxyCache(state / "previas", source_dir=source)
        info = rev.get_source_for_preview(photos[0]["id"])
        path = cache.get_preview(
            info["source_dir"], info["rel_path"], info["kind"], info["sha256"],
            controls=info["controls"], variant="after",
        )  # fmt: skip
        steps["previa"] = Path(path).read_bytes()[:2] == b"\xff\xd8"
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        export.run_export(rev, out)
        written = sorted(p.name for p in out.iterdir() if p.is_file())
        steps["gravacao"] = len(written) == 3 and all((out / n).stat().st_size > 0 for n in written)
    finally:
        rev.close()
    return steps, written


def run(folder):
    """Returns 0 when everything worked, 1 otherwise; always writes `resultado.json`."""
    folder = Path(folder)
    result = {"ok": False, "versao": __version__, "passos": {}, "arquivos": [], "erro": None}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix="trabalho-", dir=folder))
        try:
            steps, written = _run(work, folder / "gravadas")
        finally:
            shutil.rmtree(work, ignore_errors=True)
        result.update(passos=steps, arquivos=written, ok=all(steps.values()))
    except Exception as exc:  # noqa: BLE001 - the result file carries the kind, never paths
        result["erro"] = type(exc).__name__
    try:
        (folder / RESULT_NAME).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    except OSError:
        result["ok"] = False
    return 0 if result["ok"] else 1

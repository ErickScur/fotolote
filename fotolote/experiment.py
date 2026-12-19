"""Reproduce L01 on a fresh private destination, never pass originals to a CLI."""

import argparse
import hashlib
import io
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path

import PIL
import rawpy
import tifffile
from PIL import Image, ImageCms, ImageOps, ImageStat

from photoqa.core import inspect

from .engines import BINARIES, render
from .gallery import write_gallery
from .inventory import digest, linked, private_output

CASES = {"3313": "ESP_3313.NEF", "3318": "ESP_3318.JPG", "3179": "ELI_3179.JPG"}
VARIANTS = (
    ("rawpy", "neutral", "rawpy · neutra"),
    ("rawpy", "fixed", "rawpy · brilho fixo"),
    ("rawpy", "scene", "rawpy · proposta de quadra"),
    ("rawtherapee", "camera", "RawTherapee · câmera"),
    ("darktable", "sigmoid", "darktable · sigmoid"),
)
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))


def convert(image, camera):
    icc = image.info.get("icc_profile")
    if icc:
        profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        return ImageCms.profileToProfile(
            image,
            profile,
            SRGB,
            outputMode="RGB",
            renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
        ), "ICC → sRGB"
    if camera and image.getexif().get_ifd(34665).get(40961) == 1:
        return image.convert("RGB"), "sRGB declarado no EXIF"
    raise ValueError("Cor de origem não identificada")


def preview(source, output, camera=False):
    with Image.open(source) as original:
        if original.format not in {"JPEG", "MPO", "TIFF"} or original.mode != "RGB":
            raise ValueError("Formato inesperado")
        if original.width * original.height > 25_000_000:
            raise ValueError("Dimensões fora da prova")
        if original.format == "TIFF" and original.getexif().get(274, 1) != 1:
            raise ValueError("Motor não aplicou orientação")
        pixels, color = convert(original, camera)
        if original.format != "TIFF":
            pixels.info["exif"] = original.getexif().tobytes()
            pixels = ImageOps.exif_transpose(pixels)
    pixels.info.clear()
    with output.open("xb") as stream:
        pixels.save(stream, "JPEG", quality=96, subsampling=0, icc_profile=SRGB.tobytes())
    check = inspect(output)
    if pixels.size != (check["width"], check["height"]):
        raise ValueError("Dimensões inconsistentes")
    hist = pixels.histogram()
    return {
        "size": list(pixels.size),
        "color": color,
        "sha256": digest(output),
        "median_y": ImageStat.Stat(pixels.convert("L")).median[0],
        "white_percent": [
            round(hist[n] * 100 / (pixels.width * pixels.height), 4) for n in (255, 511, 767)
        ],
    }


def sources(root, manifest):
    catalog = json.loads(private_output(root, manifest).read_text(encoding="utf8"))
    if not isinstance(catalog, dict) or catalog.get("schema") != 1:
        raise ValueError("Manifesto incompatível")
    expected = {}
    for number, name in CASES.items():
        ref = f"PRONTAS-{number}.jpg"
        if [name, ref] not in catalog["candidates"] or name not in catalog["selected"]:
            raise ValueError("Par ausente")
        for filename in (name, ref):
            (item,) = (i for i in catalog["items"] if i["path"] == filename)
            path = root / filename
            if linked(path) or not path.is_file() or digest(path) != item["sha256"]:
                raise ValueError("Fonte alterada")
            expected[filename] = item["sha256"]
    return expected


def pixel_hash(path):
    """Fingerprint decoded samples and their interpretation, excluding ICC creation time."""
    with tifffile.TiffFile(path) as image:
        if len(image.pages) != 1:
            raise ValueError("Esperado um quadro TIFF")
        page = image.pages[0]
        icc = page.tags.valueof(34675)
        if (
            page.dtype != "uint16"
            or page.photometric != tifffile.PHOTOMETRIC.RGB
            or page.shape != (page.imagelength, page.imagewidth, 3)
            or page.imagelength * page.imagewidth > 25_000_000
            or page.tags.valueof(274, 1) != 1
            or not icc
        ):
            raise ValueError("TIFF fora do contrato RGB16 orientado com ICC")
        try:
            profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            ImageCms.buildTransform(
                profile, SRGB, "RGB", "RGB", renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC
            )
        except (OSError, ImageCms.PyCMSError) as exc:
            raise ValueError("Perfil inválido") from exc
        return {
            "shape": list(page.shape),
            "dtype": str(page.dtype),
            "icc": hashlib.sha256(icc[:24] + icc[36:]).hexdigest(),
            "pixels": hashlib.sha256(page.asarray()).hexdigest(),
        }


def row(folder, source, number, stem, label, camera=False):
    filename = f"{number}-{stem}.jpg"
    info = preview(source, folder / filename, camera)
    width, height = info["size"]
    return {
        "file": filename,
        "scene": number,
        "label": label,
        "note": f"{width} × {height} · {info['color']}",
        **info,
    }


def develop(folder, work):
    rows = []
    runs = {}
    for engine, recipe, label in VARIANTS:
        key = f"{engine}-{recipe}"
        probe = work / key
        if engine in BINARIES and not binary_available(engine):
            runs[key] = {"status": "indisponível"}
            continue
        times = render(engine, work / "3313.nef", probe, recipe)
        first = probe / "render1.tif"
        fingerprints = [pixel_hash(first), pixel_hash(probe / "render2.tif")]
        runs[key] = {
            "measurements": times,
            "rgb16": [f["pixels"] for f in fingerprints],
            "fingerprints": fingerprints,
            "repeat_equal": fingerprints[0] == fingerprints[1],
        }
        result = row(folder, first, "3313", key, label)
        if result["size"][0] >= result["size"][1]:
            raise ValueError("Orientação do NEF incorreta")
        rows.append(result)
    return rows, runs


def binary_available(engine):
    from .engines import binary

    return binary(engine).is_file()


def run(root, manifest, output):
    folder = private_output(root, output)
    checks = sources(root, manifest)
    folder.mkdir(mode=0o700, parents=True)
    work = folder / "work"
    work.mkdir(mode=0o700)
    for name, checksum in checks.items():
        dest = work / ("3313.nef" if name == CASES["3313"] else name)
        shutil.copyfile(root / name, dest)
        if digest(dest) != checksum:
            raise ValueError("Cópia inconsistente")
    rows, runs = develop(folder, work)
    for number, name in CASES.items():
        if number != "3313":
            rows.append(row(folder, work / name, number, "camera", "Câmera", True))
        rows.append(row(folder, work / f"PRONTAS-{number}.jpg", number, "ref", "Referência pronta"))
    if sources(root, manifest) != checks or digest(work / "3313.nef") != checks[CASES["3313"]]:
        raise ValueError("Integridade alterada")
    versions = {k: v[2] for k, v in BINARIES.items() if binary_available(k)}
    report = {
        "schema": 1,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "pillow": PIL.__version__,
        "rawpy": rawpy.__version__,
        "libraw": rawpy.libraw_version,
        "cli": versions,
        "runs": runs,
        "rows": rows,
        "inputs": checks,
    }
    with (folder / "report.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
    write_gallery(folder, rows)
    return len(rows)


def main():
    parser = argparse.ArgumentParser()
    for field in ("source", "manifest", "output"):
        parser.add_argument(field, type=Path)
    args = parser.parse_args()
    try:
        count = run(args.source, args.manifest, args.output)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        SyntaxError,
        ImageCms.PyCMSError,
        subprocess.SubprocessError,
        Image.DecompressionBombError,
    ) as exc:
        print(
            f"Falha na prova ({type(exc).__name__}). Confira catálogo, motores e destino novo.",
            file=sys.stderr,
        )
        return 1
    print(f"Prévias verificadas: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

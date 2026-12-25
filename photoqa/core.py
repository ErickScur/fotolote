"""Small Pillow-only checks; no input metadata is returned or logged."""

import io
import math
import statistics
import threading
import time
import warnings
from contextlib import contextmanager

from PIL import Image, ImageChops, ImageCms, ImageStat

MAX_PIXELS = 25_000_000
_WARNINGS_LOCK = threading.RLock()


class QAError(ValueError):
    """Safe public failure message."""


def positive_integer(value, maximum):
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= maximum:
        raise QAError(f"Inteiro esperado entre 1 e {maximum}.")
    return value


@contextmanager
def guarded_warnings(user="error", bomb=None):
    """The only way to change warning filters: they are process-wide, so one thread at a time.

    `user` is the action for UserWarning, `bomb` for DecompressionBombWarning (None leaves it).
    """
    with _WARNINGS_LOCK, warnings.catch_warnings():
        warnings.simplefilter(user, UserWarning)
        if bomb:
            warnings.simplefilter(bomb, Image.DecompressionBombWarning)
        yield


@contextmanager
def decoded(path, max_pixels=MAX_PIXELS):
    positive_integer(max_pixels, MAX_PIXELS)
    try:
        # the lock covers the reading only, never the caller's work
        with guarded_warnings():
            opened = Image.open(path)
        with opened as image:
            with guarded_warnings():
                if image.width * image.height > max_pixels:
                    raise QAError("Limite de pixels excedido.")
                if image.format not in {"JPEG", "PNG", "TIFF"}:
                    raise QAError("Formato não suportado; use JPEG, PNG ou TIFF.")
                if getattr(image, "n_frames", 1) != 1:
                    raise QAError("Imagem deve conter um único quadro.")
                if image.mode != "RGB":
                    raise QAError("Imagem deve ser RGB de 8 bits, sem transparência.")
                if "transparency" in image.info:
                    raise QAError("Transparência não suportada.")
                if image.getexif().get(274, 1) != 1:
                    raise QAError("Orientação deve estar aplicada aos pixels (valor 1).")
                icc = image.info.get("icc_profile")
                if not icc:
                    raise QAError("Perfil ICC obrigatório; não presumimos sRGB.")
                profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
                image.load()
            yield image, profile
    except QAError:
        raise
    except (
        OSError,
        ValueError,
        SyntaxError,
        TypeError,
        ImageCms.PyCMSError,
        Image.DecompressionBombError,
        UserWarning,
    ):
        raise QAError("Falha ao ler/decodificar imagem ou validar perfil ICC.") from None


def srgb(image, profile):
    return ImageCms.profileToProfile(
        image,
        profile,
        ImageCms.createProfile("sRGB"),
        outputMode="RGB",
        renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
    )


def inspect(path, max_pixels=MAX_PIXELS):
    with decoded(path, max_pixels) as (image, profile), srgb(image, profile):
        return {
            "width": image.width,
            "height": image.height,
            "mode": "RGB",
            "icc_valid": True,
            "orientation_applied": True,
        }


def validate_limit(value):
    if value is not None and (not math.isfinite(value) or not 0 <= value <= 255):
        raise QAError("Limite deve ser finito entre 0 e 255.")


def metrics(a, b):
    with ImageChops.difference(a, b) as difference:
        stats = ImageStat.Stat(difference)
        mae = sum(stats.mean) / 3
        rmse = math.sqrt(sum(v * v for v in stats.rms) / 3)
        maximum = max(high for low, high in stats.extrema)
    return {
        "mae": mae,
        "rmse": rmse,
        "max_error": maximum,
        "psnr_db": 20 * math.log10(255 / rmse) if rmse else None,
        "identical": maximum == 0,
    }


def compare(a, b, max_mae=None, max_rmse=None, max_error=None, max_pixels=MAX_PIXELS):
    for value in (max_mae, max_rmse, max_error):
        validate_limit(value)
    with decoded(a, max_pixels) as (first, p1), decoded(b, max_pixels) as (second, p2):
        if first.size != second.size:
            raise QAError("Imagens com geometria incompatível.")
        with srgb(first, p1) as left, srgb(second, p2) as right:
            result = metrics(left, right)
    limits = {"mae": max_mae, "rmse": max_rmse, "max_error": max_error}
    return {
        **result,
        "space": "sRGB encoded 8-bit",
        "limits": limits,
        "within_limits": all(v is None or result[k] <= v for k, v in limits.items()),
    }


def benchmark(path, repetitions=5, max_pixels=MAX_PIXELS):
    positive_integer(repetitions, 100)
    # Validate once before timing; this also warms the filesystem cache.
    info = inspect(path, max_pixels)
    samples = []
    for _ in range(repetitions):
        start = time.perf_counter()
        with decoded(path, max_pixels):
            pass
        samples.append(time.perf_counter() - start)
    ordered = sorted(samples)
    return {
        "repetitions": repetitions,
        "seconds": samples,
        "median_seconds": statistics.median(samples),
        "p95_seconds": ordered[math.ceil(0.95 * repetitions) - 1],
        "rgb_payload_bytes": info["width"] * info["height"] * 3,
        "peak_ram_bytes": None,
        "limitations": [
            "RAM de pico não medida; buffers, ICC e codec usam memória adicional.",
            "Cache aquecido; inclui abertura, validação e decodificação, sem conversão ICC.",
            "Sem previsão de lote, concorrência ou desempenho de motor RAW.",
        ],
    }

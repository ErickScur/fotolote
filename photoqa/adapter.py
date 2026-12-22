"""F39 reference adapter: normalize managed NEF/JPEG inputs in memory for strict RGB8 metrics."""

# F39-BEGIN
import io
import struct
import threading
import warnings

from PIL import Image, ImageCms, ImageOps

from photoqa.core import MAX_PIXELS, QAError, metrics, positive_integer, srgb, validate_limit

ADAPTER_VERSION = "photoqa-adapter-v1"
_WARNINGS_LOCK = threading.Lock()
_SOF_MARKERS = frozenset(
    {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)
VALID_ORIENTATIONS = frozenset(range(1, 9))
PENDING_REASONS = frozenset(
    {
        "perfil_indeterminado",
        "formato_nao_suportado",
        "dimensao_acima_do_limite",
        "geometria_incompativel",
        "fonte_antes_ausente",
    }
)


class PendingPair(Exception):
    """Expected non-comparable condition; keeps pair pending instead of error."""

    def __init__(self, reason, provenance=None):
        super().__init__(reason)
        self.reason = reason
        self.provenance = provenance


def raw_adapter_version():
    import rawpy

    return f"rawpy-{rawpy.__version__}-neutral-srgb8-v1"


def adapter_signature():
    return f"{ADAPTER_VERSION};{raw_adapter_version()}"


def _jpeg_header_pixels(blob):
    """Read SOF width*height before Pillow open so oversized headers never trigger bomb stderr."""
    if len(blob) < 4 or blob[0:2] != b"\xff\xd8":
        return None
    pos = 2
    end = len(blob)
    while pos + 1 < end:
        if blob[pos] != 0xFF:
            break
        while pos < end and blob[pos] == 0xFF:
            pos += 1
        if pos >= end:
            break
        marker = blob[pos]
        pos += 1
        if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        if pos + 2 > end:
            break
        seg_len = struct.unpack_from(">H", blob, pos)[0]
        if seg_len < 2 or pos + seg_len > end:
            break
        if marker in _SOF_MARKERS and seg_len >= 7:
            height, width = struct.unpack_from(">HH", blob, pos + 3)
            return int(width) * int(height)
        if marker == 0xDA:  # SOS
            break
        pos += seg_len
    return None


def _adapt_nef(blob, max_pixels):
    import numpy as np
    import rawpy

    try:
        with _WARNINGS_LOCK, warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(blob)) as header:
                if (
                    header.format != "TIFF"
                    or 50706 in header.tag_v2
                    or str(header.getexif().get(271, "")).strip() != "NIKON CORPORATION"
                ):
                    raise QAError("NEF inválido.")
        with rawpy.imread(io.BytesIO(blob)) as raw:
            width = int(raw.sizes.width)
            height = int(raw.sizes.height)
            if width <= 0 or height <= 0:
                raise QAError("NEF sem dimensões válidas.")
            if width * height > max_pixels:
                raise PendingPair("dimensao_acima_do_limite")
            rgb = raw.postprocess(
                demosaic_algorithm=rawpy.DemosaicAlgorithm.AHD,
                half_size=False,
                four_color_rgb=False,
                fbdd_noise_reduction=rawpy.FBDDNoiseReductionMode.Off,
                noise_thr=None,
                median_filter_passes=0,
                use_camera_wb=True,
                use_auto_wb=False,
                output_color=rawpy.ColorSpace.sRGB,
                output_bps=8,
                gamma=(2.4, 12.92),
                no_auto_bright=True,
                no_auto_scale=False,
                adjust_maximum_thr=0.0,
                bright=1.0,
                highlight_mode=rawpy.HighlightMode.Clip,
                exp_shift=1.0,
                exp_preserve_highlights=1.0,
            )
        if (
            not isinstance(rgb, np.ndarray)
            or rgb.dtype != np.uint8
            or rgb.ndim != 3
            or rgb.shape[2] != 3
            or not rgb.size
        ):
            raise QAError("Saída RAW inválida.")
        out_height, out_width = int(rgb.shape[0]), int(rgb.shape[1])
        if out_width * out_height > max_pixels:
            raise PendingPair("dimensao_acima_do_limite")
        image = Image.fromarray(rgb, mode="RGB")
        provenance = {
            "format": "NEF",
            "adapter": raw_adapter_version(),
            "color_source": "rawpy_srgb",
            "orientation_applied": "libraw",
            "width": out_width,
            "height": out_height,
        }
        return image, provenance
    except (PendingPair, QAError):
        raise
    except (
        rawpy.LibRawError,
        OSError,
        ValueError,
        SyntaxError,
        TypeError,
        Image.DecompressionBombError,
        UserWarning,
    ):
        raise QAError("Falha ao revelar referência NEF.") from None


def _exif_colorspace(exif):
    try:
        sub = exif.get_ifd(34665)
        if isinstance(sub, dict) and 40961 in sub:
            return sub[40961]
    except (KeyError, ValueError, TypeError, AttributeError):
        pass
    return exif.get(40961)


def _adapt_jpeg(blob, max_pixels):
    header_pixels = _jpeg_header_pixels(blob)
    if header_pixels is not None and header_pixels > max_pixels:
        raise PendingPair("dimensao_acima_do_limite")
    try:
        with _WARNINGS_LOCK, warnings.catch_warnings():
            warnings.simplefilter("error", UserWarning)
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            try:
                image = Image.open(io.BytesIO(blob))
            except Image.DecompressionBombError:
                raise PendingPair("dimensao_acima_do_limite") from None
            try:
                # MPO is what cameras write as .JPG: the photo is the first frame
                if image.format not in {"JPEG", "MPO"}:
                    raise PendingPair("formato_nao_suportado")
                if image.width * image.height > max_pixels:
                    raise PendingPair("dimensao_acima_do_limite")
                if image.mode != "RGB" or "transparency" in image.info:
                    raise PendingPair("formato_nao_suportado")
                exif = image.getexif()
                orientation = exif.get(274, 1)
                if orientation not in VALID_ORIENTATIONS:
                    raise QAError("Orientação EXIF inválida.")
                icc = image.info.get("icc_profile")
                if icc:
                    profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
                    color_source = "embedded_icc"
                elif _exif_colorspace(exif) == 1:
                    profile = None
                    color_source = "exif_declared_srgb"
                else:
                    raise PendingPair("perfil_indeterminado")
            except Exception:
                image.close()
                raise
        try:
            image.load()
            if orientation != 1:
                oriented = ImageOps.exif_transpose(image)
                orientation_applied = "exif_transposed"
            else:
                oriented = image.copy()
                orientation_applied = "none"
        finally:
            image.close()
        try:
            if profile is not None:
                normalized = srgb(oriented, profile)
                oriented.close()
            else:
                normalized = oriented
        except Exception:
            oriented.close()
            raise
        provenance = {
            "format": "JPEG",
            "adapter": ADAPTER_VERSION,
            "color_source": color_source,
            "orientation_applied": orientation_applied,
            "width": normalized.width,
            "height": normalized.height,
        }
        return normalized, provenance
    except (PendingPair, QAError):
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
        raise QAError("Falha ao decodificar referência JPEG ou perfil ICC.") from None


def adapt_reference(blob, fmt, max_pixels=MAX_PIXELS):
    """Normalize a managed NEF or JPEG reference in memory to 8-bit sRGB."""
    positive_integer(max_pixels, MAX_PIXELS)
    if fmt == "NEF":
        return _adapt_nef(blob, max_pixels)
    if fmt == "JPEG":
        return _adapt_jpeg(blob, max_pixels)
    raise PendingPair("formato_nao_suportado")


def compare_adapted(
    before_blob,
    before_fmt,
    after_blob,
    after_fmt,
    *,
    max_pixels=MAX_PIXELS,
    max_mae=None,
    max_rmse=None,
    max_error=None,
):
    """Adapt both references in memory, verify compatible geometry, and run strict RGB8 metrics."""
    for value in (max_mae, max_rmse, max_error):
        validate_limit(value)
    before_img = None
    after_img = None
    try:
        before_img, before_prov = adapt_reference(before_blob, before_fmt, max_pixels=max_pixels)
        after_img, after_prov = adapt_reference(after_blob, after_fmt, max_pixels=max_pixels)
        provenance = {"before": before_prov, "after": after_prov}
        if before_img.size != after_img.size:
            raise PendingPair("geometria_incompativel", provenance=provenance)
        result = metrics(before_img, after_img)
    finally:
        if before_img is not None:
            before_img.close()
        if after_img is not None:
            after_img.close()
    limits = {"mae": max_mae, "rmse": max_rmse, "max_error": max_error}
    return provenance, {
        **result,
        "space": "sRGB encoded 8-bit",
        "limits": limits,
        "within_limits": all(v is None or result[k] <= v for k, v in limits.items()),
    }


# F39-END

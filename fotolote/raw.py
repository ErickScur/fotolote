"""Isolated RAW worker: python -I /absolute/path/raw.py INPUT.nef OUTPUT.tif RECIPE.

Only operate on private working copies supplied by the caller. LibRaw applies
camera orientation; no second rotation or original EXIF is written. All recipes
use camera WB, full resolution AHD, sRGB transfer (2.4, 12.92), 16-bit RGB,
standard sensor scaling, no denoising and no automatic brightness. Neutral uses
unit exposure/brightness and clips highlights. Fixed uses brightness 1.15.
Scene is an unlearned indoor-court proposal: linear exposure 1.25, full highlight
preservation, and LibRaw highlight blending. It makes no reference-image claim.
"""

import sys
from pathlib import Path

import numpy as np
import rawpy
import tifffile
from PIL import ImageCms


class RawError(Exception):
    """Sanitized processing error suitable for the worker boundary."""


def _parameters(recipe: str) -> dict:
    recipes = {
        "neutral": (1.0, 1.0, rawpy.HighlightMode.Clip),
        "fixed": (1.15, 1.0, rawpy.HighlightMode.Clip),
        "scene": (1.0, 1.25, rawpy.HighlightMode.Blend),
    }
    if recipe not in recipes:
        raise RawError("RAW processing failed.")
    brightness, exposure, highlights = recipes[recipe]
    return {
        "demosaic_algorithm": rawpy.DemosaicAlgorithm.AHD,
        "half_size": False,
        "four_color_rgb": False,
        "fbdd_noise_reduction": rawpy.FBDDNoiseReductionMode.Off,
        "noise_thr": None,
        "median_filter_passes": 0,
        "use_camera_wb": True,
        "use_auto_wb": False,
        "output_color": rawpy.ColorSpace.sRGB,
        "output_bps": 16,
        "gamma": (2.4, 12.92),
        "no_auto_bright": True,
        "no_auto_scale": False,
        "adjust_maximum_thr": 0.0,
        "bright": brightness,
        "highlight_mode": highlights,
        "exp_shift": exposure,
        "exp_preserve_highlights": 1.0,
    }


def render_raw(source: Path, output: Path, recipe: str) -> None:
    """Render a working NEF exclusively; remove partial outputs on failure."""
    created = False
    try:
        params = _parameters(recipe)
        source, output = Path(source), Path(output)
        if source.suffix.lower() != ".nef" or output.suffix.lower() not in {".tif", ".tiff"}:
            raise ValueError("Unsupported input or output")
        if not source.is_file():
            raise ValueError("Missing input")
        with output.open("xb") as stream:
            created = True
            with rawpy.imread(str(source)) as raw:
                rgb = raw.postprocess(**params)
            if (
                not isinstance(rgb, np.ndarray)
                or rgb.dtype != np.uint16
                or rgb.ndim != 3
                or rgb.shape[2] != 3
                or not rgb.size
            ):
                raise ValueError("Invalid decoder pixels")
            profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
            tifffile.imwrite(
                stream,
                rgb,
                photometric="rgb",
                metadata=None,
                extratags=[(34675, "B", len(profile), profile, False)],
            )
    except Exception:  # noqa: BLE001 -- sanitize native decoder errors at process boundary.
        if created:
            try:
                output.unlink(missing_ok=True)
            except OSError:
                raise RawError("RAW processing failed.") from None
        raise RawError("RAW processing failed.") from None


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 3:
        print("Usage: raw.py INPUT.nef OUTPUT.tif RECIPE", file=sys.stderr)
        return 2
    try:
        render_raw(Path(args[0]), Path(args[1]), args[2])
    except RawError:
        print("RAW processing failed.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

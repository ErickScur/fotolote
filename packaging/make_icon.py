"""Draw the program icon with Pillow, for the .exe and for the page. Run once; both are committed.

uv run --frozen python packaging/make_icon.py
"""

import math
from pathlib import Path

from PIL import Image, ImageDraw

SIZES = (16, 24, 32, 48, 64, 128, 256)
ROOT = Path(__file__).resolve().parent.parent
TARGETS = (ROOT / "packaging" / "fotolote.ico", ROOT / "fotolote" / "static" / "icone.ico")

# the colours of the screen (styles.css); the mark has the same shape there, in SVG
TILE = (24, 24, 24, 255)  # --bg
DISC = (128, 200, 255, 255)  # --accent
BLADE = (59, 130, 181, 255)
BOX = 64  # side of the drawing's own square, as in the SVG viewBox


def _curve(p0, p1, p2, p3, steps=48):
    for n in range(steps + 1):
        t = n / steps
        a, b, c, d = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3
        yield tuple(a * w + b * x + c * y + d * z for w, x, y, z in zip(p0, p1, p2, p3))


def _arc(start, stop, steps=96):
    """The disc's edge from one angle to another, in degrees, clockwise on the screen."""
    for n in range(steps + 1):
        angle = math.radians(start + (stop - start) * n / steps)
        yield 32 + 28 * math.cos(angle), 32 + 28 * math.sin(angle)


def draw(size=256):
    """A shutter of two overlapping blades with its opening in the middle."""
    scale = max(4, 256 // size)  # draw big, shrink for smooth edges
    side = size * scale
    # small sizes use the whole tile, or the opening closes
    zoom = side / BOX * (1.08 if size <= 24 else 0.92)
    offset = side / 2 - 32 * zoom
    image = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    paint = ImageDraw.Draw(image)
    paint.rounded_rectangle((0, 0, side - 1, side - 1), radius=side // 5, fill=TILE)

    def shape(points, fill):
        paint.polygon([(x * zoom + offset, y * zoom + offset) for x, y in points], fill=fill)

    shape(_arc(0, 360), DISC)
    shape([*_arc(-60, 120), *_curve((18, 56.2), (35, 52), (47, 41), (46, 7.8))], BLADE)
    shape(
        [
            *_curve((44, 14), (46, 32), (36, 46), (20, 50)),
            *_curve((20, 50), (18, 32), (28, 18), (44, 14)),
        ],
        TILE,
    )
    return image.resize((size, size), Image.Resampling.LANCZOS)


def main():
    pictures = [draw(size) for size in SIZES]  # each size drawn for itself, never shrunk
    for target in TARGETS:
        pictures[-1].save(
            target,
            format="ICO",
            sizes=[(size, size) for size in SIZES],
            append_images=pictures[:-1],
        )
        print(f"Ícone gravado em {target.name}")


if __name__ == "__main__":
    main()

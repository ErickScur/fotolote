"""Draw the program icon (`packaging/fotolote.ico`) with Pillow. Run once; the .ico is committed.

uv run --frozen python packaging/make_icon.py
"""

from pathlib import Path

from PIL import Image, ImageDraw

SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
TARGET = Path(__file__).with_name("fotolote.ico")


BACKGROUND = (28, 27, 26, 255)
ACCENT = (217, 138, 60, 255)  # the same orange as the screen (--accent)
PAPER = (245, 240, 232, 255)


def draw(size=256):
    """A small stack of photos: two sheets behind, the developed one in front."""
    scale = 4  # draw big, shrink for smooth edges
    s = size * scale
    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    paint = ImageDraw.Draw(image)
    paint.rounded_rectangle((0, 0, s - 1, s - 1), radius=s // 5, fill=BACKGROUND)

    def sheet(left, top, fill):
        box = (int(s * left), int(s * top), int(s * (left + 0.52)), int(s * (top + 0.40)))
        paint.rounded_rectangle(box, radius=s // 28, fill=fill)
        return box

    sheet(0.32, 0.20, (92, 86, 80, 255))
    sheet(0.24, 0.29, (150, 141, 131, 255))
    x0, y0, x1, y1 = sheet(0.16, 0.38, PAPER)
    m = s // 40  # white margin of the print
    paint.rounded_rectangle((x0 + m, y0 + m, x1 - m, y1 - m), radius=s // 50, fill=ACCENT)
    r = int(s * 0.045)  # the sun
    cx, cy = x0 + int((x1 - x0) * 0.74), y0 + int((y1 - y0) * 0.32)
    paint.ellipse((cx - r, cy - r, cx + r, cy + r), fill=PAPER)
    base = y1 - m  # two hills
    paint.polygon(
        [
            (x0 + m, base),
            (x0 + int((x1 - x0) * 0.34), y0 + int((y1 - y0) * 0.42)),
            (x0 + int((x1 - x0) * 0.62), base),
        ],
        fill=BACKGROUND,
    )
    paint.polygon(
        [
            (x0 + int((x1 - x0) * 0.42), base),
            (x0 + int((x1 - x0) * 0.66), y0 + int((y1 - y0) * 0.58)),
            (x1 - m, base),
        ],
        fill=(60, 56, 52, 255),
    )
    return image.resize((size, size), Image.LANCZOS)


def main():
    draw(256).save(TARGET, format="ICO", sizes=SIZES)
    print(f"Ícone gravado em {TARGET.name}")


if __name__ == "__main__":
    main()

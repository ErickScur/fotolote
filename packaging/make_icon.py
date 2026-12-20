"""Draw the program icon (`packaging/fotolote.ico`) with Pillow. Run once; the .ico is committed.

uv run --frozen python packaging/make_icon.py
"""

from pathlib import Path

from PIL import Image, ImageDraw

SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
TARGET = Path(__file__).with_name("fotolote.ico")


def draw(size=256):
    scale = 4  # draw big, shrink for smooth edges
    s = size * scale
    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    paint = ImageDraw.Draw(image)
    paint.rounded_rectangle((0, 0, s - 1, s - 1), radius=s // 5, fill=(31, 41, 55, 255))
    # a lens: three rings and a highlight
    center = s // 2
    for radius, color in (
        (0.36, (209, 213, 219, 255)),
        (0.29, (55, 65, 81, 255)),
        (0.20, (37, 99, 235, 255)),
        (0.09, (15, 23, 42, 255)),
    ):
        r = int(s * radius)
        paint.ellipse((center - r, center - r, center + r, center + r), fill=color)
    h = int(s * 0.06)
    paint.ellipse((center - 2 * h, center - 3 * h, center - h, center - 2 * h), fill=(255,) * 4)
    return image.resize((size, size), Image.LANCZOS)


def main():
    draw(256).save(TARGET, format="ICO", sizes=SIZES)
    print(f"Ícone gravado em {TARGET.name}")


if __name__ == "__main__":
    main()

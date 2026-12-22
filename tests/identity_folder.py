"""F09: a fixed synthetic folder whose automatic edit was recorded with the code before F09.

`tests/data/identidade_f09.json` holds those recipes. With nothing learned the program must
still produce them, number by number.
"""

import numpy as np
from PIL import Image

# name, camera, capture, ISO, background level, subject level, bright window share
PHOTOS = (
    ("palco_1", "NIKON D7000", "2026:06:15 18:00:00", 3200, 6, 60, 0.0),
    ("palco_2", "NIKON D7000", "2026:06:15 18:00:20", 3200, 8, 75, 0.0),
    ("palco_3", "NIKON D7000", "2026:06:15 18:00:40", 3200, 5, 45, 0.0),
    ("janela_1", "NIKON D750", "2026:06:15 19:00:00", 200, 90, 55, 0.45),
    ("janela_2", "NIKON D750", "2026:06:15 19:00:20", 200, 95, 70, 0.40),
    ("suave_1", "NIKON D750", "2026:06:15 20:00:00", 400, 120, 130, 0.0),
    ("suave_2", "NIKON D750", "2026:06:15 20:00:20", 400, 115, 105, 0.0),
    ("escura_1", "NIKON D750", "2026:06:15 21:00:00", 6400, 25, 35, 0.0),
    ("clara_1", "NIKON D750", "2026:06:15 22:00:00", 100, 190, 215, 0.2),
)


def write_photo(path, camera, capture, iso, background, subject, window):
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    exif[272] = camera
    sub = exif.get_ifd(34665)
    sub.update(
        {
            36867: capture,
            34855: iso,
            33434: 0.005,
            33437: 2.8,
            37385: 0,
            40961: 1,
            42033: f"BODY-{camera}",
        }
    )
    pixels = np.empty((200, 240, 3), dtype=np.float32)
    pixels[:] = (background, background * 0.98, background * 0.95)
    pixels += np.linspace(-4, 4, 240, dtype=np.float32)[None, :, None]
    if window:
        pixels[:, : int(240 * window)] = (240, 242, 245)
    pixels[60:150, 85:165] = (subject, subject * 0.9, subject * 0.82)
    Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8), "RGB").save(
        path, "JPEG", exif=exif, quality=95, subsampling=0
    )


def build(root):
    root.mkdir(parents=True)
    for name, *rest in PHOTOS:
        write_photo(root / f"{name}.jpg", *rest)
    return root


def recipes(rev):
    """File name -> current controls of every photo."""
    rows = rev._conn.execute(
        "SELECT s.rel_path, r.controls_json FROM sources s "
        "JOIN recipe_revisions r ON r.id = s.current_revision_id WHERE s.session_id = ? "
        "ORDER BY s.rel_path",
        (rev.session_id,),
    ).fetchall()
    return {row[0]: row[1] for row in rows}

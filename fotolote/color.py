"""Colour of the sources: the one NEF development and the JPEG conversion to sRGB."""

import io
import os
import struct
from concurrent.futures import ThreadPoolExecutor

import rawpy
from PIL import Image, ImageCms

SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))

# Version of the NEF development in what is recorded (JPEG keeps `export.ENGINE_VERSION`):
# raise it whenever `nef_params` or anything else changes the pixels of a NEF.
NEF_VERSION = "fotolote-nef-2"


def nef_params(half_size):
    """The only way a NEF is developed: linear 16-bit sRGB with the camera white balance.

    `adjust_maximum_thr` at 0 keeps the white level of the camera; the library's default moves
    it to the brightest pixel of each photo (magenta highlights, light that varies by frame).
    """
    return {
        "half_size": half_size,
        "use_camera_wb": True,
        "use_auto_wb": False,
        "no_auto_bright": True,
        "output_bps": 16,
        "gamma": (1, 1),
        "output_color": rawpy.ColorSpace.sRGB,
        "adjust_maximum_thr": 0.0,
    }


def _adobe_rgb_icc():
    """A minimal ICC v2 profile of Adobe RGB (1998), built here: cameras embed none."""

    def fixed(*values):
        return b"".join(struct.pack(">i", round(v * 65536)) for v in values)

    def xyz(*values):
        return b"XYZ " + bytes(4) + fixed(*values)

    name = b"Adobe RGB (1998) compativel\0"
    curve = b"curv" + bytes(4) + struct.pack(">IH", 1, 563)  # gamma 563/256
    tags = [
        (b"desc", b"desc" + bytes(4) + struct.pack(">I", len(name)) + name + bytes(78)),
        (b"cprt", b"text" + bytes(4) + b"Sem direitos reservados\0"),
        (b"wtpt", xyz(0.95045, 1.0, 1.08905)),
        (b"rXYZ", xyz(0.60974, 0.31111, 0.01947)),  # D65 primaries adapted to D50
        (b"gXYZ", xyz(0.20528, 0.62567, 0.06087)),
        (b"bXYZ", xyz(0.14919, 0.06322, 0.74457)),
        (b"rTRC", curve),
        (b"gTRC", curve),
        (b"bTRC", curve),
    ]
    table, body = struct.pack(">I", len(tags)), b""
    start = 128 + 4 + 12 * len(tags)
    for tag, data in tags:
        table += tag + struct.pack(">II", start + len(body), len(data))
        body += data + bytes(-len(data) % 4)
    header = bytearray(128)
    header[0:4] = struct.pack(">I", start + len(body))
    header[8:12] = bytes([2, 0x10, 0, 0])
    header[12:24] = b"mntrRGB XYZ "
    header[36:40] = b"acsp"
    header[68:80] = fixed(0.9642, 1.0, 0.8249)  # D50, the connection space
    return bytes(header) + table + body


ADOBE_RGB = ImageCms.ImageCmsProfile(io.BytesIO(_adobe_rgb_icc()))


def declared(image):
    """Colour space the EXIF names for a picture with no profile: "srgb", "adobe" or None.

    Cameras in Adobe RGB write no ColorSpace value for it: the sign is the DCF interoperability
    index "R03". The file name (`_DSC...`) proves nothing.
    """
    exif = image.getexif()
    if exif.get_ifd(34665).get(40961) == 1:
        return "srgb"
    if str(exif.get_ifd(40965).get(1, "")).strip("\0 ") == "R03":
        return "adobe"
    return None


# F83: a big picture changes profile in bands of rows side by side: the very same bytes
STRIPS = max(1, min(6, os.cpu_count() or 1))
STRIP_MIN_PIXELS = 1_000_000
_POOL = ThreadPoolExecutor(max_workers=STRIPS)


def _transform_strip(transform, image, top, bottom):
    return transform.apply(image.crop((0, top, image.width, bottom)))


def _to_srgb(image, profile):
    intent = ImageCms.Intent.RELATIVE_COLORIMETRIC
    width, height = image.size
    if STRIPS == 1 or width * height < STRIP_MIN_PIXELS or height < STRIPS:
        return ImageCms.profileToProfile(
            image, profile, SRGB, outputMode="RGB", renderingIntent=intent
        )
    image.load()  # before the threads
    try:  # the errors of profileToProfile
        transform = ImageCms.buildTransform(profile, SRGB, image.mode, "RGB", intent)
        step = -(-height // STRIPS)
        tops = range(0, height, step)
        parts = _POOL.map(
            lambda top: _transform_strip(transform, image, top, min(top + step, height)), tops
        )
        out = Image.new("RGB", image.size)
        for top, part in zip(tops, parts, strict=True):
            out.paste(part, (0, top))
            out.info.update(part.info)
    except (OSError, TypeError, ValueError) as error:
        raise ImageCms.PyCMSError(error) from error
    return out


def convert(image, camera):
    icc = image.info.get("icc_profile")
    if icc:
        profile, label = ImageCms.ImageCmsProfile(io.BytesIO(icc)), "ICC → sRGB"
    else:
        space = declared(image) if camera else None
        if space == "srgb":
            return image.convert("RGB"), "sRGB declarado no EXIF"
        if space != "adobe" or image.mode != "RGB":
            raise ValueError("Cor de origem não identificada")
        profile, label = ADOBE_RGB, "Adobe RGB declarado no EXIF"
    return _to_srgb(image, profile), label

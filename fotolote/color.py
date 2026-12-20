"""Colour conversion shared by the experiment and the feature measurements."""

import io

from PIL import ImageCms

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

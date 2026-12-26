"""Images in a Gempub have to be PNG or JPEG."""

from __future__ import annotations

import os
import shutil
import subprocess

SUPPORTED_EXTS = {".png", ".jpg", ".jpeg"}
RASTER = {".gif": "gif", ".webp": "webp", ".bmp": "bmp", ".tif": "tiff", ".tiff": "tiff", ".avif": "avif"}
IMAGE_EXTS = {*SUPPORTED_EXTS, ".svg", *RASTER}


def extension(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def to_png_or_jpeg(name: str, media_type: str, data: bytes) -> tuple[str, bytes]:
    """Gempub images are PNG or JPEG, recognised by extension: convert or rename others.

    Returns the image unchanged if it can't be converted.
    """
    ext = extension(name)
    if data.startswith(b"\x89PNG"):
        return (name if ext == ".png" else name + ".png"), data
    if data.startswith(b"\xff\xd8\xff"):
        return (name if ext in (".jpg", ".jpeg") else name + ".jpg"), data
    if ext == ".svg" or media_type == "image/svg+xml":
        cmd = ["rsvg-convert", "--format=png"]
    else:
        fmt = RASTER.get(ext) or RASTER.get("." + media_type.removeprefix("image/"))
        if not fmt:
            return name, data
        cmd = ["magick", f"{fmt}:-[0]", "png:-"]
    if shutil.which(cmd[0]):
        try:
            png = subprocess.run(cmd, input=data, capture_output=True, timeout=60).stdout
        except subprocess.TimeoutExpired:
            png = b""
        if png.startswith(b"\x89PNG"):
            return name + ".png", png
    return name, data

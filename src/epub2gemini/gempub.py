"""Gempub (.gpub) output: the converted book as a ZIP archive with a metadata.txt.

Spec: https://codeberg.org/oppenlab/gempub
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

from .epub import Book

GPUB_VERSION = "1.0.0"
RASTER = {".gif": "gif", ".webp": "webp", ".bmp": "bmp", ".tif": "tiff", ".tiff": "tiff", ".avif": "avif"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".svg", *RASTER}
# An image link whose label says nothing about the picture
UNDESCRIBED = re.compile(r"^=> (assets/\S+\.(?:png|jpe?g))(?: \[Image\]| \1)?$", re.M | re.I)


@dataclass
class Result:
    files: list[str]
    warnings: list[str] = field(default_factory=list)


def convert_gempub(epub_path: str, out_file: str, opts=None) -> Result:
    from .convert import Options, convert

    opts = replace(opts or Options(nav=False), gempub=True)
    if opts.single:
        raise ValueError("a Gempub index is a table of contents, so the book can't be a single page")
    out = Path(out_file)
    with tempfile.TemporaryDirectory(prefix="epub2gemini-") as tmp:
        root = Path(tmp)
        files = convert(epub_path, tmp, opts)
        result = Result(files)
        n = sum(len(UNDESCRIBED.findall((root / f).read_text("utf-8"))) for f in files if f.endswith(".gmi"))
        if n:
            result.warnings.append(f"{n} image link(s) have no description in the EPUB; labelled just [Image]")
        for f in files:
            ext = Path(f).suffix.lower()
            if ext in IMAGE_EXTS - {".png", ".jpg", ".jpeg"}:
                tool = "rsvg-convert" if ext == ".svg" else "ImageMagick"
                result.warnings.append(f"{f}: kept as is, readers may not show it (converting to PNG needs {tool})")

        out.parent.mkdir(parents=True, exist_ok=True)
        part = out.with_name(out.name + ".part")
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
                for f in files:
                    z.write(root / f, f)
            os.replace(part, out)
        finally:
            part.unlink(missing_ok=True)
    return result


def metadata_text(book: Book, title: str, cover: str | None) -> str:
    fields = [("title", title), ("gpubVersion", GPUB_VERSION), ("index", "index.gmi"),
              ("author", ", ".join(book.authors))]
    if book.language.lower() != "und":
        fields.append(("language", book.language.replace("_", "-")))
    fields.append(("description", book.description))
    if full := _full_date(book.date):
        fields.append(("publishDate", full))
    elif m := re.match(r"(\d{4})(?:-\d\d)?$", book.date):
        fields.append(("published", m.group(1)))
    fields += [("revisionDate", _full_date(book.modified)), ("copyright", book.rights), ("cover", cover)]
    # one line per value
    clean = ((k, " ".join((v or "").split())) for k, v in fields)
    return "".join(f"{k}: {v}\n" for k, v in clean if v)


def _full_date(text: str) -> str:
    try:
        d = date.fromisoformat(text[:10]) if re.match(r"\d{4}-\d\d-\d\d", text) else None
    except ValueError:
        return ""
    # Calibre writes 0101-01-01 for "unknown"
    return d.isoformat() if d and d.year != 101 else ""


def to_png_or_jpeg(name: str, media_type: str, data: bytes) -> tuple[str, bytes]:
    """Gempub images are PNG or JPEG, recognised by extension: convert or rename others.

    Returns the image unchanged if it can't be converted.
    """
    ext = os.path.splitext(name)[1].lower()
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

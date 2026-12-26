"""Make a book from a folder of gemtext, such as a Gemini capsule."""

from __future__ import annotations

import os
import re
from pathlib import Path

from .book import METADATA, Gempub, GempubError, clean_path, heading, is_page, parse_metadata


def pack(folder: str | os.PathLike, *, exclude: str | os.PathLike | None = None, **metadata: str | None) -> Gempub:
    """Make a book from the files in `folder`, leaving out hidden ones and the file `exclude`.

    Metadata comes from the folder's metadata.txt, if any, and from the arguments, which win.
    A folder without an index.gmi gets a contents page, with its pages sorted by path.
    """
    root = Path(folder)
    if not root.is_dir():
        raise GempubError(f"{folder} is not a folder.")
    skip = Path(exclude).resolve() if exclude else None
    book = Gempub()
    real_root = root.resolve()
    for file in _files(root):
        path = file.relative_to(root).as_posix()
        # a link out of the folder could bring in a private file
        if file.resolve() == skip or not file.resolve().is_relative_to(real_root):
            continue
        if path == METADATA:
            book.metadata |= parse_metadata(file.read_bytes().decode("utf-8-sig", errors="replace"))
        else:
            book.add_file(path, file.read_bytes())
    book.metadata |= {k: v for k, v in metadata.items() if v}

    named = book.metadata.get("index")
    if named and book.resolve(named, "") is None and clean_path(named) not in book.files:
        raise GempubError(f"The index is not in the folder: {named}")
    if book.index not in book.files:
        for path in sorted(filter(is_page, book.files), key=_natural):
            text = book.read(path)
            book.add_page(path, text, heading(text) or Path(path).stem)
    if not book.title:
        book.metadata["title"] = heading(book.read(book.index)) if book.index in book.files else ""
        book.metadata["title"] = book.title or real_root.name
    return book


def _files(root: Path):
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__MACOSX")
        for name in sorted(names):
            if not name.startswith(".") and (Path(folder) / name).is_file():
                yield Path(folder) / name


def _natural(path: str) -> list:
    """Sort key that puts chapter2 before chapter10."""
    return [(0, int(s), "") if s.isdecimal() else (1, 0, s.lower()) for s in re.split(r"(\d+)", path) if s]

"""Check a book against the Gempub spec."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date

from .book import GPUB_VERSION, METADATA, Gempub, is_local, is_page, links
from .images import IMAGE_EXTS, SUPPORTED_EXTS, extension

ERROR, WARNING = "error", "warning"


@dataclass(frozen=True)
class Problem:
    level: str  # "error": the spec rules it out; "warning": readers may have trouble with it
    path: str  # the file it is in
    message: str

    def __str__(self) -> str:
        return f"{self.level}: {self.path}: {self.message}"


def check(book: Gempub) -> list[Problem]:
    """What is wrong with the book, errors first."""
    out = [*_metadata(book), *_contents(book)]
    for path in book.files:
        if is_page(path):
            out += _page(book, path)
    return sorted(dict.fromkeys(out), key=lambda p: p.level != ERROR)


def _metadata(book: Gempub):
    meta = book.metadata

    def problem(level, message):
        return Problem(level, METADATA, message)

    if not meta.get("title"):
        yield problem(ERROR, "no title")
    if not meta.get("gpubVersion"):
        yield problem(ERROR, "no gpubVersion")
    elif meta["gpubVersion"] != GPUB_VERSION:
        yield problem(WARNING, f"gpubVersion is {meta['gpubVersion']}, not {GPUB_VERSION}")
    if meta.get("index") and book.resolve(meta["index"], "") != book.index:
        yield problem(ERROR, f"the index is not in the book: {meta['index']}")
    if cover := meta.get("cover"):
        if not book.cover:
            yield problem(ERROR, f"the cover is not in the book: {cover}")
        elif extension(cover) not in SUPPORTED_EXTS:
            yield problem(ERROR, f"the cover is not a PNG or JPEG image: {cover}")
    for key in ("publishDate", "revisionDate"):
        if meta.get(key) and not _is_date(meta[key]):
            yield problem(WARNING, f"{key} is not a YYYY-MM-DD date: {meta[key]}")
    if meta.get("published") and not re.fullmatch(r"\d{4}", meta["published"]):
        yield problem(WARNING, f"published is not a YYYY year: {meta['published']}")
    if meta.get("language") and not re.fullmatch(r"[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8})*", meta["language"]):
        yield problem(WARNING, f"language is not a BCP 47 tag like en or pt-PT: {meta['language']}")


def _contents(book: Gempub):
    index = book.index
    text = book.read(index)
    targets = [t for url, _ in links(text) if (t := book.resolve(url, index)) and t != index]
    if not targets:
        yield Problem(WARNING, index, "links to no page in the book, so readers have no contents to show")
    for path, n in Counter(targets).items():
        if n > 1:
            yield Problem(WARNING, index, f"links to {path} {n} times: some readers show it as many times")
    # Pages that no chain of links from the index leads to
    seen, todo = {index}, [index]
    while todo:
        page = todo.pop()
        for url, _ in links(book.read(page)):
            target = book.resolve(url, page)
            if target and target not in seen:
                seen.add(target)
                if is_page(target):
                    todo.append(target)
    for path in book.files:
        if is_page(path) and path not in seen:
            yield Problem(WARNING, path, "no link leads to this page")


def _page(book: Gempub, path: str):
    if "\ufffd" in book.read(path) and "\ufffd".encode() not in book.files[path]:
        yield Problem(ERROR, path, "not valid text in " + (book.metadata.get("charset") or "UTF-8"))
    for url, label in links(book.read(path)):
        if not is_local(url):
            continue
        target = book.resolve(url, path)
        if target is None:
            yield Problem(ERROR, path, f"broken link: {url}")
            continue
        if url.startswith("/"):
            yield Problem(WARNING, path, f"link is not relative: {url}")
        ext = extension(target)
        if ext in IMAGE_EXTS:
            if not label:
                yield Problem(ERROR, path, f"image without a description: {url}")
            elif label in ("[Image]", url):
                yield Problem(WARNING, path, f"image without a real description: {url}")
            if ext not in SUPPORTED_EXTS:
                yield Problem(WARNING, path, f"not a PNG or JPEG image, readers may not show it: {url}")


def _is_date(text: str) -> bool:
    try:
        return bool(re.fullmatch(r"\d{4}-\d\d-\d\d", text)) and bool(date.fromisoformat(text))
    except ValueError:
        return False

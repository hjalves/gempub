"""The Gempub class: a book in memory, read from or written to a .gpub file."""

from __future__ import annotations

import codecs
import io
import os
import posixpath
import re
import tempfile
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

GPUB_VERSION = "1.0.0"
MIME_TYPE = "application/gpub+zip"
METADATA = "metadata.txt"
INDEX = "index.gmi"
PAGE_EXTS = (".gmi", ".gemini")
# The fields the spec names, in the order they are written
FIELDS = ("title", "gpubVersion", "index", "author", "language", "charset", "description", "published",
          "publishDate", "revisionDate", "copyright", "license", "version", "cover")
MAX_SIZE = 1 << 30  # unpacked: more than this is a ZIP bomb rather than a book


class GempubError(Exception):
    """The book can't be read or written. The message is a sentence for the user."""


@dataclass(frozen=True)
class Page:
    """An entry of the contents: a file in the book (usually gemtext) and its label."""

    path: str
    title: str


def is_page(path: str) -> bool:
    return path.lower().endswith(PAGE_EXTS)


def quote_path(path: str) -> str:
    """A path in the book as a link URL."""
    url = quote(path, safe="/-_.~")
    return "./" + url if url.startswith("/") else url


def clean_path(path: str) -> str:
    """'./book/../index.gmi' -> 'index.gmi'. Never leaves the book."""
    return posixpath.normpath("/" + path).lstrip("/")


def links(gemtext: str) -> Iterator[tuple[str, str]]:
    """(URL, label) of each link line; the label is "" if there is none."""
    pre = False
    for line in re.split(r"\r?\n", gemtext):
        if line.startswith("```"):
            pre = not pre
        elif line.startswith("=>") and not pre and (parts := line[2:].split(None, 1)):
            yield parts[0], parts[1].strip() if len(parts) > 1 else ""


def heading(gemtext: str) -> str:
    """The first heading, or ""."""
    pre = False
    for line in re.split(r"\r?\n", gemtext):
        if line.startswith("```"):
            pre = not pre
        elif line.startswith("#") and not pre and (text := line.lstrip("#").strip()):
            return text
    return ""


def is_local(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return not parts.scheme and not parts.netloc


class Gempub:
    """A Gempub book.

    ``metadata`` holds the values of metadata.txt and ``files`` all the other files, by
    path. A book without an index file gets one when saved: a contents page that links to
    the pages in the order they were added.
    """

    def __init__(self, title: str = "", **metadata: str):
        self.metadata: dict[str, str] = {"title": title, **metadata}
        self.files: dict[str, bytes] = {}
        self._added: dict[str, str] = {}  # page path -> title, for the generated index

    # -- making a book ----------------------------------------------------

    def add_file(self, path: str, data: bytes) -> None:
        """Add a file, like an image, at `path` in the book."""
        clean = clean_path(path)
        if not clean or clean == METADATA:
            raise GempubError(f"A file in a book can't be called {path!r}.")
        self.files[clean] = data

    def add_page(self, path: str, text: str, title: str = "") -> None:
        """Add a gemtext page. In the contents it has `title`, or else its first heading."""
        path = clean_path(path)
        self.add_file(path, text.encode("utf-8"))
        if path != self.index:
            self._added[path] = " ".join(title.split()) or heading(text) or posixpath.basename(path)

    def set_cover(self, path: str | os.PathLike, data: bytes | None = None) -> None:
        """Set the cover, a PNG or JPEG image: a file on disk or, with `data`, its path in the book."""
        if data is None:
            data = Path(path).read_bytes()
            path = Path(path).name
        path = clean_path(os.fspath(path))
        self.add_file(path, data)
        self.metadata["cover"] = path

    # -- reading a book ---------------------------------------------------

    @property
    def title(self) -> str:
        return self.metadata.get("title", "")

    @property
    def index(self) -> str:
        """Path of the index page. The file may not exist (yet)."""
        named = self.metadata.get("index", "")
        for path in (clean_path(named), clean_path(unquote(named))):
            if path and path in self.files:
                return path
        return INDEX

    @property
    def pages(self) -> list[Page]:
        """The contents in reading order: the files the index links to, each once."""
        if self.index not in self.files:
            return [Page(p, t) for p, t in self._added.items() if p in self.files]
        out: dict[str, Page] = {}
        for url, label in links(self.read(self.index)):
            path = self.resolve(url, self.index)
            if path and path != self.index:
                out.setdefault(path, Page(path, label or url))
        return list(out.values())

    @property
    def cover(self) -> str | None:
        """Path of the cover image, if there is one."""
        return self.resolve(quote_path(self.metadata.get("cover", "")), "") or None

    def read(self, path: str) -> str:
        """The text of a page."""
        # The index and the metadata are always UTF-8
        charset = self.metadata.get("charset") if path != self.index else None
        try:
            codecs.lookup(charset or "utf-8")
        except LookupError:
            charset = None
        return self.files[path].decode(charset or "utf-8", errors="replace").removeprefix("\ufeff")

    def resolve(self, url: str, page: str) -> str | None:
        """The file that a link on `page` leads to, or None if it isn't in the book.

        A folder stands for the index.gmi in it, as on a Gemini server.
        """
        if not url or not is_local(url):
            return None
        target = unquote(urlsplit(url).path)
        if not target:
            return page or None
        if target.startswith("/"):
            # the root of a zipped capsule may be the folder its index is in
            tries = [clean_path(target), clean_path(posixpath.dirname(self.index) + target)]
        else:
            tries = [clean_path(posixpath.join(posixpath.dirname(page), target))]
        for path in tries:
            for file in (path, posixpath.join(path, INDEX)):
                if file in self.files:
                    return file
        return None

    # -- files ------------------------------------------------------------

    @classmethod
    def open(cls, file) -> "Gempub":
        """Read a .gpub file, given its path or a binary file object."""
        book = cls()
        book.metadata = {}
        try:
            with zipfile.ZipFile(file) as z:
                infos = [i for i in z.infolist() if not i.is_dir()]
                if sum(i.file_size for i in infos) > MAX_SIZE:
                    raise GempubError("It's too big to be a book (over 1 GB unpacked).")
                files = {clean_path(i.filename): z.read(i) for i in infos}
        except (zipfile.BadZipFile, zlib.error, EOFError) as e:
            raise GempubError(f"It isn't a Gempub book, or it's damaged ({e}).") from e
        except (RuntimeError, NotImplementedError) as e:  # encrypted, or an unusual compression
            raise GempubError(f"Its files can't be unpacked ({e}).") from e
        book.metadata = parse_metadata(files.pop(METADATA, b"").decode("utf-8-sig", errors="replace"))
        book.files = files
        if book.index not in files:
            raise GempubError("It isn't a valid Gempub book: it has no index page.")
        return book

    def index_text(self) -> str:
        """The index page, generated if the book has none of its own."""
        if self.index in self.files:
            return self.read(self.index)
        out = [f"# {_line(self.title)}", ""]
        for text in (self.metadata.get("author") and "by " + self.metadata["author"], self.metadata.get("description")):
            if text:
                out += [_line(text), ""]
        out += ["## Contents", ""]
        out += [f"=> {quote_path(p.path)} {p.title}" for p in self.pages]
        return "\n".join(out) + "\n"

    def metadata_text(self) -> str:
        """The contents of metadata.txt."""
        meta = {**self.metadata, "gpubVersion": self.metadata.get("gpubVersion") or GPUB_VERSION, "index": self.index}
        keys = [k for k in FIELDS if k in meta] + [k for k in meta if k not in FIELDS]
        return "".join(f"{k}: {_line(meta[k])}\n" for k in keys if _line(meta[k]))

    def to_bytes(self) -> bytes:
        """The book as the contents of a .gpub file."""
        if not _line(self.title):
            raise GempubError("A book needs a title.")
        if self.index not in self.files and not self.pages:
            raise GempubError("The book has no pages.")
        files = {METADATA: self.metadata_text().encode("utf-8"), self.index: self.index_text().encode("utf-8")}
        files |= {p: d for p, d in self.files.items() if p != self.index}
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for path, data in files.items():
                # a fixed date, so that the same book is always the same file
                info = zipfile.ZipInfo(path, (1980, 1, 1, 0, 0, 0))
                info.external_attr = 0o644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, data)
        return buf.getvalue()

    def save(self, path: str | os.PathLike) -> None:
        """Write the .gpub file, replacing any file there once the new one is complete."""
        data = self.to_bytes()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp, 0o666 & ~umask)
            os.replace(tmp, path)
        except BaseException:
            os.unlink(tmp)
            raise


def parse_metadata(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        key, colon, value = line.partition(":")
        if colon and key.strip():
            out.setdefault(key.strip(), value.strip())
    return out


def _line(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()

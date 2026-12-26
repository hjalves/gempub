"""Reading an EPUB (2 or 3): container, OPF metadata, manifest, spine, TOC."""

from __future__ import annotations

import os
import posixpath
import re
import zlib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urldefrag
from xml.etree import ElementTree as ET

from ..book import GempubError
from .html import parse_html, text_of


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _find_all(el: ET.Element, name: str):
    return [e for e in el.iter() if _local(e.tag) == name]


def _attr(el: ET.Element, name: str) -> str | None:
    for k, v in el.attrib.items():
        if _local(k) == name:
            return v
    return None


def resolve(base: str, href: str) -> tuple[str, str]:
    """Resolve an href relative to the zip path `base`. Returns (path, fragment)."""
    href, frag = urldefrag(href)
    href = unquote(href)
    if not href:
        return base, frag
    path = posixpath.normpath(posixpath.join(posixpath.dirname(base), href))
    return path.lstrip("/"), frag


@dataclass
class TocEntry:
    label: str
    path: str
    fragment: str
    depth: int


@dataclass
class Book:
    zf: zipfile.ZipFile
    opf_path: str
    title: str = ""
    authors: list[str] = field(default_factory=list)
    language: str = ""
    date: str = ""
    modified: str = ""
    rights: str = ""
    publisher: str = ""
    description: str = ""
    manifest: dict[str, tuple[str, str]] = field(default_factory=dict)  # id -> (path, media-type)
    spine: list[str] = field(default_factory=list)  # paths
    toc: list[TocEntry] = field(default_factory=list)
    cover: str | None = None  # path of cover image
    nav_path: str | None = None  # the EPUB 3 contents page

    def __enter__(self) -> "Book":
        return self

    def __exit__(self, *exc) -> None:
        self.zf.close()

    def read(self, path: str) -> bytes:
        try:
            return self.zf.read(path)
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError) as e:
            raise GempubError(f"The EPUB is damaged: {path} can't be unpacked ({e}).") from e

    def exists(self, path: str) -> bool:
        try:
            self.zf.getinfo(path)
            return True
        except KeyError:
            return False

    def media_type(self, path: str) -> str:
        for p, mt in self.manifest.values():
            if p == path:
                return mt
        return ""


def decode(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    m = re.match(rb'<\?xml[^>]*encoding=["\']([\w.-]+)["\']', data)
    enc = m.group(1).decode() if m else "utf-8"
    try:
        return data.decode(enc, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def open_epub(path: str | os.PathLike) -> Book:
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise GempubError("It isn't an EPUB book, or it's damaged (not a ZIP archive).") from e
    try:
        book = _read_package(zf)
        _refuse_drm(book)
    except (KeyError, StopIteration, ET.ParseError) as e:
        zf.close()
        raise GempubError(f"It isn't a valid EPUB book ({e or 'no package file'}).") from e
    except BaseException:
        zf.close()
        raise
    book.title = book.title or Path(path).stem
    return book


def _refuse_drm(book: Book) -> None:
    """encryption.xml also lists obfuscated fonts, which don't matter: look for chapters."""
    if book.exists("META-INF/encryption.xml"):
        encryption = ET.fromstring(book.read("META-INF/encryption.xml"))
        encrypted = {unquote(e.get("URI", "")) for e in _find_all(encryption, "CipherReference")}
        if encrypted & set(book.spine):
            raise GempubError("The EPUB is copy-protected (DRM), so its text can't be read.")


def _read_package(zf: zipfile.ZipFile) -> Book:
    container = ET.fromstring(zf.read("META-INF/container.xml"))
    rootfile = next(e for e in _find_all(container, "rootfile"))
    opf_path = rootfile.get("full-path") or ""
    book = Book(zf=zf, opf_path=opf_path)
    opf = ET.fromstring(zf.read(opf_path))

    # Metadata
    meta = next(iter(_find_all(opf, "metadata")), None)
    cover_id = None
    if meta is not None:
        for el in meta:
            name = _local(el.tag)
            text = (el.text or "").strip()
            if name == "title" and not book.title:
                book.title = " ".join(text.split())
            elif name == "creator" and text:
                book.authors.append(text)
            elif name == "language" and not book.language:
                book.language = text
            elif name == "date":
                event = _attr(el, "event")  # EPUB 2: publication, modification, creation...
                if event == "modification":
                    book.modified = book.modified or text
                elif not book.date or event == "publication":
                    book.date = text
            elif name == "rights" and not book.rights:
                book.rights = text
            elif name == "meta" and el.get("property") == "dcterms:modified":
                book.modified = text
            elif name == "publisher" and not book.publisher:
                book.publisher = text
            elif name == "description" and not book.description:
                # descriptions are often escaped HTML
                book.description = text_of(parse_html(text)) if "<" in text else text
            elif name == "meta" and el.get("name") == "cover":
                cover_id = el.get("content")

    # Manifest
    nav_path = None
    for item in _find_all(opf, "item"):
        href = item.get("href")
        if not href:
            continue
        p, _ = resolve(opf_path, href)
        book.manifest[item.get("id")] = (p, item.get("media-type", ""))
        props = (item.get("properties") or "").split()
        if "nav" in props:
            nav_path = book.nav_path = p
        if "cover-image" in props:
            book.cover = p
    if book.cover is None and cover_id in book.manifest:
        p, mt = book.manifest[cover_id]
        if mt.startswith("image/"):
            book.cover = p

    # Spine
    spine_el = next(iter(_find_all(opf, "spine")), None)
    ncx_path = None
    if spine_el is not None:
        toc_id = spine_el.get("toc")
        if toc_id in book.manifest:
            ncx_path = book.manifest[toc_id][0]
        for ref in _find_all(spine_el, "itemref"):
            idref = ref.get("idref")
            if idref in book.manifest:
                p, mt = book.manifest[idref]
                if p == nav_path and ref.get("linear") == "no":
                    continue  # the EPUB 3 nav page: the capsule index already has the contents
                if "html" in mt or p.endswith((".xhtml", ".html", ".htm")):
                    book.spine.append(p)
    if ncx_path is None:
        for p, mt in book.manifest.values():
            if mt == "application/x-dtbncx+xml":
                ncx_path = p

    # TOC: prefer EPUB 3 nav, fall back to NCX
    if nav_path and book.exists(nav_path):
        book.toc = _parse_nav(book, nav_path)
    if not book.toc and ncx_path and book.exists(ncx_path):
        book.toc = _parse_ncx(book, ncx_path)
    return book


def _parse_nav(book: Book, nav_path: str) -> list[TocEntry]:
    root = parse_html(decode(book.read(nav_path)))
    navs = [n for n in root.iter() if n.tag == "nav"]
    toc_nav = next((n for n in navs if "toc" in (n.attrs.get("epub:type") or "").split()), None)
    if toc_nav is None and navs:
        toc_nav = navs[0]
    if toc_nav is None:
        return []
    out: list[TocEntry] = []

    def walk_ol(ol, depth):
        for li in ol.children_tags("li"):
            a = next((c for c in li.children_tags() if c.tag in ("a", "span")), None)
            if a is not None:
                label = re.sub(r"\s+", " ", text_of(a)).strip()
                href = a.attrs.get("href")
                if href and label:
                    p, frag = resolve(nav_path, href)
                    out.append(TocEntry(label, p, frag, depth))
            for sub in li.children_tags("ol", "ul"):
                walk_ol(sub, depth + 1)

    for ol in toc_nav.iter():
        if ol.tag in ("ol", "ul"):
            walk_ol(ol, 0)
            break
    return out


def _parse_ncx(book: Book, ncx_path: str) -> list[TocEntry]:
    root = ET.fromstring(book.read(ncx_path))
    nav_map = next(iter(_find_all(root, "navMap")), None)
    if nav_map is None:
        return []
    out: list[TocEntry] = []

    def walk(el, depth):
        for np in el:
            if _local(np.tag) != "navPoint":
                continue
            label_el = next(iter(_find_all(np, "text")), None)
            content = next((c for c in np if _local(c.tag) == "content"), None)
            label = re.sub(r"\s+", " ", "".join(label_el.itertext()) if label_el is not None else "").strip()
            if content is not None and content.get("src") and label:
                p, frag = resolve(ncx_path, content.get("src"))
                out.append(TocEntry(label, p, frag, depth))
            walk(np, depth + 1)

    walk(nav_map, 0)
    return out

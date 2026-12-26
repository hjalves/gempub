"""EPUB -> Gempub book, or Gemini capsule (a directory of .gmi files plus assets)."""

from __future__ import annotations

import os
import posixpath
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlparse

from ..book import INDEX, Gempub, GempubError
from ..images import IMAGE_EXTS, SUPPORTED_EXTS, extension, to_png_or_jpeg
from .html import parse_html
from .reader import Book, decode, open_epub, resolve
from .render import Context, Renderer, Section, section_to_lines

PH = re.compile(r"\x00L([^\x00]*)\x00")  # placeholder for an internal link: \x00L<path>#<frag>\x00


@dataclass
class Options:
    split: bool = True  # split files at TOC anchors
    single: bool = False  # whole book in one index.gmi (capsules only)
    images: bool = True
    links: bool = True  # emit link lines for links inside the text
    nav: bool | None = None  # prev/next/contents links on each page; None: only in capsules
    min_chars: int = 200  # pages with less prose than this are merged into the next one


@dataclass
class OutSection:
    doc: str
    section: Section
    title: str = ""
    filename: str = ""
    from_toc: bool = False
    extra_docs: list[str] = field(default_factory=list)  # docs joined onto this section
    ids: list[tuple[str, str]] = field(default_factory=list)  # (doc, element id) on this page
    starts: list[tuple[str, str]] = field(default_factory=list)  # those that mark its start


def slugify(text: str, maxlen: int = 40) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return text[:maxlen].rstrip("-")


def link_quote(path: str) -> str:
    return quote(path, safe="/-_.~")


def _linked_starts(sections: list[OutSection]) -> dict[str, str]:
    """Files that a contents page links to the start of, with the link's label.

    A contents page is one that links to the start of at least three files: a link here or
    there is just a reference, like one to a page number.
    """
    out: dict[str, str] = {}
    starts = {key: o.doc for o in sections if o.section.anchor is None for key in [(o.doc, ""), *o.starts]}
    for o in sections:
        found: dict[str, str] = {}
        for block in o.section.blocks:
            for line in block.lines if block.kind == "link" else ():
                if m := PH.search(line):
                    path, _, frag = m.group(1).partition("#")
                    label = line[m.end():].strip()
                    doc = starts.get((path, frag), o.doc)
                    if doc != o.doc and re.search(r"[^\W\d_]", label):
                        found.setdefault(doc, label)
        if len(found) >= 3:
            for path, label in found.items():
                out.setdefault(path, label)
    return out


def gempub_contents(book: Book, sections: list[OutSection], target_of, split: bool) -> list[str]:
    """Index lines for a Gempub: its links are the reading order, so each page is linked once,
    and pages the EPUB's contents leave out are added after the page they follow."""
    entries: list[tuple[str, str]] = []  # (page filename, line)
    linked: dict[str, int] = {}  # page filename -> index in entries of its link
    for e in book.toc:
        t = target_of(e.path, e.fragment)
        if t is None:
            continue
        name, label = t.filename, "· " * e.depth + e.label
        if name not in linked:
            linked[name] = len(entries)
            entries.append((name, f"=> {link_quote(name)} {label}"))
        elif not split:
            entries.append((name, f"* {label}"))  # sections of a page: named, not linked
        elif entries[linked[name]][1].split(" ", 2)[2].lstrip("· ") != e.label:
            # a page merged from several, like "Part One" and "Chapter 1"
            i = linked[name]
            entries[i] = (name, f"{entries[i][1]} / {e.label}")
    prev = None
    for o in sections:
        if o.filename not in linked:
            at = max((i + 1 for i, (name, _) in enumerate(entries) if name == prev), default=0)
            entries.insert(at, (o.filename, f"=> {link_quote(o.filename)} {o.title}"))
        prev = o.filename
    return [line for _, line in entries]


def convert_epub(epub_path: str | os.PathLike, opts: Options | None = None) -> Gempub:
    """Convert an EPUB file to a Gempub book."""
    opts = opts or Options()
    if opts.single:
        raise GempubError("A Gempub can't be a single page: its index is a table of contents.")
    with open_epub(epub_path) as epub:
        files, cover = _convert(epub, opts, gempub=True)
        book = Gempub(epub.title, author=", ".join(epub.authors), description=epub.description,
                      copyright=epub.rights, revisionDate=_full_date(epub.modified))
        if epub.language.lower() != "und":
            book.metadata["language"] = epub.language.replace("_", "-")
        if full := _full_date(epub.date):
            book.metadata["publishDate"] = full
        elif m := re.match(r"(\d{4})(?:-\d\d)?$", epub.date):
            book.metadata["published"] = m.group(1)
        if cover and extension(cover) in SUPPORTED_EXTS:
            book.metadata["cover"] = cover
    book.metadata = {k: v for k, v in book.metadata.items() if v}
    for path, data in files.items():
        book.add_file(path, data)
    return book


def epub_to_capsule(epub_path: str | os.PathLike, out_dir: str | os.PathLike,
                    opts: Options | None = None) -> list[str]:
    """Convert an EPUB file to a Gemini capsule in `out_dir`. Returns the files written."""
    with open_epub(epub_path) as epub:
        files, _ = _convert(epub, opts or Options(), gempub=False)
    for path, data in files.items():
        dest = Path(out_dir) / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    return list(files)


def _full_date(text: str) -> str:
    try:
        d = date.fromisoformat(text[:10]) if re.match(r"\d{4}-\d\d-\d\d", text) else None
    except ValueError:
        return ""
    # Calibre writes 0101-01-01 for "unknown"
    return d.isoformat() if d and d.year != 101 else ""


def _page_bytes(lines: list[str]) -> bytes:
    return ("\n".join(lines).rstrip() + "\n").encode("utf-8")


def _convert(book: Book, opts: Options, gempub: bool) -> tuple[dict[str, bytes], str | None]:
    """The files of the converted book, and the path of its cover."""
    nav = not gempub if opts.nav is None else opts.nav
    opf_dir = posixpath.dirname(book.opf_path)
    assets: dict[str, str] = {}  # zip path -> output relative path
    converted: dict[str, bytes] = {}  # zip path -> image data that replaces the original
    if gempub and len(book.spine) > 1:
        # the index is the contents page
        book.spine = [p for p in book.spine if p != book.nav_path]
    spine_set = set(book.spine)

    def asset_target(path: str) -> str | None:
        if not opts.images or not book.exists(path):
            return None
        if path not in assets:
            rel = posixpath.relpath(path, opf_dir) if opf_dir else path
            if rel.startswith(".."):
                rel = path
            rel = "/".join(p for p in rel.split("/") if p != "..")  # never outside out_dir
            mt = book.media_type(path)
            if gempub and (mt.startswith("image/") or posixpath.splitext(rel)[1].lower() in IMAGE_EXTS):
                rel, converted[path] = to_png_or_jpeg(rel, mt, book.read(path))
            assets[path] = "assets/" + rel
        return link_quote(assets[path])

    # Split points: TOC fragments, per document
    split_ids: dict[str, set[str]] = {}
    if opts.split and not opts.single:
        for e in book.toc:
            if e.fragment and e.path in spine_set:
                split_ids.setdefault(e.path, set()).add(e.fragment)

    # 1. Render every spine document into sections, with link placeholders
    sections: list[OutSection] = []
    for doc in book.spine:
        if not book.exists(doc):
            continue
        root = parse_html(decode(book.read(doc)))

        def link(href: str, doc=doc) -> str | None:
            scheme = urlparse(href).scheme
            if scheme:
                return href if opts.links or scheme not in ("http", "https") else None
            path, frag = resolve(doc, href)
            if path in spine_set or (gempub and path == book.nav_path):
                return f"\x00L{path}#{frag}\x00"
            return asset_target(path)

        def asset(href: str, doc=doc) -> str | None:
            path, _ = resolve(doc, href)
            return asset_target(path)

        ctx = Context(link=link, asset=asset, split_ids=split_ids.get(doc, set()),
                      links_mode="after" if opts.links else "none")
        for s in Renderer(ctx).render(root):
            sections.append(OutSection(doc, s, ids=[(doc, i) for i in s.ids],
                                       starts=[(doc, i) for i in s.start_ids]))

    # An anchor after the last text of a section, like a page number, marks the start of the next
    for o, after in zip(sections, sections[1:]):
        moved = [i for i in o.section.end_ids if i not in o.section.start_ids]
        o.ids = [(d, i) for d, i in o.ids if i not in moved]
        after.ids[:0] = [(o.doc, i) for i in moved]
        after.starts += [(o.doc, i) for i in moved]

    # TOC labels by (doc, anchor)
    toc_label: dict[tuple[str, str | None], str] = {}
    for e in book.toc:
        toc_label.setdefault((e.path, e.fragment or None), e.label)

    for o in sections:
        lbl = toc_label.get((o.doc, o.section.anchor))
        if lbl is None and o.section.anchor is None:
            # a TOC entry may point at the first id of the document
            for i in o.section.ids[:1]:
                lbl = toc_label.get((o.doc, i))
        if lbl:
            o.title, o.from_toc = lbl, True
        else:
            o.title = o.section.heading or ""

    # 2. Drop empty sections; their ids (and TOC titles) move to the next section of the same doc
    kept: list[OutSection] = []
    pending: list[OutSection] = []
    for o in sections:
        if not o.section.has_content():
            pending.append(o)
            continue
        for p in pending:
            if p.doc == o.doc:
                o.ids[:0] = p.ids
                if p.from_toc and not o.from_toc:
                    o.title, o.from_toc = p.title, True
        pending = []
        kept.append(o)
    sections = kept

    # 2a. With a TOC, an EPUB file that no TOC entry points at, and that has no heading, is
    # usually a chapter continued in the next file (Gutenberg splits long chapters): join it
    # to the page before. But if the book's own contents page links to its start, it is a
    # chapter that the TOC lacks, because its title isn't marked up as a heading.
    if opts.split and not opts.single and book.toc:
        linked = _linked_starts(sections)
        for o in sections:
            if not o.from_toc and not o.section.heading and o.doc in linked:
                o.title = linked[o.doc]
        joined: list[OutSection] = []
        for o in sections:
            if (joined and o.section.anchor is None and not o.from_toc
                    and not o.section.heading and o.doc not in linked):
                prev = joined[-1]
                prev.section.blocks.extend(o.section.blocks)
                prev.ids.extend(o.ids)
                prev.extra_docs += [o.doc, *o.extra_docs]
            else:
                joined.append(o)
        sections = joined

    # 2b. Pages with (almost) no prose -- a cover, a title page, a "Part One" heading -- are
    # merged into the page that follows them.
    if not opts.single:
        merged: list[OutSection] = []
        carry: OutSection | None = None
        sizes = {id(o): o.section.text_size() for o in sections}
        for o in sections:
            if carry is not None:
                o.section.blocks[:0] = carry.section.blocks
                o.ids[:0] = carry.ids
                o.extra_docs += [carry.doc, *carry.extra_docs]
                if carry.from_toc or (carry.title and not o.from_toc):
                    o.title, o.from_toc = carry.title, carry.from_toc
                carry = None
            if sizes[id(o)] < opts.min_chars and o is not sections[-1]:
                carry = o
            else:
                merged.append(o)
        sections = merged

    # 3. Name files and build the link map
    first_of_doc: dict[str, OutSection] = {}
    by_id: dict[tuple[str, str], OutSection] = {}
    width = max(2, len(str(len(sections))))
    for n, o in enumerate(sections, 1):
        if not o.title:
            o.title = f"Section {n}"
        if opts.single:
            o.filename = "index.gmi"
        else:
            slug = slugify(o.title)
            o.filename = f"{n:0{width}d}{'-' + slug if slug else ''}.gmi"
        for d in [o.doc, *o.extra_docs]:
            first_of_doc.setdefault(d, o)
        for key in o.ids:
            by_id.setdefault(key, o)

    def target_of(path: str, frag: str) -> OutSection | None:
        if frag and (path, frag) in by_id:
            return by_id[(path, frag)]
        return first_of_doc.get(path)

    def resolve_lines(lines: list[str], here: str) -> list[str]:
        res = []
        for ln in lines:
            if "\x00" in ln:
                m = PH.search(ln)
                path, _, frag = m.group(1).partition("#")
                t = target_of(path, frag)
                name = t.filename if t else "index.gmi" if path == book.nav_path else here
                if name == here:
                    continue  # link into the same page (or nowhere): useless in gemtext
                ln = PH.sub(link_quote(name), ln)
            elif cover and ln == f"=> {cover} [Image]":
                ln = f"=> {cover} [Cover image]"
            res.append(ln)
        return res

    title = book.title
    # Gempub has the cover in metadata.txt: a link in the index would make it the first chapter
    cover = asset_target(book.cover) if gempub and book.cover else None
    files: dict[str, bytes] = {}

    # 4. Index page
    idx: list[str] = [f"# {title}", ""]
    if book.authors:
        idx.append("by " + ", ".join(book.authors))
        idx.append("")
    if book.description:
        for para in re.split(r"\n\s*\n", book.description.strip()):
            idx.append(re.sub(r"\s+", " ", para).strip())
            idx.append("")
    if book.cover and opts.images and not gempub:
        t = asset_target(book.cover)
        if t:
            idx.append(f"=> {t} [Cover image]")
            idx.append("")

    if opts.single:
        body: list[str] = []
        for o in sections:
            body.extend(section_to_lines(o.section.blocks))
            body.append("")
        idx.extend(resolve_lines(body, "index.gmi"))
    else:
        idx.append("## Contents")
        idx.append("")
        listed = set()
        if gempub:
            idx += gempub_contents(book, sections, target_of, opts.split)
            listed.add("index.gmi")
        elif book.toc:
            for e in book.toc:
                t = target_of(e.path, e.fragment)
                if t is None:
                    continue
                listed.add(t.filename)
                idx.append(f"=> {link_quote(t.filename)} {'· ' * e.depth}{e.label}")
        if not listed:
            # no usable TOC: list every page instead
            for o in sections:
                idx.append(f"=> {link_quote(o.filename)} {o.title}")

    meta = []
    if book.language:
        meta.append(f"Language: {book.language}")
    if book.date:
        meta.append(f"Date: {book.date[:10]}")
    if book.publisher:
        meta.append(f"Publisher: {book.publisher}")
    if meta:
        idx += [""] + meta
    files[INDEX] = _page_bytes(idx)

    # 5. Chapter pages
    if not opts.single:
        for n, o in enumerate(sections):
            lines: list[str] = []
            if nav:
                lines += [f"=> index.gmi {title}", ""]
            body = resolve_lines(section_to_lines(o.section.blocks), o.filename)
            # make sure every page starts with a heading (page title in clients)
            if not body or not body[0].startswith("#"):
                lines += [f"# {o.title}", ""]
            lines += body
            if nav:
                lines += [""]
                if n > 0:
                    p = sections[n - 1]
                    lines.append(f"=> {link_quote(p.filename)} ← {p.title}")
                lines.append("=> index.gmi ↑ Contents")
                if n + 1 < len(sections):
                    q = sections[n + 1]
                    lines.append(f"=> {link_quote(q.filename)} → {q.title}")
            files[o.filename] = _page_bytes(lines)

    # 6. Assets
    for src, dst in assets.items():
        files[dst] = converted[src] if src in converted else book.read(src)
    return files, assets.get(book.cover) if book.cover else None

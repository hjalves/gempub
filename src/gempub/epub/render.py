"""Render a parsed XHTML document to gemtext, optionally split into sections."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import unquote

from .html import Node

SKIP = {"head", "script", "style", "title", "noscript", "template", "button", "form", "input"}
BLOCK = {"p", "div", "section", "article", "aside", "header", "footer", "main", "nav",
         "figure", "figcaption", "address", "center", "body", "html", "dd", "dt", "dl",
         "caption", "details", "summary", "hgroup", "svg"}
HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 3, "h5": 3, "h6": 3}
WS = re.compile(r"[ \t\n\r\f\v]+")
GEM_MARKERS = ("=>", "```", "#", "* ", ">")
QUOTES = "\"'“‘„«"
DROP_CAP = re.compile(rf"[{QUOTES}]?[^\W\d_]{{1,2}}")  # alt text of an initial drawn as an image
# a footnote marker: 1, 12, *, †, a, iv ...
NOTEREF_RE = re.compile(r"^\W*(\d{1,3}|[*†‡§]{1,3}|[a-z]|[ivxl]{1,5})\W*$")


@dataclass
class Block:
    kind: str  # text, heading, li, pre, link, rule
    lines: list[str]


@dataclass
class Section:
    anchor: str | None
    blocks: list[Block] = field(default_factory=list)
    heading: str | None = None
    ids: list[str] = field(default_factory=list)
    start_ids: list[str] = field(default_factory=list)  # those before the first text
    end_ids: list[str] = field(default_factory=list)  # those after the last text

    def has_content(self) -> bool:
        return any(b.kind != "rule" for b in self.blocks)

    def text_size(self) -> int:
        """Characters of prose and links, not counting headings or image links."""
        return sum(len(ln) for b in self.blocks if b.kind in ("text", "li", "pre", "link")
                   for ln in b.lines if "[Image" not in ln)


def normalize_headings(blocks: list[Block]) -> list[Block]:
    """Shift heading levels so the page's top heading is '#'."""
    levels = [len(b.lines[0]) - len(b.lines[0].lstrip("#")) for b in blocks if b.kind == "heading"]
    if not levels or min(levels) == 1:
        return blocks
    shift = min(levels) - 1
    return [Block(b.kind, [b.lines[0][shift:]]) if b.kind == "heading" else b for b in blocks]


def escape_line(line: str) -> str:
    """Stop a plain text line from being parsed as a gemtext line type."""
    if line.startswith(GEM_MARKERS) or line == "*":
        return " " + line if line.startswith("```") else " " + line
    return line


@dataclass
class Context:
    # (doc_path, href) -> gemtext link target, or None to drop the link
    link: Callable[[str], str | None]
    # resource href -> link target (copies the asset)
    asset: Callable[[str], str | None]
    split_ids: set[str] = field(default_factory=set)
    links_mode: str = "after"  # after | none


class Renderer:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.sections: list[Section] = [Section(None)]
        self.buf: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.quote = 0
        self.lists: list[list] = []  # stack of [kind, counter]
        self.bullet: str | None = None
        self.pre = 0
        self.initial = ""  # a drop cap that is still to be joined to its word

    # -- output helpers -------------------------------------------------
    @property
    def sec(self) -> Section:
        return self.sections[-1]

    def add(self, kind: str, lines: list[str]):
        if not lines:
            return
        blocks = self.sec.blocks
        if kind == "link" and blocks and blocks[-1].kind == "link" and blocks[-1].lines == lines:
            return  # the same image/link twice in a row (e.g. an SVG cover and its fallback)
        blocks.append(Block(kind, lines))

    def flush(self, kind: str = "text", final: bool = False):
        text = "".join(self.buf)
        if self.initial:
            if text.strip() == self.initial and not final:
                self.buf = [self.initial]  # in a block of its own: the word goes on in the next one
                return []
            if self.buf[0] == self.initial and text[len(self.initial):].lstrip()[:1].isupper():
                text = self.initial + text[len(self.initial):].lstrip()
            self.initial = ""
        self.buf = []
        raw = [WS.sub(" ", ln).strip() for ln in text.split("\n")]
        # keep a single blank line where <br/><br/> separated lines (stanzas, letters)
        lines: list[str] = []
        for ln in raw:
            if ln or (lines and lines[-1]):
                lines.append(ln)
        while lines and not lines[-1]:
            lines.pop()
        if lines and self.links and kind != "heading" and self.ctx.links_mode != "none":
            # A block that is nothing but its link(s), like a TOC entry, becomes just the link lines
            if " ".join(ln for ln in lines if ln) == " ".join(label for _, label in self.links):
                self.bullet = None
                self.flush_links()
                return lines
        if lines:
            if kind == "heading":
                lines = [" ".join(lines)]
            else:
                lines = [escape_line(ln) for ln in lines]
                if self.bullet is not None:
                    lines[0] = self.bullet + lines[0]
                    self.bullet = None
                    kind = "li"
                if self.quote:
                    lines = ["> " + ln.lstrip() if ln else ">" for ln in lines]
            self.add(kind, lines)
        self.flush_links()
        return lines

    def flush_links(self):
        if self.links and self.ctx.links_mode != "none":
            seen = set()
            out = []
            for target, label in self.links:
                if (target, label) in seen:
                    continue
                seen.add((target, label))
                out.append(f"=> {target} {label}".rstrip())
            self.add("link", out)
        self.links = []

    # -- walking --------------------------------------------------------
    def render(self, root: Node) -> list[Section]:
        self.walk(root)
        self.flush(final=True)
        return self.sections

    def maybe_split(self, node: Node):
        ident = node.attrs.get("id") or (node.attrs.get("name") if node.tag == "a" else None)
        if ident and ident in self.ctx.split_ids:
            self.flush(final=True)
            self.sections.append(Section(ident))
        if ident:
            self.sec.ids.append(ident)
            if not self.sec.blocks and not "".join(self.buf).strip():
                self.sec.start_ids.append(ident)
            self.sec.end_ids.append(ident)

    def walk(self, node: Node):
        for child in node.children:
            if isinstance(child, str):
                if child.strip():
                    self.sec.end_ids = []
                if self.pre:
                    self.buf.append(child)
                else:
                    self.buf.append(WS.sub(" ", child))
            else:
                self.element(child)

    def element(self, n: Node):
        tag = n.tag
        if tag in SKIP:
            return
        self.maybe_split(n)
        if "hidden" in n.attrs or "display:none" in n.attrs.get("style", "").replace(" ", ""):
            return

        if tag in HEADINGS:
            self.flush(final=True)
            self.walk(n)
            lines = self.flush_heading(HEADINGS[tag])
            if lines and self.sec.heading is None:
                self.sec.heading = lines
        elif tag == "br":
            self.buf.append("\n")
        elif tag == "hr":
            self.flush(final=True)
            self.add("rule", ["· · ·"])
        elif tag == "blockquote":
            self.flush()
            self.quote += 1
            self.walk(n)
            self.flush()
            self.quote -= 1
        elif tag in ("ul", "ol"):
            self.flush()
            start = n.attrs.get("start", "1")
            self.lists.append([tag, int(start) - 1 if start.isdigit() else 0])
            self.walk(n)
            self.flush()
            self.lists.pop()
        elif tag == "li":
            self.flush()
            if self.lists and self.lists[-1][0] == "ol":
                self.lists[-1][1] += 1
                self.bullet = f"* {self.lists[-1][1]}. "
            else:
                self.bullet = "* "
            self.walk(n)
            self.flush()
            self.bullet = None
        elif tag == "pre":
            self.flush()
            self.pre += 1
            self.walk(n)
            self.pre -= 1
            text = "".join(self.buf).strip("\n")
            self.buf = []
            if text.strip():
                lines = text.split("\n")
                # A line that is itself ``` would end the block early
                lines = [(" " + ln if ln.startswith("```") else ln) for ln in lines]
                self.add("pre", ["```"] + lines + ["```"])
            self.flush_links()
        elif tag == "table":
            self.flush()
            self.table(n)
        elif tag in ("img", "image"):
            self.sec.end_ids = []
            src = n.attrs.get("src") or n.attrs.get("xlink:href") or n.attrs.get("href")
            alt0 = (n.attrs.get("alt") or "").strip()
            if DROP_CAP.fullmatch(alt0):
                # a drop-cap initial drawn as an image: keep the letter, skip the picture
                self.buf.append(alt0)
                if len(alt0.strip(QUOTES)) == 1 and not "".join(self.buf[:-1]).strip():
                    self.buf = [alt0]
                    self.initial = alt0
            elif src:
                target = self.ctx.asset(src)
                if target:
                    alt = WS.sub(" ", n.attrs.get("alt") or n.attrs.get("title") or "").strip()
                    stem = unquote(src).rsplit("/", 1)[-1].rsplit(".", 1)[0]
                    if alt.lower() in (stem.lower(), "image", "img", "cover"):
                        alt = ""  # a filename or placeholder is not a caption
                    self.links.append((target, f"[Image: {alt}]" if alt else "[Image]"))
        elif tag == "a":
            self.anchor(n)
        elif tag == "sup":
            start = len(self.buf)
            self.walk(n)
            inner = "".join(self.buf[start:]).strip()
            if inner and NOTEREF_RE.match(inner) and any(
                isinstance(c, Node) and c.tag == "a" for c in n.iter()
            ):
                self.buf[start:] = ["[" + inner.strip("[]() ") + "]"]
        elif tag in ("td", "th"):
            self.walk(n)
            self.buf.append(" ")
        elif tag in BLOCK or tag in ("tr", "tbody", "thead", "tfoot"):
            self.flush()
            self.walk(n)
            self.flush()
        else:
            self.walk(n)

    def flush_heading(self, level: int) -> str | None:
        text = WS.sub(" ", "".join(self.buf)).strip()
        self.buf = []
        if text:
            self.add("heading", ["#" * level + " " + text])
        self.flush_links()
        return text or None

    def anchor(self, n: Node):
        href = n.attrs.get("href")
        start = len(self.buf)
        self.walk(n)
        if not href:
            return
        label = WS.sub(" ", "".join(self.buf[start:])).strip()
        target = self.ctx.link(href)
        if target is None:
            return
        if not label:
            label = target
        elif NOTEREF_RE.match(label) and not label.startswith("["):
            label = "[" + label.strip("[]() ") + "]"
        self.links.append((target, label))

    def table(self, t: Node):
        rows = [r for r in t.iter() if r.tag == "tr"]
        caption = next((c for c in t.iter() if c.tag == "caption"), None)
        if caption is not None:
            self.walk(caption)
            self.flush()
        out = []
        for r in rows:
            cells, links = [], []
            for c in r.children_tags("td", "th"):
                sub = Renderer(self.ctx)
                sub.walk(c)
                cells.append(WS.sub(" ", "".join(sub.buf)).strip())
                links.extend(sub.links)
            if not any(cells) and not links:
                continue
            if links and len({t for t, _ in links}) == 1:
                # a row that links somewhere (e.g. a contents table) becomes one link line
                if out:
                    self.emit_table(out)
                    out = []
                if len(cells) > 1 and cells[-1].isdigit() and any(cells[:-1]):
                    cells.pop()  # the page number in the printed book
                label = " ".join(c for c in cells if c) or links[0][1]
                self.add("link", [f"=> {links[0][0]} {label}"])
                continue
            self.links.extend(links)
            out.append(cells)
        self.emit_table(out)
        self.flush_links()

    def emit_table(self, out: list[list[str]]):
        if not out:
            return
        ncol = max(len(r) for r in out)
        widths = [max((len(r[i]) if i < len(r) else 0) for r in out) for i in range(ncol)]
        if sum(widths) + 3 * ncol <= 80:
            lines = ["  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in out]
            self.add("pre", ["```"] + lines + ["```"])
        else:
            # too wide for preformatted text: one paragraph per row
            self.add("text", [escape_line(" | ".join(c for c in r if c)) for r in out])


def section_to_lines(blocks: list[Block], shift_headings: bool = True) -> list[str]:
    if shift_headings:
        blocks = normalize_headings(blocks)
    out: list[str] = []
    prev: Block | None = None
    for b in blocks:
        if prev is not None and b.kind == "link" and prev.kind == "link" and b.lines == prev.lines:
            continue  # the same image/link twice in a row (cover page + title page, SVG + fallback)
        if prev is not None:
            tight = (b.kind == "link" and prev.kind != "heading") or (
                b.kind == "li" and prev.kind == "li"
            ) or (b.kind == "li" and prev.kind == "link" and out and out[-1].startswith("=>"))
            if not tight:
                out.append("")
        out.extend(b.lines)
        prev = b
    return out

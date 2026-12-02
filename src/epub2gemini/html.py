"""A small, forgiving (X)HTML tree builder on top of html.parser."""

from __future__ import annotations

from html.parser import HTMLParser

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr", "image"}
# Elements whose open tag implicitly closes an open <p>
P_CLOSERS = {"p", "div", "ul", "ol", "dl", "table", "blockquote", "pre", "h1",
             "h2", "h3", "h4", "h5", "h6", "section", "hr", "figure", "aside"}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict | None = None, parent: "Node | None" = None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list["Node | str"] = []
        self.parent = parent

    def iter(self):
        yield self
        for c in self.children:
            if isinstance(c, Node):
                yield from c.iter()

    def children_tags(self, *tags):
        return [c for c in self.children if isinstance(c, Node) and (not tags or c.tag in tags)]

    def __repr__(self):
        return f"<{self.tag} {self.attrs}>"


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        tag = tag.lower().split(":")[-1] if tag.lower().startswith("svg:") else tag.lower()
        if tag in P_CLOSERS and self._open("p"):
            self._close("p")
        if tag == "li" and self._open("li", stop={"ul", "ol"}):
            self._close("li")
        node = Node(tag, {k.lower(): (v or "") for k, v in attrs}, self.cur)
        self.cur.children.append(node)
        if tag not in VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        node = Node(tag, {k.lower(): (v or "") for k, v in attrs}, self.cur)
        self.cur.children.append(node)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in VOID:
            return
        if self._open(tag):
            self._close(tag)

    def handle_data(self, data):
        self.cur.children.append(data)

    def _open(self, tag, stop=()):
        n = self.cur
        while n is not None and n.tag != "#root":
            if n.tag == tag:
                return True
            if n.tag in stop:
                return False
            n = n.parent
        return False

    def _close(self, tag):
        while self.cur.tag != tag and self.cur.parent is not None:
            self.cur = self.cur.parent
        if self.cur.parent is not None:
            self.cur = self.cur.parent


def parse_html(text: str) -> Node:
    b = _Builder()
    b.feed(text)
    b.close()
    return b.root


def text_of(node: Node) -> str:
    out = []

    def walk(n):
        for c in n.children:
            if isinstance(c, str):
                out.append(c)
            elif c.tag not in ("script", "style", "head"):
                if c.tag == "br":
                    out.append(" ")
                walk(c)

    walk(node)
    return "".join(out)

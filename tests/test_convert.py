import zipfile
from pathlib import Path

import pytest

from epub2gemini.convert import Options, convert

CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""

OPF = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:title>Test Book</dc:title><dc:creator>Ann Author</dc:creator><dc:language>en</dc:language>
<dc:description>&lt;p&gt;A &lt;b&gt;small&lt;/b&gt; book.&lt;/p&gt;</dc:description>
</metadata>
<manifest>
{nav}
<item id="c1" href="text/ch1.xhtml" media-type="application/xhtml+xml"/>
<item id="c2" href="text/ch2.xhtml" media-type="application/xhtml+xml"/>
<item id="notes" href="text/notes.xhtml" media-type="application/xhtml+xml"/>
<item id="img" href="images/a picture.png" media-type="image/png" properties="cover-image"/>
</manifest>
<spine>{navref}<itemref idref="c1"/><itemref idref="c2"/><itemref idref="notes"/></spine>
</package>"""

NAV = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><body>
<nav epub:type="toc"><ol>
<li><a href="text/ch1.xhtml">One</a><ol><li><a href="text/ch1.xhtml#s2">One, part two</a></li></ol></li>
<li><a href="text/ch2.xhtml">Two</a></li>
<li><a href="text/notes.xhtml">Notes</a></li>
</ol></nav></body></html>"""

CH1 = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title><style>p{}</style></head><body>
<h2>Chapter One</h2>
<p>First <em>paragraph</em>&#160;with a note<sup><a href="notes.xhtml#n1">1</a></sup>.</p>
<p>* not a list</p>
<p># not a heading</p>
<blockquote><p>Quoted line one<br/>line two</p></blockquote>
<ul><li>apple</li><li>pear<ul><li>nested</li></ul></li></ul>
<ol start="3"><li>three</li><li>four</li></ol>
<pre>code
```
  indented</pre>
<p><img src="../images/a%20picture.png" alt="A fine picture"/></p>
<p>Again:</p><div><img src="../images/a%20picture.png" alt="a picture"/></div><div><img src="../images/a%20picture.png" alt="a picture"/></div>
<p>Art by <a href="https://example.com/u35">U35</a>, note<a href="notes.xhtml#n1">*</a>.</p>
<p><img src="../images/missing.png" alt="W"/>hen it began.</p>
<h3 id="s2">Part two</h3>
<p>See <a href="ch2.xhtml#end">the end</a> and <a href="https://example.com/">a site</a>.</p>
<table><tr><th>Name</th><th>Qty</th></tr><tr><td>Eggs</td><td>12</td></tr></table>
<p>Stanza one a<br/>Stanza one b<br/><br/>Stanza two a</p>
</body></html>"""

CH2 = """<html><body><h2>Chapter Two</h2><p>Middle.<p>Unclosed paragraph
<p id="end">The end.</p><hr/><p>After rule.</p></body></html>"""

NOTES = """<html><body><h2>Notes</h2>
<aside id="n1"><p><a href="ch1.xhtml">1</a>. The note text.</p></aside></body></html>"""


def make_epub(path: Path, with_nav=True):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", CONTAINER)
        nav = '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        z.writestr("OEBPS/content.opf", OPF.format(nav=nav if with_nav else "", navref=""))
        if with_nav:
            z.writestr("OEBPS/nav.xhtml", NAV)
        z.writestr("OEBPS/text/ch1.xhtml", CH1)
        z.writestr("OEBPS/text/ch2.xhtml", CH2)
        z.writestr("OEBPS/text/notes.xhtml", NOTES)
        z.writestr("OEBPS/images/a picture.png", b"\x89PNG fake")
    return path


@pytest.fixture
def book(tmp_path):
    out = tmp_path / "out"
    files = convert(str(make_epub(tmp_path / "b.epub")), str(out), Options(min_chars=0))
    return out, files


def page(out, prefix):
    return next(out.glob(prefix + "*.gmi")).read_text()


def test_index(book):
    out, files = book
    idx = (out / "index.gmi").read_text()
    assert idx.startswith("# Test Book\n\nby Ann Author\n\nA small book.\n")
    assert "=> assets/images/a%20picture.png [Cover image]" in idx
    assert "=> 01-one.gmi One" in idx
    assert "=> 02-one-part-two.gmi · One, part two" in idx
    assert (out / "assets/images/a picture.png").exists()


def test_chapter_one(book):
    out, _ = book
    p = page(out, "01-")
    assert "# Chapter One" in p
    assert "First paragraph with a note[1].\n=> 04-notes.gmi [1]" in p
    assert "\n * not a list\n" in p
    assert "\n # not a heading\n" in p
    assert "> Quoted line one\n> line two" in p
    assert "* apple\n* pear\n* nested" in p
    assert "* 3. three\n* 4. four" in p
    assert "```\ncode\n ```\n  indented\n```" in p
    assert "=> assets/images/a%20picture.png [Image: A fine picture]" in p
    assert "When it began." in p
    assert "Part two" not in p  # split off at the TOC anchor
    assert "=> 02-one-part-two.gmi → One, part two" in p


def test_part_two(book):
    out, _ = book
    p = page(out, "02-")
    assert p.splitlines()[2] == "# Part two"
    assert "=> 03-two.gmi the end\n=> https://example.com/ a site" in p
    assert "```\nName  Qty\nEggs  12\n```" in p
    assert "Stanza one a\nStanza one b\n\nStanza two a" in p


def test_chapter_two_and_notes(book):
    out, _ = book
    p = page(out, "03-")
    assert "Middle.\n\nUnclosed paragraph\n\nThe end.\n\n· · ·\n\nAfter rule." in p
    n = page(out, "04-")
    assert "=> 01-one.gmi 1" in n or "=> 01-one.gmi [1]" in n


def test_no_toc_lists_all_pages(tmp_path):
    out = tmp_path / "out"
    convert(str(make_epub(tmp_path / "b.epub", with_nav=False)), str(out), Options(min_chars=0))
    idx = (out / "index.gmi").read_text()
    assert "=> 01-chapter-one.gmi Chapter One" in idx
    assert "=> 02-chapter-two.gmi Chapter Two" in idx


def test_single(tmp_path):
    out = tmp_path / "out"
    files = convert(str(make_epub(tmp_path / "b.epub")), str(out), Options(single=True, min_chars=0))
    assert [f for f in files if f.endswith(".gmi")] == ["index.gmi"]
    idx = (out / "index.gmi").read_text()
    assert "Part two" in idx and "The note text." in idx
    assert ".gmi" not in idx  # internal links all point inside the page: dropped


def test_near_empty_pages_are_merged(tmp_path):
    out = tmp_path / "out"
    convert(str(make_epub(tmp_path / "b.epub")), str(out), Options(min_chars=60))
    names = sorted(p.name for p in out.glob("*.gmi"))
    # "Two" (~40 chars of prose) is merged into "Notes"; the TOC link follows it
    assert names == ["01-one.gmi", "02-one-part-two.gmi", "03-two.gmi", "index.gmi"]
    assert "# Notes" in (out / "03-two.gmi").read_text()
    assert "=> 03-two.gmi Notes" in (out / "index.gmi").read_text()


def test_link_labels_and_images(book):
    out, _ = book
    p = page(out, "01-")
    assert p.count("=> assets/images/a%20picture.png [Image]\n") == 1  # duplicate dropped, filename alt hidden
    assert "=> https://example.com/u35 U35\n" in p
    assert "note*.\n=> https://example.com/u35 U35\n=> 04-notes.gmi [*]\n" in p

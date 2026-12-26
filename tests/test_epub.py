import io
import shutil
import zipfile
from pathlib import Path

import pytest

from gempub import Gempub, GempubError, Options, check, convert_epub, epub_to_capsule
from gempub.epub.convert import _full_date
from gempub.images import to_png_or_jpeg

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
    files = epub_to_capsule(str(make_epub(tmp_path / "b.epub")), str(out), Options(min_chars=0))
    return out, files


def page(out, prefix):
    return next(out.glob(prefix + "*.gmi")).read_text("utf-8")


def test_index(book):
    out, files = book
    idx = (out / "index.gmi").read_text("utf-8")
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
    epub_to_capsule(str(make_epub(tmp_path / "b.epub", with_nav=False)), str(out), Options(min_chars=0))
    idx = (out / "index.gmi").read_text("utf-8")
    assert "=> 01-chapter-one.gmi Chapter One" in idx
    assert "=> 02-chapter-two.gmi Chapter Two" in idx


def test_single(tmp_path):
    out = tmp_path / "out"
    files = epub_to_capsule(str(make_epub(tmp_path / "b.epub")), str(out), Options(single=True, min_chars=0))
    assert [f for f in files if f.endswith(".gmi")] == ["index.gmi"]
    idx = (out / "index.gmi").read_text("utf-8")
    assert "Part two" in idx and "The note text." in idx
    assert ".gmi" not in idx  # internal links all point inside the page: dropped


def test_near_empty_pages_are_merged(tmp_path):
    out = tmp_path / "out"
    epub_to_capsule(str(make_epub(tmp_path / "b.epub")), str(out), Options(min_chars=60))
    names = sorted(p.name for p in out.glob("*.gmi"))
    # "Two" (~40 chars of prose) is merged into "Notes"; the TOC link follows it
    assert names == ["01-one.gmi", "02-one-part-two.gmi", "03-two.gmi", "index.gmi"]
    assert "# Notes" in (out / "03-two.gmi").read_text("utf-8")
    assert "=> 03-two.gmi Notes" in (out / "index.gmi").read_text("utf-8")


def test_link_labels_and_images(book):
    out, _ = book
    p = page(out, "01-")
    assert p.count("=> assets/images/a%20picture.png [Image]\n") == 1  # duplicate dropped, filename alt hidden
    assert "=> https://example.com/u35 U35\n" in p
    assert "note*.\n=> https://example.com/u35 U35\n=> 04-notes.gmi [*]\n" in p


# -- Gempub -------------------------------------------------------------

GIF = bytes.fromhex("47494638396101000100800000ff0000ffffff2c00000000010001000002024401003b")
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"><rect width="4" height="4"/></svg>'


def make_gpub_source(path, edit=lambda files: None):
    make_epub(path)
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n).decode("latin-1") if n.endswith(".png") else z.read(n).decode() for n in z.namelist()}
    edit(files)
    with zipfile.ZipFile(path, "w") as z:
        for n, data in files.items():
            z.writestr(n, data.encode("latin-1") if n.endswith(".png") else data)
    return str(path)


def to_gpub(tmp_path, edit=lambda files: None, **kw):
    """The converted book as a reader gets it, and the text of its pages."""
    converted = convert_epub(make_gpub_source(tmp_path / "b.epub", edit), Options(**{"min_chars": 0, **kw}))
    book = Gempub.open(io.BytesIO(converted.to_bytes()))
    return book, {p: book.read(p) for p in book.files if p.endswith(".gmi")}


def paths(book):
    return [p.path for p in book.pages]


def test_gpub(tmp_path):
    book, text = to_gpub(tmp_path)
    assert book.metadata == {
        "title": "Test Book", "gpubVersion": "1.0.0", "index": "index.gmi", "author": "Ann Author",
        "language": "en", "description": "A small book.", "cover": "assets/images/a picture.png"}
    assert book.cover in book.files
    # only the chapters, in order: a cover link would be the first "chapter"
    assert paths(book) == ["01-one.gmi", "02-one-part-two.gmi", "03-two.gmi", "04-notes.gmi"]
    assert text["01-one.gmi"].startswith("# Chapter One\n")
    assert "Contents" not in text["01-one.gmi"]  # no navigation links
    assert [p for p in check(book) if p.level == "error"] == []


def test_gpub_nav(tmp_path):
    _, text = to_gpub(tmp_path, nav=True)
    assert "=> index.gmi \u2191 Contents" in text["01-one.gmi"]


def test_gpub_dates(tmp_path):
    def edit(files):
        files["OEBPS/content.opf"] = files["OEBPS/content.opf"].replace("</metadata>", """
            <dc:date>1937-05</dc:date><dc:rights>Line one
            line two</dc:rights><meta property="dcterms:modified">2020-01-02T03:04:05Z</meta></metadata>""")
    meta = to_gpub(tmp_path, edit)[0].metadata
    assert meta["published"] == "1937" and "publishDate" not in meta
    assert meta["revisionDate"] == "2020-01-02"
    assert meta["copyright"] == "Line one line two"


def test_full_date():
    assert _full_date("1981-02-01T00:00:00+00:00") == "1981-02-01"
    assert _full_date("0101-01-01T00:00:00+00:00") == ""  # Calibre's "unknown"
    assert _full_date("1981-13-45") == _full_date("1981") == ""


def test_gpub_pages_missing_from_toc_are_in_reading_order(tmp_path):
    def edit(files):
        files["OEBPS/nav.xhtml"] = files["OEBPS/nav.xhtml"].replace('<li><a href="text/ch2.xhtml">Two</a></li>', "")
    book, text = to_gpub(tmp_path, edit)
    assert paths(book) == [
        "01-one.gmi", "02-one-part-two.gmi", "03-chapter-two.gmi", "04-notes.gmi"]


def test_gpub_links_each_page_once(tmp_path):
    book, text = to_gpub(tmp_path, min_chars=60)
    assert "=> 03-two.gmi Two / Notes\n" in text["index.gmi"]
    book, text = to_gpub(tmp_path, split=False)
    assert "=> 01-one.gmi One\n* · One, part two\n=> 02-two.gmi Two\n" in text["index.gmi"]


def test_gpub_contents_page_becomes_the_index(tmp_path):
    def edit(files):
        files["OEBPS/content.opf"] = files["OEBPS/content.opf"].replace("<spine>", '<spine><itemref idref="nav"/>')
        files["OEBPS/text/ch2.xhtml"] = CH2.replace("Middle.", 'Back to <a href="../nav.xhtml">contents</a>.')
    book, text = to_gpub(tmp_path, edit)
    assert paths(book)[0] == "01-one.gmi"
    assert "=> index.gmi contents\n" in text["03-two.gmi"]


@pytest.mark.parametrize("name, mt, data, tool", [
    ("a.gif", "image/gif", GIF, "magick"), ("a.svg", "image/svg+xml", SVG, "rsvg-convert")])
def test_image_conversion(monkeypatch, name, mt, data, tool):
    if shutil.which(tool):
        new, png = to_png_or_jpeg(name, mt, data)
        assert new == name + ".png" and png.startswith(b"\x89PNG")
    monkeypatch.setattr(shutil, "which", lambda _: None)
    assert to_png_or_jpeg(name, mt, data) == (name, data)


def test_image_extension_matches_content():
    assert to_png_or_jpeg("a.png", "image/png", b"\xff\xd8\xff")[0] == "a.png.jpg"
    assert to_png_or_jpeg("a.JPG", "image/jpeg", b"\xff\xd8\xff")[0] == "a.JPG"


def test_gpub_undescribed_images(tmp_path):
    def edit(files):
        files["OEBPS/text/ch2.xhtml"] = CH2.replace("Middle.", '<img src="../images/other.png"/>')
        files["OEBPS/images/other.png"] = "\x89PNG other"
    book, text = to_gpub(tmp_path, edit)
    assert "=> assets/images/a%20picture.png [Cover image]" in text["01-one.gmi"]
    assert [str(p) for p in check(book)] == [
        "warning: 03-two.gmi: image without a real description: assets/images/other.png"]


def test_gpub_cannot_be_a_single_page(tmp_path):
    with pytest.raises(GempubError):
        to_gpub(tmp_path, single=True)


def test_bad_epubs(tmp_path):
    bad = tmp_path / "bad.epub"
    bad.write_bytes(b"nope")
    with pytest.raises(GempubError, match="not a ZIP"):
        convert_epub(bad)
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("a", "b")
    with pytest.raises(GempubError, match="valid EPUB"):
        convert_epub(bad)


@pytest.mark.parametrize("uri, drm", [("OEBPS/text/ch1.xhtml", True), ("OEBPS/fonts/a.otf", False)])
def test_drm(tmp_path, uri, drm):
    def edit(files):
        files["META-INF/encryption.xml"] = (
            '<encryption xmlns:e="http://www.w3.org/2001/04/xmlenc#"><e:EncryptedData><e:CipherData>'
            f'<e:CipherReference URI="{uri}"/></e:CipherData></e:EncryptedData></encryption>')
    if drm:
        with pytest.raises(GempubError, match="DRM"):
            to_gpub(tmp_path, edit)
    else:
        to_gpub(tmp_path, edit)


def test_assets_stay_inside_the_output_directory(tmp_path):
    src = make_epub(tmp_path / "b.epub")
    with zipfile.ZipFile(src, "a") as z:
        z.writestr("../../evil.png", b"\x89PNG")
        z.writestr("OEBPS/text/ch3.xhtml", "")
    book_opf = OPF.format(nav="", navref="").replace("images/a picture.png", "../../../evil.png")
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files["OEBPS/content.opf"] = book_opf.encode()
    with zipfile.ZipFile(src, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    out = tmp_path / "x" / "y" / "out"
    for f in epub_to_capsule(str(src), str(out)):
        assert (out / f).resolve().is_relative_to(out.resolve())


def test_cli_convert(tmp_path):
    from gempub.cli import main

    def run(*args):
        with pytest.raises(SystemExit) as e:
            main(["convert", *map(str, args)])
        return e.value.code

    src = make_epub(tmp_path / "b.epub")
    assert run(src) == 0
    assert Gempub.open(tmp_path / "b.gpub").title == "Test Book"
    assert "already exists" in run(src)
    assert run("-f", src) == 0
    assert "single page" in run("-f", "--single", src)
    capsule = tmp_path / "capsule"
    assert run(src, "--capsule", capsule, "--single") == 0
    assert (capsule / "index.gmi").exists()
    assert "not empty" in run(src, "--capsule", capsule)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["b.epub", "b.gpub", "capsule"]


def test_chapters_missing_from_the_toc(tmp_path):
    """A Gutenberg book: chapters aren't headings, so its TOC lacks them, and the contents page
    links to page numbers, which are at the end of the file before."""
    def anchor(n):
        return f'<p><a id="Page_{n}"></a></p>'

    def row(n, title, file):
        return f'<tr><td>{title}</td><td><a href="{file}#Page_{n}">{n}</a></td></tr>'

    def edit(files):
        rows = row(1, "I. Down", "ch1.xhtml") + row(9, "II. Pool", "a.xhtml") + row(20, "III. Race", "b.xhtml")
        prose = "<p>" + "Some words of prose. " * 20 + "</p>"
        files["OEBPS/text/ch1.xhtml"] = f"<html><body><h2>Contents</h2><table>{rows}</table>{anchor(1)}</body></html>"
        for name, text in {"a": f"CHAPTER I{prose}{anchor(9)}", "b": f"CHAPTER II{prose}{anchor(20)}",
                           "c": f"CHAPTER III{prose}", "d": f"<p>Chapter III goes on.</p>{prose}"}.items():
            files[f"OEBPS/text/{name}.xhtml"] = f"<html><body>{text}</body></html>"
        opf = files["OEBPS/content.opf"]
        for name in "abcd":
            opf = opf.replace("</manifest>", f'<item id="{name}" href="text/{name}.xhtml" '
                              'media-type="application/xhtml+xml"/></manifest>')
        files["OEBPS/content.opf"] = opf.replace('<itemref idref="c2"/>', "".join(f'<itemref idref="{n}"/>' for n in "abcd"))
        files["OEBPS/nav.xhtml"] = files["OEBPS/nav.xhtml"].replace("#s2", "").replace("One, part two", "One")

    book, text = to_gpub(tmp_path, edit)
    assert [p.title for p in book.pages] == ["One", "I. Down", "II. Pool", "III. Race", "Notes"]
    assert "=> 02-i-down.gmi I. Down\n=> 03-ii-pool.gmi II. Pool\n=> 04-iii-race.gmi III. Race" in text["01-one.gmi"]
    assert "Chapter III goes on." in text["04-iii-race.gmi"]  # not linked to: still joined


@pytest.mark.parametrize("html, expected", [
    ('<div><img alt="A" src="a.png"/></div><div>LICE was tired</div>', "ALICE was tired"),
    ('<div><img alt="&quot;C" src="a.png"/></div> <div>URIOUSER!"</div>', '"CURIOUSER!"'),
    ('<p><img alt="W" src="a.png"/>hen</p>', "When"),
    ('<p><img alt="A" src="a.png"/> cat</p>', "A cat"),
    ('<div><img alt="A" src="a.png"/></div><h2>Next</h2>', "A\n\n# Next"),
    ('<p>End<img alt="A" src="a.png"/></p><p>Next</p>', "EndA\n\nNext"),
])
def test_drop_caps(html, expected):
    from gempub.epub.html import parse_html
    from gempub.epub.render import Context, Renderer, section_to_lines
    sections = Renderer(Context(link=lambda h: h, asset=lambda h: h)).render(parse_html(html))
    assert "\n".join(section_to_lines(sections[0].blocks)) == expected

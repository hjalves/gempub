import io
import os
import zipfile

import pytest

from gempub import Gempub, GempubError, check, pack
from gempub.cli import main

PNG = b"\x89PNG\r\n\x1a\n"


def reopen(book):
    return Gempub.open(io.BytesIO(book.to_bytes()))


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    buf.seek(0)
    return buf


def problems(files):
    return [str(p) for p in check(Gempub.open(make_zip(files)))]


META = "title: T\ngpubVersion: 1.0.0\n"


# -- Gempub -------------------------------------------------------------


def test_make_and_open(tmp_path):
    cover = tmp_path / "cover.png"
    cover.write_bytes(PNG)
    book = Gempub("Star Maker", author="Olaf Stapledon", description="Two\nlines", shelf="7")
    book.add_page("ch 1.gmi", "# The Hill\n\nText é", title="Chapter 1")
    book.add_page("ch2.gmi", "## Second\n")
    book.set_cover(cover)
    book.save(tmp_path / "new" / "b.gpub")
    assert os.listdir(tmp_path / "new") == ["b.gpub"]

    with zipfile.ZipFile(tmp_path / "new" / "b.gpub") as z:
        assert z.read("metadata.txt").decode() == (
            "title: Star Maker\ngpubVersion: 1.0.0\nindex: index.gmi\nauthor: Olaf Stapledon\n"
            "description: Two lines\ncover: cover.png\nshelf: 7\n")
    got = Gempub.open(tmp_path / "new" / "b.gpub")
    assert [(p.path, p.title) for p in got.pages] == [("ch 1.gmi", "Chapter 1"), ("ch2.gmi", "Second")]
    assert got.read("index.gmi") == (
        "# Star Maker\n\nby Olaf Stapledon\n\nTwo lines\n\n## Contents\n\n=> ch%201.gmi Chapter 1\n=> ch2.gmi Second\n")
    assert got.read("ch 1.gmi").endswith("é")
    assert got.cover == "cover.png"
    assert check(got) == []
    assert got.to_bytes() == book.to_bytes()


def test_needs_a_title_and_pages():
    with pytest.raises(GempubError, match="title"):
        Gempub().to_bytes()
    with pytest.raises(GempubError, match="no pages"):
        Gempub("T").to_bytes()


def test_own_index_wins():
    book = Gempub("T")
    book.add_page("a.gmi", "a")
    book.add_page("b.gmi", "b")
    book.add_page("index.gmi", "=> b.gmi B\n=> https://example.com/ Web\n=> b.gmi again\n```\n=> a.gmi no\n```\n=> a.gmi")
    assert [(p.path, p.title) for p in reopen(book).pages] == [("b.gmi", "B"), ("a.gmi", "a.gmi")]


def test_index_in_a_folder():
    book = Gempub.open(make_zip({
        "metadata.txt": "\ufefftitle:T\r\nindex: ./capsule/index.gmi \r\n",
        "capsule/index.gmi": "=> one.gmi\n=> /two/ Two\n=> ../../up.gmi Up\n=> index.gmi me",
        "capsule/one.gmi": "", "capsule/two/index.gmi": "", "up.gmi": ""}))
    assert (book.title, book.index) == ("T", "capsule/index.gmi")
    assert [p.path for p in book.pages] == ["capsule/one.gmi", "capsule/two/index.gmi", "up.gmi"]


def test_paths_stay_in_the_book():
    book = Gempub("T")
    book.add_page("../../etc/a.gmi", "x")
    assert list(book.files) == ["etc/a.gmi"]
    with pytest.raises(GempubError):
        book.add_file("metadata.txt", b"")


def test_charset():
    book = Gempub.open(make_zip({
        "metadata.txt": META + "charset: iso-8859-1", "index.gmi": "=> a.gmi é", "a.gmi": "é".encode("latin-1")}))
    assert book.pages[0].title == book.read("a.gmi") == "é"
    assert check(book) == []


@pytest.mark.parametrize("data", [b"", b"nope", make_zip({"a.gmi": ""}).getvalue()])
def test_not_a_book(data):
    with pytest.raises(GempubError):
        Gempub.open(io.BytesIO(data))


# -- check --------------------------------------------------------------


def test_check_metadata():
    assert problems({"index.gmi": "=> a.gmi A", "a.gmi": ""}) == [
        "error: metadata.txt: no title", "error: metadata.txt: no gpubVersion"]
    assert problems({
        "metadata.txt": "title: T\ngpubVersion: 2\nindex: x.gmi\ncover: c.gif\npublishDate: 1981-02-30\n"
        "published: May 1981\nlanguage: English language", "index.gmi": "=> a.gmi A", "a.gmi": "", "c.gif": ""}) == [
        "error: metadata.txt: the index is not in the book: x.gmi",
        "error: metadata.txt: the cover is not a PNG or JPEG image: c.gif",
        "warning: metadata.txt: gpubVersion is 2, not 1.0.0",
        "warning: metadata.txt: publishDate is not a YYYY-MM-DD date: 1981-02-30",
        "warning: metadata.txt: published is not a YYYY year: May 1981",
        "warning: metadata.txt: language is not a BCP 47 tag like en or pt-PT: English language"]


def test_check_pages():
    assert problems({
        "metadata.txt": META, "index.gmi": "=> a.gmi A\n=> a.gmi#x A again\n=> /b.gmi B\n",
        "a.gmi": "=> pic.png\n=> pic.png [Image]\n=> pic.png A cat\n=> pic.gif A dog\n=> gone.gmi Gone\n"
                 "=> gemini://example.com/x.png\n```\n=> nope.gmi\n```\n",
        "b.gmi": b"\xff\xfe", "lost.gmi": "", "pic.png": "", "pic.gif": ""}) == [
        "error: a.gmi: image without a description: pic.png",
        "error: a.gmi: broken link: gone.gmi",
        "error: b.gmi: not valid text in UTF-8",
        "warning: index.gmi: links to a.gmi 2 times: some readers show it as many times",
        "warning: lost.gmi: no link leads to this page",
        "warning: index.gmi: link is not relative: /b.gmi",
        "warning: a.gmi: image without a real description: pic.png",
        "warning: a.gmi: not a PNG or JPEG image, readers may not show it: pic.gif"]


def test_check_empty_contents():
    assert problems({"metadata.txt": META, "index.gmi": "Hello"}) == [
        "warning: index.gmi: links to no page in the book, so readers have no contents to show"]


# -- pack and the commands ----------------------------------------------


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "my-book"
    (root / "img").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("secret")
    (root / ".meta").write_text("x")
    (root / "ch10.gmi").write_text("# Ten\n")
    (root / "ch2.gmi").write_text("# Two\n=> img/a.png A cat\n")
    (root / "ch1.gmi").write_text("no heading\n")
    (root / "img" / "a.png").write_bytes(PNG)
    (tmp_path / "private.txt").write_text("secret")
    (root / "link.txt").symlink_to(tmp_path / "private.txt")
    return root


def test_pack_makes_an_index(folder):
    book = pack(folder)
    assert book.title == "my-book"
    assert [p.title for p in book.pages] == ["ch1", "Two", "Ten"]
    assert set(book.files) == {"ch1.gmi", "ch2.gmi", "ch10.gmi", "img/a.png"}
    assert check(reopen(book)) == []


def test_pack_capsule(folder):
    (folder / "index.gmi").write_text("# My capsule\n=> ch2.gmi Two\n")
    (folder / "metadata.txt").write_text("author: A\nlicense: CC0\n")
    book = reopen(pack(folder, author="B", language=None))
    assert book.metadata == {
        "title": "My capsule", "gpubVersion": "1.0.0", "index": "index.gmi", "author": "B", "license": "CC0"}
    assert [p.path for p in book.pages] == ["ch2.gmi"]
    with pytest.raises(GempubError, match="index"):
        pack(folder, index="nope.gmi")


def test_cli_pack(folder, tmp_path, capsys):
    cover = tmp_path / "front.png"
    cover.write_bytes(PNG)
    out = folder / "out.gpub"  # inside the folder: must not end up in itself
    for _ in range(2):
        with pytest.raises(SystemExit) as e:
            main(["pack", str(folder), str(out), "-f", "--title", "T", "--publish-date", "1981-02-01", "--cover", str(cover)])
        assert e.value.code == 0
    book = Gempub.open(out)
    assert book.metadata["publishDate"] == "1981-02-01" and book.cover == "front.png"
    assert "out.gpub" not in book.files
    with pytest.raises(SystemExit) as e:
        main(["pack", str(folder), str(out)])
    assert "already exists" in e.value.code

    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        main(["info", str(out)])
    assert e.value.code == 0
    assert "title: T\n" in (text := capsys.readouterr().out) and "  Two  (ch2.gmi)\n" in text


def test_cli_check(folder, tmp_path, capsys):
    def run(path):
        with pytest.raises(SystemExit) as e:
            main(["check", str(path)])
        return e.value.code, capsys.readouterr().out

    out = tmp_path / "b.gpub"
    pack(folder).save(out)
    assert run(out) == (0, "No problems found.\n")
    (folder / "ch1.gmi").write_text("=> gone.gmi x\n")
    pack(folder).save(out)
    assert run(out) == (1, "error: ch1.gmi: broken link: gone.gmi\n1 errors, 0 warnings\n")
    out.write_bytes(b"nope")
    assert run(out)[0] == 1


def test_cli_missing_file():
    with pytest.raises(SystemExit) as e:
        main(["info", "/nonexistent.gpub"])
    assert e.value.code == "gempub: /nonexistent.gpub: No such file or directory"

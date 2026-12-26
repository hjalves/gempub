from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .book import FIELDS, Gempub, GempubError
from .check import ERROR, Problem, check
from .epub.convert import Options, convert_epub, epub_to_capsule
from .pack import pack

SHOWN = 10  # problems listed after making a book
# metadata.txt field -> help, for the options of `pack`
META_OPTIONS = {"title": None, "author": None, "language": "such as en or pt-PT", "description": None,
                "published": "year", "publishDate": "YYYY-MM-DD", "revisionDate": "YYYY-MM-DD",
                "copyright": None, "license": None, "version": None, "index": "path of the index page in the folder"}


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    try:
        sys.exit(args.run(args))
    except GempubError as e:
        sys.exit(f"gempub: {args.input}: {e}")
    except BrokenPipeError:
        sys.stderr.close()
        sys.exit(1)
    except OSError as e:
        sys.exit(f"gempub: {e.filename or args.input}: {e.strerror or e}")


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="gempub", description="Create, check and read Gempub (.gpub) e-books.")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(required=True, metavar="command")

    p = sub.add_parser("convert", help="convert an EPUB book to a .gpub file, or to a Gemini capsule")
    p.set_defaults(run=_convert)
    p.add_argument("input", metavar="epub", help="input .epub file")
    p.add_argument("output", nargs="?", help="output file (default: the EPUB's name, in .gpub)")
    p.add_argument("--capsule", metavar="DIR", help="write a Gemini capsule to this folder instead")
    p.add_argument("--single", action="store_true", help="with --capsule: put the whole book in one index.gmi")
    p.add_argument("--no-split", action="store_true",
                   help="one page per EPUB file; don't split files at table-of-contents anchors")
    p.add_argument("--no-images", action="store_true", help="leave out images")
    p.add_argument("--no-links", action="store_true",
                   help="drop link lines for links inside the text (web links, footnote refs)")
    p.add_argument("--nav", action=argparse.BooleanOptionalAction,
                   help="previous/next/contents links on pages (default: only with --capsule, "
                   "since Gempub readers turn the pages)")
    _output_options(p)

    p = sub.add_parser("pack", help="make a .gpub file from a folder of gemtext, such as a capsule",
                       description="Make a .gpub file from a folder of gemtext. Uses the folder's metadata.txt "
                       "and index.gmi if it has them; without an index, makes one from the pages.")
    p.set_defaults(run=_pack)
    p.add_argument("input", metavar="folder")
    p.add_argument("output", nargs="?", help="output file (default: the folder's name, in .gpub)")
    for field, text in META_OPTIONS.items():
        name = {"publishDate": "publish-date", "revisionDate": "revision-date"}.get(field, field)
        p.add_argument(f"--{name}", dest=f"meta_{field}", metavar="TEXT", help=text)
    p.add_argument("--cover", metavar="FILE", help="PNG or JPEG image, in the folder or elsewhere")
    _output_options(p)

    p = sub.add_parser("check", help="check a .gpub file against the spec",
                       description="Check a .gpub file against the spec. The exit status is 1 if it has errors.")
    p.set_defaults(run=_check)
    p.add_argument("input", metavar="gpub")

    p = sub.add_parser("info", help="show the metadata and contents of a .gpub file")
    p.set_defaults(run=_info)
    p.add_argument("input", metavar="gpub")
    return ap


def _output_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("-f", "--force", action="store_true", help="replace the output if it exists")
    p.add_argument("-q", "--quiet", action="store_true", help="print only errors")


def _convert(a) -> int:
    opts = Options(split=not a.no_split, single=a.single, images=not a.no_images, links=not a.no_links, nav=a.nav)
    if a.capsule is None:
        out = _output_file(a, Path(a.input).with_suffix(".gpub"))
        return _save(convert_epub(a.input, opts), out, a.quiet)
    if a.output:
        raise GempubError("Give either an output file or --capsule, not both.")
    out = Path(a.capsule)
    if out.exists() and not out.is_dir():
        raise GempubError(f"{out} is not a folder.")
    if out.exists() and any(out.iterdir()) and not a.force:
        raise GempubError(f"{out} is not empty (use --force to write into it anyway).")
    files = epub_to_capsule(a.input, out, opts)
    if not a.quiet:
        pages = sum(f.endswith(".gmi") for f in files)
        print(f"{out}: {pages} pages, {len(files) - pages} other files")
    return 0


def _pack(a) -> int:
    folder = Path(a.input).resolve()
    out = _output_file(a, folder.with_name(folder.name + ".gpub"))
    meta = {k.removeprefix("meta_"): v for k, v in vars(a).items() if k.startswith("meta_")}
    book = pack(a.input, exclude=out, **meta)
    if a.cover:
        cover = Path(a.cover).resolve()
        inside = cover.is_relative_to(folder)
        path = cover.relative_to(folder).as_posix() if inside else cover.name
        data = cover.read_bytes()
        if book.files.get(path, data) != data:
            raise GempubError(f"The folder already has another file called {path}: rename the cover.")
        book.set_cover(path, data)
    return _save(book, out, a.quiet)


def _output_file(a, default: Path) -> Path:
    out = Path(a.output) if a.output else default
    if out.is_dir():
        raise GempubError(f"The output, {out}, is a folder.")
    if out.exists() and not a.force:
        raise GempubError(f"{out} already exists (use --force to replace it).")
    return out


def _save(book: Gempub, out: Path, quiet: bool) -> int:
    book.save(out)
    # Read it back: what counts is what a reader sees
    problems = check(Gempub.open(out))
    if quiet:
        problems = [p for p in problems if p.level == ERROR]
    else:
        print(f"{out}: {len(book.pages)} pages in the contents, {len(book.files)} files")
    for p in problems[:SHOWN]:
        print(f"gempub: {p}", file=sys.stderr)
    if len(problems) > SHOWN:
        print(f"gempub: and {len(problems) - SHOWN} more: see them with gempub check {out}", file=sys.stderr)
    return 0


def _check(a) -> int:
    try:
        problems = check(Gempub.open(a.input))
    except GempubError as e:
        problems = [Problem(ERROR, a.input, str(e))]
    for p in problems:
        print(p)
    errors = sum(p.level == ERROR for p in problems)
    print(f"{errors} errors, {len(problems) - errors} warnings" if problems else "No problems found.")
    return 1 if errors else 0


def _info(a) -> int:
    book = Gempub.open(a.input)
    for key in [*FIELDS, *(k for k in book.metadata if k not in FIELDS)]:
        if book.metadata.get(key):
            print(f"{key}: {book.metadata[key]}")
    size = Path(a.input).stat().st_size
    print(f"\n{len(book.files)} files, {size / 1024:.0f} KB\n\nContents:")
    for page in book.pages:
        print(f"  {page.title}  ({page.path})")
    return 0

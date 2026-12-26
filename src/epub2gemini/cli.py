import argparse
import sys
from pathlib import Path

from . import __version__
from .convert import Options, convert
from .gempub import convert_gempub


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="epub2gemini",
        description="Convert an EPUB book into a Gemini capsule directory "
        "(index.gmi + one .gmi page per chapter + assets/), or into a Gempub book (.gpub).",
    )
    ap.add_argument("epub", help="input .epub file")
    ap.add_argument("outdir", nargs="?", help="output directory (default: <epub name without .epub>), or a .gpub file")
    ap.add_argument("--gpub", action="store_true",
                    help="write a Gempub book (default: <epub name>.gpub); implied by an output name in .gpub")
    ap.add_argument("--single", action="store_true", help="put the whole book in one index.gmi")
    ap.add_argument("--no-split", action="store_true",
                    help="one page per EPUB file; don't split files at table-of-contents anchors")
    ap.add_argument("--no-images", action="store_true", help="don't copy images or link to them")
    ap.add_argument("--no-links", action="store_true",
                    help="drop link lines for links inside the text (web links, footnote refs)")
    ap.add_argument("--nav", action=argparse.BooleanOptionalAction,
                    help="previous/next/contents links on pages (default: yes, but not in a Gempub, "
                    "where the reader turns the pages)")
    ap.add_argument("-f", "--force", action="store_true", help="write into a non-empty output directory, or replace a .gpub")
    ap.add_argument("-q", "--quiet", action="store_true")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    a = ap.parse_args(argv)

    gpub = a.gpub or (a.outdir or "").lower().endswith(".gpub")
    out = Path(a.outdir or Path(a.epub).with_suffix(".gpub" if gpub else ""))
    if gpub:
        if a.single:
            ap.error("--single can't be used for a Gempub: its index is a table of contents")
        if out.is_dir():
            sys.exit(f"epub2gemini: {out} is a directory")
        if out.exists() and not a.force:
            sys.exit(f"epub2gemini: {out} already exists (use --force to replace it)")
    elif out.exists() and any(out.iterdir()) and not a.force:
        sys.exit(f"epub2gemini: {out} is not empty (use --force to write into it anyway)")
    opts = Options(split=not a.no_split, single=a.single, images=not a.no_images,
                   links=not a.no_links, nav=not gpub if a.nav is None else a.nav)
    if gpub:
        result = convert_gempub(a.epub, str(out), opts)
        written = [f for f in result.files if f != "metadata.txt"]
        for w in result.warnings:
            print(f"epub2gemini: warning: {w}", file=sys.stderr)
    else:
        written = convert(a.epub, str(out), opts)
    if not a.quiet:
        pages = sum(1 for w in written if w.endswith(".gmi"))
        print(f"{out}: {pages} pages, {len(written) - pages} assets")

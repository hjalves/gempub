# gempub

Create, check and read [Gempub](https://codeberg.org/oppenlab/gempub) e-books
(`.gpub`), and convert EPUB books to them. A Gempub is a ZIP archive of gemtext, the
format of [Gemini](https://geminiprotocol.net/) pages, with a contents page and a
little metadata.

A command and a Python library, with no dependencies beyond the standard library.

```sh
gempub convert book.epub      # EPUB -> book.gpub
gempub pack my-capsule/       # folder of .gmi files -> my-capsule.gpub
gempub check book.gpub        # check it against the spec
gempub info book.gpub         # metadata and contents
```

Install it with `uv tool install gempub` or `pipx install gempub`; from a clone, run
`uv run gempub`. This is an independent implementation, not part of the Gempub project.

## `gempub pack`

Makes a book from a folder. Hidden files are left out, and so are symbolic links that
lead out of the folder.

- If the folder has an `index.gmi`, that is the contents page: readers turn the pages
  in the order it links to them. If not, one is made that links to every page, sorted
  by file name (`ch2` before `ch10`) and named by its first heading.
- Metadata comes from the folder's `metadata.txt`, if there is one, and from options
  like `--title`, `--author`, `--language`, `--cover` (see `gempub pack --help`). The
  title is otherwise the index's heading, or the folder's name.

## `gempub check`

Reports as errors what the spec rules out: a missing title, version or index, broken
links, images without a description, a cover that isn't PNG or JPEG, text in the wrong
charset. Warnings are for what readers may have trouble with, such as pages that no link
leads to. The exit status is 1 if there are errors. `pack` and `convert` run the same
checks on the books they make.

## `gempub convert`

Converts an EPUB (2 or 3), except copy-protected ones.

| Option | Effect |
|---|---|
| `--no-split` | one page per EPUB file instead of splitting at table-of-contents anchors |
| `--no-images` | leave out images |
| `--no-links` | drop link lines for links inside the text (web links, footnote refs) |
| `--nav`, `--no-nav` | previous / contents / next links on pages (default: no, as readers turn the pages) |
| `--capsule DIR` | write a Gemini capsule to a folder instead (see below) |
| `-f`, `--force` | replace the output |

- **Pages** follow the book's table of contents (EPUB 3 nav, or the EPUB 2 NCX):
  each entry starts a page, even mid-file. EPUB files that no entry points at and that
  start without a heading are joined to the page before (Project Gutenberg splits long
  chapters across files), unless a contents page in the book links to them: those are
  chapters that the table of contents lacks. Pages with almost no prose (cover, title page, a "Part One"
  heading) are merged into the next page.
- **The index** links to every page exactly once, in reading order, and to nothing
  else. Pages the EPUB's contents leave out are added where they belong; entries that
  share a page are joined ("Part One / Chapter 1"). The cover is only in the metadata,
  so that it doesn't become the first chapter.
- **Text**: headings become `#`/`##`/`###` (shifted so each page's top heading is
  `#`); paragraphs are single lines; `<br/>` keeps line breaks and `<br/><br/>`
  becomes a blank line (verse, letters); blockquotes become `>` lines; list items
  become `*` lines (ordered ones numbered); `<pre>` becomes a preformatted block;
  narrow tables become preformatted text, wide ones a line per row. Inline formatting
  is dropped. Lines that would be read as gemtext syntax are escaped with a leading space.
- **Links** can't be inline in gemtext, so each block is followed by `=>` lines for the
  links it contained. Links to other chapters go to the right page; links into the same
  page are dropped. Footnote references appear as `[1]` in the text.
- **Images** have to be PNG or JPEG. Others are converted to PNG with `rsvg-convert`
  (SVG) or ImageMagick (GIF, WebP, BMP, TIFF, AVIF) if installed; if not, they are kept
  as they are, with a warning. Drop-cap images are replaced by their letter.
- **Dates**: `publishDate` is the EPUB's own date (often that of the e-book, not of the
  work), or `published` when it only gives the year; `revisionDate` is when the EPUB
  was last modified.

### Capsules

`gempub convert book.epub --capsule out/` writes a folder to serve on a Gemini site: an
`index.gmi` with the metadata, cover and contents, pages with previous / contents / next
links, and the images, as they are, under `assets/`. All links are relative. With
`--single` the whole book is in one `index.gmi`.

## Python

```python
from gempub import Gempub, check, convert_epub, pack

book = Gempub("Star Maker", author="Olaf Stapledon", language="en")
book.add_page("ch1.gmi", "# The Earth\n\nOne night...", title="Chapter 1")
book.add_file("images/hill.png", png_data)
book.set_cover("cover.jpg")
book.save("star-maker.gpub")

book = Gempub.open("star-maker.gpub")
book.metadata["author"]
for page in book.pages:  # in reading order
    print(page.title, book.read(page.path))
for problem in check(book):
    print(problem)

convert_epub("book.epub").save("book.gpub")
pack("my-capsule", title="My capsule").save("my-capsule.gpub")
```

A book is read into memory whole: `book.files` has the contents of every file by path.
Errors in a book raise `GempubError`.

## Tests

```sh
uv run pytest
```

This was `epub2gemini` until version 0.1.0, which only converted EPUBs.

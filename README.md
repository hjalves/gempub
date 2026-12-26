# epub2gemini

Convert an EPUB (2 or 3) into a Gemini capsule: an `index.gmi` with the book's
metadata, cover and table of contents, one gemtext page per chapter with
previous / contents / next links, and the book's images under `assets/`. Or into
a [Gempub](https://codeberg.org/oppenlab/gempub) book: the same, in one `.gpub` file.

No dependencies beyond the Python standard library.

```sh
uv run epub2gemini book.epub            # -> ./book/
uv run epub2gemini book.epub out/ --single   # whole book in one index.gmi
uv run epub2gemini --gpub book.epub     # -> ./book.gpub
uv tool install .                       # then just: epub2gemini book.epub
```

Copy the output directory into a capsule (e.g. `/srv/gemini/<host>/books/<name>/`);
all links are relative.

## Options

| Flag | Effect |
|---|---|
| `--gpub` | write a Gempub book; implied by an output name ending in `.gpub` |
| `--single` | one `index.gmi` with the whole book |
| `--no-split` | one page per EPUB file instead of splitting at table-of-contents anchors |
| `--no-images` | don't copy images or link to them |
| `--no-links` | drop link lines for links inside the text (web links, footnote refs) |
| `--nav`, `--no-nav` | previous / contents / next links on pages (default: yes, but no in a Gempub) |
| `-f`, `--force` | write into a non-empty output directory, or replace a `.gpub` |

## How the conversion works

- **Pages** follow the book's table of contents (EPUB 3 nav, or the EPUB 2 NCX):
  each TOC entry starts a page, even mid-file. EPUB files that no TOC entry
  points at and that start without a heading are joined to the page before
  (Project Gutenberg splits long chapters across files). Pages with almost no
  prose (cover, title page, a "Part One" heading) are merged into the next page.
  Without a TOC, each EPUB file is a page and the index lists them all.
- **Text**: headings become `#`/`##`/`###` (shifted so each page's top heading is
  `#`); paragraphs are single lines; `<br/>` keeps line breaks and `<br/><br/>`
  becomes a blank line (verse, letters); blockquotes become `>` lines; list items
  become `*` lines (ordered ones numbered); `<pre>` becomes a preformatted block;
  narrow tables become preformatted text, wide ones a line per row, and table rows
  that are links (contents tables) become link lines. Inline formatting is dropped.
- **Links** can't be inline in gemtext, so each block is followed by `=>` lines
  for the links it contained. Links to other chapters are rewritten to the
  right `.gmi` page; links into the same page are dropped. Footnote references
  appear as `[1]` in the text. A block that is nothing but a link becomes just
  the link line.
- **Images** are copied and linked as `=> assets/... [Image: alt]`. Drop-cap
  images whose alt text is one letter are replaced by the letter.
- Text lines that would be read as gemtext syntax (`* `, `#`, `=>`, `>`, ```` ``` ````)
  are escaped with a leading space.

## Gempub

What `--gpub` does differently, to follow the spec (version 1.0.0):

- **`metadata.txt`** has the title, author, language, description, copyright, cover
  and dates (`publishDate`, or `published` when only the year is known;
  `revisionDate` is when the EPUB was last modified).
- **The index is the reading order**, so it links to every page exactly once and to
  nothing else. The cover is only in the metadata. Pages the EPUB's contents leave
  out are added where they belong; contents entries that share a page are joined
  ("Part One / Chapter 1"). The EPUB's own contents page is dropped.
- **Pages have no navigation links**: the reader turns the pages.
- **Images** have to be PNG or JPEG. Others are converted to PNG, with `rsvg-convert`
  (SVG) or ImageMagick (GIF, WebP, BMP, TIFF, AVIF) if installed; if not, they are
  kept as they are, with a warning. There is also a warning for images that the EPUB
  has no description for, since the spec asks for one.

## Tests

```sh
uv run pytest
```

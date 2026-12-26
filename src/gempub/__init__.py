"""Create, check and read Gempub (.gpub) e-books, and convert EPUB books to them.

Gempub is a ZIP archive of gemtext: https://codeberg.org/oppenlab/gempub
"""

from importlib.metadata import version as _version

from .book import Gempub, GempubError, Page
from .check import Problem, check
from .epub.convert import Options, convert_epub, epub_to_capsule
from .pack import pack

__all__ = ["Gempub", "GempubError", "Options", "Page", "Problem", "check", "convert_epub", "epub_to_capsule", "pack"]
__version__ = _version("gempub")

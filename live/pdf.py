"""A whole HTML page as PDF: WeasyPrint prints it offline, and says how wide a character prints with a stylesheet. It
holds the transaction its caller has open, if any, while it prints (a moment for a short invoice, a second or more for a
very long one): what prints many, or before a wait, reads first and prints outside it.

Nothing outside the page is fetched: a page carries its styles inline, or they come with it as stylesheets, and its
images as ``data:`` URIs, so the fetcher allows ``data:`` alone and a URL among the texts it prints never makes the server
call anywhere (it is left out with a warning). WeasyPrint needs Pango and HarfBuzz (the image of each project that prints
installs them); it is imported when a PDF is asked for, so a machine without them still runs everything else. On a Mac, Homebrew's library
directories are offered to the loader (its ``ctypes.util.find_library`` reads them at that moment).
"""

import os
import sys
from collections.abc import Iterable, Sequence
from html import escape

HOMEBREW_LIBRARIES = ("/opt/homebrew/lib", "/usr/local/lib")
#: WeasyPrint lays a page out in CSS pixels, 96 to the inch.
PIXELS_PER_MILLIMETRE = 96 / 25.4
#: Each character measured on a line of its own, a space too.
MEASURED_LINE = "p { margin: 0; white-space: pre; }"


def _weasyprint():
    if sys.platform == "darwin" and not os.environ.get("DYLD_FALLBACK_LIBRARY_PATH"):
        os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = ":".join(HOMEBREW_LIBRARIES)
    import weasyprint
    import weasyprint.urls

    return weasyprint


def page_fetcher():
    """WeasyPrint's fetcher for a document: ``data:`` URIs only, without redirects."""
    return _weasyprint().urls.URLFetcher(
        timeout=5, allowed_protocols=("data",), allow_redirects=False
    )


def render_pdf(html: str, *, stylesheets: Sequence[str] = ()) -> bytes:
    """``html`` (a whole page) as PDF bytes, with the CSS of ``stylesheets`` applied to it."""
    weasyprint = _weasyprint()
    fetcher = page_fetcher()
    sheets = [weasyprint.CSS(string=sheet, url_fetcher=fetcher) for sheet in stylesheets]
    return weasyprint.HTML(string=html, url_fetcher=fetcher).write_pdf(stylesheets=sheets)


def character_widths(characters: Iterable[str], *, stylesheets: Sequence[str] = ()) -> dict[str, float]:
    """How wide each of ``characters`` prints with the CSS of ``stylesheets``, in millimetres: each one is laid out on a
    line of its own between two anchors, and WeasyPrint says where each anchor is (``Page.anchors``)."""
    weasyprint = _weasyprint()
    fetcher = page_fetcher()
    measured = sorted(set(characters))
    lines = "".join(
        f'<p><span id="from-{at}"></span>{escape(character)}<span id="to-{at}"></span></p>'
        for at, character in enumerate(measured)
    )
    sheets = [weasyprint.CSS(string=sheet, url_fetcher=fetcher) for sheet in [*stylesheets, MEASURED_LINE]]
    pages = weasyprint.HTML(string=f"<html><body>{lines}</body></html>", url_fetcher=fetcher).render(stylesheets=sheets)
    places = {anchor: place for page in pages.pages for anchor, place in page.anchors.items()}
    return {
        character: (places[f"to-{at}"][0] - places[f"from-{at}"][0]) / PIXELS_PER_MILLIMETRE
        for at, character in enumerate(measured)
    }

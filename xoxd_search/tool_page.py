# SPDX-License-Identifier: AGPL-3.0-or-later
"""The site search page for the Great Falls Tool Bus (TIN-8889).

``PATH`` is a public page on search.xoxd.ai that searches the club's public
pages, the ``gftb`` engine's index, and says in plain words what it searches.
It lists no tool and copies no club page: the tools are on the members site,
which the engine refuses by host (Jess, TIN-8889 ``7e1a79cd``, "Members
pages").

The page holds the ``<xoxd-gftb-search>`` element around a plain form. With
scripts off, or before the element's script is served, the form posts ``q``
and ``engines=gftb`` to ``/search``. With the script, the element searches
as the visitor types and reads ``/widget/gftb/search``, which is unchanged.

It loads its own stylesheet and the element's script only, under a
Content-Security-Policy that allows no inline code and no other host. It
imports nothing from ``searx``. The routes in ``searx/webapp.py`` call it.
"""

from __future__ import annotations

from pathlib import Path

PATH = "/gftb-search"
STYLE_PATH = "/gftb-search.css"
SCRIPT_PATH = "/widget/gftb-search.js"
FILES_DIR = Path(__file__).with_name("tool_page")
PAGE_FILE = "gftb-search.html"
STYLE_FILE = "gftb-search.css"

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)

# The page and its stylesheet change only with a release, so a browser or the
# edge may keep them five minutes and an hour. The page sets no cookie.
PAGE_HEADERS = {
    "Cache-Control": "public, max-age=300",
    "Content-Security-Policy": CSP,
    "Cross-Origin-Opener-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
STYLE_HEADERS = {
    "Cache-Control": "public, max-age=3600",
    "X-Content-Type-Options": "nosniff",
}


def page() -> tuple[bytes, str, dict[str, str]]:
    """The body, content type and headers of ``PATH``."""
    return (FILES_DIR / PAGE_FILE).read_bytes(), "text/html", dict(PAGE_HEADERS)


def style() -> tuple[bytes, str, dict[str, str]]:
    """The body, content type and headers of ``STYLE_PATH``."""
    return (FILES_DIR / STYLE_FILE).read_bytes(), "text/css", dict(STYLE_HEADERS)

# SPDX-License-Identifier: AGPL-3.0-or-later
"""The page description, the share tags and the web app manifest values
(TIN-9053).

The live site still sent upstream's SearXNG description and no Open Graph or
Twitter card tags, and its page icons were upstream's SearXNG mark.

``DESCRIPTION`` says only what the About page says: "Great Falls Metasearch
is run by xoxd.ai in Lewiston, Maine" (``brand.ABOUT``) and that it
aggregates "the results of other search engines". It makes no privacy or
tracking claim. The About page drops upstream's promises of no stored search
data, and the build keeps each search and its results in a cache.

Every result page shares the site, never the search. ``share`` gives no tag
the visitor's query: the title is the site name and the page address is the
home page.

English only, like ``default_engine.WORDS``. It imports nothing from
``searx``.
"""

from __future__ import annotations

from xoxd_search import brand

NAME = brand.DISPLAY_NAME
# The manifest's short name: what a phone shows under the home screen icon.
# The OpenSearch ShortName is the same words (default_engine.SHORT_NAME).
SHORT_NAME = "Great Falls"

DESCRIPTION = (
    "Great Falls Metasearch is a metasearch engine run by xoxd.ai in Lewiston, Maine, "
    "that gathers results from other search engines."
)

# The share card (tools/build_icons.py share_svg), served from the image's
# theme layer at /static/themes/simple/xoxd/icons/.
SHARE_IMAGE = "xoxd/icons/share-card.png"
SHARE_IMAGE_SIZE = (1200, 630)
# The bird is a great blue heron drawn in white ink (theme/icons/NOTICE).
SHARE_IMAGE_ALT = (
    "A great blue heron in flight, drawn in white ink, beside the name Great Falls Metasearch "
    "and the address search.xoxd.ai."
)

# The page grounds of theme-xoxd.css: surface-50, oklch(97% 0.012 305deg),
# and surface-950, oklch(8% 0.012 305deg), as sRGB. They are also the ink and
# paper of the heron icons. The manifest takes one value, so it follows the
# visitor's saved style as upstream's manifest() does.
MANIFEST_COLORS = {
    "light": {"theme_color": "#f7f3fc", "background_color": "#f7f3fc"},
    "dark": {"theme_color": "#020103", "background_color": "#020103"},
}


def manifest_colors(simple_style: str | None) -> dict[str, str]:
    """The manifest's colours for the ``simple_style`` preference. Dark and
    black take the dark ground; light, auto and anything else the light one,
    as upstream's manifest() picks."""
    return MANIFEST_COLORS["dark" if simple_style in ("dark", "black") else "light"]


def share(endpoint: str, page_url: str, index_url: str, static_url: str) -> dict[str, str]:
    """The values base.html writes into its description and share tags.

    ``page_url`` is the page's address without its query string. A result
    page gives the home page instead, so a shared search shows the site and
    not the visitor's words. ``static_url`` is the absolute address of the
    share card."""
    width, height = SHARE_IMAGE_SIZE
    return {
        "title": NAME,
        "description": DESCRIPTION,
        "site_name": NAME,
        "type": "website",
        "url": index_url if endpoint == "results" else page_url,
        "image": static_url,
        "image_width": str(width),
        "image_height": str(height),
        "image_alt": SHARE_IMAGE_ALT,
        "twitter_card": "summary_large_image",
    }

# Interface strings this change adds to the templates through gettext
# (TIN-9053). Each has an entry in searx/translations/messages.pot, the
# catalogue template. No locale's messages.po translates them yet, so every
# locale shows them in English until the translation pass.
NEW_STRINGS = ("Close", "Previous image", "Next image")

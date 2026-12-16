# SPDX-License-Identifier: AGPL-3.0-or-later
"""Great Falls Tool Bus site search (xoxd-search overlay, TIN-8889).

Answers only from the public pages that greatfallstoolbus.org/sitemap.xml
lists. Jess chose "Site search via search.xoxd.ai" (Linear TIN-3814,
``2c94aef3``). The crawler, the host rule and the index are
``xoxd_search.gftb``. A search reads the index in memory and never waits on a
crawl.

The stable request is ``GET /search?q=<text>&engines=gftb``. The default
settings.yml sets ``disabled: true``, so a general search does not send it.
"""

from xoxd_search import gftb as _site

engine_type = "offline"
categories = ["general"]
paging = False

about = {
    "website": _site.ORIGIN,
    "wikidata_id": None,
    "official_api_documentation": None,
    "use_official_api": False,
    "require_api_key": False,
    "results": "HTML",
}


def init(engine_settings=None):  # pylint: disable=unused-argument
    """Start this process's refresh thread. It returns at once: the first
    crawl runs on the thread, and searches before it ends find no pages."""
    _site.INDEX.start()
    return True


def search(query, params):  # pylint: disable=unused-argument
    return _site.INDEX.search(query)

# SPDX-License-Identifier: AGPL-3.0-or-later
"""Podcast Index

xoxd-search overlay (TIN-9053). Upstream removed this engine in f5be39e245:
podcastindex.org put its web endpoint behind a proof-of-work challenge. This
version calls the official API at api.podcastindex.org, which signs each
request with an API key and secret. Without both, :py:obj:`setup` refuses and
the engine does not load. A deploy names the engine only when it has the key.
Each key not in the settings is read from the environment,
``XOXD_PODCASTINDEX_API_KEY`` and ``XOXD_PODCASTINDEX_API_SECRET``, so a deploy
can keep them in a Secret instead of the settings file.

.. code:: yaml

  - name: podcastindex
    engine: podcastindex
    shortcut: podcast
    api_key: "..."
    api_secret: "..."
"""

import hashlib
import os
import time
from datetime import datetime
from urllib.parse import urlencode

about = {
    'website': 'https://podcastindex.org',
    'official_api_documentation': 'https://podcastindex-org.github.io/docs-api/',
    'use_official_api': True,
    'require_api_key': True,
    'results': 'JSON',
}
categories = []

base_url = "https://api.podcastindex.org/api/1.0/search/byterm"
page_size = 20
api_key = ""
api_secret = ""


def setup(engine_settings):
    """Refuse to load without an API key and secret, from settings or the environment."""
    global api_key, api_secret  # pylint: disable=global-statement
    api_key = engine_settings.get("api_key") or os.environ.get("XOXD_PODCASTINDEX_API_KEY", "")
    api_secret = engine_settings.get("api_secret") or os.environ.get("XOXD_PODCASTINDEX_API_SECRET", "")
    if api_key and api_secret:
        return True
    logger.error("podcastindex: api_key and api_secret are required")  # pylint: disable=undefined-variable
    return False


def auth_headers(now=None):
    """The X-Auth-* headers the API asks for: sha1 of key, secret and the unix time."""
    stamp = str(int(time.time() if now is None else now))
    digest = hashlib.sha1((api_key + api_secret + stamp).encode()).hexdigest()
    return {"X-Auth-Key": api_key, "X-Auth-Date": stamp, "Authorization": digest}


def request(query, params):
    params['url'] = f"{base_url}?{urlencode({'q': query, 'max': page_size})}"
    params['headers'].update(auth_headers())
    return params


def response(resp):
    results = []

    for result in resp.json().get('feeds', []):
        url = result.get('link') or result.get('url')
        if not url:
            continue
        item = {
            'url': url,
            'title': result.get('title', ''),
            'content': result.get('description', ''),
            'thumbnail': result.get('artwork') or result.get('image') or '',
        }
        stamp = result.get('newestItemPubdate') or result.get('lastUpdateTime')
        if stamp:
            item['publishedDate'] = datetime.fromtimestamp(stamp)
        author = result.get('author') or result.get('ownerName')
        episodes = result.get('episodeCount')
        item['metadata'] = ", ".join(
            part for part in (author, f"{episodes} episodes" if episodes is not None else "") if part
        )
        results.append(item)

    return results

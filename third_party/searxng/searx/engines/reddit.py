# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reddit

xoxd-search overlay (TIN-9053). Upstream removed this engine in 702f702f9b
because reddit now requires authentication: ``www.reddit.com/search.json``
answers 403 without it. This version uses reddit's application-only OAuth
grant: a client id and secret from a reddit "script" app buy a bearer token,
and the search goes to ``oauth.reddit.com``. Without both, :py:obj:`setup`
refuses and the engine does not load. A deploy names the engine only when it
has them. Each key not in the settings is read from the environment,
``XOXD_REDDIT_CLIENT_ID`` and ``XOXD_REDDIT_CLIENT_SECRET``, so a deploy can
keep them in a Secret instead of the settings file.

.. code:: yaml

  - name: reddit
    engine: reddit
    shortcut: re
    client_id: "..."
    client_secret: "..."
"""

import base64
import json
import os
import threading
import time
from datetime import datetime
from urllib.parse import urlencode, urljoin, urlparse

from searx.exceptions import SearxEngineAccessDeniedException
from searx.network import post as http_post

# about
about = {
    "website": 'https://www.reddit.com/',
    "wikidata_id": 'Q1136',
    "official_api_documentation": 'https://www.reddit.com/dev/api',
    "use_official_api": True,
    "require_api_key": True,
    "results": 'JSON',
}

# engine dependent config
categories = ['social media']
page_size = 25
client_id = ""
client_secret = ""
user_agent = "linux:xoxd-search:1.0"

# search-url
base_url = 'https://www.reddit.com/'
token_url = 'https://www.reddit.com/api/v1/access_token'
search_url = 'https://oauth.reddit.com/search?{query}'

_token = {"value": "", "expires": 0.0}
_token_lock = threading.Lock()


def setup(engine_settings):
    """Refuse to load without a client id and secret, from settings or the environment."""
    global client_id, client_secret  # pylint: disable=global-statement
    client_id = engine_settings.get("client_id") or os.environ.get("XOXD_REDDIT_CLIENT_ID", "")
    client_secret = engine_settings.get("client_secret") or os.environ.get("XOXD_REDDIT_CLIENT_SECRET", "")
    if client_id and client_secret:
        return True
    logger.error("reddit: client_id and client_secret are required")  # pylint: disable=undefined-variable
    return False


def access_token():
    """A bearer token from the client credentials grant, renewed a minute before it expires."""
    with _token_lock:
        if _token["value"] and time.time() < _token["expires"]:
            return _token["value"]
        basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        resp = http_post(
            token_url,
            data={"grant_type": "client_credentials"},
            headers={"Authorization": f"Basic {basic}", "User-Agent": user_agent},
        )
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if resp.status_code != 200 or not isinstance(body, dict) or not body.get("access_token"):
            # A wrong id or secret answers 401. Suspend the engine instead of
            # failing every search with a KeyError.
            raise SearxEngineAccessDeniedException(message=f"reddit token refused: HTTP {resp.status_code}")
        _token["value"] = body["access_token"]
        _token["expires"] = time.time() + max(int(body.get("expires_in", 3600)) - 60, 60)
        return _token["value"]


def request(query, params):

    query = urlencode({'q': query, 'limit': page_size, 'raw_json': 1})
    params['url'] = search_url.format(query=query)
    params['headers']['Authorization'] = f"bearer {access_token()}"
    params['headers']['User-Agent'] = user_agent

    return params


def response(resp):

    img_results = []
    text_results = []

    search_results = json.loads(resp.text)

    # return empty array if there are no results
    if 'data' not in search_results:
        return []

    posts = search_results.get('data', {}).get('children', [])

    # process results
    for post in posts:
        data = post['data']

        # extract post information
        params = {'url': urljoin(base_url, data['permalink']), 'title': data['title']}

        # if thumbnail field contains a valid URL, we need to change template
        thumbnail = data['thumbnail']
        url_info = urlparse(thumbnail)
        # netloc & path
        if url_info[1] != '' and url_info[2] != '':
            params['img_src'] = data['url']
            params['thumbnail_src'] = thumbnail
            params['template'] = 'images.html'
            img_results.append(params)
        else:
            created = datetime.fromtimestamp(data['created_utc'])
            content = data['selftext']
            if len(content) > 500:
                content = content[:500] + '...'
            params['content'] = content
            params['publishedDate'] = created
            text_results.append(params)

    # show images first and text results second
    return img_results + text_results

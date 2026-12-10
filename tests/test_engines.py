# SPDX-License-Identifier: AGPL-3.0-or-later
"""The restored reddit and podcastindex engines load only with their keys (TIN-9053).

Jess, December 10 2026: "Add the engine files". Without credentials reddit
answers 403 and podcastindex.org answers 401 "Missing POW headers", so both
engines use the official, keyed APIs and refuse to load without a key.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import sys
import types
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

ROOT = Path(__file__).absolute().parents[1]
ENGINES = ROOT / "third_party/searxng/searx/engines"


class _Resp:
    def __init__(self, body, status_code=200):
        self._body = body
        self.status_code = status_code
        self.text = json.dumps(body)

    def json(self):
        return self._body


class _AccessDenied(Exception):
    """Stands in for searx.exceptions.SearxEngineAccessDeniedException."""

    def __init__(self, suspended_time=None, message="Access denied"):
        super().__init__(message)
        self.message = message


def _load(monkeypatch, name, posts=None, token=None):
    """Load searx/engines/<name>.py over stub searx modules, as load_engine does."""
    network = types.ModuleType("searx.network")
    calls = posts if posts is not None else []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        if token is not None:
            return token(len(calls))
        return _Resp({"access_token": "tok", "expires_in": 86400})

    network.post = post
    exceptions = types.ModuleType("searx.exceptions")
    exceptions.SearxEngineAccessDeniedException = _AccessDenied
    searx = types.ModuleType("searx")
    searx.network, searx.exceptions = network, exceptions
    monkeypatch.setitem(sys.modules, "searx", searx)
    monkeypatch.setitem(sys.modules, "searx.network", network)
    monkeypatch.setitem(sys.modules, "searx.exceptions", exceptions)
    spec = importlib.util.spec_from_file_location(f"engine_{name}_under_test", ENGINES / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.logger = logging.getLogger(f"engine_{name}_test")
    return mod


def _configure(mod, settings):
    # searx.engines.update_engine_attributes copies settings onto the module.
    for key, value in settings.items():
        setattr(mod, key, value)
    return mod.setup(settings)


@pytest.mark.parametrize(
    "name,settings",
    [
        ("podcastindex", {}),
        ("podcastindex", {"api_key": "k"}),
        ("podcastindex", {"api_secret": "s"}),
        ("reddit", {}),
        ("reddit", {"client_id": "i"}),
        ("reddit", {"client_secret": "s"}),
    ],
)
def test_engine_refuses_to_load_without_its_credentials(monkeypatch, name, settings):
    for var in ENV_KEYS[name].values():
        monkeypatch.delenv(var, raising=False)
    mod = _load(monkeypatch, name)
    assert mod.setup({"name": name, **settings}) is False


ENV_KEYS = {
    "reddit": {"client_id": "XOXD_REDDIT_CLIENT_ID", "client_secret": "XOXD_REDDIT_CLIENT_SECRET"},
    "podcastindex": {"api_key": "XOXD_PODCASTINDEX_API_KEY", "api_secret": "XOXD_PODCASTINDEX_API_SECRET"},
}


@pytest.mark.parametrize("name", sorted(ENV_KEYS))
def test_engine_reads_missing_keys_from_the_environment(monkeypatch, name):
    """blahaj mounts the keys from a Secret as env, so settings.yml holds none."""
    keys = ENV_KEYS[name]
    for setting, var in keys.items():
        monkeypatch.setenv(var, f"env-{setting}")
    mod = _load(monkeypatch, name)
    assert mod.setup({"name": name}) is True
    assert {k: getattr(mod, k) for k in keys} == {k: f"env-{k}" for k in keys}
    # A key in the settings wins over the environment.
    first = next(iter(keys))
    assert mod.setup({"name": name, first: "from-settings"}) is True
    assert getattr(mod, first) == "from-settings"
    # One key alone is not enough.
    monkeypatch.delenv(keys[first])
    mod = _load(monkeypatch, name)
    assert mod.setup({"name": name}) is False


def test_no_engine_attribute_is_none(monkeypatch):
    """load_engine drops an engine with a public attribute left at None."""
    for name in ("podcastindex", "reddit"):
        mod = _load(monkeypatch, name)
        assert not [a for a in dir(mod) if not a.startswith("_") and getattr(mod, a) is None], name


def test_podcastindex_signs_each_request(monkeypatch):
    mod = _load(monkeypatch, "podcastindex")
    assert _configure(mod, {"name": "podcastindex", "api_key": "KEY", "api_secret": "SECRET"})
    headers = mod.auth_headers(now=1765400000)
    assert headers == {
        "X-Auth-Key": "KEY",
        "X-Auth-Date": "1765400000",
        "Authorization": hashlib.sha1(b"KEYSECRET1765400000").hexdigest(),
    }
    params = mod.request("lewiston maine", {"headers": {}})
    url = urlparse(params["url"])
    assert (url.scheme, url.netloc, url.path) == ("https", "api.podcastindex.org", "/api/1.0/search/byterm")
    assert parse_qs(url.query)["q"] == ["lewiston maine"]
    assert set(params["headers"]) == {"X-Auth-Key", "X-Auth-Date", "Authorization"}


def test_podcastindex_parses_feeds(monkeypatch):
    mod = _load(monkeypatch, "podcastindex")
    body = {
        "status": "true",
        "feeds": [
            {"title": "A", "link": "https://a.test/", "description": "d", "artwork": "https://a.test/a.jpg",
             "author": "Ann", "episodeCount": 3, "newestItemPubdate": 1765400000},
            {"title": "B", "url": "https://b.test/feed.xml", "image": "https://b.test/b.jpg"},
            {"title": "no link"},
        ],
    }
    results = mod.response(_Resp(body))
    assert [r["url"] for r in results] == ["https://a.test/", "https://b.test/feed.xml"]
    assert results[0]["metadata"] == "Ann, 3 episodes" and "publishedDate" in results[0]
    assert results[1]["thumbnail"] == "https://b.test/b.jpg" and results[1]["metadata"] == ""


def test_reddit_buys_one_token_and_searches_oauth(monkeypatch):
    posts = []
    mod = _load(monkeypatch, "reddit", posts)
    assert _configure(mod, {"name": "reddit", "client_id": "ID", "client_secret": "SECRET"})
    first = mod.request("lewiston", {"headers": {}})
    second = mod.request("auburn", {"headers": {}})
    assert len(posts) == 1
    url, kwargs = posts[0]
    assert url == "https://www.reddit.com/api/v1/access_token"
    assert kwargs["data"] == {"grant_type": "client_credentials"}
    assert kwargs["headers"]["Authorization"] == "Basic SUQ6U0VDUkVU"  # base64 of ID:SECRET
    for params, query in ((first, "lewiston"), (second, "auburn")):
        url = urlparse(params["url"])
        assert (url.netloc, url.path) == ("oauth.reddit.com", "/search")
        assert parse_qs(url.query)["q"] == [query]
        assert params["headers"]["Authorization"] == "bearer tok"


def test_reddit_parses_a_listing(monkeypatch):
    mod = _load(monkeypatch, "reddit")
    body = {"data": {"children": [
        {"data": {"permalink": "/r/maine/1", "title": "t", "thumbnail": "self", "selftext": "x" * 600,
                  "created_utc": 1765400000, "url": "https://www.reddit.com/r/maine/1"}},
        {"data": {"permalink": "/r/maine/2", "title": "p", "thumbnail": "https://i.test/t.jpg",
                  "created_utc": 1765400000, "url": "https://i.test/p.jpg", "selftext": ""}},
    ]}}
    results = mod.response(_Resp(body))
    assert [r["url"] for r in results] == ["https://www.reddit.com/r/maine/2", "https://www.reddit.com/r/maine/1"]
    assert results[0]["template"] == "images.html"
    assert results[1]["content"].endswith("...") and len(results[1]["content"]) == 503
    assert mod.response(_Resp({"error": 403})) == []


def test_reddit_renews_the_token_a_minute_before_it_expires(monkeypatch):
    posts = []
    mod = _load(monkeypatch, "reddit", posts,
                token=lambda n: _Resp({"access_token": f"tok{n}", "expires_in": 3600}))
    assert _configure(mod, {"name": "reddit", "client_id": "ID", "client_secret": "SECRET"})
    now = [1000.0]
    monkeypatch.setattr(mod.time, "time", lambda: now[0])
    assert mod.access_token() == "tok1"
    now[0] += 3600 - 61  # still inside the token's life less the 60 second margin
    assert mod.access_token() == "tok1" and len(posts) == 1
    now[0] += 1  # 60 seconds before reddit's expiry: renew
    assert mod.access_token() == "tok2" and len(posts) == 2


@pytest.mark.parametrize(
    "resp",
    [
        _Resp({"message": "Unauthorized", "error": 401}, status_code=401),
        _Resp({"error": "invalid_grant"}, status_code=200),
        _Resp(["not", "a", "dict"], status_code=200),
    ],
)
def test_reddit_a_refused_token_suspends_the_engine(monkeypatch, resp):
    mod = _load(monkeypatch, "reddit", token=lambda n: resp)
    assert _configure(mod, {"name": "reddit", "client_id": "ID", "client_secret": "WRONG"})
    with pytest.raises(_AccessDenied, match="reddit token refused"):
        mod.request("lewiston", {"headers": {}})
    assert mod._token["value"] == ""  # pylint: disable=protected-access

# SPDX-License-Identifier: AGPL-3.0-or-later
"""GET /local/search.json, the local items for programs (TIN-8889).

The source is a fake with the shape of ``xoxd_search.local.lookup``."""

from __future__ import annotations

import ast
import dataclasses
import datetime as dt
import json
import logging
import threading
import time
from pathlib import Path

import pytest

from xoxd_search import config, local, local_api, local_block, local_index, place, runtime, toolbus
from xoxd_search.local import LocalAnswer, LocalItem

ROOT = Path(__file__).absolute().parents[1]
WEBAPP = (ROOT / "third_party/searxng/searx/webapp.py").read_text()
AGENTS = (ROOT / "AGENTS.md").read_text()
NOW = dt.datetime(2027, 1, 6, 17, 0, tzinfo=dt.timezone.utc)  # noon on a Wednesday in Lewiston
KEYS = [
    "kind", "title", "url", "source", "source_title", "snippet", "place", "starts_at", "ends_at", "all_day", "match",
    "in_asked_days",
]  # fmt: skip


def at(text):
    return dt.datetime.fromisoformat(text)


def item(kind, title, score=0.9, source="toolbus", **kw):
    url = "https://x.example.org/" + title.replace(" ", "-")
    return LocalItem(source, kind, title, url, kw.pop("snippet", "Words."), score=score, **kw)


def event(title, starts, ends=None, **kw):
    return item("event", title, source=kw.pop("source", "dla-events"), starts_at=at(starts), ends_at=ends and at(ends), **kw)


DRILL = item("tool", "Cordless drill")
BITS = item("tool", "Driver bits", 0.3)
WALK = event("Art walk", "2027-01-08T18:30:00-05:00", place="Lisbon Street")
FAIR = event("Ice fair", "2027-01-20T00:00:00-05:00")
OVER = event("New year", "2027-01-01T10:00:00-05:00", "2027-01-01T12:00:00-05:00")
STORY = item("news", "Lewiston bridge opens", source="sunjournal", snippet="The bridge opened on Monday.")


class Find:
    def __init__(self, *items):
        self.items, self.asked = list(items), []

    def __call__(self, query, lang, limit, deadline_s):
        self.asked.append((query, lang, limit, deadline_s))
        return LocalAnswer(self.items[:limit], True)


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    """A long time limit, so that a busy machine is not late."""

    def use(**kw):
        monkeypatch.setitem(runtime._STATE, "config", dataclasses.replace(config.Config.from_env({}), **{"local_timeout": 1.0, **kw}))

    use()
    return use


def ask(find, status=200, allowed=True, **args):
    got, body, headers = local_api.reply(args, allowed, now=NOW, find=find)
    assert got == status, body
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert not any(name.lower().startswith("access-control") for name in headers)
    assert headers["Cache-Control"] == ("private, max-age=60" if status == 200 else "no-store")
    reply = json.loads(body)
    if status != 200:
        assert list(reply) == ["error"]
    return reply, headers


def titles(reply):
    return [i["title"] for i in reply["items"]]


# --- the answer ------------------------------------------------------------------


def test_the_body_and_one_item_of_each_kind():
    others = [item("notice", "Closed Monday"), item("page", "How to join"), item("business", "Chamber", source="la-metro-chamber")]
    find = Find(DRILL, WALK, STORY, *others)
    reply, _ = ask(find, q="  cordless   drill ")
    assert {k: v for k, v in reply.items() if k != "items"} == {
        "version": 1,
        "query": "cordless drill",
        "read_as": "cordless drill",
        "area": "Lewiston-Auburn, Maine",
        "elsewhere": False,
        "partial": False,
        "generated_at": "2027-01-06T17:00:00+00:00",
    }
    assert [i["kind"] for i in reply["items"]] == ["tool", "event", "news", "notice", "page", "business"]
    assert all(list(i) == KEYS for i in reply["items"])
    assert reply["items"][0] == {
        "kind": "tool",
        "title": "Cordless drill",
        "url": "https://x.example.org/Cordless-drill",
        "source": "toolbus",
        "source_title": "Great Falls Tool Bus",
        "snippet": "Words.",
        "place": None,
        "starts_at": None,
        "ends_at": None,
        "all_day": None,
        "match": "strong",
        "in_asked_days": None,
    }
    walk = reply["items"][1]
    assert (walk["starts_at"], walk["all_day"], walk["place"]) == ("2027-01-08T18:30:00-05:00", False, "Lisbon Street")
    assert [i["source_title"] for i in reply["items"]][1:3] == ["Downtown Lewiston Association events", "Sun Journal"]
    assert find.asked[0][1:3] == ("all", 50)


def test_news_has_no_excerpt():
    reply, _ = ask(Find(STORY), q="news")
    assert reply["items"][0]["snippet"] == "" and reply["items"][0]["title"] == STORY.title


def test_an_unknown_source_is_its_own_title():
    reply, _ = ask(Find(dataclasses.replace(DRILL, source="new-one")), q="drill")
    assert reply["items"][0]["source_title"] == "new-one"


def test_strong_matches_come_first_and_the_others_say_related():
    talk = item("event", "Drill team", 0.4, starts_at=at("2027-01-09T10:00"))
    reply, _ = ask(Find(talk, BITS, DRILL), q="drill")
    # The bits are a loose match of a tool, which the page does not offer.
    assert [(i["title"], i["match"]) for i in reply["items"]] == [("Cordless drill", "strong"), ("Drill team", "related")]


SHUT = [
    row["q"]
    for row in map(json.loads, (Path(__file__).parent / "relevance/shut.jsonl").read_text("utf-8").splitlines())
]
CARDS = Path(__file__).parent / "fixtures/toolbus-cards.json"


@pytest.fixture(scope="module")
def club():
    """The club's own lookup over the real list of tools."""
    tools = toolbus.usable(toolbus.feed_rows(CARDS.read_bytes(), "tools"), toolbus.parse_tool, toolbus.MAX_TOOLS)
    feeds = toolbus.Feeds(tools=toolbus.match.Index(map(toolbus._tool_entry, tools)))

    def find(query, lang, limit, deadline_s):
        items = local.club_items(query, limit, None, feeds, deadline_s=10.0)
        return LocalAnswer(items, any(i.score >= local.STRONG for i in items))

    return find


@pytest.mark.parametrize("q", ["i cut my hand with a saw", "homeless need a tent", *SHUT])
def test_a_search_that_must_show_no_tool_gives_none(club, q):
    assert titles(ask(club, q=q, limit="20")[0]) == []
    assert titles(ask(club, q=q, kind="tool")[0]) == []


def test_a_person_in_trouble_gets_no_strong_tool_but_the_rest():
    found = LocalAnswer([item("tool", "Hand saw", 1.0), item("page", "Help")], True)
    assert titles(ask(lambda *a, **k: found, q="i cut my hand with a saw")[0]) == ["Help"]


@pytest.mark.parametrize("q", ["cordless drill", "dril", "sewng machne", "hem my curtains", "circular saw", "tent"])
def test_a_tool_that_is_asked_for_is_there(club, q):
    assert titles(ask(club, q=q)[0])


def test_the_tools_are_those_of_the_page(club, monkeypatch):
    """Each row of the query sets gets the tools here that the page chooses,
    the page's cut aside."""
    monkeypatch.setattr(local_block, "LIMIT", local_api.ASK)
    some = 0
    for name in ("queries", "answered", "shut", "named"):
        path = Path(__file__).parent / f"relevance/{name}.jsonl"
        for row in map(json.loads, path.read_text("utf-8").splitlines()):
            where = place.read(row["q"], "all", now=NOW)
            if where.elsewhere or not where.block:
                continue
            answer = club(where.local_query, where.local_lang, local_api.ASK, 1.0)
            kept = local_api._offered(list(answer.items), answer.strong, where.query)
            names = {i.title.casefold() for i in kept if i.kind == "tool"}
            assert names == {i.title.casefold() for i in local_block.chosen(answer, where, NOW) if i.kind == "tool"}, row["q"]
            some += bool(names)
    assert some > 100


def test_the_kind_is_filtered_before_the_cut():
    find = Find(*(item("page", f"Page {n}") for n in range(12)), DRILL)
    assert titles(ask(find, q="drill", kind="tool", limit="1")[0]) == ["Cordless drill"]
    assert len(titles(ask(find, q="drill")[0])) == 10
    assert len(titles(ask(find, q="drill", limit="20", kind="")[0])) == 13


def test_ended_events_and_bad_links_are_out():
    bad = dataclasses.replace(DRILL, url="javascript:alert(1)")
    assert titles(ask(Find(OVER, bad, WALK), q="art walk")[0]) == ["Art walk"]


# --- days and places ----------------------------------------------------------------


def test_events_of_the_asked_days_come_first_and_say_so():
    """The weekend is January 8 from 5 PM to 10."""
    reply, _ = ask(Find(DRILL, FAIR, WALK), q="events this weekend")
    assert [(i["title"], i["in_asked_days"]) for i in reply["items"]] == [
        ("Art walk", True),
        ("Ice fair", False),
        ("Cordless drill", None),
    ]
    assert reply["items"][1]["all_day"] is True
    assert [i["in_asked_days"] for i in ask(Find(WALK), q="events")[0]["items"]] == [None]


def test_a_month_gives_more_than_the_four_of_the_page():
    days = [event(f"Show {n}", f"2027-01-{n}T19:00:00-05:00") for n in range(10, 22)]
    other = event("Skating", "2027-01-25T10:00:00-05:00", source="lewiston-library")
    spring = event("Plant sale", "2027-05-01T10:00:00-04:00")
    reply, _ = ask(Find(spring, *days, other), q="events in january", limit="20")
    assert len(reply["items"]) == 14 and len(set(titles(reply))) == 14
    assert reply["items"][-1]["title"] == "Plant sale"
    assert [i["in_asked_days"] for i in reply["items"]] == [True] * 13 + [False]


def test_la_is_read_as_this_place():
    find = Find(WALK)
    reply, _ = ask(find, q="LA events")
    assert (reply["query"], reply["read_as"], reply["elsewhere"]) == ("LA events", "events", False)
    assert find.asked[0][0] == "events" and titles(reply) == ["Art walk"]


def test_another_place_gives_nothing_and_asks_nothing():
    find = Find(WALK)
    reply, _ = ask(find, q="events in portland oregon")
    assert reply["elsewhere"] is True and reply["items"] == [] and find.asked == []


def test_events_of_the_past_give_nothing():
    find = Find(WALK)
    reply, _ = ask(find, q="march 2020 events")
    assert reply["elsewhere"] is False and reply["items"] == [] and find.asked == []


# --- errors ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"q": "  "},
        {"q": "x" * 201},
        {"q": "a\x00b"},
        {"q": "drill", "kind": "tools"},
        *({"q": "drill", "limit": n} for n in ("0", "21", "-1", "1.5", "ten", "100", "\u0665")),
    ],
)
def test_bad_input_is_400_and_asks_nothing(args):
    find = Find(DRILL)
    ask(find, 400, **args)
    assert find.asked == []


def test_200_characters_after_folding_are_allowed():
    ask(Find(), q=" x  " + "y" * 198)


def test_over_the_limit_is_429():
    find = Find(DRILL)
    _, headers = ask(find, 429, allowed=False, q="drill")
    assert headers["Retry-After"] == "60" and find.asked == []


def test_off_is_503(settings):
    settings(local_enabled=False)
    find = Find(DRILL)
    _, headers = ask(find, 503, q="drill")
    assert headers["Retry-After"] == "5" and find.asked == []


def test_no_lookup_is_503(monkeypatch):
    monkeypatch.setattr(local_block, "lookup", lambda: None)
    ask(None, 503, q="drill")


def test_a_failed_lookup_is_503_and_logs_no_query(caplog):
    def find(query, *_):
        raise RuntimeError(query)

    with caplog.at_level(logging.DEBUG):
        reply, _ = ask(find, 503, q="private words")
    assert "private" not in caplog.text and "private" not in json.dumps(reply) and "RuntimeError" in caplog.text


def test_a_late_lookup_and_a_full_pool_are_503_and_leave_the_page_its_places(settings, monkeypatch):
    settings(local_timeout=0.05)
    monkeypatch.setattr(local_api, "API", local_block.Places("test-api"))
    gate, calls = threading.Event(), []

    def find(*_):
        calls.append(1)
        gate.wait(30)
        return LocalAnswer()

    try:
        for _ in range(local_block.WORKERS + 1):
            _, headers = ask(find, 503, q="drill")
            assert headers["Retry-After"] == "5"
        # The last one found no place, so it never ran.
        assert len(calls) <= local_block.WORKERS
        assert local_block.ask(Find(DRILL), "drill", "en", 5, 5.0).items == [DRILL]
    finally:
        gate.set()


# --- a provider that fails -----------------------------------------------------------


def gives(*items):
    return lambda query, lang, limit, deadline_s: list(items)


def raises(query, lang, limit, deadline_s):
    raise RuntimeError(query)


def times_out(query, lang, limit, deadline_s):
    """It uses up its time and then fails, as a stopped database does."""
    time.sleep(deadline_s)
    raise TimeoutError


def too_slow(query, lang, limit, deadline_s):
    """It takes the time of the providers after it, which are then skipped."""
    time.sleep(deadline_s / local.SHARE)
    return []


def in_part(*items):
    def provider(query, lang, limit, deadline_s):
        raise local.Incomplete(list(items))

    return provider


@pytest.fixture
def providers(monkeypatch):
    """The real ``local.lookup`` over stand-in providers."""

    def use(*fns):
        by_name = {str(n): fn for n, fn in enumerate(fns)}
        monkeypatch.setattr(local, "PROVIDERS", list(by_name))
        monkeypatch.setattr(local, "_load", by_name.__getitem__)
        return local.lookup

    return use


@pytest.mark.parametrize("q", ["events this weekend", "news", "drill"])
@pytest.mark.parametrize(
    "fns",
    [(gives(), raises), (raises, gives()), (gives(), times_out), (too_slow, gives(DRILL)), (gives(), in_part())],
    ids=["raises", "raises-first", "times-out", "skipped", "in-part"],
)
def test_a_failed_provider_and_no_item_is_503(providers, caplog, fns, q):
    reply, headers = ask(providers(*fns), 503, q=q)
    assert headers["Retry-After"] == "5" and "failed" in reply["error"]
    assert q not in caplog.text


@pytest.mark.parametrize(
    "fns",
    [(gives(DRILL), raises), (raises, gives(DRILL)), (gives(DRILL), times_out), (gives(), in_part(DRILL))],
    ids=["raises", "raises-first", "times-out", "in-part"],
)
def test_a_failed_provider_and_some_items_is_partial(providers, fns):
    reply, _ = ask(providers(*fns), q="drill")
    assert reply["partial"] is True and titles(reply) == ["Cordless drill"]


def test_items_of_another_kind_do_not_hide_a_failure(providers):
    ask(providers(gives(DRILL), raises), 503, q="drill", kind="event")
    ask(providers(gives(OVER), raises), 503, q="events")


@pytest.mark.parametrize("q", ["events this weekend", "news", "drill"])
def test_an_honest_empty_answer_is_200(providers, q):
    reply, _ = ask(providers(gives(), gives()), q=q)
    assert reply["items"] == [] and reply["partial"] is False


def test_another_place_is_200_while_a_provider_is_down(providers):
    reply, _ = ask(providers(raises), q="events in portland oregon")
    assert reply["elsewhere"] is True and reply["partial"] is False


def test_a_stored_index_that_gives_no_connection_is_503(providers, monkeypatch):
    """The index catches the errors of its database itself."""

    class Gone:
        def connection(self, timeout):
            raise OSError

    monkeypatch.setattr(local_index, "_index", lambda: index)
    for q in ("events this weekend", "news", "drill"):
        index = local_index.LocalIndex(Gone(), now=lambda: NOW)
        ask(providers(gives(), local_index.stored_items), 503, q=q)
        assert ask(providers(gives(DRILL), local_index.stored_items), q=q)[0]["partial"] is True


# --- the routes -------------------------------------------------------------------


def function(name):
    return next(n for n in ast.parse(WEBAPP).body if isinstance(n, ast.FunctionDef) and n.name == name)


def test_the_route_is_get_only_and_limited():
    node = function("xoxd_local_search")
    assert [ast.unparse(d) for d in node.decorator_list] == ["app.route(xoxd_local_api.PATH, methods=['GET'])"]
    assert "xoxd_local_api.reply(sxng_request.args, limiter.widget_allowed(sxng_request))" in ast.unparse(node)
    assert local_api.PATH == "/local/search.json" and f"`GET {local_api.PATH}" in AGENTS


def test_the_json_of_a_web_search_stays_as_it_was():
    """SearXNG's own shape: no place is read into the query of a program and
    no local item is added."""
    text = ast.unparse(function("search"))
    assert "if output_format == 'html' and xoxd_local_block.PLUGIN_ID in sxng_request.user_plugins:" in text
    start = text.index("if output_format == 'json':")
    branch = text[start : text.index("if output_format == 'csv':")]
    assert "webutils.get_json_response(search_query, result_container)" in branch
    assert "xoxd" not in branch and "xoxd_local_api" not in text

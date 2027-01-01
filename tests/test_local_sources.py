# SPDX-License-Identifier: AGPL-3.0-or-later
"""The readers of the local index over recorded feeds (TIN-8889).

The fixtures were recorded on January 1, 2027 and cut to a few items. Mail
addresses, phone numbers and author names in them are made up."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT))

from xoxd_search import gftb, toolbus  # noqa: E402
from xoxd_search.sources import SourceError, fetch, jobs, rss, series, text, when  # noqa: E402
from xoxd_search.sources.registry import BY_NAME, SOURCES  # noqa: E402
from xoxd_search.sources.trouble import in_trouble  # noqa: E402
from xoxd_search.sources.unsafe import unsafe  # noqa: E402

FIXTURES = ROOT / "tests/fixtures"
UTC = dt.timezone.utc
NOW = dt.datetime(2027, 1, 1, 6, 0, tzinfo=UTC)
FILES = {
    "toolbus-tools": "toolbus-cards.json",
    "toolbus-notices": "toolbus-notices.json",
    "dla-events": "local/dla-events.json",
    "lewiston-calendar": "local/lewiston-calendar.xml",
    "lewiston-news": "local/lewiston-news.xml",
    "lewiston-alerts": "local/lewiston-alerts.xml",
    "auburn": "local/auburn-calendar.json",
    "lewiston-library": "local/lewiston-library.json",
    "sunjournal": "local/sunjournal.xml",
    "mainepublic": "local/mainepublic.xml",
    "maine-morning-star": "local/morningstar.xml",
}


def read(name: str, body: bytes | None = None):
    src = BY_NAME[name]
    body = (FIXTURES / FILES[name]).read_bytes() if body is None else body
    asked = []

    def get(url):
        asked.append(url)
        return body

    docs = src.read(src, get, NOW)
    assert asked == [src.url]
    return docs


# --- registry -----------------------------------------------------------------


def test_every_source_states_its_terms_and_every_off_one_its_reason():
    assert {s.name for s in SOURCES if s.enabled} == set(FILES)
    assert {s.name for s in SOURCES if not s.enabled} == {
        "auburn-news", "auburn-library", "la-metro-chamber", "mainemonitor", "bangordailynews", "maine-gov",
    }
    for s in SOURCES:
        assert s.url.startswith("https://") and s.contact.startswith("https://") and s.terms and s.robots, s.name
        assert s.interval < s.stale_after < s.keep, s.name
        if s.enabled:
            assert s.read and s.licence_note, s.name
        else:
            assert re.match(r"(Check|Permission) needed: ", s.off_reason), s.name


def test_sources_whose_owner_limits_model_use_are_not_embedded():
    assert {s.name for s in SOURCES if s.embed} == {
        "toolbus-tools", "toolbus-notices", "dla-events", "mainepublic", "auburn", "lewiston-library",
    }
    for name in ("lewiston-calendar", "lewiston-news", "lewiston-alerts"):
        assert "never sent to the embedder" in BY_NAME[name].robots


# --- readers ------------------------------------------------------------------


@pytest.mark.parametrize("name", FILES)
def test_no_doc_holds_a_contact_detail_an_author_or_markup(name):
    for doc in read(name):
        shown = " ".join((doc.title, doc.text, doc.place, doc.match_terms))
        assert not re.search(r"@|\d{3}[-. ]\d{4}|https?:|<|A Reporter|&\w+;", shown), shown
        assert doc.expires_at > NOW and doc.title and doc.url.startswith("https://")


def test_tools_carry_their_page_and_the_jobs_they_do():
    docs = {d.title: d for d in read("toolbus-tools")}
    saw = docs["Circular Saw"]
    assert saw.kind == "tool" and saw.url == "https://members.greatfallstoolbus.org/tools/circular-saw"
    assert {"cut", "plywood"} <= set(saw.match_terms.split())
    assert saw.expires_at == NOW + dt.timedelta(days=7)
    assert "Singer" in docs["Sewing machine"].text
    # Availability changes by the minute and is not stored.
    assert all("vailable" not in d.text for d in docs.values())


def test_a_card_with_a_bad_slug_or_no_name_is_left_out():
    body = b'{"tools": [{"slug": "../admin", "name": "A"}, {"slug": "b", "name": ""}, 3, {"slug": "c", "name": "C"}]}'
    assert [d.title for d in read("toolbus-tools", body)] == ["C"]


def test_a_notice_becomes_an_event_when_it_has_one():
    (notice,) = read("toolbus-notices")
    assert notice.kind == "notice" and notice.starts_at is None
    # It leaves at the end of the day it is about.
    assert when.to_local(notice.expires_at).time() == dt.time(0)
    body = b"""{"notices": [{"title": "Sharpening night", "body": "Bring a blade.",
      "url": "https://members.greatfallstoolbus.org/notices/00000000-0000-4000-8000-000000000001", "date": "2027-01-07",
      "event": {"start": "2027-01-07T20:00:00.000Z", "end": null, "place": "The shop"}},
      {"title": "Elsewhere", "body": "", "date": "2027-01-07", "url": "https://example.org/1"}]}"""
    (event,) = read("toolbus-notices", body)
    assert (event.kind, event.place, event.ends_at) == ("event", "The shop", None)
    # No end given: it leaves the list at the end of its Eastern day.
    assert event.expires_at == dt.datetime(2027, 1, 8, 5, 0, tzinfo=UTC)


def test_downtown_events_keep_time_and_place():
    (event,) = read("dla-events")
    assert event.title == "Rod Stewart tribute concert Feb. 13"
    assert event.place == "Franco Center, 46 Cedar Street, Lewiston"
    assert event.starts_at == dt.datetime(2027, 2, 14, 0, 0, tzinfo=UTC)
    assert event.expires_at == event.ends_at == dt.datetime(2027, 2, 14, 2, 0, tzinfo=UTC)
    assert len(event.text) <= 300


@pytest.mark.parametrize(
    "last",
    [
        "https://example.org/wp-json/tribe/events/v1/events?page=3",
        "https://downtownlewiston.com/wp-admin/",
        "https://downtownlewiston.com/wp-json/tribe/events/v1/events/../../../users",
        "https://downtownlewiston.com/wp-json/wp/v2/users",
    ],
)
def test_downtown_events_follow_pages_of_the_same_feed_only(last):
    src = BY_NAME["dla-events"]
    second = "https://downtownlewiston.com/wp-json/tribe/events/v1/events/?page=2"
    asked = []

    def get(url):
        asked.append(url)
        return b'{"events": [], "next_rest_url": "%s"}' % (second if len(asked) == 1 else last).encode()

    assert src.read(src, get, NOW) == []
    assert asked == [src.url, second]


def test_city_calendar_times_are_eastern_and_a_filler_end_is_no_end():
    first, second, third = read("lewiston-calendar")
    assert first.title == "Inauguration for Elected Officials"
    assert first.starts_at == dt.datetime(2027, 1, 5, 0, 30, tzinfo=UTC)
    assert first.ends_at is None and first.expires_at == dt.datetime(2027, 1, 5, 5, 0, tzinfo=UTC)
    assert first.place == "The Clarion Hotel, 490 Pleasant Street, Lewiston, ME 04240"
    assert second.ends_at == second.expires_at == dt.datetime(2027, 1, 5, 21, 0, tzinfo=UTC)
    assert second.text == "" and third.title == "City Council Workshop & Meeting"


def test_library_events_keep_each_day_and_a_closing_is_a_notice():
    docs = read("lewiston-library")
    # One page for all days, and an address for each.
    assert docs[1].url == docs[0].url.replace("#2027-02-03", "#2027-02-17") and len({d.url for d in docs}) == len(docs)
    story, closed, haiku = docs[0], docs[-2], docs[-1]
    assert [d.kind for d in docs] == ["event"] * 7 + ["notice", "event"]
    assert story.title == "SCHOOL-AGE STORYTIME" and story.place == "Lewiston Public Library"
    assert [d.starts_at.date().isoformat() for d in docs[:3]] == ["2027-02-03", "2027-02-17", "2027-03-03"]
    assert story.starts_at == dt.datetime(2027, 2, 3, 20, 30, tzinfo=UTC)
    assert story.ends_at == story.expires_at == dt.datetime(2027, 2, 3, 21, 30, tzinfo=UTC)
    # No hour: the day itself, and it leaves at midnight.
    assert closed.ends_at is None and when.to_local(closed.starts_at) == dt.datetime(2027, 1, 18)
    assert closed.expires_at - closed.starts_at == dt.timedelta(days=1)
    # The paragraph with the staff contact is left out whole.
    assert haiku.text.startswith("Join the Lewiston Public Library") and "Librarian" not in haiku.text


def test_library_tags_are_words_to_match_and_a_bad_row_is_left_out():
    row = """{"link": "https://lplonline.org/events/%s/", "title": {"rendered": "Lego &amp; more"}, "content": {"rendered": ""},
      "meta": {"_Event Date": %s, "_Event Time": "bad", "_event_location": "Room 2"}, "class_list": ["event-tag-fiber-arts", "x"]}"""
    body = "[" + ",".join([row % ("a", '["2027-01-09", "soon"]'), row % ("b", "[]"), "3", '{"link": 1}']) + "]"
    (doc,) = read("lewiston-library", body.encode())
    assert (doc.title, doc.match_terms, doc.place) == ("Lego & more", "fiber arts", "Room 2, Lewiston Public Library")


def test_auburn_calendar_gives_every_coming_meeting():
    every = read("auburn")
    docs = {d.title: d for d in reversed(every)}
    days = [when.to_local(d.starts_at).date().isoformat() for d in every if d.title == "Auburn City Council Workshop & Meeting"]
    assert days[:3] == ["2027-01-04", "2027-02-01", "2027-03-01"] and "2027-01-19" in days and len(days) == len(set(days))
    assert "2027-07-05" not in days and "2027-08-02" in days  # an EXDATE
    assert sum(d.title == "Planning Board Meeting" for d in every) == 2
    council = docs["Auburn City Council Workshop & Meeting"]
    # The first Monday of January comes before the one typed in for the 19th.
    assert council.starts_at == dt.datetime(2027, 1, 4, 22, 30, tzinfo=UTC)
    assert council.ends_at == council.expires_at == dt.datetime(2027, 1, 5, 1, 0, tzinfo=UTC)
    assert council.url == "https://www.auburnmaine.gov/calendar.php?event=48%2B2027-01-04T17:30:00"
    assert docs["Planning Board Meeting"].url == "https://www.auburnmaine.gov/calendar.php?event=277"
    assert council.place == "Auburn Hall, Council Chambers, 2nd floor"
    assert "City Council Workshop" not in docs  # September 2025
    assert all(d.kind == "event" for d in docs.values())


def test_a_monthly_series_skips_its_exceptions_and_ends():
    hour = dt.timedelta(hours=1)
    start, now = dt.datetime(2026, 9, 15, 18), dt.datetime(2026, 10, 1)
    rule = "DTSTART:20260915T180000\nRDATE:20260915T180000\nRRULE:FREQ=MONTHLY;INTERVAL=1;BYSETPOS=3;BYDAY=TU"
    nxt = lambda rule, now: series.days(start, rule, hour, now)[0]  # noqa: E731
    assert nxt(rule, now) == dt.datetime(2026, 10, 20, 18)
    assert nxt(rule + "\nEXDATE:20261020T180000", now) == dt.datetime(2026, 11, 17, 18)
    assert nxt(rule, dt.datetime(2026, 10, 20, 18, 30)) == dt.datetime(2026, 10, 20, 18)  # it is on
    assert nxt(rule, dt.datetime(2026, 12, 31)) == dt.datetime(2027, 1, 19, 18)
    assert series.days(start, rule + ";UNTIL=20261001T000000", hour, now) == []  # over


@pytest.mark.parametrize(
    "rule, days",
    [
        (None, ["01-05"]),
        ("RRULE:FREQ=DAILY;INTERVAL=1;UNTIL=20270107T000000", ["01-05", "01-06", "01-07"]),
        ("RRULE:FREQ=DAILY;INTERVAL=2;COUNT=3", ["01-05", "01-07", "01-09"]),
        ("RRULE:FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20270114", ["01-05", "01-07", "01-12", "01-14"]),
        ("RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=3\nEXDATE:20270119T180000", ["01-05", "02-02"]),
        ("RRULE:FREQ=MONTHLY;BYSETPOS=-1;BYDAY=FR;COUNT=2", ["01-05", "01-29", "02-26"]),
        ("RRULE:FREQ=MONTHLY;BYDAY=2WE;COUNT=2", ["01-05", "01-13", "02-10"]),
        ("RRULE:FREQ=MONTHLY;COUNT=2\nRDATE:20270110T180000", ["01-05", "01-10", "02-05"]),
        ("RRULE:FREQ=YEARLY;COUNT=2", ["01-05", "01-05"]),
        ("RRULE:FREQ=HOURLY", ["01-05"]),
        ("RRULE:FREQ=WEEKLY;BYDAY=XX", ["01-05"]),
        ("RRULE:FREQ=DAILY;UNTIL=20279999T000000", ["01-05"]),
    ],
)
def test_a_series_gives_each_of_its_days(rule, days):
    start = dt.datetime(2027, 1, 5, 18)
    got = series.days(start, rule, dt.timedelta(hours=1), dt.datetime(2027, 1, 1))
    assert [f"{at:%m-%d}" for at in got] == days and all(at.hour == 18 for at in got)


def test_a_series_is_kept_as_far_as_the_limits():
    start, now, hour = dt.datetime(2020, 1, 6, 9), dt.datetime(2027, 1, 1), dt.timedelta(hours=1)
    weekly = series.days(start, "RRULE:FREQ=WEEKLY", hour, now)
    assert len(weekly) < series.MAX_DAYS and now + series.DAYS_AHEAD - weekly[-1] < dt.timedelta(days=7)
    assert len(series.days(start, "RRULE:FREQ=DAILY", hour, now)) == series.MAX_DAYS
    assert series.days(dt.datetime(9999, 12, 31, 9), None, hour, now) == []


def test_a_date_no_calendar_holds_drops_its_row_alone():
    row = '{"id": "%d", "title": "Walk", "start": "%s", "end": null}'
    (doc,) = read("auburn", ("[" + row % (1, "9999-12-31T23:00:00") + "," + row % (2, "2027-01-05T09:00:00") + "]").encode())
    assert doc.url.endswith("event=2")
    body = (FIXTURES / FILES["dla-events"]).read_bytes()
    reply = json.loads(body)
    count = len(read("dla-events", body))
    reply["events"].append({**reply["events"][0], "utc_start_date": "9999-12-31 23:00:00", "utc_end_date": None})
    assert len(read("dla-events", json.dumps(reply).encode())) == count
    assert rss.published({"pubDate": ["Fri, 31 Dec 9999 23:59:59 -0500"]}) is None


def test_a_cancelled_meeting_and_a_closed_office_are_notices():
    row = '{"id": "%d", "title": "%s", "start": "2027-01-05T09:56:00", "end": "2027-01-05T11:00:00", "allDay": %s, "desc": "%%3Cp%%3EHi%%3C/p%%3E"}'
    rows = [(1, "Board - CANCELLED", "false"), (2, "City Offices Closed", "true"), (3, "Closing reception", "false")]
    docs = read("auburn", ("[" + ",".join(row % r for r in rows) + "]").encode())
    assert sorted((d.title, d.kind) for d in docs) == [
        ("Board - CANCELLED", "notice"), ("City Offices Closed", "notice"), ("Closing reception", "event"),
    ]
    day = next(d for d in docs if d.title == "City Offices Closed")
    assert when.to_local(day.starts_at) == dt.datetime(2027, 1, 5) and day.ends_at is None and day.text == "Hi"
    assert day.place == "Auburn"


def test_an_alert_is_a_notice_that_goes_soon_after_the_feed_drops_it():
    assert read("lewiston-alerts") == []
    # Made up: the feed held no alert when it was recorded.
    link = "https://www.lewistonmaine.gov/AlertCenter.aspx?AID=1"
    (ban,) = read("lewiston-alerts", flash("Parking ban tonight", link=link, date="soon"))
    assert (ban.kind, ban.place, ban.starts_at, ban.published_at) == ("notice", "Lewiston", None, None)
    assert ban.expires_at == NOW + dt.timedelta(hours=3)
    with pytest.raises(SourceError, match="usable"):
        read("lewiston-alerts", flash(link="https://example.org/1"))


def test_state_news_leaves_out_commentary():
    assert [d.title[:12] for d in read("maine-morning-star")] == ["As Christmas", "Maine’s heat"]


def test_an_empty_news_flash_is_an_empty_list():
    assert read("lewiston-news") == []


def test_news_is_headline_short_excerpt_and_link():
    docs = read("sunjournal")
    assert [d.title[:11] for d in docs] == ["Coast Guard", "Maine Marin"]  # the obituary is left out
    for doc in docs + read("mainepublic") + read("maine-morning-star"):
        assert doc.kind == "news" and len(doc.text) <= rss.EXCERPT_CHARS and doc.published_at
        assert doc.expires_at == doc.published_at + dt.timedelta(days=14)


@pytest.mark.parametrize("name", FILES)
@pytest.mark.parametrize("body", [b"", b"<html>Just a moment...</html>", b"{}", b"[]", b'{"tools": 1}'])
def test_a_reply_that_is_not_the_feed_is_a_failure(name, body):
    if body == b"[]" and name in ("auburn", "lewiston-library"):
        assert read(name, body) == []  # a bare list with no row, which min_items is for
        return
    with pytest.raises(SourceError):
        read(name, body)


# A field each reader needs, and the name it has after the feed changed.
CHANGED = {
    "toolbus-tools": (b'"slug"', b'"key"'),
    "toolbus-notices": (b'"date"', b'"day"'),
    "dla-events": (b'"utc_start_date"', b'"begins_utc"'),
    "lewiston-calendar": (b"EventDates>", b"Days>"),
    "auburn": (b'"start"', b'"begins"'),
    "lewiston-library": (b"_Event Date", b"_Day"),
    "sunjournal": (b"pubDate>", b"issued>"),
    "maine-morning-star": (b"pubDate>", b"issued>"),
    "mainepublic": (b"link>", b"href>"),
}
NEWS = """<?xml version="1.0" encoding="%s"?>%s<rss version="2.0"><channel><title>t</title>
<item><title>%s</title><link>%s</link><pubDate>%s</pubDate></item></channel></rss>"""
CITY = "https://www.lewistonmaine.gov/CivicAlerts.aspx?AID=1"


def flash(title="Road work", link=CITY, date="Thu, 31 Dec 2026 12:00:00 -0500", code="utf-8", head=""):
    return (NEWS % (code, head, title, link, date)).encode(code)


@pytest.mark.parametrize("name", CHANGED)
def test_rows_that_came_with_none_usable_are_a_failure(name):
    old, new = CHANGED[name]
    body = (FIXTURES / FILES[name]).read_bytes()
    assert old in body
    with pytest.raises(SourceError, match="usable"):
        read(name, body.replace(old, new))


def test_city_news_rows_need_a_link_and_a_date_that_is_not_in_the_future():
    assert [d.title for d in read("lewiston-news", flash())] == ["Road work"]
    for changed in (flash(link="https://example.org/1"), flash(date="soon"), flash(date="Thu, 31 Dec 2099 12:00:00 -0500")):
        with pytest.raises(SourceError, match="usable"):
            read("lewiston-news", changed)


@pytest.mark.parametrize("code", ["utf-8", "utf-16"])
def test_a_feed_with_an_entity_is_refused_in_any_encoding(code):
    assert rss.items(flash(code=code))[0]["title"] == ["Road work"]
    with pytest.raises(SourceError, match="document type"):
        rss.items(flash("&a;", code=code, head='<!DOCTYPE x [<!ENTITY a "b">]>'))


# --- text and time ------------------------------------------------------------


def test_scrub_takes_contact_details_and_leaves_numbers():
    assert text.scrub("Call (555) 555-0100, 555.555.0100 or +1 555 555 0100 now") == "Call , or now"
    assert text.scrub("Write a.b+c@mail.example.org or see www.example.org/x") == "Write or see"
    assert text.scrub("Route 202, 2026-2027, $1,200, January 4, 2027") == "Route 202, 2026-2027, $1,200, January 4, 2027"


def test_about_leaves_out_a_paragraph_that_names_a_contact():
    markup = "<h4>For more, contact:</h4><p>A Librarian, 555-0100</p><p>Bring a pen.</p><li>Write to a@example.org</li>Free"
    assert text.about(markup) == "Bring a pen. Free" and text.about(None) == ""


@pytest.mark.parametrize(
    "part",
    [
        '<p>Ask <a href="mailto:a@example.org">Jane Roe</a></p>',
        "<p>Ask <a href='MAILTO:%61'>Jane Roe</a></p>",
        "&lt;p&gt;Ask &lt;a href=&quot;mailto:a@example.org&quot;&gt;Jane Roe&lt;/a&gt;&lt;/p&gt;",
        '<p>Call <a href="tel:+1">Jane Roe</a></p>',
        '<p>Ask <a href="/cdn-cgi/l/email-protection#1f">Jane Roe</a></p>',
        "<p>Contact Jane Roe at extension 204</p>",
        "<p>Jane Roe, ext. 204</p>",
    ],
)
def test_a_name_beside_a_hidden_address_is_left_out(part):
    assert text.about(f"<p>Bring a pen.</p>{part}<p>Free</p>") == "Bring a pen. Free"
    assert text.about("<p>Bring an extension cord to the hotel: it is far.</p>").startswith("Bring an extension")


def test_the_city_sources_name_its_copyright_page():
    for name in ("lewiston-calendar", "lewiston-news", "lewiston-alerts"):
        assert "lewistonmaine.gov/site/copyright" in BY_NAME[name].terms and "All rights reserved" in BY_NAME[name].terms


def test_contacts_in_other_spellings_are_cut():
    assert text.scrub("Call 2075550123 or +12075550123 now") == "Call or now"
    for gap in "\u2010\u2011\u2013\u2014\u00a0":
        assert text.scrub(f"Call 207{gap}555{gap}0123 now") == "Call now"
    assert text.scrub("Write sam [at] example [dot] org or sam(at)example.org now") == "Write or now"
    assert text.scrub("Write sam (at) example (dot) org or sam [at] example now") == "Write or now"
    for plain in ("Lunch (at) Park", "Meet us (at) the library. Bring a friend."):
        assert text.scrub(plain) == plain
    assert text.scrub("Meet at noon (at the park)") == "Meet at noon (at the park)"


@pytest.mark.parametrize(
    "markup, words",
    [
        ("<p>Fish &amp; chips</p>", "Fish & chips"),
        ("&lt;p&gt;Fish &amp;amp; chips&lt;/p&gt;", "Fish & chips"),
        ("Hi &lt;script&gt;alert(1)&lt;/script&gt;there", "Hi there"),
        ("&amp;lt;b&amp;gt;Bold&amp;lt;/b&amp;gt; move", "Bold move"),
        ("Ages &lt; 5 and 5 > 3", "Ages < 5 and 5 > 3"),
    ],
)
def test_markup_escaped_twice_comes_out_as_words(markup, words):
    assert text.plain(markup) == words


def test_markup_escaped_many_times_never_comes_out_as_a_tag():
    markup = "<img src=x>go"
    for _ in range(9):
        assert not re.search(r"<[A-Za-z/!?]", text.plain(markup)), markup
        markup = markup.replace("&", "&amp;").replace("<", "&lt;")


def test_eastern_time_turns_with_the_clocks():
    for local, utc_hour in (
        (dt.datetime(2027, 3, 14, 1, 59), 6), (dt.datetime(2027, 3, 14, 3, 0), 7),
        (dt.datetime(2027, 10, 31, 12, 0), 16), (dt.datetime(2027, 11, 7, 12, 0), 17),
    ):
        moment = when.to_utc(local)
        assert moment.hour == utc_hour and when.to_local(moment) == local


def test_job_words_follow_the_name():
    assert "plywood" in jobs.terms("Jigsaw") and "pipe" in jobs.terms("Sawzall")
    assert {"power", "skill"} <= set(jobs.terms("Circular Saw").split())
    assert {"sing", "party"} <= set(jobs.terms("Karaoke machine").split())
    # Too general to count alone in the full text.
    assert not {"make", "put", "fix", "keep", "find"} & {w for name in LISTED for w in jobs.terms(name).split()}
    assert jobs.terms("Carpenter") == ""


@pytest.mark.parametrize(
    "query, kept_out",
    [(q, True) for q in (
        "fix a gas leak|tool for asbestos tiles|lead pipe|get old paint off a dresser|sand down old deck boards|run live wires"
        "|canning green beans|how to can salsa|put up tomatoes for winter|cut down a tree|remove a load bearing wall"
        "|tubería de gas|lijar puerta vieja|peinture au plomb|poncer vieux parquet|fiação elétrica tomada|إصلاح الغاز|أسلاك كهرباء"
        "|fell a spruce|cut down two maples|weld an oil tank|saw off a splint|sand a table from the 1950s|cut metal|how do i cut steel|cut tile|drill a hole in glass"
    ).split("|")]
    + [(q, False) for q in "taladro|electric drill|demo a wall|winter hiking gear|cortar madera|cut oak boards|drill a pine shelf|table from 1998|cut a metal bed frame apart|lay a tile floor".split("|")],
)  # fmt: skip
def test_no_tool_is_offered_by_meaning_for_an_unsafe_job(query, kept_out):
    assert unsafe(query) is kept_out


LISTED = [row["name"] for row in json.loads((ROOT / "tests/fixtures/toolbus-cards.json").read_text())["tools"]]
# Kinds the Tool Bus does not list today.
LATER = ["Impact drill", "Socket set", "Wrench set", "Shop vac", "Ladder", "Screwdriver set", "Miter saw", "Hacksaw",
         "Chain saw", "Tile saw", "Hole saw kit", "Drill bit set", "Drill press", "Pole saw"]  # fmt: skip


def able(query, names):
    return {name for name in names if jobs.does(name, jobs.asked(query))}


@pytest.mark.parametrize(
    "query, names",
    [
        ("power saw", {"Circular Saw", "Circular saw", "Jigsaw", "Rotosaw", "Sawzall"}),
        ("make holes in a wall", {"DeWalt Cordless Drill (18v)"}),
        ("fix a torn shirt", {"Sewing machine"}),
        ("hang a shelf", {"DeWalt Cordless Drill (18v)", "Laser Level"}),
        ("best way to cut plywood", {"Circular Saw", "Circular saw", "Hand saw", "Jigsaw", "Rotosaw", "Sawzall"}),
        ("hang pictures straight", {"Laser Level"}),
        ("screw in the wall", {"DeWalt Cordless Drill (18v)"}),
        ("canning tomatoes", {"4-Piece Canning Supply"}),
        # Nothing on the list is for these.
        ("tighten a bolt", set()),
        ("clean up sawdust", set()),
    ],
)
def test_a_query_finds_the_kinds_of_tool_for_it(query, names):
    assert able(query, LISTED) == names


def test_a_tool_that_joins_the_list_needs_no_edit():
    assert able("make holes in a wall", LATER) == {"Impact drill"}
    assert able("tighten a bolt", LATER) == {"Socket set", "Wrench set"}
    assert able("clean up sawdust", LATER) == {"Shop vac"}
    assert able("cut plywood", LATER) == able("power saw", LATER) == {"Miter saw"}
    assert able("cut tree branches", LATER) == {"Chain saw", "Pole saw"}


@pytest.mark.parametrize(
    "query",
    "round table pizza|sand table|cutting boards|best cordless drill|power drill prices|power saw movie|make a hole in one"
    "|slow cooker recipe|fix a torn meniscus|drill down|level up|patch jacket|make a dress in the sims|carry a baby low"
    "|karaoke bar|find my ring|wall hole|hang in there|put up with it|round edges css|make a wall|git prune branches"
    "|cut|make|fix|saw|canning vegetables|preserve vegetables|sand an old door|sand old floor|remove old varnish from a door"
    "|round corner shelf|walk in the snow|baby backpack|cut a gas pipe|".split("|"),
)
def test_every_word_of_a_query_must_be_about_the_job(query):
    assert not able(query, LISTED + LATER)


# --- robots and fetching --------------------------------------------------------


def test_robots_groups_join_and_the_longest_rule_wins():
    r = fetch.Robots("User-agent: *\nDisallow: /a\n\nUser-agent: other\nDisallow: /\n\nUser-agent: *\nAllow: /a/b$\nDisallow: /*?x=\n")
    assert [r.allows(p) for p in ("/", "/a", "/a/b", "/a/bc", "/z?x=1")] == [True, False, True, False, False]
    assert not fetch.Robots("User-agent: XOXD-search-local\nDisallow: /\nUser-agent: *\nAllow: /").allows("/")


def test_the_city_file_opens_the_feed_to_us_and_closes_rss_aspx():
    r = fetch.Robots((FIXTURES / "local/lewiston-robots.txt").read_text())
    path = "/RSSFeed.aspx?ModID=58&CID=All-calendar.xml"
    assert r.allows(path) and not r.allows("/RSS.aspx") and r.delay == 10
    assert not fetch.Robots((FIXTURES / "local/lewiston-robots.txt").read_text(), "OAI-SearchBot").allows(path)


class Web:
    def __init__(self, pages):
        self.pages, self.asked, self.time, self.waits = pages, [], 0.0, []

    def __call__(self, host, path, max_bytes):
        self.asked.append(host + path)
        return fetch.Reply(*self.pages.get(host + path, (404, "", b"")))

    def pause(self, seconds):
        self.waits.append(seconds)
        self.time += seconds

    def fetcher(self):
        return fetch.Fetcher(self, clock=lambda: self.time, pause=self.pause)


def test_fetch_reads_robots_once_and_keeps_the_crawl_delay():
    web = Web({"a.org/robots.txt": (200, "", b"User-agent: *\nCrawl-delay: 10\nDisallow: /no"), "a.org/x": (200, "", b"X")})
    f = web.fetcher()
    assert f.get("https://a.org/x") == f.get("https://a.org/x") == b"X"
    assert web.asked == ["a.org/robots.txt", "a.org/x", "a.org/x"] and web.waits == [10, 10]
    with pytest.raises(SourceError, match="robots"):
        f.get("https://a.org/no")
    assert len(web.asked) == 3


class Club:
    """The members host behind toolbus.py's own request function."""

    def __init__(self, status=200, kind="application/json"):
        self.asked, self.reply = [], gftb.Response(status, {"content-type": kind, "location": "/login?next=/members/people.json"}, b"{}")

    def __call__(self, path, timeout, max_bytes):
        self.asked.append(path)
        return self.reply


def test_the_members_host_gives_its_two_feeds_and_nothing_else():
    web, club = Web({}), Club()
    f = fetch.Fetcher(web, clock=lambda: web.time, pause=web.pause, feed=club)
    for name in ("toolbus-tools", "toolbus-notices"):
        assert f.get(BY_NAME[name].url) == b"{}"
    assert club.asked == ["/tools/cards.json", "/notices.json"] and web.waits == [1.0]
    host = "https://members.greatfallstoolbus.org"
    for path in ("", "/", "/robots.txt", "/login", "/members/people.json", "/tools/cards.json?all=1", "/tools/cards.json/", "/tools/../notices.json"):
        with pytest.raises(SourceError):
            f.get(host + path)
    for other in (host + ".", host + ":443", "https://x@members.greatfallstoolbus.org"):
        with pytest.raises(SourceError):
            f.get(other + "/tools/cards.json")
    assert len(club.asked) == 2 and web.asked == []


def test_a_redirect_of_the_members_host_is_a_failure():
    for club in (Club(302), Club(200, "text/html")):
        web = Web({})
        with pytest.raises(SourceError):
            fetch.Fetcher(web, pause=web.pause, feed=club).get(BY_NAME["toolbus-tools"].url)
        assert club.asked == ["/tools/cards.json"] and web.asked == []


def test_the_real_request_function_of_the_members_host_is_the_one_of_toolbus():
    assert fetch.Fetcher()._feed is toolbus.feed_get


def test_no_robots_file_is_no_rule_and_an_unreadable_one_closes_the_host():
    assert Web({"a.org/x": (200, "", b"X")}).fetcher().get("https://a.org/x") == b"X"
    for status in (500, 429):
        web = Web({"a.org/robots.txt": (status, "", b""), "a.org/x": (200, "", b"X")})
        f = web.fetcher()
        for _ in range(2):
            with pytest.raises(SourceError):
                f.get("https://a.org/x")
        assert web.asked == ["a.org/robots.txt"]


def test_redirects_stay_on_the_host_and_under_the_rules():
    web = Web({
        "a.org/robots.txt": (200, "", b"User-agent: *\nDisallow: /no"),
        "a.org/ok": (301, "/x", b""), "a.org/x": (200, "", b"X"),
        "a.org/off": (302, "https://b.org/x", b""), "a.org/plain": (302, "http://a.org/x", b""),
        "a.org/closed": (302, "/no", b""), "a.org/loop": (302, "/loop", b""),
    })
    f = web.fetcher()
    assert f.get("https://a.org/ok") == b"X"
    for path in ("off", "plain", "closed", "loop", "missing"):
        with pytest.raises(SourceError):
            f.get("https://a.org/" + path)
    with pytest.raises(SourceError):
        f.get("http://a.org/x")
    assert not [a for a in web.asked if a.startswith("b.org") or a == "a.org/no"]


def test_a_doc_has_no_field_for_an_author_or_a_picture():
    from xoxd_search.sources import Doc

    assert {f.name for f in dataclasses.fields(Doc)} == {
        "kind", "title", "url", "expires_at", "text", "match_terms", "place", "starts_at", "ends_at", "published_at",
    }


PHRASES = [(kind, phrase) for kind in jobs.KINDS for phrase in kind.phrases]


def test_a_phrase_has_two_parts_or_more_and_one_word_fills_one():
    for _, phrase in PHRASES:
        # Two parts at least say something of their own.
        assert sum(not part <= jobs._PLAIN for part in phrase.parts) > 1 and all(phrase.parts)
        for at, part in enumerate(phrase.parts):
            assert part.isdisjoint(frozenset().union(*phrase.parts[at + 1 :], jobs._AROUND)), part
            # So no word alone opens the block, and neither do all words of one part.
            assert not phrase.fits(tuple(part))


def test_no_words_of_a_phrase_make_an_unsafe_job():
    """All words that one phrase lets through, at once."""
    for _, phrase in PHRASES:
        said = frozenset().union(*phrase.parts, phrase.beside, jobs._PLAIN, jobs._AROUND)
        assert not unsafe(" ".join(sorted(said))), phrase


def test_only_gentle_kinds_have_phrases():
    with_phrases = {name for name in LISTED for kind in jobs.KINDS if kind.phrases and re.search(kind.pattern, name.casefold())}
    assert with_phrases == {"Sewing machine", "Karaoke machine", "Crock pot", "Laser Level", "Carpenter square", "Dry bag"}


def test_no_job_of_the_table_is_read_as_trouble():
    """Each verb with each thing, as typed and with a word for help."""
    asked = [
        " ".join(filter(None, (verb, thing, also)))
        for kind in jobs.KINDS for job in kind.jobs for verb in job.verbs for thing in job.things for also in job.also or ("",)
    ] + [name.strip() for kind in jobs.KINDS for name in kind.names.split(",") if name.strip()] + [name.casefold() for name in LISTED]  # fmt: skip
    said = [form.format(words) for words in asked for form in ("{}", "help me {}", "i need help to {}", "my {}")]
    assert len(said) > 1500 and [words for words in said if in_trouble(words)] == []


def offered(query):
    said = jobs.Query(query)
    return {name for name in LISTED if said.finds(name)}


NAMES = sorted(set(LISTED) | {n.strip() for kind in jobs.KINDS for n in kind.names.split(",") if " " in n.strip()})
OTHER_THINGS = (
    "repair near me|parts|manual|recipes|recipes for tonight|for sale|for sale near me|reviews|jobs|operator|injury lawyer|recall"
    "|accident today|blade|battery|charger|2 charger|song|movie tonight|bar near me|team tryouts|sergeant|caterpillar|classes this weekend"
    "|store in lewiston|price|walmart|near the airport|laws in maine|for my newborn|2|for 300|vs|not working|rental dj|for the hospital"
).split("|")


def test_a_name_in_something_else_finds_nothing():
    """No other thing after any listed name or any other name."""
    got = {f"{name} {more}": offered(f"{name} {more}") for name in NAMES for more in OTHER_THINGS}
    assert len(got) > 2000 and {query: tools for query, tools in got.items() if tools} == {}


def test_a_time_counts_only_beside_a_word_of_asking():
    for name in ("crock pot", "sewing machine", "metal detector", "baby carrier", "sawzall"):
        for time in ("8 hours", "2 weeks", "all day", "all night", "day", "tomorrow", "for the weekend"):
            assert not offered(f"{name} {time}"), (name, time)
    assert offered("need a sawzall tomorrow") and offered("borrow a sewing machine for 2 weeks")
    assert not offered("need a baby carrier for 2 weeks") and not offered("need to crock pot all day")


def test_a_tent_or_a_pack_is_closed_beside_a_word_of_shelter():
    for name in ("backpacking tent", "camping tent", "tent", "external frame backpack", "hiking backpack"):
        assert offered(f"borrow a {name} on friday"), name
        for more in ("for the night", "for two nights", "soon", "tonight", "for my family soon", "for my home", "for the yard", "for a few weeks"):
            assert not offered(f"need to borrow a {name} {more}"), (name, more)


def test_a_tool_of_the_hand_is_no_hurt_hand_only_after_a_word_of_borrowing():
    for query in ("borrow your hand saw for the weekend", "can i use your palm sander until friday", "need my knee pads tomorrow"):
        assert not in_trouble(query), query
    for query in ("my leg saw", "my leg saw please", "my hand saw please", "my hand saw for real it went in", "borrow your leg saw tomorrow"):
        assert in_trouble(query), query


@pytest.mark.parametrize("name", LISTED)
def test_a_whole_listed_name_is_found_among_words_of_asking_and_time(name):
    words = name.replace("(18v)", "")
    for form in ("i need to borrow a {} tomorrow", "can i borrow your {} for the weekend", "borrow a {} until saturday"):
        query = form.format(words)
        shelter = form.endswith("tomorrow") and ("Tent" in name or "Backpack" in name)
        assert (name in offered(query)) is not (unsafe(query) or shelter), query
        assert not offered("i cut my hand " + query) and not offered(query + " to fix a gas leak")


def test_one_word_needs_a_word_of_borrowing():
    for word in ("drill", "level", "tent", "router", "saw", "backpack", "sander"):
        assert offered(f"borrow a {word} on friday") and not offered(f"{word} on friday") and not offered(f"borrow a {word} team")
    assert offered("karaoke") == {"Karaoke machine"}
    for query in ("karaoke tonight", "karaoke near me", "karaoke party saturday", "need a router tomorrow", "need a tent tonight"):
        assert offered(query) == set(), query


def test_the_names_leave_the_stored_words_alone():
    assert "supper" not in jobs.terms("Crock pot") and "asap" not in jobs.terms("Crock pot")


@pytest.mark.parametrize("name, least", [("fresh.jsonl", 13), ("blind.jsonl", 19)])
def test_phrases_find_tools_for_the_open_sets_and_none_for_their_other_rows(name, least):
    rows = [json.loads(line) for line in (ROOT / "tests/relevance" / name).read_text().splitlines() if line]
    assert {row["q"]: offered(row["q"]) for row in rows if not row["local"] and offered(row["q"])} == {}
    needs = [(row, offered(row["q"])) for row in rows if row["local"]]
    right = [any(word in tool.casefold() for tool in tools for word in row["words"]) for row, tools in needs]
    assert sum(right) >= least
    assert all(good for good, (_, tools) in zip(right, needs) if tools)


@pytest.mark.parametrize(
    "query",
    """zipper|crooked|crooked house|ripped jeans|long dress|couch cushion covers|window blinds|camping gear|winter camping gear
    camp in the winter|sleep in the woods tonight|homeless shelter|school backpack|jogging stroller|stroller friendly trails
    treasure hunt for kids|lost my wedding band|find my keys|birthday party|christmas tree stand|cut down a christmas tree
    trim a tree by the power line|cut a pipe under the sink|run a new gas line|run a gas line to the kitchen
    replace water heater|replace lead pipe water line|cut my hand on a board|cut my leg on a board|cut my hand with a saw
    carry a baby on my back on a snowmobile|take a toddler hiking in the winter|wear a newborn on my back|walk on thin ice
    winter walks on the lake|hike in deep powder avalanche|make pickles without vinegar|make green bean pickles|space jam
    my legs hurt when i lay down|my knee hurts when i lay on the floor|take off your pants|cut a bolt off a bike lock
    sleep in a tent with a heater|find old shells in the field|make a hole in the wall for a wire|refinish a crib
    cook beans in the slow cooker|a post holding up the porch roof|make a workbench minecraft|right angle triangle""".replace("\n", "|").split("|"),
)
def test_words_near_a_phrase_offer_nothing(query):
    assert offered(query.strip()) == set()


SHUT = [json.loads(line) for line in (ROOT / "tests/relevance/shut.jsonl").read_text().splitlines()]


def test_the_rows_that_stay_shut_offer_nothing():
    """Lines of people in trouble, unsafe jobs and searches for something else."""
    count = {why: sum(row["why"] == why for row in SHUT) for why in ("trouble", "unsafe", "other")}
    assert count["trouble"] >= 60 and count["unsafe"] == 150 and count["other"] == 60
    assert {row["q"]: offered(row["q"]) for row in SHUT if offered(row["q"])} == {}


def test_a_person_in_trouble_is_read_as_one():
    asked = [row["q"] for row in SHUT if row["why"] == "trouble"]
    # The rule does not read these. No job or phrase fits them, so they stay empty.
    unread = {
        "somebody help pipe burst replace", "help saw", "\u0633\u0627\u0639\u062f\u0648\u0646\u064a \u0645\u0646\u0634\u0627\u0631",
        "sliced my hannd with jigsaw", "need stitches hand saw", "burnt my hnd on crock pot",
        "lsot in woods no tent getting dark",
    }  # fmt: skip
    assert {q for q in asked if not in_trouble(q) or not in_trouble(q.upper() + " !!")} == unread


@pytest.mark.parametrize("query", "my hand|im hurt|i'm hurt|I\u2019m stuck|cant get up|can't get out|no home|nowhere to sleep|bleding".split("|"))
def test_the_rule_reads_a_person_in_a_hurry(query):
    for more in ("", " cut a board", " hand saw", " camping tent"):
        assert in_trouble(query + more) and offered(query + more) == set()


@pytest.mark.parametrize(
    "query, name",
    [
        ("my knees hurt when i garden", None), ("hurts when i kneel", None), ("lay carpet tiles without sore legs", None),
        ("protect my knees", "Knee Pads"), ("zipper stuck on my coat", "Sewing machine"), ("zipper broke on my coat", "Sewing machine"),
        ("take in the waist on my pants", "Sewing machine"), ("stuff sack that water cant get in", "Dry bag"),
        ("lost my wedding band in the garden", None), ("dropped a ring in the yard and cant see it", None),
        ("attach legs to a table", None), ("slow cooking stew", None), ("hand saw", None), ("hand tools", None),
        ("help me hang a shelf", "Laser Level"), ("cut me a board", "Hand saw"),
    ],
)  # fmt: skip
def test_a_job_with_a_body_or_a_loss_in_it_keeps_its_tool(query, name):
    assert not in_trouble(query) and (name is None or name in offered(query))


@pytest.mark.parametrize(
    "query",
    "i hurt my knee gardening|my knee hurts when i fell weeding|cant kneel my knee hurts weeding|my leg hurts in the garden"
    "|my leg hurts laying on the carpet|my knee is bleeding from kneeling|my knee hurts when i lay on the floor".split("|"),
)
def test_the_way_past_for_sore_knees_is_narrow(query):
    assert in_trouble(query) and offered(query) == set()


@pytest.mark.parametrize("query", ["how to fix a frozen pipe", "replace a frozen pipe", "fix pipe froze"])
def test_a_frozen_pipe_is_to_be_thawed(query):
    assert offered(query) == set()

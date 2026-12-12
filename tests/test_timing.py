# SPDX-License-Identifier: AGPL-3.0-or-later
"""The engine timing line (xoxd_search/timing.py). Linear TIN-9053."""

from __future__ import annotations

import logging
import pathlib
import re

import pytest

from xoxd_search import timing

SEARX = pathlib.Path(__file__).resolve().parent.parent / "third_party" / "searxng" / "searx"


def test_the_line_lists_answering_engines_slowest_first_and_the_failures():
    text = timing.line(
        2.4567,
        3.0,
        [("bing", 0.8, 0.7), ("google cse", 1.25, 1.2), ("mwmbl", 0.3, 0.2)],
        [("duckduckgo", "CAPTCHA", False), ("brave", "too many requests", True)],
    )
    assert text == (
        "engine timings: total=2.457s timeout=3.0s answered=3 failed=2 "
        "times=google cse:1.250,bing:0.800,mwmbl:0.300 "
        "unresponsive=brave:too many requests (suspended),duckduckgo:CAPTCHA"
    )


def test_a_search_that_asked_no_engine_logs_nothing():
    # A cache hit or an answerer: no timing and no failure.
    assert timing.line(0.1, None, [], []) is None
    assert timing.log_search(0.1, None, [], [], env={}) is None


def test_the_line_never_carries_the_query():
    text = timing.line(1.0, 3.0, [("bing", 0.5, 0.4)], [])
    assert "q=" not in text and "query" not in text


@pytest.mark.parametrize("raw,on", [("", True), ("true", True), ("1", True), ("false", False), ("0", False)])
def test_the_env_switch(raw, on):
    assert timing.enabled({timing.ENV: raw}) is on


def test_a_bad_switch_value_never_fails_a_search(caplog):
    with caplog.at_level(logging.WARNING, logger="xoxd_search.timing"):
        assert timing.log_search(1.0, 3.0, [("bing", 0.5, 0.4)], [], env={timing.ENV: "maybe"}) is None
    assert "not logged: ValueError" in caplog.text


def test_the_line_is_logged_at_info_past_a_warning_root():
    # SearXNG sets the root logger to WARNING when debug is off, and its
    # handler has no level of its own (logging.basicConfig).
    seen: list[str] = []

    class Sink(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())

    root = logging.getLogger()
    old = root.level
    sink = Sink()
    root.addHandler(sink)
    root.setLevel(logging.WARNING)
    try:
        text = timing.log_search(1.5, 3.0, [("bing", 0.5, 0.4)], [("wikidata", "timeout", False)], env={})
        assert text is not None
        assert seen == [text]
    finally:
        root.removeHandler(sink)
        root.setLevel(old)


def test_finish_logs_the_line_after_the_container_closes():
    # The timings are read from the closed container, after the after_close
    # work, so the line costs the visitor nothing before the store is handed off.
    src = (SEARX / "search" / "__init__.py").read_text()
    assert "from xoxd_search import timing as xoxd_timing\n" in src
    finish = src.split("    def finish(self) -> ResultContainer:", 1)[1].split("\n    def ", 1)[0]
    assert finish.index("self.result_container.close()") < finish.index("xoxd_timing.log_search(")
    assert finish.index("for fn in work:") < finish.index("xoxd_timing.log_search(")
    assert re.search(r"self\.result_container\.timings,\n\s+self\.result_container\.unresponsive_engines,", finish)

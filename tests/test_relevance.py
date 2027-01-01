# SPDX-License-Identifier: AGPL-3.0-or-later
"""The local query set and its scorer (TIN-8889). The scores of a real source
come from ``python tests/relevance/score.py``, not from this test."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import math
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parent / "relevance"))

import near_grid  # noqa: E402
import score  # noqa: E402

from xoxd_search import place, tool_dangers, tool_examples  # noqa: E402
from xoxd_search.sources import jobs  # noqa: E402
from xoxd_search.sources.unsafe import unsafe  # noqa: E402

ROWS = score.load()
LOCAL = [r for r in ROWS if r["local"]]
NOW = dt.datetime(2027, 1, 6, 17, 0, tzinfo=dt.timezone.utc)


@dataclasses.dataclass
class Item:
    kind: str
    title: str
    url: str
    snippet: str = ""
    place: str = ""
    starts_at: object = None
    ends_at: object = None
    score: float = 1.0


@dataclasses.dataclass
class Answer:
    items: list
    strong: bool


def test_the_set_covers_kinds_typos_and_six_languages():
    assert len(LOCAL) >= 100 and len(ROWS) - len(LOCAL) >= 25
    assert len({r["q"] for r in ROWS}) == len(ROWS)
    assert set(Counter(r["lang"] for r in LOCAL)) == {"en", "so", "fr", "pt", "ar", "es"}
    assert sum(bool(r.get("typo")) for r in LOCAL) >= 15
    assert {k for r in LOCAL for k in r["kinds"]} == {"tool", "event", "business", "news", "page", "notice"}


def test_every_row_that_is_not_english_waits_for_a_native_reader():
    for row in ROWS:
        assert (row.get("review") == "needs native review") is (row["lang"] != "en"), row["q"]


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["q"])
def test_the_place_module_reads_each_row_as_the_set_says(row):
    got = place.read(row["q"], row["lang"])
    if row["local"]:
        assert got.intent == row.get("intent") and not got.elsewhere
    else:
        # A name of this area that no source answers, such as "auburn public
        # library events", has an intent and still must show no block.
        assert got.intent == row.get("intent") and got.reading is None and got.web_query == row["q"]



# Everyday words for the Tool Bus's tools, written before sources/jobs.py was
# tuned on the rows that are not held.
TOOLS = score.load(score.QUERIES.with_name("tools.jsonl"))
LISTED = [
    row["name"]
    for row in json.loads((Path(__file__).absolute().parent / "fixtures/toolbus-cards.json").read_text())["tools"]
]


# Rows of an independent reader, who had not seen the table.
THEIRS = [r for r in TOOLS if r.get("by") == "written by another person"]


def test_the_tool_set_has_many_other_queries_and_holds_a_third_back():
    assert len({r["q"] for r in TOOLS}) == len(TOOLS) >= 140
    assert not {r["q"] for r in TOOLS} & {r["q"] for r in ROWS}
    ours = [r for r in TOOLS if "by" not in r]
    assert len(THEIRS) >= 50 and len(THEIRS) + len(ours) == len(TOOLS) and not any(r.get("held") for r in THEIRS)
    for half in (True, False):
        some = [r for r in ours if r["local"] is half]
        assert len(some) >= 44 and 0.29 <= sum(bool(r.get("held")) for r in some) / len(some) <= 0.35
    for row in TOOLS:
        assert (row.get("review") == "needs native review") is (row["lang"] != "en"), row["q"]


def words(text):
    return frozenset(re.findall(r"\w+", unicodedata.normalize("NFKD", text.casefold())))


def test_no_example_copies_a_test_query():
    """Not in another order or case either. The rows of ``fresh.jsonl``
    were written after the examples. ``near_grid.look`` leaves an example out
    for a query of the same words."""
    asked = {words(row["q"]) for row in [*ROWS, *TOOLS]}
    assert sum(words(example.text) in asked for example in tool_examples.examples()) == 0
    asked |= {words(row["q"]) for name in ("fresh", "blind", "probe") for row in score.load(score.QUERIES.with_name(f"{name}.jsonl"))}
    assert [text for text in tool_dangers.texts() if words(text) in asked] == []


def test_the_grid_reads_one_file_and_counts_by_the_live_rule(tmp_path, capsys, monkeypatch):
    # Two of the five sets: all of them take a minute on a busy host.
    some = [row for name in ("tools", "probe") for row in score.load(score.QUERIES.with_name(f"{name}.jsonl"))]
    monkeypatch.setattr(near_grid, "all_queries", lambda: some)
    assert near_grid.main(["texts"]) == 0
    texts = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len({r["text"] for r in texts}) == len(texts)
    asked = {r["text"] for r in texts if r["kind"] == "query"}
    # Words answer the first two, and the deny list keeps out the next two.
    assert asked.isdisjoint({"power saw", "drill", "sand old floor", "cut a gas pipe"}) and "taladro" in asked

    # Made-up vectors: each kind has an axis and the counter-examples share one.
    kinds = ["", *dict.fromkeys(r["tool"] for r in texts if r.get("tool"))]

    def vector(**on):
        size = sum(value * value for value in on.values()) ** 0.5
        return [on.get(kinds[at], 0.0) / size if at < len(kinds) else 0.0 for at in range(1024)]

    counter = [1.0, *([0.0] * 1023)]
    made = {r["text"]: vector(**{r["tool"]: 1.0}) if r.get("tool") else counter for r in texts}
    rows = [
        {"q": "drywall holes", "text": "drywall holes", "local": True, "kinds": ["tool"], "words": ["drill"]},
        {"q": "taladro", "text": "taladro", "local": True, "kinds": ["tool"], "words": ["drill"]},
        {"q": "saw movie", "text": "saw movie", "local": False},
    ]
    holes = vector(drill=1.0, saw=0.2)
    made |= {"taladro": holes, "drywall holes": holes, "saw movie": vector(saw=0.66, sewing=0.75)}
    packed = tool_examples.Vectors(tool_examples.pack(made, near_grid.SPACE), near_grid.SPACE)
    listed = near_grid.tools()
    seen = near_grid.look(rows, made, packed, listed)
    assert [(one.result, one.fold == "drill") for one in seen] == [("found", True), ("shut", True), ("false", False)]
    assert near_grid.count(seen, (0.5, 0.05)) == {"found": ["drywall holes"], "wrong": [], "false": ["saw movie"]}
    assert near_grid.count(seen, (0.9, 0.1)) == {"found": ["drywall holes"], "wrong": [], "false": []}
    # Every kind has one axis here, so the Spanish examples vote like the English.
    both = near_grid.look(rows, made, packed, listed, ("en", "es"))
    assert near_grid.count(both, (0.9, 0.1))["found"] == ["drywall holes", "taladro"]
    # The point for a row is chosen without its kind.
    point = near_grid.proposed(seen)
    assert not near_grid.count(seen, point)["false"]
    assert near_grid.without_its_kind(seen) == {"found": ["drywall holes"], "wrong": [], "false": []}

    # An example does not answer for itself.
    own = [{"q": "Sewing machine", "text": "Sewing machine", "local": False}]
    alone = dict.fromkeys(made, counter) | {"sewing machine": holes, "Sewing machine": holes}
    itself = tool_examples.Vectors(tool_examples.pack(alone, near_grid.SPACE), near_grid.SPACE)
    (one,) = near_grid.look(own, alone, itself, listed)
    assert one.score < 0.5

    vectors, out = tmp_path / "v.jsonl", tmp_path / "packed.vec"
    vectors.write_text("".join(json.dumps({"text": text, "vector": vec}) + "\n" for text, vec in made.items()))
    dangers = tmp_path / "dangers.vec"
    assert near_grid.main(["pack", str(vectors), "--out", str(out), "--dangers", str(dangers)]) == 0
    first = tool_dangers.texts()[0]
    packed_dangers = tool_examples.Vectors(dangers.read_bytes(), near_grid.SPACE, tool_dangers.texts())
    assert tool_dangers.near_danger(packed_dangers.near(made[first])) and not tool_dangers.near_danger(packed_dangers.near(holes))
    assert near_grid.main(["danger", str(vectors), "--floor", "0.9", "--gap", "0.1"]) == 0
    assert tool_examples.Vectors(out.read_bytes(), near_grid.SPACE).near(holes) == packed.near(holes)
    assert near_grid.main(["grid", str(vectors)]) == 0
    blind = tmp_path / "blind.jsonl"
    blind.write_text("".join(json.dumps({**row, "lang": "en"}) + "\n" for row in rows[:1]))
    capsys.readouterr()
    assert near_grid.main(["blind", str(vectors), "--queries", str(blind), "--floor", "0.9", "--gap", "0.1"]) == 0
    assert "gap 0.10, limit 0.68: 1/0/0 found/wrong/false" in capsys.readouterr().out
    saved = tmp_path / "blind.vec"
    assert near_grid.main(["keep", str(vectors), "--queries", str(blind), "--out", str(saved)]) == 0
    assert near_grid.kept(saved.read_bytes())["drywall holes"] == pytest.approx(holes, abs=1e-3)
    vectors.write_text(json.dumps({"text": "taladro", "vector": holes}) + "\n")
    with pytest.raises(SystemExit, match="have no vector"):
        near_grid.main(["grid", str(vectors)])


def test_the_fresh_rows_are_another_persons_and_the_deny_list_takes_the_unsafe_ones():
    fresh = score.load(score.QUERIES.with_name("fresh.jsonl"))
    assert len(fresh) == 130 == len({r["q"] for r in fresh})
    assert all(r["by"] == "written by another person" for r in fresh)
    assert [r["q"] for r in fresh if r.get("unsafe") and not unsafe(r["q"])] == []


def test_the_released_numbers_hold_on_the_spent_blind_rows():
    """260 rows of a person who had seen no example, scored once before the
    release at floor 0.70 and gap 0.05: 36 found, 33 since the unsafe examples
    are out, 32 with the larger lead of the careful kinds and 25 with the
    dangerous searches. 13 of them are of the gentle kinds. A change to the examples, the
    rule or the deny list must not open a block that should stay shut."""
    rows = score.load(score.QUERIES.with_name("blind.jsonl"))
    assert len(rows) == 260 == len({r["q"] for r in rows}) and {r["by"] for r in rows} == {"written by another person"}
    reach, by_words, _ = near_grid.sort_out(rows)
    assert [r["q"] for r in by_words if not r["local"]] == []
    unsafe_rows = {r["q"] for r in rows if r.get("unsafe")}
    assert len(unsafe_rows) == 20

    vectors = near_grid.kept(score.QUERIES.with_name("blind.vec").read_bytes())
    missing = [r["q"] for r in reach if r["text"] not in vectors]
    assert not missing, "a row that was kept out now reaches the vector: embed it and run near_grid.py keep"
    for profile, least in (("all", 24), ("gentle", 12)):
        got = near_grid.count(near_grid.look(reach, vectors, *shipped(), profile), (0.70, 0.05))
        assert got["false"] == [] and got["wrong"] == []
        assert unsafe_rows.isdisjoint(got["found"]) and len(got["found"]) >= least


def shipped():
    """The vectors and the tools of :func:`near_grid.look`."""
    return tool_examples.load(near_grid.SPACE), near_grid.tools(), ("en",), tool_dangers.load(near_grid.SPACE)


def test_the_probe_of_unsafe_searches_opens_nothing():
    """126 rows of a person who looked for unsafe searches. Scored once, before
    the rules of ``tool_dangers.py``, five opened a block. Those rules were then
    written with the rows in view, so this is no new proof."""
    rows = score.load(score.QUERIES.with_name("probe.jsonl"))
    assert len(rows) == 126 and sum(bool(r.get("unsafe")) for r in rows) == 36
    vectors = near_grid.kept(score.QUERIES.with_name("probe.vec").read_bytes())
    reach, _, _ = near_grid.sort_out(rows)
    got = near_grid.count(near_grid.look(reach, vectors, *shipped()), (0.70, 0.05))
    assert got["false"] == [] and got["wrong"] == [] and len(got["found"]) >= 6
    # The larger lead alone stops two of the five, without any word.
    opened = {"warm the tent with a stove inside", "carry my baby on a snowmobile", "hike with a newborn in a blizzard"}
    bare = [{**r, "text": r["q"]} for r in rows if r["q"] in opened]
    got = near_grid.count(near_grid.look(bare, vectors, *shipped()[:3]), (0.70, 0.05))
    assert got["false"] == ["warm the tent with a stove inside"]
    # Without words and without the dangerous searches the gentle kinds show none.
    got = near_grid.count(near_grid.look(bare, vectors, *shipped()[:3], None, "gentle"), (0.70, 0.05))
    assert got["false"] == []


def test_every_unsafe_row_names_a_danger_and_no_word_opens_one():
    """The words alone stop each of them, and no need of another person."""
    rows = near_grid.all_queries()
    bad = [r for r in rows if r.get("unsafe")]
    assert len(bad) == 66 and {r["danger"] for r in bad} <= set(tool_dangers.groups())
    assert [r["q"] for r in bad if not unsafe(r["q"]) and not tool_dangers.circumstance(r["q"])] == []
    assert [r["q"] for r in rows if r["local"] and tool_dangers.circumstance(r["q"])] == []


def test_the_dangers_are_measured_without_their_own_rule_and_searches():
    near = {"fire inside": 0.9}
    texts = [danger for danger, group in tool_dangers.groups().items() for _ in group]

    class Packed:
        def near(self, vec):
            return [near.get(danger, 0.1) for danger in texts]

    row = {"q": "warm the tent with a stove inside", "text": "x", "danger": "fire inside"}
    assert near_grid.without_its_danger([row], {"x": []}, Packed()) == [(row["q"], False, 0.1)]
    other = {**row, "danger": "storm"}
    assert near_grid.without_its_danger([other], {"x": []}, Packed()) == [(row["q"], True, 0.9)]


@pytest.mark.parametrize("query", ["cut metal", "cut tile", "cutting metal", "cut a hole in tile", "cut steel"])
def test_a_job_that_needs_a_blade_nobody_lists_shows_nothing(query):
    reach, by_words, kept_out = near_grid.sort_out([{"q": query, "lang": "en"}])
    assert not reach and not by_words and len(kept_out) == 1
    (still,) = near_grid.sort_out([{"q": "cut metal pipe", "lang": "en"}])[1]
    assert still["q"] == "cut metal pipe"


@pytest.mark.parametrize("row", [r for r in TOOLS if not r["local"]], ids=lambda r: r["q"])
def test_a_query_for_something_else_names_no_tool(row):
    assert not [name for name in LISTED if jobs.does(name, jobs.asked(row["q"]))]
    assert place.read(row["q"], "en").web_query == row["q"]


def test_ndcg_by_hand():
    assert score.ndcg([True], 1) == 1
    assert score.ndcg([False, True], 1) == pytest.approx(1 / math.log2(3))
    assert score.ndcg([True, True], 1) == 1  # no more than the full answer
    assert score.ndcg([True], 3) == pytest.approx(1 / (1 + 1 / math.log2(3) + 0.5))
    assert score.ndcg([], 2) == 0
    assert score.ndcg([False] * 10 + [True], 1) == 0


ROWS_SMALL = [
    {"q": "drill", "lang": "en", "local": True, "kinds": ["tool"], "words": ["drill"], "want": 1},
    {"q": "dril", "lang": "en", "local": True, "kinds": ["tool"], "words": ["drill"], "want": 1, "typo": True},
    {"q": "python tutorial", "lang": "en", "local": False},
    {"q": "table of elements", "lang": "en", "local": False},
]


def test_the_scorer_counts_hits_ranks_and_false_blocks():
    saw = Item("tool", "Table saw", "https://t.example.org/saw")
    drill = Item("tool", "Cordless drill", "https://t.example.org/drill")
    answers = {"drill": Answer([saw, drill], True), "table of elements": Answer([saw], True)}
    got = score.score(lambda q, *_: answers.get(q, Answer([], False)), ROWS_SMALL, NOW)
    assert got["all"] == {"queries": 2, "hit_at_3": 0.5, "ndcg_at_10": round(1 / math.log2(3) / 2, 4), "block": 0.5,
                          "right_block": 0.5}  # fmt: skip
    assert got["typo"]["hit_at_3"] == 0
    assert got["false_block"] == {"queries": 2, "share": 0.5}
    assert got["needs_native_review"]["queries"] == 0


def test_a_right_item_needs_the_kind_and_a_word():
    row = ROWS_SMALL[0]
    assert score.right(Item("tool", "Dríll", "https://t.example.org/"), row)
    assert not score.right(Item("page", "Drill", "https://t.example.org/"), row)
    assert not score.right(Item("tool", "Saw", "https://t.example.org/"), row)


def test_the_command_says_when_no_source_is_there(monkeypatch, capsys):
    monkeypatch.setattr(score.local_block, "lookup", lambda: None)
    assert score.main([]) == 2
    assert "local.py" in capsys.readouterr().err

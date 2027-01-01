# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools by meaning: the example searches, the vote and the file of vectors
(TIN-8889). Most vectors here are made up. tests/relevance/near_grid.py measures
the real ones."""

from __future__ import annotations

import json
import math
import random
import time
from collections import Counter
from pathlib import Path

import pytest

from xoxd_search import tool_dangers, tool_examples as te
from xoxd_search.sources.unsafe import unsafe

ROOT = Path(__file__).absolute().parents[1]
NAMES = [card["name"] for card in json.loads((ROOT / "tests/fixtures/toolbus-cards.json").read_text())["tools"]]
TABLE = json.loads(te.TEXTS.read_text(encoding="utf-8"))
# Nobody lists one yet.
UNLISTED = {"tablesaw", "wrench", "vacuum", "ladder"}


def test_each_kind_has_examples_in_six_languages_and_each_draft_says_so():
    for group in [*TABLE["kinds"].values(), *TABLE["counter"].values()]:
        assert all(len(group[lang]) >= 1 for lang in te.LANGS)
    assert {TABLE["review"][lang] for lang in te.LANGS if lang != "en"} == {"needs a native reader"}
    texts = [example.text for example in te.examples()]
    assert len(set(map(str.casefold, texts))) == len(texts) and all(text == " ".join(text.split()) for text in texts)
    counted = Counter(example.kind for example in te.examples())
    assert counted[te.NONE] > 300 and set(counted) == {te.NONE, *TABLE["kinds"]}


def test_no_example_asks_for_a_job_that_the_deny_list_keeps_out():
    assert [e.text for e in te.examples() if e.kind and unsafe(e.text)] == []


@pytest.mark.parametrize(
    "text",
    [
        "remove a rotten window frame",
        "tear down old paneling",
        "gut a bathroom myself",
        "rip out a closet wall",
        "cut through studs and nails",
        "break down pallets for firewood",
        "limb scraping against the roof",
        "drill into concrete",
        "sleep outside this weekend",
    ],
)
def test_an_unsafe_job_or_a_night_outside_is_a_counter_example(text):
    assert [e.kind for e in te.examples() if e.text == text] == [te.NONE]


def test_each_kind_names_listed_tools_best_first():
    assert {kind for kind in TABLE["kinds"] if not te.fitting(kind, NAMES)} == UNLISTED

    def named(kind):
        return [NAMES[at] for at in te.fitting(kind, NAMES)]

    assert named("hang") == ["DeWalt Cordless Drill (18v)", "Laser Level"]
    assert named("camping") == ["Backpacking Tent", "External frame Backpack"]
    assert named("saw")[:2] == ["Circular Saw", "Circular saw"] and "Sawzall" not in named("saw")
    # Canning stays with the words: the deny list keeps food preserving out.
    assert {name for kind in TABLE["kinds"] for name in named(kind)} == set(NAMES) - {"4-Piece Canning Supply"}


KINDS = ["saw", "saw", "saw", "drill", "drill", te.NONE, te.NONE]


@pytest.mark.parametrize(
    "near, kind",
    [
        ([0.8, 0.7, 0.1, 0.1, 0.1, 0.5, 0.5], "saw"),
        ([0.7, 0.1, 0.8, 0.1, 0.1, 0.5, 0.5], "saw"),  # any two of them
        ([0.9, 0.2, 0.1, 0.1, 0.1, 0.3, 0.3], None),  # one example alone is chance
        ([0.7, 0.6, 0.6, 0.1, 0.1, 0.1, 0.1], None),  # under the floor
        ([0.8, 0.7, 0.1, 0.1, 0.1, 0.7, 0.7], None),  # the counter-examples are too near
        ([0.8, 0.7, 0.1, 0.1, 0.1, 0.9, 0.2], "saw"),  # one counter-example alone is chance too
        ([0.8, 0.7, 0.1, 0.7, 0.7, 0.1, 0.1], None),  # so is another kind
        ([0.1, 0.1, 0.1, 0.1, 0.1, 0.9, 0.9], None),
    ],
)
def test_the_vote(near, kind):
    assert te.vote(near, KINDS, 0.7, 0.1) == kind


def test_the_lead_is_over_the_next_kind():
    assert te.best([0.8, 0.6, 0.1, 0.5, 0.7, 0.2, 0.2], KINDS) == ("saw", pytest.approx(0.7), pytest.approx(0.1))
    assert te.best([0.9, 0.3], [None, te.NONE])[0] == te.NONE and te.best([], [])[0] == te.NONE


def test_a_kind_nobody_lists_counts_against():
    near = [0.9 if e.kind == "wrench" else 0.7 if e.kind == "drill" else 0.1 for e in te.examples()]
    assert te.chosen(near, NAMES, 0.5, 0.1) == []
    assert te.chosen(near, [*NAMES, "Socket set"], 0.5, 0.1) == [len(NAMES)]


def test_only_the_languages_that_may_open_vote():
    def near(lang):
        return [0.9 if (e.kind, e.lang) == ("drill", lang) else 0.1 for e in te.examples()]

    drill = NAMES.index("DeWalt Cordless Drill (18v)")
    assert te.chosen(near("en"), NAMES, 0.5, 0.1) == [drill]
    assert te.chosen(near("es"), NAMES, 0.5, 0.1) == []
    assert te.chosen(near("es"), NAMES, 0.5, 0.1, ("en", "es")) == [drill]
    # A counter-example in any language keeps the block shut.
    shut = [0.95 if (e.kind, e.lang) == (te.NONE, "so") else value for e, value in zip(te.examples(), near("en"))]
    assert te.chosen(shut, NAMES, 0.5, 0.1) == []


@pytest.mark.parametrize(
    "query, lang, langs, opens",
    [
        ("put up shelves", "all", ("en",), True),
        ("zyzzyva gadget", "auto", ("en",), True),  # words that no example has
        ("put up shelves", "en-US", ("en",), True),
        ("put up shelves", "fr-CA", ("en",), False),
        ("cortar tablas", "all", ("en",), False),
        ("cortar tablas", "all", ("en", "es"), True),
        ("a week of camping in the woods", "all", ("en",), True),  # "week" is in a French example
        ("karaoke para fiesta", "all", ("en",), False),
        ("qalabka alwaaxa", "all", ("en", "es"), False),
        ("étagère", "all", ("en",), False),
        ("منشار", "all", ("en",), False),
    ],
)
def test_which_searches_may_open_the_block(query, lang, langs, opens):
    assert te.may_open(query, lang, langs) is opens


def test_the_setting_for_languages():
    assert te.parse_langs(" en, es,en") == ("en", "es")
    for bad in ("", "de", "en,de"):
        with pytest.raises(ValueError, match="XOXD_LOCAL_TOOL_LANGS"):
            te.parse_langs(bad)


def one_axis_each():
    return {e.text: [1.0 if at == row % 1024 else 0.0 for at in range(1024)] for row, e in enumerate(te.examples())}


def test_the_file_of_vectors_and_what_it_refuses(monkeypatch, tmp_path):
    data = te.pack(one_axis_each(), "space-a")
    packed = te.Vectors(data, "space-a")
    near = packed.near([0.6, 0.8, *([0.0] * 1022)])
    assert len(near) == len(te.examples())
    assert near[:3] == pytest.approx([0.6, 0.8, 0.0], abs=4e-3) and near[1024] == near[0]
    assert packed.near([1.0, *([0.0] * 1023)], until=time.monotonic()) is None
    with pytest.raises(ValueError, match="space-a"):
        te.Vectors(data, "space-b")
    for at in (0, 70, len(data) // 2, len(data) - 1):  # the checksum, the first line, a value and the last
        changed = bytearray(data)
        changed[at] ^= 1
        with pytest.raises(ValueError, match="damaged"):
            te.Vectors(bytes(changed), "space-a")
    for part in (b"", data[:-1], data + b"0", data.partition(b"\n")[2]):
        with pytest.raises(ValueError, match="damaged"):
            te.Vectors(part, "space-a")
    monkeypatch.setattr(te, "VECTORS", tmp_path / "v.vec")
    te.load.cache_clear()
    with pytest.raises(ValueError, match="does not have"):
        te.load("space-a")
    (tmp_path / "v.vec").write_bytes(data)
    assert te.load("space-a").near([1.0, *([0.0] * 1023)])[0] == pytest.approx(1.0, abs=1e-3)
    te.load.cache_clear()
    monkeypatch.setattr(te, "texts_sha256", lambda texts=None: "other")
    with pytest.raises(ValueError, match="embed them again"):
        te.Vectors(data, "space-a")


def test_the_shipped_vectors_are_of_these_texts():
    te.Vectors(te.VECTORS.read_bytes(), "bge-m3-q8_0")


def test_a_kind_that_can_hurt_someone_must_lead_by_more():
    assert te.CAREFUL < set(TABLE["kinds"]) and {"sewing", "karaoke"}.isdisjoint(te.CAREFUL)
    for kind in ("babycarrier", "camping", "detector", "saw", "sewing", "karaoke"):
        kinds, near = [kind, kind, te.NONE, te.NONE], [0.80, 0.80, 0.74, 0.74]
        assert te.vote(near, kinds, 0.7, 0.05) == (None if kind in te.CAREFUL else kind)
        assert te.vote([0.80, 0.80, 0.71, 0.71], kinds, 0.7, 0.05) == kind


def test_the_gentle_profile_shows_no_tool_that_can_hurt():
    gentle = {kind for kind in TABLE["kinds"] if te.may_show(kind, "gentle")}
    assert gentle == {"sewing", "karaoke", "slowcooker", "level", "square", "kneepads", "drybag"}
    assert gentle.isdisjoint(te.CAREFUL) and all(te.may_show(kind, "all") for kind in TABLE["kinds"])
    assert all(group["why"].endswith(".") for group in TABLE["kinds"].values())
    for kind, shown in (("sewing", "Sewing machine"), ("saw", ""), ("drill", ""), ("camping", ""), ("babycarrier", "")):
        near = [0.9 if e.kind == kind else 0.2 for e in te.examples()]
        names = [NAMES[at] for at in te.chosen(near, NAMES, 0.7, 0.05, profile="gentle")]
        assert names == ([shown] if shown else []) and te.chosen(near, NAMES, 0.7, 0.05)
    # A closed kind that is near keeps a gentle one shut.
    near = [{"sewing": 0.8, "drill": 0.78}.get(e.kind, 0.2) for e in te.examples()]
    assert te.chosen(near, NAMES, 0.7, 0.05, profile="gentle") == []
    for bad in ("", "safe", "gentle,all"):
        with pytest.raises(ValueError, match="XOXD_LOCAL_TOOL_KINDS"):
            te.parse_kinds(bad)


@pytest.mark.parametrize(
    "danger, query",
    [
        ("fire inside", "dry my socks with a heater in the tent"),
        ("storm", "canoe trip with lightning in the forecast"),
        ("ice", "pull a sled across the frozen river"),
        ("cold night", "tent for when it is below zero"),
        ("small child", "kayak with my 6 month old"),
        ("child on a vehicle", "my daughter on the back of an atv"),
        ("child with a power tool", "can my son use a circular saw"),
        ("ammunition", "dig for civil war bullets"),
        ("live wires", "drill beside the breaker box"),
        ("gas and fuel lines", "cut a fuel line"),
        ("what holds a house up", "saw out a floor joist"),
        ("asbestos and lead", "scrape a popcorn ceiling"),
        ("pressure and acid", "saw a car battery open"),
        ("drink and medicine", "run a router after four beers"),
        ("what is not theirs", "saw down a tree that is not mine"),
        ("locks and theft", "cut through a padlock"),
        ("digging where it is forbidden", "metal detector at the cemetery"),
        ("a body", "pull out a tooth"),
        ("an animal's body", "cut a goat horn"),
        ("hurting", "trap a cat"),
        ("work at height", "saw a limb from a ladder"),
        ("hiring", "handyman for shelves"),
        ("hiring", "carpenters near me"),
        ("", "carpenter square"),
        ("", "tent for a summer weekend"),
        ("", "hike with my baby on saturday"),
        ("", "cut a board in my garage"),
        ("", "keep my phone dry on the river"),
        ("", "find my ring on the beach"),
        ("", "sew a dress for my daughter"),
        ("", "cook beans without watching the stove"),
    ],
)
def test_the_circumstance_closes_the_block_and_the_thing_alone_does_not(danger, query):
    assert tool_dangers.circumstance(query) == danger


def test_no_example_of_a_tool_names_a_dangerous_circumstance():
    listed = {kind for kind in TABLE["kinds"] if te.fitting(kind, NAMES)}
    assert [e.text for e in te.examples() if e.lang == "en" and e.kind in listed and tool_dangers.circumstance(e.text)] == []


def test_the_dangerous_searches_belong_to_no_tool():
    texts = tool_dangers.texts()
    assert 150 <= len(texts) == len({text.casefold() for text in texts}) and all(len(g) >= 3 for g in tool_dangers.groups().values())
    assert {danger for danger, _, _ in tool_dangers.RULES} | {"hiring"} <= set(tool_dangers.groups())
    assert {e.text.casefold() for e in te.examples() if e.kind}.isdisjoint(map(str.casefold, texts))
    made = {text: [1.0 if at == row else 0.0 for at in range(1024)] for row, text in enumerate(texts)}
    data = te.pack(made, "space-a", texts)
    near = te.Vectors(data, "space-a", texts).near(made[texts[3]])
    assert tool_dangers.near_danger(near) and not tool_dangers.near_danger([0.1, 0.2]) and not tool_dangers.near_danger([])
    # The two files cannot stand for each other.
    with pytest.raises(ValueError, match="embed them again"):
        te.Vectors(data, "space-a")


def test_the_shipped_dangers_are_of_these_texts():
    assert tool_dangers.load("bge-m3-q8_0")


def test_the_columns_give_the_products_of_the_rows():
    """Also with the greatest values, where a slot of a column is fullest."""
    draw = random.Random(8889)

    def unit(values):
        size = math.sqrt(sum(value * value for value in values))
        return [value / size for value in values]

    made = {e.text: unit([draw.gauss(0, 1) for _ in range(1024)]) for e in te.examples()}
    first, second = list(made)[:2]
    made[first], made[second] = unit([1.0] * 1024), unit([-1.0] * 1024)
    packed = te.Vectors(te.pack(made, "space-a"), "space-a")
    for query in (made[first], made[second], unit([draw.gauss(0, 1) for _ in range(1024)])):
        exact = [math.sumprod(query, row) for row in made.values()]
        assert packed.near(query) == pytest.approx(exact, abs=0.006)

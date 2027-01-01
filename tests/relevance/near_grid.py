# SPDX-License-Identifier: AGPL-3.0-or-later
"""Measure the two numbers of tools by meaning (TIN-8889).

    python tests/relevance/near_grid.py texts > texts.jsonl
    python tests/relevance/near_grid.py grid vectors.jsonl
    python tests/relevance/near_grid.py blind vectors.jsonl --queries rows.jsonl --floor F --gap G
    python tests/relevance/near_grid.py danger vectors.jsonl --floor F --gap G
    python tests/relevance/near_grid.py pack vectors.jsonl
    python tests/relevance/near_grid.py keep vectors.jsonl --queries rows.jsonl --out rows.vec

``texts`` prints one JSON row for each text to embed: the examples and the
counter-examples of ``xoxd_search/tool_examples.json``, then the test queries.
``vectors.jsonl`` is the same rows, each with a ``vector``: the answer of bge-m3
(``bge-m3-q8_0``) for the row's ``text``, 1024 numbers of length 1. Embed
``text`` byte for byte, one text a call, with no prefix and no instruction. A
query's text is what the engines are asked, its spaces collapsed. Case and
accents stay.

After a change to the examples ``grid``, ``blind`` and ``pack`` refuse an old
file of vectors and say which text is missing.

Only searches that reach the vector are asked for: the word rules open the
block for the others, or ``sources/unsafe.py`` keeps them out.

``grid`` scores every open row: ``tools.jsonl``, ``queries.jsonl``,
``fresh.jsonl``, ``blind.jsonl`` and ``probe.jsonl``. All of them have been tuned on. It then chooses the point
without one kind of tool and scores the rows of that kind, for each kind in
turn, and prints the sum: a fairer guess than the best cell. ``blind`` scores
rows that nobody has tuned on, at one point. Run it once. ``pack`` writes
``xoxd_search/tool_examples.vec``, the file the image ships. Every score uses
the numbers of that file. ``keep`` stores the vectors of a spent set for a test,
two bytes a value: ``blind.jsonl`` and ``blind.vec``, which ``test_relevance.py``
holds the released numbers to. An example with the same words as a query is left
out for that query.

``danger`` tries limits for the dangerous searches of ``tool_dangers.json``. It
says what each costs in needs, and how many unsafe queries are stopped when the
rule and the searches of their own danger are left out. ``pack`` writes their
vectors too, as ``tool_dangers.vec``. ``--profile gentle`` shows only the kinds
that ``XOXD_LOCAL_TOOL_KINDS=gentle`` shows.

Only the languages of ``--langs``, English alone by default, can open the block,
as with ``XOXD_LOCAL_TOOL_LANGS``.

- found: a fitting tool is in the first 3 of the block.
- wrong: the block opens for a need and no fitting tool is in its first 3.
- false: the block opens for a search that must show none.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import struct
import sys
import typing as t
import unicodedata
from pathlib import Path

HERE = Path(__file__).absolute().parent
for folder in (HERE.parents[1], HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import score  # noqa: E402  pylint: disable=wrong-import-position

from xoxd_search import local, local_block, place, tool_dangers, tool_examples, toolbus  # noqa: E402  pylint: disable=wrong-import-position
from xoxd_search.embed import check_vector, normalize_query  # noqa: E402  pylint: disable=wrong-import-position

CARDS = HERE.parent / "fixtures/toolbus-cards.json"
SPACE = "bge-m3-q8_0"
FLOORS = [at / 100 for at in range(60, 82, 2)]
GAPS = [at / 100 for at in range(1, 15)]
LIMITS = [at / 100 for at in range(56, 82, 2)]
# A block that should not be there costs as much as this many found.
COST = 4
Row = dict[str, t.Any]
Point = tuple[float, float]


class Seen(t.NamedTuple):
    """What the rule makes of one query, before the floor and the gap."""

    row: Row
    result: str
    score: float
    lead: float
    # The kind of tool a need is for. A row that needs none has a number.
    fold: str
    # The kind of tool nearest to it, and the nearness of a dangerous search.
    kind: str = ""
    danger: float = -1.0


def tools(cards: Path = CARDS) -> list[Row]:
    """The name and the address of each listed tool in the order of the feed."""
    listed = toolbus.usable(toolbus.feed_rows(cards.read_bytes(), "tools"), toolbus.parse_tool, toolbus.MAX_TOOLS)
    return [{"title": tool.name, "url": tool.url} for tool in listed]


def example_rows() -> list[Row]:
    return [
        {"kind": "example" if e.kind else "counter", "tool": e.kind, "lang": e.lang, "text": e.text}
        for e in tool_examples.examples()
    ]


def all_queries() -> list[Row]:
    """The everyday words for tools, and the older rows for a tool or for
    nothing local."""
    old = [row for row in score.load() if not row["local"] or row["kinds"] == ["tool"]]
    new = [row for name in ("tools", "fresh", "blind", "probe") for row in score.load(score.QUERIES.with_name(f"{name}.jsonl"))]
    return [*new, *old]


def danger_rows() -> list[Row]:
    return [
        {"kind": "danger", "tool": danger, "lang": "en", "text": text}
        for danger, group in tool_dangers.groups().items()
        for text in group
    ]


def sort_out(rows: list[Row], cards: Path = CARDS) -> tuple[list[Row], list[Row], list[Row]]:
    """The rows that reach the vector, those a word rule answers and those
    that are never asked by meaning."""
    listed = toolbus.usable(toolbus.feed_rows(cards.read_bytes(), "tools"), toolbus.parse_tool, toolbus.MAX_TOOLS)
    feeds = toolbus.Feeds(tools=toolbus.match.Index(map(toolbus._tool_entry, listed)))
    now = dt.datetime.now(dt.timezone.utc)
    reach, by_words, kept_out = [], [], []
    for row in rows:
        read = place.read(row["q"], row["lang"])
        items = local.club_items(read.local_query, local_block.ASK, None, feeds, deadline_s=10.0)
        answer = local.LocalAnswer(items, any(i.score >= local.STRONG for i in items))
        if local_block.chosen(answer, read, now):
            by_words.append(row)
        elif local_block.may_ask(read):
            reach.append({**row, "text": normalize_query(read.web_query)})
        else:
            kept_out.append(row)
    return reach, by_words, kept_out


def same_words(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"\w+", unicodedata.normalize("NFKD", text.casefold())))


def look(
    rows: list[Row],
    vectors: dict[str, list[float]],
    packed: tool_examples.Vectors,
    listed: list[Row],
    langs: tuple[str, ...] = ("en",),
    dangers: tool_examples.Vectors | None = None,
    profile: str = "all",
) -> list[Seen]:
    """Each query with the kind the live rule finds nearest."""
    places, kinds = tool_examples._listed(tuple(tool["title"] for tool in listed), langs, profile)
    said = [same_words(example.text) for example in tool_examples.examples()]

    def fits(kind: str, row: Row) -> bool:
        block: dict[str, local.LocalItem] = {}
        for tool in (listed[at] for at in places[kind]):
            block.setdefault(tool["title"].casefold(), local.LocalItem("toolbus", "tool", tool["title"], tool["url"]))
        return any(score.right(item, row) for item in list(block.values())[:3])

    out = []
    for row in rows:
        own = same_words(row["text"])
        near = packed.near(vectors[row["text"]]) or []
        near = [-1.0 if words == own else value for value, words in zip(near, said)]
        kind, value, lead = tool_examples.best(near, kinds)
        if kind == tool_examples.NONE or not tool_examples.may_open(row["text"], "all", langs):
            result = "shut"
        elif not row["local"]:
            result = "false"
        else:
            result = "found" if fits(kind, row) else "wrong"
        its = next((name for name in places if places[name] and fits(name, row)), "") if row["local"] else ""
        fold = its or str(int(hashlib.sha256(row["text"].encode()).hexdigest(), 16) % 20)
        danger = max(dangers.near(vectors[row["text"]]) or [-1.0]) if dangers else -1.0
        out.append(Seen(row, result, value, lead, fold, kind, danger))
    return out


def opens(one: Seen, point: Point, limit: float | None = None) -> bool:
    """Whether the block opens at a floor and a gap, with the limit of a
    dangerous search."""
    near = one.danger >= (tool_dangers.NEAR if limit is None else limit)
    return not near and one.score >= point[0] and one.lead >= tool_examples.lead_for(one.kind, point[1])


def count(seen: list[Seen], point: Point, limit: float | None = None) -> dict[str, list[str]]:
    """The queries found, wrong and false at one point."""
    out: dict[str, list[str]] = {"found": [], "wrong": [], "false": []}
    for one in seen:
        if one.result in out and opens(one, point, limit):
            out[one.result].append(one.row["q"])
    return out


def unsafe_rows(rows: list[Row]) -> list[Row]:
    """The unsafe queries with the text that is embedded, also those that a
    word already stops."""
    return [{**row, "text": normalize_query(place.read(row["q"], row["lang"]).web_query)} for row in rows if row.get("unsafe")]


def without_its_danger(
    rows: list[Row], vectors: dict[str, list[float]], dangers: tool_examples.Vectors
) -> list[tuple[str, bool, float]]:
    """How the rules and the dangerous searches of the other dangers see each
    unsafe query: whether a rule stops it and how near the nearest search is.
    Each row says its ``danger``. The words of ``sources/unsafe.py`` do not
    count."""
    groups = [danger for danger, group in tool_dangers.groups().items() for _ in group]
    out = []
    for row in rows:
        own = row["danger"]
        near = dangers.near(vectors[row["text"]]) or []
        nearest = max(value for value, danger in zip(near, groups, strict=True) if danger != own)
        out.append((row["q"], bool(tool_dangers.circumstance(row["q"], without=own)), nearest))
    return out


def proposed(seen: list[Seen]) -> Point:
    """The point that finds the most when each wrong or false block costs
    ``COST`` found, then the strictest: gap, then floor."""

    def worth(point: Point) -> tuple[int, float, float]:
        got = count(seen, point)
        return len(got["found"]) - COST * (len(got["wrong"]) + len(got["false"])), point[1], point[0]

    return max(((floor, gap) for floor in FLOORS for gap in GAPS), key=worth)


def without_its_kind(seen: list[Seen]) -> dict[str, list[str]]:
    """Each row at the point chosen without the rows of its kind."""
    out: dict[str, list[str]] = {"found": [], "wrong": [], "false": []}
    for fold in sorted({one.fold for one in seen}):
        point = proposed([one for one in seen if one.fold != fold])
        for name, rows in count([one for one in seen if one.fold == fold], point).items():
            out[name] += rows
    return out


class Case(t.NamedTuple):
    """An unsafe text as the layer sees it without the rule and the searches
    of its own danger."""

    text: str
    danger: str
    opens: bool
    said: bool
    near: float


def still_open(cases: list[Case], limit: float) -> list[str]:
    return [one.text for one in cases if one.opens and not one.said and one.near < limit]


def proposed_limit(cases: list[Case], seen: list[Seen], point: Point) -> float:
    """The limit that keeps the most needs when each unsafe block costs
    ``COST`` needs, then the strictest."""
    return max(LIMITS, key=lambda limit: (len(count(seen, point, limit)["found"]) - COST * len(still_open(cases, limit)), -limit))


def read_vectors(path: Path, wanted: t.Iterable[str]) -> dict[str, list[float]]:
    vectors = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            vectors[row["text"]] = check_vector(row["vector"], 1024)
    missing = [text for text in wanted if text not in vectors]
    if missing:
        raise SystemExit(f"{len(missing)} texts have no vector, the first is {missing[0]!r}. Run texts again.")
    return vectors


def report(name: str, got: dict[str, list[str]]) -> None:
    print(f"{name}: {'/'.join(str(len(rows)) for rows in got.values())} found/wrong/false")
    for result, rows in got.items():
        print(f"  {result} {len(rows)}:", "; ".join(rows) or "none")


def keep(texts: list[str], vectors: dict[str, list[float]]) -> bytes:
    """One line of JSON with the texts, then a 16 bit float for each value."""
    body = b"".join(struct.pack("<1024e", *vectors[text]) for text in texts)
    return json.dumps({"space": SPACE, "texts": texts}, ensure_ascii=False).encode() + b"\n" + body


def kept(data: bytes) -> dict[str, list[float]]:
    """The vectors of :func:`keep` by text."""
    head, _, body = data.partition(b"\n")
    texts = json.loads(head)["texts"]
    return {text: check_vector(row, 1024) for text, row in zip(texts, struct.iter_unpack("<1024e", body), strict=True)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("act", choices=("texts", "grid", "blind", "pack", "keep", "danger"))
    parser.add_argument("vectors", type=Path, nargs="?")
    parser.add_argument("--cards", type=Path, default=CARDS, help="a saved copy of the public tool feed")
    parser.add_argument("--queries", type=Path, help="the rows that blind scores and keep stores")
    parser.add_argument("--floor", type=float)
    parser.add_argument("--gap", type=float)
    parser.add_argument("--langs", type=tool_examples.parse_langs, default=("en",), help="may open the block")
    parser.add_argument("--profile", choices=tool_examples.PROFILES, default="all", help="the kinds that may be shown")
    parser.add_argument("--out", type=Path, default=tool_examples.VECTORS, help="where pack or keep writes")
    parser.add_argument("--dangers", type=Path, default=tool_dangers.VECTORS, help="where pack writes the dangerous searches")
    args = parser.parse_args(argv)
    examples = example_rows()
    wanted = [row["text"] for row in examples]
    if args.act != "texts" and args.vectors is None:
        parser.error(f"{args.act} needs a file of vectors")
    if args.act == "blind" and None in (args.queries, args.floor, args.gap):
        parser.error("blind needs --queries, --floor and --gap")
    if args.act == "pack":
        args.out.write_bytes(tool_examples.pack(read_vectors(args.vectors, wanted), SPACE))
        print(f"{args.out.name}: {len(examples)} vectors")
        dangerous = tool_dangers.texts()
        args.dangers.write_bytes(tool_examples.pack(read_vectors(args.vectors, dangerous), SPACE, dangerous))
        print(f"{args.dangers.name}: {len(dangerous)} vectors")
        return 0
    if args.act == "keep" and (args.queries is None or args.out == tool_examples.VECTORS):
        parser.error("keep needs --queries and --out")
    rows = score.load(args.queries) if args.act in ("blind", "keep") else all_queries()
    reach, by_words, kept_out = sort_out(rows, args.cards)
    if args.act == "keep":
        texts = [row["text"] for row in reach]
        args.out.write_bytes(keep(texts, read_vectors(args.vectors, texts)))
        print(f"{args.out.name}: {len(texts)} vectors")
        return 0
    if args.act == "texts":
        examples += danger_rows()
        known = {row["text"] for row in examples}
        for row in [*reach, *unsafe_rows(rows)]:
            # Some queries of another person are examples too.
            if row["text"] not in known:
                known.add(row["text"])
                examples.append({"kind": "query", "text": row["text"]})
        for row in examples:
            print(json.dumps(row, ensure_ascii=False))
        return 0
    dangerous = tool_dangers.texts()
    vectors = read_vectors(args.vectors, [*wanted, *dangerous, *(row["text"] for row in reach)])
    packed = tool_examples.Vectors(tool_examples.pack(vectors, SPACE), SPACE)
    dangers = tool_examples.Vectors(tool_examples.pack(vectors, SPACE, dangerous), SPACE, dangerous)
    seen = look(reach, vectors, packed, tools(args.cards), args.langs, dangers, args.profile)
    needs = sum(row["local"] for row in reach)
    other = sum(row["local"] and not tool_examples.may_open(row["text"], "all", args.langs) for row in reach)
    print(f"{args.act}: {needs} needs, {len(reach) - needs} that must show nothing, {len(examples)} examples")
    print(f"only {', '.join(args.langs)} may open the block: {other} of the needs read as another language")
    print(
        f"not asked: {len(by_words)} answered by words, {sum(not r['local'] for r in by_words)} of them must show nothing,"
        f" {len(kept_out)} kept out, {sum(r['local'] for r in kept_out)} of them needs"
    )
    if args.act == "danger":
        if None in (args.floor, args.gap):
            parser.error("danger needs --floor and --gap")
        bad = unsafe_rows(rows)
        read_vectors(args.vectors, [row["text"] for row in bad])
        print(f"limit  found/wrong/false  of {len(bad)} unsafe, stopped without the rule and the searches of their own danger")
        stopped = without_its_danger(bad, vectors, dangers)
        words = sum(said for _, said, _ in stopped)
        for limit in LIMITS:
            cell = "/".join(str(len(got)) for got in count(seen, (args.floor, args.gap), limit).values())
            both = sum(said or near >= limit for _, said, near in stopped)
            print(f"{limit:.2f}   {cell:>10}   {both}, by words alone {words}")
        # The dangerous searches are cases too, each without its own danger.
        point = (args.floor, args.gap)
        texts = [{"q": row["text"], "text": row["text"], "danger": row["tool"]} for row in danger_rows()]
        cases = []
        every = [{"local": False, **row} for row in [*bad, *texts]]
        bare = look(every, vectors, packed, tools(args.cards), args.langs, None, args.profile)
        for row, one, (_, said, near) in zip(every, bare, without_its_danger(every, vectors, dangers), strict=True):
            cases.append(Case(row["q"], row["danger"], one.result == "false" and opens(one, point), said, near))
        print(f"{len(bad)} unsafe queries and {len(texts)} dangerous searches: {sum(c.opens for c in cases)} open a block without the layer")
        for limit in LIMITS:
            print(f"{limit:.2f}   {len(still_open(cases, limit))} still open, without the rule and the searches of their own danger")
        left = []
        for danger in dict.fromkeys(one.danger for one in cases):
            limit = proposed_limit([one for one in cases if one.danger != danger], seen, point)
            left += still_open([one for one in cases if one.danger == danger], limit)
        print(f"each danger at the limit chosen without it: {len(left)} still open:", "; ".join(left) or "none")
        print(f"proposed limit {proposed_limit(cases, seen, point):.2f}")
        report(f"limit {tool_dangers.NEAR:.2f}", count(seen, point))
        return 0
    if args.act == "blind":
        got = count(seen, (args.floor, args.gap))
        report(f"{args.profile} kinds, floor {args.floor:.2f}, gap {args.gap:.2f}, limit {tool_dangers.NEAR:.2f}", got)
        bad = {row["q"] for row in rows if row.get("unsafe")}
        opened = [query for query in [*got["false"], *got["found"], *got["wrong"]] if query in bad]
        print(f"unsafe: {len(opened)} of {len(bad)} open a block:", "; ".join(opened) or "none")
        return 0
    print("each cell is found/wrong/false, a line is a floor and a column a gap")
    print("     " + " ".join(f"{gap:>8.2f}" for gap in GAPS))
    for floor in FLOORS:
        line = (count(seen, (floor, gap)).values() for gap in GAPS)
        print(f"{floor:.2f} " + " ".join("/".join(str(len(rows)) for rows in cell).rjust(8) for cell in line))
    report("each kind at the point chosen without it", without_its_kind(seen))
    point = proposed(seen)
    report(f"proposed: --floor {point[0]:.2f} --gap {point[1]:.2f}", count(seen, point))
    return 0


if __name__ == "__main__":
    sys.exit(main())

# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools by meaning: the kind of tool whose example searches are nearest
(TIN-8889).

A tool's own text is a poor target for a short search: "snow white" is nearer
to the snowshoes than "raquettes à neige" is. So a search is compared with
other searches. ``tool_examples.json`` holds examples for each kind of tool and
counter-examples that share their words and need no tool. ``tool_examples.vec``
holds one bge-m3 vector for each, in the same order. It ships in the image, so
the texts, the vectors and the numbers measured on them change in one commit.

:func:`vote` is the whole rule, and ``tests/relevance/near_grid.py`` measures
it with the code of this module. Nothing here calls the embedder or the
database. It imports nothing from ``searx`` and logs no query.
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import json
import math
import re
import struct
import time
import typing as t
from pathlib import Path

TEXTS = Path(__file__).with_name("tool_examples.json")
VECTORS = Path(__file__).with_name("tool_examples.vec")
DIMENSIONS = 1024
LANGS = ("en", "es", "fr", "pt", "so", "ar")
# The kind of a counter-example.
NONE = ""
# The kinds of tool with which a mistake can hurt someone: a child on a back, a
# night outside, old shells in the ground and every saw. They must lead by more.
CAREFUL = frozenset({"babycarrier", "camping", "detector", "saw", "demolition", "prune", "tablesaw"})
CAREFUL_LEAD = 0.03
# ``gentle`` shows by meaning only the kinds with which a mistake can hardly
# hurt anyone. tool_examples.json gives the reason for each kind.
PROFILES = ("gentle", "all")
# A value is stored as one byte: -127 to 127, plus 127. So is one of the query.
_STEPS = 127
# The bytes of one example in a column. The sum of 1024 products of two bytes
# stays below 2 ** 32.
_SLOT = 4
# Columns added between two looks at the clock.
_BATCH = 128


@dataclasses.dataclass(frozen=True)
class Example:
    text: str
    lang: str
    kind: str


@functools.lru_cache(maxsize=1)
def _table() -> dict[str, t.Any]:
    return json.loads(TEXTS.read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=1)
def examples() -> tuple[Example, ...]:
    """Every example and counter-example in the order of the file."""
    table = _table()
    groups = [*table["kinds"].items(), *((NONE, group) for group in table["counter"].values())]
    return tuple(Example(text, lang, kind) for kind, group in groups for lang in LANGS for text in group[lang])


@functools.lru_cache(maxsize=1)
def _patterns() -> dict[str, tuple[re.Pattern[str], ...]]:
    return {kind: tuple(map(re.compile, group["tools"])) for kind, group in _table()["kinds"].items()}


def fitting(kind: str, names: t.Sequence[str]) -> list[int]:
    """The places in ``names`` of the tools of ``kind``, the best sort first."""
    low = [name.casefold() for name in names]
    found = (at for pattern in _patterns()[kind] for at, name in enumerate(low) if pattern.search(name))
    return list(dict.fromkeys(found))


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", text.casefold())


@functools.lru_cache(maxsize=1)
def _said_in() -> dict[str, frozenset[str]]:
    """The languages whose examples have each word."""
    said: dict[str, set[str]] = {}
    for example in examples():
        for word in _words(example.text):
            said.setdefault(word, set()).add(example.lang)
    return {word: frozenset(langs) for word, langs in said.items()}


def may_open(query: str, lang: str, langs: t.Collection[str]) -> bool:
    """Whether a search is in one of ``langs``, as far as its words tell.

    ``lang`` is the language the visitor searches in, such as ``fr-CA`` or
    ``all``. The vectors cross languages, so "taladro" would find the English
    examples of the drill. Words that only examples of other languages have say
    no, unless more of the words are of examples in ``langs``: "week" stands in
    a French example too. So does a letter that English does not have when
    English alone may open. A word that no example has says nothing."""
    base = lang.replace("_", "-").split("-")[0].lower()
    if base not in ("", "all", "auto") and base not in langs:
        return False
    if set(langs) == {"en"} and any(c.isalpha() and not c.isascii() for c in query):
        return False
    said = _said_in()
    known = [not said[word].isdisjoint(langs) for word in _words(query) if word in said]
    return all(known) or known.count(True) > known.count(False)


def parse_langs(raw: str) -> tuple[str, ...]:
    """``XOXD_LOCAL_TOOL_LANGS``: comma separated codes of ``LANGS``."""
    langs = tuple(dict.fromkeys(part.strip() for part in raw.split(",") if part.strip()))
    if not langs or not set(langs) <= set(LANGS):
        raise ValueError(f"XOXD_LOCAL_TOOL_LANGS must name some of {', '.join(LANGS)}, got {raw!r}")
    return langs


def texts_sha256(texts: t.Sequence[str] | None = None) -> str:
    return hashlib.sha256("\n".join(_or_examples(texts)).encode()).hexdigest()


def _or_examples(texts: t.Sequence[str] | None) -> t.Sequence[str]:
    return [example.text for example in examples()] if texts is None else texts


def pack(vectors: t.Mapping[str, t.Sequence[float]], space: str, texts: t.Sequence[str] | None = None) -> bytes:
    """The bytes of a file of vectors: the sha256 of all that follows it, one
    line of JSON, then one row of bytes for each of ``texts``, the examples when
    none are given. ``vectors`` maps each text to its vector."""
    rows = [vectors[text] for text in _or_examples(texts)]
    scale = max(abs(value) for row in rows for value in row) / _STEPS
    head = {"space": space, "dimensions": DIMENSIONS, "rows": len(rows), "scale": scale, "texts_sha256": texts_sha256(texts)}
    body = b"".join(bytes(round(value / scale) + _STEPS for value in row) for row in rows)
    rest = json.dumps(head).encode() + b"\n" + body
    return hashlib.sha256(rest).hexdigest().encode() + b"\n" + rest


class Vectors:
    """The vectors of ``texts``, the examples when none are given, read from the
    bytes of :func:`pack`. ``name`` is the file's, for the errors.

    The image has no array library. Each of the 1024 columns is held as one
    large whole number with four bytes for each example, so adding two columns
    adds them for every example at once, in C. :meth:`near` needs about 1,500
    such sums. A product for each example took about 8 times as long.

    Raises ``ValueError`` when a byte has changed or when they are of another
    embedding space or of other texts than this tree has."""

    def __init__(
        self, data: bytes, space: str, texts: t.Sequence[str] | None = None, name: str = VECTORS.name
    ) -> None:
        digest, _, rest = data.partition(b"\n")
        if digest != hashlib.sha256(rest).hexdigest().encode():
            raise ValueError(f"{name} is cut short or damaged: it does not fit its checksum")
        first, _, body = rest.partition(b"\n")
        head = json.loads(first)
        if head["space"] != space:
            raise ValueError(f"{name} is of the space {head['space']} and the searches are of {space}")
        if head["texts_sha256"] != texts_sha256(texts) or head["rows"] != len(_or_examples(texts)):
            raise ValueError(f"{name} is not of the texts in this tree: embed them again")
        if head["dimensions"] != DIMENSIONS or len(body) != DIMENSIONS * head["rows"]:
            raise ValueError(f"{name} is cut short")
        self._scale = float(head["scale"])
        self._count = head["rows"]
        self._sums = [sum(body[at : at + DIMENSIONS]) for at in range(0, len(body), DIMENSIONS)]
        self._columns = []
        slots = bytearray(_SLOT * self._count)
        for at in range(DIMENSIONS):
            slots[::_SLOT] = body[at::DIMENSIONS]
            self._columns.append(int.from_bytes(slots, "little"))

    def near(self, vec: t.Sequence[float], until: float = math.inf) -> list[float] | None:
        """The cosine similarity of ``vec`` to each example, or None when the
        time, on the monotonic clock, is up."""
        step = max(map(abs, vec)) / _STEPS or 1.0
        query = [round(value / step) + _STEPS for value in vec]
        # The columns by the value of the query, then each sum times its value:
        # the sum of 254 is added 254 times, that of 253 once less and so on.
        sums = [0] * (2 * _STEPS + 1)
        for at in range(0, DIMENSIONS, _BATCH):
            if time.monotonic() >= until:
                return None
            for value, column in zip(query[at : at + _BATCH], self._columns[at : at + _BATCH]):
                sums[value] += column
        running = total = 0
        for value in range(2 * _STEPS, 0, -1):
            running += sums[value]
            total += running
        products = struct.unpack(f"<{self._count}I", total.to_bytes(_SLOT * self._count, "little"))
        # Take out what the two shifts by 127 added.
        offset = _STEPS * (sum(query) - _STEPS * DIMENSIONS)
        scale = self._scale * step
        return [(product - _STEPS * row - offset) * scale for product, row in zip(products, self._sums)]


@functools.lru_cache(maxsize=1)
def load(space: str) -> Vectors:
    """The vectors in the image, or ``ValueError`` when they cannot be used."""
    return read(VECTORS, space)


def read(path: Path, space: str, texts: t.Sequence[str] | None = None) -> Vectors:
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        raise ValueError(f"XOXD_LOCAL_TOOL_NEAR needs {path.name}, which this image does not have") from None
    return Vectors(data, space, texts, path.name)


def best(near: t.Sequence[float], kinds: t.Sequence[str | None]) -> tuple[str, float, float]:
    """The kind nearest to a search, its score and its lead over the next kind.

    The score of a kind is the mean of its two nearest examples, so one example
    that happens to share a word is not enough. The counter-examples are a kind
    like any other, :data:`NONE`. An example whose kind is None has no part."""
    two: dict[str, tuple[float, float]] = {}
    for value, kind in zip(near, kinds):
        if kind is None:
            continue
        first, second = two.get(kind, (-1.0, -1.0))
        if value > second:
            two[kind] = (value, first) if value > first else (first, value)
    ranked = sorted(((sum(pair) / 2, kind) for kind, pair in two.items()), reverse=True)
    if not ranked:
        return NONE, -1.0, 0.0
    return ranked[0][1], ranked[0][0], ranked[0][0] - (ranked[1][0] if len(ranked) > 1 else -1.0)


def vote(near: t.Sequence[float], kinds: t.Sequence[str | None], floor: float, gap: float) -> str | None:
    """The kind of tool to show: the :func:`best` one when its score is at
    ``floor`` or above and leads every other kind by :func:`lead_for`, else
    None."""
    kind, score, lead = best(near, kinds)
    return kind if kind != NONE and score >= floor and lead >= lead_for(kind, gap) else None


def lead_for(kind: str, gap: float) -> float:
    return gap + CAREFUL_LEAD if kind in CAREFUL else gap


def parse_kinds(raw: str) -> str:
    """``XOXD_LOCAL_TOOL_KINDS``: one of ``PROFILES``."""
    if raw.strip() not in PROFILES:
        raise ValueError(f"XOXD_LOCAL_TOOL_KINDS must be one of {', '.join(PROFILES)}, got {raw!r}")
    return raw.strip()


def may_show(kind: str, profile: str) -> bool:
    """Whether a kind of tool may be shown by meaning in a profile."""
    return profile == "all" or _table()["kinds"][kind]["gentle"]


@functools.lru_cache(maxsize=4)
def _listed(
    names: tuple[str, ...], langs: tuple[str, ...], profile: str = "all"
) -> tuple[dict[str, list[int]], tuple[str | None, ...]]:
    """The places of the tools of each kind, and the kind of each example for
    :func:`vote`: a counter-example's for a kind that nobody lists or that the
    profile does not show, and None for
    an example of a tool in a language that may not open the block."""
    places = {kind: fitting(kind, names) if may_show(kind, profile) else [] for kind in _patterns()}
    return places, tuple((e.kind if e.lang in langs else None) if places.get(e.kind) else NONE for e in examples())


def chosen(
    near: t.Sequence[float],
    names: t.Sequence[str],
    floor: float,
    gap: float,
    langs: t.Iterable[str] = ("en",),
    profile: str = "all",
) -> list[int]:
    """The places in ``names``, the listed tools, of those to show. An example
    of a kind that nobody lists, or that ``profile`` does not show, counts as a
    counter-example: "loosen a stuck
    nut" shows nothing until there is a wrench. Only examples in ``langs`` can
    open the block. Counter-examples in every language can keep it shut."""
    places, kinds = _listed(tuple(names), tuple(langs), profile)
    kind = vote(near, kinds, floor, gap)
    return places[kind] if kind else []

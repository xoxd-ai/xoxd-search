# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a kind of tool is for and what else it is called, so "make holes in a
wall" finds the drill and "power saw" the circular saw.

Most listed tools have no description, so their name is all a search can
match. ``KINDS`` is this repository's own table, reviewed by hand and not the
Tool Bus's. It is matched and embedded and never shown. A row is a kind and
not one tool, so the next drill on the list needs no edit. Kinds that are not
on the list yet, such as a wrench, are here for the day they are.

A row is read in two ways:

- :func:`terms` gives the words of the stored copy, for the full text and the
  vector. They find a tool and never open the local block alone.
- :func:`asked` and :func:`does` read a whole query, and the tools they name
  open the block under "Tools that may help". Every word of the query must be
  accounted for, so "cutting board", "slow cooker recipe", "saw movie" and
  "fix a torn meniscus" show none. A new job needs a thing that says what it is
  about: "make" and "fix" alone say nothing. A :class:`Phrase` is the same for
  words in any order: "my shelves always come out crooked". It needs two parts
  or more, so one common word opens nothing.
"""

from __future__ import annotations

import dataclasses
import functools
import re

from .. import match
from . import named
from .trouble import in_trouble


def _words(text: str) -> frozenset[str]:
    return frozenset(match.tokenize(text))


@dataclasses.dataclass(frozen=True)
class Job:
    """A query for it starts with one of ``verbs`` and holds one of ``things``,
    and one of ``also`` when that is set. Only words of ``extra`` may stand
    beside them."""

    verbs: frozenset[str]
    things: frozenset[str]
    also: frozenset[str]
    extra: frozenset[str]

    def fits(self, words: tuple[str, ...]) -> bool:
        rest = set(words[1:])
        return (
            words[0] in self.verbs
            and bool(rest & self.things)
            and (not self.also or bool(rest & self.also))
            and rest <= self.things | self.also | self.extra
        )


def _job(verbs: str, things: str, also: str = "", extra: str = "") -> Job:
    return Job(_words(verbs), _words(things), _words(also), _words(extra))


# May stand in any phrase: they name no thing and no job.
_PLAIN = _words(
    "it them they this that these there where when while so just always never get getting go all any every"
    " day big heavy new own are be im m t s dont cant wont without out into onto around by not no one two"
)


@dataclasses.dataclass(frozen=True)
class Phrase:
    """How people say that they need a tool without naming it or its job: "my
    shelves always come out crooked". A query fits when it holds one word of
    each part, in any order, and every other word is of ``beside``, plain or a
    number. There are two parts or more, and no word is in two of them."""

    parts: tuple[frozenset[str], ...]
    beside: frozenset[str]

    def fits(self, words: tuple[str, ...]) -> bool:
        rest = {word for word in words if not word.isdigit()} - _PLAIN - self.beside
        return all(not part.isdisjoint(words) for part in self.parts) and rest <= frozenset().union(*self.parts)


def _said(*parts: str, beside: str = "") -> Phrase:
    return Phrase(tuple(map(_words, parts)), _words(beside))


@dataclasses.dataclass(frozen=True)
class Kind:
    # Searched for in the tool's name in lower case.
    pattern: str
    # What else people call it, separated by commas.
    names: str = ""
    # Words that may stand beside one of ``names``: "child carrier for hiking".
    beside: str = ""
    jobs: tuple[Job, ...] = ()
    # More words for the stored copy. They open no block.
    words: str = ""
    # These are not in the stored copy, where each word counts alone.
    phrases: tuple[Phrase, ...] = ()
    # Words that may stand after the name and "for": "a dry bag for the river".
    uses: str = ""
    # The one word people say for it. It counts right after "borrow" or "lend",
    # and with ``needs`` after "need": "need a drill tomorrow".
    short: str = ""
    needs: bool = False
    # A word that finds it when it is the whole search.
    alone: str = ""
    # Words that close the rule of ``named.py`` for it.
    never: frozenset[str] = frozenset()
    # Whether "for 2" may stand after its name.
    for_two: bool = False


_WOOD = "wood plywood board lumber 2x4 plank"
_ON_A_WALL = "wall drywall"
_STRAIGHT = _ON_A_WALL + " straight level"  # a job for the level and not the drill
_CLOTHES = "clothes shirt pants jeans dress skirt coat jacket"
_CLOTH = _CLOTHES + " curtain fabric quilt"
_SHELVES = "shelf shelves bookshelf bookcase"

KINDS: tuple[Kind, ...] = (
    Kind(
        # Not the saws for metal, tile, holes or trees.
        r"^(?!.*\b(?:chain|hack|tile|wet|hole|pole) ?saw\b).*(?:saw\b|sawzall)",
        jobs=(_job("cut cutting saw trim", _WOOD, extra="sheet piece"),),
        uses=_WOOD + " building deck fence shed",
        short="saw",
        needs=True,
    ),
    Kind(
        r"\b(?:circular|table|miter|mitre|chop|band|scroll|reciprocating|jig|roto) ?saw\b|sawzall",
        "power saw, electric saw",
    ),
    Kind(r"\bcircular saw\b", "skill saw, skilsaw"),
    Kind(r"\bhand ?saw\b", "handsaw"),
    Kind(
        r"\bjig ?saw\b",
        "jig saw, jigsaw, saber saw, sabre saw",
        jobs=(_job("cut cutting", "curve wood plywood", extra="circle shape hole board"),),
    ),
    # Not tile: that takes a bit of its own, and none is listed.
    Kind(r"\brotosaw\b", "spiral saw", jobs=(_job("cut cutting", "drywall", extra="hole opening wall"),)),
    Kind(
        r"sawzall|\breciprocating saw\b",
        "reciprocating saw, recip saw, sawsall, demolition saw",
        # Not metal alone: the blade for it is not the one for wood.
        jobs=(_job("cut cutting", "pipe", extra="metal"),),
        words="demolition",
    ),
    Kind(
        r"sawzall|\b(?:hand|pole|chain) ?saw\b|\bloppers?\b|\bpruners?\b",
        jobs=(_job("cut cutting trim trimming prune pruning", "branch", extra="tree limb"),),
    ),
    Kind(
        r"\bdrill\b(?! (?:bit|press))",
        "power drill, electric drill, cordless drill, drill driver, screw gun, electric screwdriver",
        jobs=(
            _job("make drill drilling bore put", "hole", extra="wall drywall wood board stud ceiling"),
            _job("drive put drill screw tighten loosen", "screw", extra="wall drywall wood board stud"),
            _job("drill screw", "wall drywall stud ceiling", extra="wood into"),
            _job("hang mount put install anchor", "shelf shelves", extra=_ON_A_WALL),
            _job("hang mount", "picture mirror cabinet tv curtain", extra=_ON_A_WALL),
        ),
        uses="shelf shelves deck furniture drywall wood screw hole",
        short="drill",
        needs=True,
    ),
    Kind(r"\bscrewdrivers?\b", jobs=(_job("tighten loosen drive turn", "screw"),)),
    Kind(r"\bwrench(?:es)?\b|\bsocket set\b|\bratchet\b", jobs=(_job("tighten loosen remove", "bolt nut"),)),
    Kind(r"\bvacuum\b|\bshop ?vac\b", jobs=(_job("clean vacuum pick", "sawdust"),)),
    Kind(
        r"\bsander\b",
        "electric sander, sanding machine",
        jobs=(
            _job(
                "sand sanding refinish refinishing smooth",
                "wood floor furniture table deck door dresser chair cabinet desk",
                # Not "old": an old finish may hold lead, and sanding spreads it.
                extra="hardwood wooden rough top kitchen",
            ),
            _job("remove strip", "varnish polyurethane", extra="wood floor furniture table door from"),
        ),
        uses="wood floor furniture table deck dresser chair cabinet desk",
        short="sander",
        needs=True,
    ),
    Kind(
        # "router" alone is as often a box for the internet.
        r"\brouter\b",
        "trim router, wood router, palm router, laminate trimmer",
        jobs=(
            _job("round shape", "edge corner", "wood table board countertop shelf", "over wooden"),
            _job("rout cut cutting", "groove dado", extra="wood board"),
            _job("trim", "laminate", extra="countertop edge"),
        ),
        uses="wood edge",
        short="router",
    ),
    Kind(
        r"\blevel\b",
        "laser line, line laser",
        jobs=(
            _job("hang mount put install level", "shelf shelves cabinet", extra=_STRAIGHT),
            _job("hang mount level", "picture mirror", extra=_STRAIGHT),
            _job("draw mark", "line", "wall", "straight level"),
        ),
        words="tile",
        uses="hanging shelf shelves picture tile deck cabinet",
        short="level",
        phrases=(
            _said(_SHELVES + " picture frame cabinet", "crooked uneven", beside="wall come floor or hang"),
            _said("picture frame " + _SHELVES, "wall", "even straight level", beside="hang"),
            _said("mark", "height", "wall", beside="same four"),
            _said("line arrange hang", "gallery", "wall"),
            _said("backsplash", "straight level even", beside="put row perfectly tile"),
            _said("install put hang level", "chair", "rail", beside="evenly even straight room"),
            _said("level", "row", "cabinet"),
            _said("install hang mount put", "towel coat curtain hat key shelf", "bar rack hook bracket rod", beside="wall"),
            _said("install hang mount put", "blind", beside="window"),
            _said("hang mount", "picture mirror", beside="heavy large wall"),
        ),
    ),
    Kind(
        r"\b(?:carpenter'?s?|framing|speed) square\b",
        "framing square, carpenters square",
        jobs=(_job("mark", "angle", extra="right 90 degree wood board"), _job("check", "corner", "square")),
        words="measure framing",
        uses="framing deck rafter stair",
        phrases=(
            _said("corner", "true 90", "deck frame box degree", beside="make check sure if board square"),
            _said("mark draw", "line", "2x4 2x6 board plank lumber plywood", beside="straight across"),
            _said("stair", "stringer", beside="lay layout mark cut"),
            _said("rafter", "angle", beside="roof figure mark find"),
            _said("mark draw", "right", "angle", "board 2x4 2x6 wood plywood"),
        ),
    ),
    Kind(
        r"\bpex\b",
        "pex expander, pex tool",
        jobs=(_job("connect join install expand", "pex", extra="pipe tubing fitting water line"),),
        words="pipe plumbing water line",
        uses="pipe plumbing bathroom kitchen",
    ),
    Kind(
        r"\bsewing machine\b",
        jobs=(
            # "stitch shirt" is the cartoon.
            _job("sew sewing hem hemming alter mend mending", _CLOTH, extra="torn ripped hole seam"),
            _job("fix repair patch", _CLOTH, "torn ripped rip tear hole seam"),
            _job("patch", "jeans pants"),
            _job("make", "curtain quilt clothes"),
        ),
        uses=_CLOTH + " costume halloween quilting hemming",
        phrases=(
            _said("zipper", "broke broken stuck replace fix repair", beside=_CLOTHES + " bag winter"),
            _said("too", "long", "curtain pants jeans dress skirt sleeve", beside="shirt"),
            _said("shorten", "curtain pants jeans dress skirt sleeve", beside="shirt"),
            # "ripped jeans" are for sale.
            _said("rip tear", "pants shirt coat jacket dress skirt", beside="work"),
            _said("take let", "waist", "dress skirt pants jacket"),
            _said("take", "dress skirt", "bridesmaid prom wedding"),
            _said("make sew", "cushion pillow", "cover", beside="couch sofa fabric"),
            _said("make sew", "costume", beside="halloween kid"),
            _said("make sew", "mask", "fabric cotton cloth", beside="face"),
            _said("turn make", "sheet fabric", "curtain pillowcase", beside="old"),
            _said("seam", _CLOTHES, beside="make button hole handmade homemade"),
            _said("button", "hole", _CLOTHES, beside="make sew handmade homemade"),
        ),
    ),
    Kind(
        r"\bcanning\b",
        "canning supplies, canning kit, canning equipment, canning set",
        # The plural loses its "s" alone. No vegetables: most need a pressure
        # canner, and the list does not say what the four pieces are.
        "tomato tomatoes jam pickle peach fruit",
        (_job("canning preserve", "tomato tomatoes jam pickle peach fruit"),),
        "jar",
    ),
    Kind(
        r"\bcrock ?pot\b|\bslow cooker\b",
        "slow cooker, crockpot, crock pot",
        "potluck party",
        (_job("keep", "warm", "soup stew chili food", "potluck party"),),
        "slow cook soup stew potluck",
        uses="soup stew chili church supper",
        # These are recipes, with "need" too.
        never=_words("hour day night all whole"),
        phrases=(
            # No beans: some are poison when they are cooked slowly.
            _said("keep serve", "warm hot", "soup stew chili meatball cider", "party potluck guest supper", beside="church mulled"),
            _said("cook", "dinner", "work", beside="am"),
            _said("have", "ready", "soup stew chili", beside="hot dinner"),
            _said("make cook", "soup stew chili", "people crowd", beside="large"),
        ),
    ),
    Kind(r"\btent\b", "camping tent, camp tent, hiking tent", words="camping campsite sleep outdoors shelter", uses="camping camp campground hike hiking backpacking", short="tent", never=named.SHELTER, for_two=True),
    Kind(
        r"\bbackpack\b",
        "rucksack, hiking backpack, hiking pack, camping backpack, backpacking pack",
        words="hike hiking trail camping",
        uses="hike hiking trail camping",
        short="backpack",
        never=named.SHELTER,
    ),
    Kind(
        r"\bbaby carrier\b|\bchild carrier\b",
        "child carrier, baby carrier, kid carrier, toddler carrier, baby hiking backpack, child hiking backpack",
        "hike hiking trail walking",
        # Without the walk it is a question about pregnancy.
        (_job("carry", "baby child kid toddler", "hike hiking trail"),),
        # These may tell the age of a baby.
        never=_words("hour day night week month year"),
    ),
    Kind(
        r"\bsnow ?shoes?\b",
        "snow shoes",
        # "walk in the snow" alone is a song.
        jobs=(_job("walk", "snow", "deep winter trail"), _job("hike", "snow", extra="deep winter trail")),
        words="winter hiking trail",
        uses="winter snow hike hiking trail",
    ),
    Kind(
        r"\bdry bag\b",
        "dry sack, waterproof bag",
        "kayak kayaking canoe boat",
        (_job("keep", "dry", "gear kayak kayaking canoe boat", "clothes phone"),),
        "paddle waterproof",
        uses="river lake paddling rafting camping phone gear",
        phrases=(
            _said(
                "keep protect", "dry wet rain soaked", "canoe kayak river rafting paddling",
                beside="phone wallet key lunch clothes gear stuff trip from androscoggin",
            ),
            _said("rafting canoe kayak", "stuff gear", "put", beside="trip"),
            _said("waterproof", "bag", "canoe kayak rafting", beside="trip"),
            _said("stuff", "sack", "water"),
        ),
    ),
    Kind(
        r"\bknee ?pads?\b",
        "kneepads, knee protection",
        "floor flooring tile gardening",
        (_job("protect", "knee", extra="floor flooring tile gardening working"),),
        "kneel flooring tile",
        uses="laying installing garden weeding carpet roofing concrete",
    ),
    Kind(
        r"\bmetal detector\b",
        jobs=(
            _job(
                "find locate detect",
                "coin treasure ring jewelry metal",
                "buried lost underground sand beach yard ground",
                "gold",
            ),
        ),
        words="buried",
        uses="beach field park coin treasure ring jewelry gold",
    ),
    Kind(
        r"\bkaraoke\b",
        "karaoke player, karaoke system, karaoke party",
        "home birthday kids",
        words="sing singing",
        uses="party wedding",
        short="karaoke",
        alone="karaoke",
        phrases=(
            _said("sing singing", "party", beside="birthday guest entertainment everybody everyone up"),
            _said("host", "singing", "contest"),
            _said("microphone", "speaker", "sing singing"),
            _said("sing singing", "lyric", "tv"),
            _said("sing singing", "along", "machine", beside="birthday party"),
        ),
    ),
    Kind(
        r"\bladder\b",
        "step ladder, stepladder, extension ladder",
        jobs=(_job("reach clean", "gutter ceiling roof"),),
    ),
)
_COMPILED = tuple((re.compile(kind.pattern), kind) for kind in KINDS)

# Words around a job or a name.
_AROUND = _words(
    "how to do i we you need want what which something anything tool tools for a an the my our some with of in on is"
    " way use used can from and help me near nearby borrow rent lewiston auburn maine up down at home"
)
# "best way to cut plywood" asks how. "best cordless drill" asks what to buy.
_BEST_WAY = frozenset({("best", "way"), ("best", "tool")})
# Things with a name of their own that reads like a job.
_NAMES = frozenset(
    {
        ("cutting", "board"),
        ("sand", "table"),
        ("sanding", "table"),
        ("round", "table"),
        ("round", "corner"),
        ("round", "edge"),
    }
)
# Verbs too general for the stored copy, where each word counts alone.
_GENERAL = _words("make put keep fix find check remove install pick clean turn round shape reach")


def asked(query: str) -> tuple[str, ...]:
    """The words of ``query`` that may name a job or a kind of tool, in order.
    None when it names something else or reads like one of a person in trouble."""
    return () if in_trouble(query) else _wanted(query)


def _wanted(query: str) -> tuple[str, ...]:
    tokens = match.tokenize(query)
    pairs = set(zip(tokens, tokens[1:]))
    if not _NAMES.isdisjoint(pairs) or ("best" in tokens and _BEST_WAY.isdisjoint(pairs)):
        return ()
    return tuple(dict.fromkeys(word for word in tokens if word not in _AROUND and word != "best"))


@functools.lru_cache(maxsize=4096)  # more than toolbus.MAX_TOOLS
def _kinds(name: str) -> tuple[tuple[tuple[frozenset[str], ...], frozenset[str], tuple[Job | Phrase, ...]], ...]:
    """The other names, the words beside them, the jobs and the phrases of each kind the
    tool ``name`` is."""
    low = name.casefold()
    return tuple(
        (tuple(_words(other) for other in kind.names.split(",") if other.strip()), _words(kind.beside), (*kind.jobs, *kind.phrases))
        for pattern, kind in _COMPILED
        if pattern.search(low)
    )


def does(name: str, words: tuple[str, ...]) -> bool:
    """Whether the tool ``name`` is for the whole job, or has the other name,
    that :func:`asked` read."""
    if not words:
        return False
    said = frozenset(words)
    return any(
        any(other <= said and said - other <= beside for other in names) or any(job.fits(words) for job in jobs)
        for names, beside, jobs in _kinds(name)
    )


@dataclasses.dataclass(frozen=True)
class _Called:
    """What the tool is called on the list, what else, and the words around."""

    own: tuple[str, ...]
    others: tuple[tuple[str, ...], ...]
    kinds: tuple[Kind, ...]
    around: named.Around


@functools.lru_cache(maxsize=4096)
def _called(name: str) -> _Called:
    low = name.casefold()
    kinds = tuple(kind for pattern, kind in _COMPILED if pattern.search(low))
    return _Called(
        tuple(named.words_of(name)),
        tuple(tuple(match.tokenize(other)) for kind in kinds for other in kind.names.split(",") if other.strip()),
        kinds,
        named.Around(
            frozenset().union(*(_words(kind.uses) for kind in kinds)),
            frozenset().union(*(_words(kind.beside) for kind in kinds)),
            frozenset().union(*(kind.never for kind in kinds)),
            any(kind.for_two for kind in kinds),
        ),
    )


class Query:
    """One search, read once for the whole list of tools. ``trouble`` is the
    answer of ``in_trouble`` when the caller has it."""

    def __init__(self, query: str, trouble: bool | None = None):
        self._closed = in_trouble(query) if trouble is None else trouble
        self._job = () if self._closed else _wanted(query)
        self._words = match.tokenize(query)
        self._named = named.Query("" if self._closed else query)
        self._texts: dict[str, tuple[str, ...]] = {}

    def _whole_job(self, tool: str, text: str) -> bool:
        if text not in self._texts:
            self._texts[text] = _wanted(text)
        words = self._texts[text]
        return bool(words) and any(job.fits(words) for _, _, jobs in _kinds(tool) for job in jobs)

    def names(self, tool: str) -> bool:
        """Whether it holds the whole listed name of ``tool`` and asks for it."""
        called = _called(tool)
        return self._named.asks_for(called.own, called.around, functools.partial(self._whole_job, tool))

    def finds(self, tool: str) -> bool:
        """Whether ``tool`` is for the job it tells or is asked for there by any
        of its names."""
        called = _called(tool)
        shelter = any(kind.never is named.SHELTER for kind in called.kinds)
        if shelter and not named.SHELTER.isdisjoint(self._words):
            return False
        if does(tool, self._job) or self.names(tool):
            return True
        job = functools.partial(self._whole_job, tool)
        return any(self._named.asks_for(other, called.around, job) for other in called.others) or any(
            (kind.alone and self._words == [kind.alone])
            or (kind.short and self._named.asks_to_borrow(kind.short, kind.needs, called.around, job))
            for kind in called.kinds
        )


def terms(name: str) -> str:
    """The words of a tool's kinds for the stored copy, each once: its other
    names, what it does and to what."""
    low = name.casefold()
    found: list[str] = []
    for pattern, kind in _COMPILED:
        if pattern.search(low):
            found += match.tokenize(kind.names)
            for job in kind.jobs:
                found += sorted(job.verbs - _GENERAL) + sorted(job.things)
            found += match.tokenize(kind.words)
    return " ".join(dict.fromkeys(found))

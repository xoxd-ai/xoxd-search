# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whether a search holds the whole name of a tool and asks for that tool:
"need a cordless drill tomorrow", "knee pads for gardening".

A name is often a part of something else: "sewing machine repair", "slow cooker
recipes", "level 2 charger". A list of those never ends, so the list here is the
other way round. Every word beside the name must be known:

- a word of asking or of this place, on either side of the name,
- a time, when the search also says "borrow", "need" or the like,
- after "for", a word of ``_PURPOSE`` or what the kind is used for (``Kind.uses``
  and ``Kind.beside`` in ``jobs.py``),
- after "to" or "for", a whole job of that tool: "a hand saw to cut plywood".

One word that nobody listed closes it. So a purpose that is not listed shows
nothing, and a wrong tool is rare. A name of one word is more often something
else. It must come right after a word of asking: "borrow a jigsaw on friday".

A tent or a pack is closed beside many more words, such as "night" and "home".
Nothing here opens for a search of ``unsafe.py``. ``jobs.py`` calls it, for nobody
in trouble. It reads English only, and its words are not in the stored copy.
"""

from __future__ import annotations

import dataclasses
import re
import typing as t

from .. import match
from .unsafe import unsafe


def words_of(name: str) -> list[str]:
    """The words of a name without its brackets: "Cordless Drill (18v)"."""
    words = match.tokenize(re.sub(r"\([^)]*\)", " ", name)) or match.tokenize(name)
    return [word for word in words if word not in match.JOINING_WORDS]


def _words(text: str) -> frozenset[str]:
    return frozenset(match.tokenize(text))


_BORROW = _words("borrow borrowing lend lending loan loaning")
_NEED = _words("need needing")
# With one of these a time counts too: "need a drill tomorrow". Without one it is
# a recipe or an age: "crock pot 8 hours".
_ASKING = _BORROW | _NEED | _words("want rent renting looking")
_SMALL = _words("a an the my your our some any of me us to")
_ASK = _BORROW | _NEED | _SMALL | _words(
    "how i im id we you u is are be do does can could would will may there it this that please pls plz"
    " d m ll ve s hoping trying look find get have has where who someone somebody anyone anybody"
    " rent renting rental free available tool toolbus library bus from at in on and for hi hello hey thanks thank"
    " near nearby nearest here local locally around close by lewiston auburn maine area"
)
_TIME = _words(
    "today tomorrow tonight weekend week month day hour morning afternoon evening night monday tuesday wednesday thursday"
    " friday saturday sunday mon tue tues wed thu thur thurs fri sat sun next until till before after during through soon asap"
    " now later just quick quickly few couple whole all"
)
# "i would like to borrow", and not "i love my crock pot".
_WITH_ASKING = _ASKING | _TIME | _words("like love")
# After "for" alone: "sewing machine project" asks for a pattern.
_PURPOSE = _words(
    "project home house garage yard basement apartment trip friend neighbor small quick big little"
)
# "until 5", "two days". Any other number is part of a name or a size. A tent
# is for two.
_NUMBERS = _words("two three four five six")
_NUMBER_AFTER = _words("until till by before after next")
_NUMBER_BEFORE = _words("day night hour week")
# A tent or a pack beside one of these may be for somebody with no place to
# sleep. The list leans to closed.
SHELTER = _words(
    "today tonight tomorrow now asap soon later quick quickly morning evening night day week month all whole few couple"
    " home house apartment basement garage yard friend neighbor family people person free"
)
# In the table for the block, and as often an event.
_EVENTS = frozenset({("karaoke", "party")})
# A job may follow so many of "to" and "for". More is no sentence.
LINKS = 4
# A question about a tool is no search for one.
_QUESTION = _words("how what which why when")
# Of one word and hardly ever anything else. "snowshoe" is a hare and a resort.
_CLEAR = _words("sawzall sawsall rotosaw handsaw crockpot kneepads rucksack stepladder snowshoes")


def _same(word: str, token: str) -> bool:
    """A word of a name as typed, with a slip that is no other word."""
    if word == token:
        return True
    if abs(len(word) - len(token)) > 2:
        return False
    short = token.startswith(word) and len(token) > len(word) + 1
    return len(token) >= 5 and not short and match.is_sure(word, token, match.token_match(word, token))


def _asked_for(before: tuple[str, ...], verbs: frozenset[str]) -> bool:
    """Whether the last word before the name, small ones aside, is of ``verbs``."""
    return next((word in verbs for word in reversed(before) if word not in _SMALL), False)


def _known(said: tuple[str, ...], around: Around, asking: bool, linked: bool) -> bool:
    """Whether every word of one side of the name is known. ``asking`` says that
    the search holds a word of ``_ASKING``, so a time counts. ``linked`` says that
    it is the side after the name, where "for" may bring a purpose."""
    beside = _ASK | _WITH_ASKING if asking else _ASK
    purpose = False
    for at, word in enumerate(said):
        if word.isdigit() or word in _NUMBERS:
            last, following = said[at - 1] if at else "", said[at + 1] if at + 1 < len(said) else ""
            people = last == "for" and around.for_two and (word in _NUMBERS or len(word) == 1)
            if not (people or (asking and (last in _NUMBER_AFTER or following in _NUMBER_BEFORE))):
                return False
        elif word not in beside and not (purpose and (word in _PURPOSE or word in around.uses or word in around.beside)):
            return False
        purpose = purpose or (linked and word == "for")
    return True


def _said(query: str) -> tuple[str, ...]:
    """The words of a search that may hold a name, or none."""
    if unsafe(query):
        return ()
    said = tuple(match.tokenize(query))
    if not _QUESTION.isdisjoint(said) and _BORROW.isdisjoint(said):
        return ()
    if "snowshoe" in said and "snowshoes" not in match.normalize(query).split():
        return ()
    return said


@dataclasses.dataclass(frozen=True)
class Around:
    """The words that may stand beside the names of one kind of tool."""

    uses: frozenset[str]
    # Before the name too: "kayak dry bag".
    beside: frozenset[str]
    # One of these anywhere closes it.
    never: frozenset[str]
    # Whether "for 2" may stand after it.
    for_two: bool


# Whether some words are a whole job of the tool.
Job = t.Callable[[str], bool]


class Query:
    """One search, read once for the whole list of tools. Nothing of it is kept
    after that. The caller has asked ``in_trouble`` before."""

    def __init__(self, query: str):
        self._words = _said(query)
        self._distinct = frozenset(self._words)
        self._asking = not _ASKING.isdisjoint(self._words)
        self._slips: dict[str, frozenset[int]] = {}

    def _at(self, token: str) -> frozenset[int]:
        if token not in self._slips:
            like = {word for word in self._distinct if _same(word, token)}
            self._slips[token] = frozenset(at for at, word in enumerate(self._words) if word in like) if like else frozenset()
        return self._slips[token]

    def _spot(self, name: tuple[str, ...]) -> int | None:
        if not name or not self._words:
            return None
        starts = self._at(name[0])
        for step, token in enumerate(name[1:], start=1):
            if not starts:
                return None
            starts = frozenset(at for at in starts if at + step in self._at(token))
        return min(starts, default=None)

    def asks_for(self, name: tuple[str, ...], around: Around, job: Job) -> bool:
        """Whether it asks for the tool called ``name``."""
        at = self._spot(name)
        if at is None or name in _EVENTS or not around.never.isdisjoint(self._words):
            return False
        if len(name) == 1 and name[0] not in _CLEAR and not _asked_for(self._words[:at], _BORROW | _NEED):
            return False
        return self._fits(self._words[:at], self._words[at + len(name) :], around, job)

    def asks_to_borrow(self, word: str, needs: bool, around: Around, job: Job) -> bool:
        """The same for the one word that people say for a kind: "borrow a drill
        on friday". ``needs`` says that "need a" is enough: "need a router" may be
        about the internet."""
        at = self._spot((word,))
        if at is None or not around.never.isdisjoint(self._words):
            return False
        verbs = _BORROW | _NEED if needs else _BORROW
        return _asked_for(self._words[:at], verbs) and self._fits(self._words[:at], self._words[at + 1 :], around, job)

    def _fits(self, before: tuple[str, ...], after: tuple[str, ...], around: Around, job: Job) -> bool:
        if not _known(tuple(word for word in before if word not in around.beside), around, self._asking, False):
            return False
        if _known(after, around, self._asking, True):
            return True
        links = [at for at, word in enumerate(after) if word in ("to", "for")]
        for at in links[:LINKS]:
            if not _known(after[:at], around, self._asking, False):
                return False
            # The time may stand after the job: "to cut plywood tomorrow".
            if job(" ".join(word for word in after[at + 1 :] if not (self._asking and word in _TIME))):
                return True
        return False

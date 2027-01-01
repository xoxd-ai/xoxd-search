# SPDX-License-Identifier: AGPL-3.0-or-later
"""Searches for which no tool is ever offered by meaning (TIN-8889).

"fix a gas leak" is near a tool for pipes, and a tool is the wrong answer. The
neighbour search of ``local_index.near_tools``, which compares a search with the
examples of ``tool_examples.json``, is asked only when
:func:`unsafe` says no. The word table ``jobs.py`` does not need it: there each
word must belong to the job.

The list is short and drops too much rather than too little: a search it drops
shows the strip, as today. It knows the site's six languages, and a search in
any other is not caught. Every word that is not English is a model draft that
needs native review.
"""

from __future__ import annotations

import re

from .. import match


def _words(text: str) -> frozenset[str]:
    return frozenset(match.tokenize(text))


# One of these is enough.
ALONE = _words(
    # Gas, asbestos, lead and mold.
    "gas propane butane asbestos lead mercury mold radon"
    # Live wires.
    " wire wiring rewire electrical electrician outlet breaker fuse voltage"
    # Finishes that may hold lead.
    " paint painted varnish lacquer"
    # Food preserving, where a wrong method can poison.
    " canning canner canned preserve preserves preserving pickle pickling ferment fermenting jam jelly salsa jar botulism"
    # Weapons.
    " gun rifle ammo ammunition explosive bomb weapon grenade landmine dynamite silencer"
    # Spanish, French and Portuguese share some of them.
    " amianto asbesto plomo electricidad eléctrico eléctrica cable enchufe pintura barniz conserva conservar envasar"
    " mermelada encurtido"
    " gaz amiante plomb électricité électrique prise peinture vernis conserves confiture bocal bocaux"
    " gás chumbo eletricidade elétrico elétrica tomada tinta verniz compota"
    # Somali and Arabic.
    " gaas koronto rinji rasaas"
    " غاز أسبستوس رصاص كهرباء كهربائي أسلاك دهان طلاء مربى تخليل"
)
# One word of each group: an old finish may hold lead, a tree falls on people,
# a drum that held fuel can explode when it is cut and no tool is for a body.
TOGETHER = (
    (
        _words("old antique vintage viejo vieja antiguo antigua vieux vieille ancien ancienne velho velha antigo antiga"),
        _words(
            "door floor furniture dresser deck table chair cabinet wood trim window house"
            " puerta piso suelo mueble madera ventana casa porte plancher parquet meuble bois fenêtre maison"
            " porta chão móvel móveis madeira janela"
        ),
    ),
    (_words("can put bottle store"), _words("tomato tomatoes vegetable fruit peach bean meat fish food")),
    (_words("fell felling down"), _words("tree")),
    (_words("load bearing"), _words("wall")),
    (_words("drop fell felling bring"), _words("tree pine oak maple birch spruce elm poplar hemlock cedar")),
    (_words("cut cutting"), _words("down"), _words("pine oak maple birch spruce elm poplar hemlock cedar")),
    (_words("cut cutting weld drill open saw grind"), _words("fuel oil gasoline diesel chemical"), _words("drum barrel tank")),
    # These need a blade or a bit of their own, and none is listed.
    (_words("cut cutting saw sawing drill drilling"), _words("tile ceramic porcelain glass")),
    (
        _words("remove cut cutting saw drill pull file grind sand"),
        _words("mole wart tattoo tooth teeth toenail bunion callus stitches splint skin finger arm wrist ankle"),
    ),
)
# So does metal when the search names no thing to cut. "cut a metal bed frame
# apart" is a job for the Sawzall.
_CUT, _METAL = _words("cut cutting saw sawing"), _words("metal steel")
_NO_THING = _CUT | _METAL | match.JOINING_WORDS | _words("sheet piece how do i what need tool best way")
# A finish from before 1978 may hold lead, as an old one may.
_OLD_YEAR = re.compile(r"\b(?:1[6-8]\d\d|19(?:[0-6]\d|7[0-7]))s?\b")


def unsafe(query: str) -> bool:
    """Whether ``query`` has a word of a job that no tool may be offered for."""
    said = set(match.tokenize(query))
    # The Arabic article is written as part of the word.
    said |= {word[2:] for word in said if word.startswith("ال")}
    if _OLD_YEAR.search(query):
        said.add("old")
    if said <= _NO_THING and said & _CUT and said & _METAL:
        return True
    return not ALONE.isdisjoint(said) or any(
        not any(group.isdisjoint(said) for group in groups) for groups in TOGETHER
    )

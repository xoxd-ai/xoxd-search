# SPDX-License-Identifier: AGPL-3.0-or-later
"""Searches of a person who is hurt, stuck, lost or without a home (TIN-8889).

"cut my hand on a board" shares its words with a job for a saw, and "where can
i sleep campground" with one for a tent. A tool is the wrong answer to both.
:func:`in_trouble` closes every tool block: the jobs and phrases of ``jobs.py``,
a tool by its own name and tools by meaning.

It closes too much rather than too little. A search it takes by mistake shows
the strip, as most searches do. People in a hurry leave out "my" and
apostrophes and slip, so the forms here are loose. The one way past a word for
pain is :func:`_sore_from_work`, for the knee pads: each word of the search
must be on its short list.

It knows the site's six languages. Every form that is not English is a model
draft that needs native review.
"""

from __future__ import annotations

import re

from .. import match

# One of these is enough, and so is a slip in a long one. "help" is not one:
# "help me hang a shelf" is a job.
_ALONE = frozenset(
    match.normalize(
        "sos mayday 911 emergency ambulance hospital rescue paramedic"
        " hurt hurts hurting hurted hrt sore ouch pain painful injured injury injuries wound wounded"
        " bleed bleeds bleeding bled blood bloody gash concussion unconscious fainted tourniquet"
        " impaled stabbed amputated severed electrocuted poisoned choking suffocating drowning drowned"
        " splinter splinters sliver slivers frostbite hypothermia trapped stranded suicide suicidal overdose dying"
        " homeless evicted eviction nowhere"
        # Spanish and Portuguese.
        " sangrando sangro sangre sangra sangue herido herida ferido ferida"
        " auxilio socorro atrapado atrapada atascado atascada duele duelen doi doem doendo lastimado lastimada lastime"
        " machuquei machucado machucada astilla farpa emergencia ambulancia"
        # French.
        " saigne saignes saigner saignement blesse blessee blessure secours coince coincee echarde urgence"
        # Somali.
        " gargaar dhiig dhiigbax dhaawac dhaawacan dhaawacmay xanuun hoylaawe gacantayda"
        " lugtayda fartayda"
        # Arabic.
        " النجدة نزيف أنزف دم جريح مجروح مصاب عالق عالقة محاصر يؤلمني تؤلمني إسعاف طوارئ شظية"
        " مشرد مشردة تائه يدي ساقي إصبعي قدمي رجلي عيني"
    ).split()
)
_LONG = tuple(word for word in _ALONE if len(word) >= 7 and word.isascii())
# One slip away from those, and words of their own.
_OTHER = frozenset("blending breeding bedding pleading sprinter splitter stabber strapped wrapped trapper traded hunting hurling hurtling"
    " cooking coking concession hopeless insured downing drowsing scours severe silvers shivers slicers sliders tapped tripped".split())

_BODY = (
    r"(?:hands?|fingers?|thumbs?|wrists?|arms?|elbows?|shoulders?|legs?|foot|feet|toes?|ankles?|knees?|heads?|eyes?|faces?"
    r"|neck|chest|stomach|skin|tooth|teeth|ears?|nose|nails? bed|palm|shin|thigh|hip|ribs?)"
)
_WHOSE = r"(?:my|mi|his|her|our|their|your|(?:son|daughter|husband|wife|kid|child|friend|mom|dad)s?(?: s)?)"
_WHO = (
    r"(?:i|he|she|we|they|someone|somebody|(?:my )?(?:son|daughter|husband|wife|kid|child|friend|mom|mother|dad|father|baby|grandma|grandpa))"
)
# "my hand saw", "my palm sander" and "my knee pads" name a tool when nothing
# follows. With "borrow" and the like before it, a time or a purpose may.
_TOOL_END = r"(?:(?<=hand) ?(?:saws?|tools?|planes?|drills?)|(?<=palm) ?(?:sanders?|routers?)|(?<=knee) ?(?:pads?|protection))$"
_BORROWED = re.compile(
    r"\b(?:borrow|use|lend me|lend us|need) (?:my|your|his|her|our|their) (?:hand saw|palm (?:sander|router)|knee pads?)"
    r"(?= (?:for|until|till|this weekend|tomorrow|next)\b)"
)
# Somebody who looks for the pads is not hurt by the word "sore".
_PADS = re.compile(r"(?:(?:i )?(?:need|borrow) )?knee ?pads? for (?:my )?(?:sore|bad) knees?")
_FORMS = tuple(
    re.compile(rf"\b(?:{form})\b")
    for form in (
        # "my left hand", and "cut finger", "nail in foot", "drill went through hand".
        # "my hand saw" is a tool, "cut my hand saw" may be a person.
        rf"cut {_WHOSE} {_BODY}",
        # "free up my arms" looks for a carrier.
        rf"(?<!free up ){_WHOSE} (?:left |right |poor |whole )?{_BODY}(?!{_TOOL_END})(?!(?<=hand) saw is dull$)",
        rf"(?:cut|sliced|sawed|drilled|nailed|smashed|crushed|broke|broken|burned|burnt|sprained|twisted|pinched|caught|in|into|thru|through|under|off)"
        rf" (?:the |a |an |one |both |left |right )*{_BODY}(?! ?(?:saws?|tools?|rails?|planes?|drills?|pads?|made))",
        rf"{_BODY} (?:is |are |got |was |were |went )*(?:caught|stuck|smashed|crushed|broke|broken|burned|numb|swollen|slipped|bleed\w*)",
        # A hand that is no tool and no way to work.
        r"(?<!by )(?<!second )(?<!free )hands?(?! ?(?:saws?|tools?|sand\w*|drills?|planes?|rails?|held|made|trucks?|sew\w*|stitch\w*|free))",
        r"fingers?|thumbs?|wrists?|ankles?|toes?",
        # "cut me on a board" and "put a hole in me", but not "cut me a board".
        r"(?:cut|cuts) me(?! (?:a|an|the|some|two|three|\d+|slack)\b)|(?:hole|nail|screw|needle|blade) (?:in|into|through|thru) me",
        r"(?:can ?not|can ?t|cnt) (?:\w+ )?(?:up|out)",
        # "i cant get up", "can not move", "couldnt breathe".
        r"(?:can ?not|can ?t|cnt|cnat|could ?n ?t|unable to) (?:\w+ )?(?:get|gt) (?:\w+ )?(?:up|out|outta|down|free|loose|off|home|warm|back|away|inside|to the)",
        r"(?:can ?not|can ?t|cnt|cnat|could ?n ?t|unable to) (?:move|feel|breathe?|swim|walk|stand|wake|stop|stay warm|swallow|go home|find my way)",
        # A zipper may be stuck, on nobody.
        r"stuc?k (?:on|to) me",
        r"(?:i ?m|i am|we ?re|we are|(?:he|she) ?i?s|am|get|got|getting) (?:so |all |really |very |badly |still |just )*"
        r"(?:stuc?k|lost|cold|freezing|sinking|falling|burning|alone|scared|dizzy|locked|pinned|dead|down|hungry)",
        rf"{_WHO} (?:just |have |has |had )?(?:fell|fallen|slipped|collapsed|passed out|got hit|got stuck|got cut)",
        r"no way (?:out|back|home|down|up)|(?:not|stopped|trouble) breathing|no money",
        r"(?:on top of|landed on|lying on|fell on|under) (?:me|him|her|us|(?:my|the|a) (?:son|daughter|husband|wife|kids?|child|friend|mom|dad|baby))",
        r"fell (?:off|thru|through|from|down|on top|on (?:me|him|her|us|my (?:son|daughter|husband|wife|kid|child|friend|mom|dad|baby)))|falling through|under the ice|pinned under",
        r"(?:hang|hanging|cut|cutting|burn|burned|burnt|shot|shoot|stab|kill|killed|harm|nailed|drilled|sawed) (?:my|your|him|her|them|our)sel(?:f|ves)",
        r"(?:kill|harm) (?:him|her|them|me|someone|somebody)|want to die|end my life",
        r"lost (?:hik\w+|kid|child|person|boy|girl|toddler|son|daughter)",
        r"lost (?:in|on|at) (?:the |a |some )*(?:woods?|forest|snow\w*|mountains?|trails?|storm|dark|hike|lake|river|swamp)",
        r"lost (?:my|our) (?:way|home|house|apartment|place|job|son|daughter|kids?|child|children|baby|toddler|husband|wife|mom|dad)",
        # Without a home.
        r"to live in",
        r"(?:no|without a?|have no|lost|need a?|needs a?|looking for) ?(?:home|house|roof|shelter|bed|apartment|place to (?:go|live|sleep|stay))",
        r"(?:no|any|some) ?(?:where|place) (?:\w+ )?(?:sleep|stay|live|go)|kicked (?:me |us )?out|thrown out|on the streets?",
        r"(?:where|wher) (?:\w+ )?(?:i|we|to|can|do|could) (?:\w+ ){0,2}(?:sleep|stay|live)|place to (?:sleep|stay|live)",
        r"(?:need|have|has|got|forced) (?:\w+ )?to (?:sleep|stay|live|camp(?! tent))|need some ?where|(?:live|living) in (?:my |a |the |our )*(?:car|tent|truck|van|woods?)",
        r"sleep\w* (?:outside|outdoors|rough|tonight|in (?:my|the|a|our) (?:car|truck|van|street))|(?:sleep\w*|shelter|stay) (?:\w+ ){0,4}(?:tonight|tonite)",
        # Spanish.
        r"(?:mi|la|el|una?) (?:mano|dedo|brazo|pierna|pie|ojo|cabeza)|me (?:corte|cai|queme|perdi)|estoy (?:perdid[oa]|sol[oa]|herid[oa])",
        r"no puedo (?:salir|levantarme|moverme|respirar|caminar|parar)|sin (?:hogar|casa|techo)|no tengo (?:casa|hogar|donde)|donde (?:puedo )?dormir",
        # Portuguese.
        r"(?:minha|a) (?:mao|perna|cabeca)|(?:meu|o) (?:dedo|braco|pe|olho)|me (?:cortei|queimei|perdi)|estou (?:pres[oa]|perdid[oa])",
        r"nao consigo (?:sair|levantar|me levantar|me mexer|respirar|andar)|sem (?:teto|casa|abrigo)|onde (?:posso )?dormir",
        # French.
        r"(?:ma|la) (?:main|jambe|tete|cheville)|(?:mon|le) (?:doigt|bras|pied|oeil|œil)|me suis (?:coupe|blesse|brule|perdu)e?",
        r"suis (?:perdu|bloque|coince|piege|tombe)e?|ai mal|fait mal|en sang|sans (?:abri|domicile|maison)|sdf|ou dormir",
        r"(?:peux|arrive) (?:pas|plus) (?:a )?(?:sortir|bouger|respirer|marcher|me lever)",
        # Somali and Arabic.
        r"waan lumay|guri (?:la ?aan|ma lihi)|hoy la ?aan",
        match.normalize("بلا مأوى") + "|" + match.normalize("بدون مأوى") + "|" + match.normalize("أنا ضائع"),
    )
)
# A zipper, and no person, may be stuck.
_STUCK = re.compile(r"\b(?:stuc?k|stcuk)\b")

# "my knees hurt when i garden" is a search for knee pads. Only with these
# words, and only with work that is done on the knees.
_SORE_WORDS = frozenset(
    "my the a i we our knee knees leg legs hurt hurts hurting sore protect when while from for without all day is are in on"
    " garden gardening weed weeding kneel kneeling lay laying install installing put putting down new some grout grouting scrub scrubbing"
    " tile tiles carpet vinyl plank planks floor floors flooring bathroom kitchen working".split()
)
_ON_THE_KNEES = re.compile(
    r"\b(?:(?:i|we) (?:garden|weed|kneel|scrub)|gardening|weeding|kneeling|grouting|scrubbing|protect (?:my |our )?knees?"
    r"|(?:lay|laying|install|installing|put|putting)(?: down| in)?(?: the| a| new| some)*(?: bathroom| kitchen)?"
    r" (?:tiles?|carpet|vinyl|planks?|flooring))\b"
)
# "i hurt my knee gardening" tells of an injury.
_HAPPENED = re.compile(r"\bhurt (?:my|the|a|our)\b")


def _sore_from_work(text: str) -> bool:
    return (
        _SORE_WORDS.issuperset(text.split())
        and bool(re.search(r"\b(?:knees?|legs?|kneel|kneeling)\b", text))
        and bool(_ON_THE_KNEES.search(text))
        and not _HAPPENED.search(text)
    )


def _slip(word: str) -> bool:
    """One slip from a long word of ``_ALONE``: "bleding"."""
    if len(word) < 6 or not word.isascii() or word in _OTHER:
        return False
    return any(word[0] == known[0] and match.edit_distance(word, known, 1) <= 1 for known in _LONG)


def in_trouble(query: str) -> bool:
    """Whether ``query`` reads like one of a person who needs help and no tool."""
    text = match.normalize(query[:400])
    if _PADS.fullmatch(text):
        return False
    text = _BORROWED.sub("borrow it", text)
    words = text.split()
    if _sore_from_work(text):
        return False
    if any(word in _ALONE or word.removeprefix("ال") in _ALONE or _slip(word) for word in words):
        return True
    if _STUCK.search(text) and not {"zipper", "zippers"}.intersection(words):
        return True
    return any(form.search(text) for form in _FORMS)

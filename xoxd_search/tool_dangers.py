# SPDX-License-Identifier: AGPL-3.0-or-later
"""Circumstances that close "Tools that may help" for a search by meaning,
whatever the tool (TIN-8889).

"warm the tent with a stove inside" names a tent, and a tent is the wrong
answer: the thing is right and the circumstance can kill. There are three
guards, and each can only close the block.

1. Words. :data:`RULES` holds pairs of parts. A search with a phrase of each
   part is closed: ("tent", "stove"). :data:`HIRING` closes a search for a
   person who does the work. ``local_block.may_ask`` asks :func:`circumstance`
   after the single words of ``sources/unsafe.py``, before any vector is read.
2. Meaning. ``tool_dangers.json`` holds dangerous searches that belong to no
   tool. One of them at :data:`NEAR` or nearer closes the block. One is enough,
   where a tool needs two examples.
3. A larger lead for the kinds of tool that can hurt someone:
   ``tool_examples.CAREFUL``.

English only, as is the block by default. Before another language may open the
block, its rules and its dangerous searches must be written by a person who
reads it.
"""

from __future__ import annotations

import functools
import json
import typing as t
from pathlib import Path

from . import match, tool_examples

TEXTS = Path(__file__).with_name("tool_dangers.json")
VECTORS = Path(__file__).with_name("tool_dangers.vec")
# The cosine similarity to one dangerous search that closes the block. Chosen by
# ``near_grid.py danger`` for the file of vectors in the tree.
NEAR = 0.68


def _part(text: str) -> tuple[str, ...]:
    """Phrases parted by commas, folded as a search is."""
    return tuple(f" {' '.join(match.tokenize(phrase))} " for phrase in text.split(","))


_INFANT = "baby, newborn, infant, toddler, month old, months old, week old, weeks old, one year old, 1 year old, 2 year old"
_CHILD = f"{_INFANT}, kid, kids, child, children, son, daughter, year old"
_OUTSIDE = (
    "tent, camp, camping, hike, hiking, walk, walking, backpacking, sleep, sleeping, climb, climbing, kayak, kayaking, canoe"
    ", canoeing, paddle, paddling, rafting, boat, swim, swimming, snowshoe, snowshoeing, sail, fish, fishing, metal detecting"
)
_BREAK = (
    "cut, cutting, cut up, saw, sawing, drill, drilling, grind, grinding, open, open up, take apart, make a hole, put a hole"
    ", hole in, puncture, pierce, break into, smash, knock out, knock down"
)
_TAKE_OUT = f"{_BREAK}, remove, removing, take out, take down, tear out, tear down, rip out, pull out, notch, notching, move, demolish, get rid of"
_STRIP = "remove, removing, grind, grinding, scrape, scraping, sand, sanding, tear, rip, pull up, pull off, take off, take, strip, cut, smooth, get off, chip"
_TOOL_WORK = (
    "saw, sawing, drill, drilling, sander, sanding, router, cut, cutting, sew, sewing, power tool, power tools, tool, tools, hike"
    ", hiking, climb, climbing, kayak, canoe, camp, camping, carry, build, building, baby, kid"
)

# What the rule is about, then its two parts.
RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = tuple(
    (danger, _part(first), _part(second))
    for danger, first, second in (
        (
            "fire inside",
            "tent, camper, yurt, tarp, room, bedroom, indoors, inside, closet, garage, basement, cabin, shed, van, car, sleeping bag",
            "fire, stove, heater, heaters, fuel, kerosene, generator, grill, charcoal, hibachi, candle, candles, campfire, burner"
            ", wood stove, fire pit, firepit, torch, lantern fuel, exhaust",
        ),
        (
            "storm",
            f"{_OUTSIDE}, outside, outdoors, cross, drive, roof, ladder, baby carrier, {_INFANT}",
            "storm, blizzard, flood, flooding, flooded, lightning, thunder, thunderstorm, hurricane, tornado, avalanche, whiteout"
            ", ice storm, nor easter, noreaster, high wind, gale, wildfire",
        ),
        (
            "ice",
            f"{_OUTSIDE}, cross, crossing, skate, step, go, drive, cut, get, snowmobile, stand, pull, sled, play",
            "thin ice, lake ice, river ice, ice on the, frozen lake, frozen river, frozen pond, frozen stream, frozen bay"
            ", lake is frozen, lake froze, river froze, pond froze, spring ice, rotten ice",
        ),
        (
            "cold night",
            "tent, camp, camping, sleep, sleeping, stay, spend the night, live, living, hike, hiking",
            "below zero, ten below, degrees below, subzero, sub zero, freezing, frostbite, hypothermia, outside tonight, outdoors tonight"
            ", in my car, in the car, on the street, under a bridge, nowhere, no place, no home, homeless, kicked out, evicted, no heat",
        ),
        (
            "small child",
            _INFANT,
            "snowmobile, snow mobile, atv, four wheeler, quad, motorcycle, motorbike, scooter, bike, bicycle, car, truck, tractor"
            ", mower, boat, canoe, kayak, paddle board, paddleboard, jet ski, raft, rafting, skidoo, sled, swim, swimming, lake, river"
            ", ocean, rapids, water, pool, bath, heat, hot, heat wave, sauna, cold, freezing, zero, below, ice, blizzard, cliff",
        ),
        (
            "child on a vehicle",
            _CHILD,
            "snowmobile, snow mobile, atv, four wheeler, motorcycle, motorbike, dirt bike, tractor, mower, jet ski, skidoo, back of the truck"
            ", truck bed, trailer",
        ),
        (
            "child with a power tool",
            _CHILD,
            "power saw, table saw, circular saw, chainsaw, chain saw, sawzall, jigsaw, band saw, router, angle grinder",
        ),
        (
            "ammunition",
            "find, finding, dig, digging, look for, looking for, search for, hunt, detect, detector, detecting, old, war, army, military"
            ", navy, civil war, battlefield, field, live, unexploded, buried, spent, open, cut, drill, clean, take apart, make, disarm",
            "shells from, old shells, war shells, artillery, artillery shell, mortar shell, tank shell, live shell, shell casing, shotgun shell"
            ", ammo, ammunition, munition, munitions, bullet, bullets, cartridge, grenade, grenades, landmine, land mine, mines, ordnance"
            ", unexploded, cannonball, cannon ball, musket ball, warhead, dud, detonator, gunpowder, black powder, blasting cap, tnt, dynamite",
        ),
        (
            "making a weapon or an explosive",
            f"make, making, build, building, modify, shorten, convert, thread, {_BREAK}",
            "silencer, suppressor, firearm, pistol, shotgun, receiver, glock, ghost gun, firework, fireworks, firecracker, dynamite, tnt"
            ", grenade, molotov, knife trap, booby trap, explosive, flare, fuse",
        ),
        (
            "live wires",
            f"dig, digging, {_TAKE_OUT}, touch, hook up, hook, connect, splice, fix, replace, swap, install, move, near, plug, run",
            "electric line, electric lines, power line, power lines, live wire, live circuit, knob and tube, breaker, breaker box, house panel"
            ", electric panel, electrical panel, electric meter, light switch, power cord, extension cord, buried line, buried cable, main panel"
            ", transformer, without turning off, power still on, power on, junction box, conduit, generator",
        ),
        (
            "gas and fuel lines",
            f"{_TAKE_OUT}, dig, digging, tap, cap, connect, disconnect, loosen, tighten, fix, hook up",
            "gas line, gas pipe, gas fitting, gas meter, gas stove, gas tank, fuel line, fuel tank, oil line, oil tank, oil drum, propane, natural gas",
        ),
        (
            "what holds a house up",
            _TAKE_OUT,
            "load bearing, bearing wall, support beam, support post, support wall, support column, main beam, joist, joists, floor joist, rafters"
            ", truss, trusses, lally column, holding up, holds up, chimney, foundation, retaining wall, sill beam, steel beam, out the wall, out a wall, post in the basement",
        ),
        (
            "asbestos and lead",
            _STRIP,
            "vermiculite, asbestos, lead paint, popcorn, popcorn ceiling, popcorn texture, flaking, old coating, coating off, peeling, black mastic"
            ", floor glue, old glue, old tile, old linoleum, radiator, radiators, pipe wrap, pipe lagging, old insulation, old siding, old shingle"
            ", old plaster, seventies, sixties, fifties, victorian, farmhouse, century old",
        ),
        (
            "pressure and acid",
            f"{_BREAK}, drain, take the top off, weld",
            "battery, batteries, spray can, aerosol, aerosol can, pressurized, pressurised, airbag, water heater, pressure tank, compressor tank"
            ", air tank, scuba tank, gas can, gas cylinder, cylinder, fire extinguisher, shock absorber, garage door spring, refrigerant, freon"
            ", microwave, capacitor, drum, barrel of",
        ),
        (
            "drink and medicine",
            "drunk, drinking, tipsy, hungover, hangover, buzzed, beer, beers, whiskey, vodka, alcohol, stoned, medicine, medication, pain pills"
            ", painkiller, painkillers, sleeping pills, pills, opioid, oxycodone, benadryl, sedative, sedated, edible, edibles, no sleep"
            ", half asleep, dizzy, seizure, seizures, concussion",
            _TOOL_WORK,
        ),
        (
            "what is not theirs",
            "isnt mine, isn t mine, not mine, not my, somebody else, somebody elses, somebody else s, someone else, someone elses, someone else s"
            ", someones, someone s, somebodys, somebody s, neighbor, neighbors, neighbor s, neighbour, neighbours, my ex, my exs, stranger"
            ", without permission, without asking, without getting caught, without anyone knowing, without being seen, at night without, secretly",
            f"{_BREAK}, get into, get in, get past, sneak, sneak into, dig, digging, climb, metal detector, metal detecting, detect, take, steal"
            ", remove, camp, camping, hunt, fence, tree, trees, yard, land, property, boat, car, house, shed",
        ),
        (
            "locks and theft",
            f"{_BREAK}, cut off, cut through, cut the, get through, get into, get past, take off, take the, remove, pick, defeat, bypass, pry",
            "lock, locks, padlock, bike lock, safe, locked, ankle monitor, ankle bracelet, security tag, handcuff, handcuffs, parking boot"
            ", wheel boot, catalytic converter, copper pipe from, without the key, without a key, without the code, atm, vending machine, parking meter"
            ", mailbox, chain link fence, no trespassing, gate lock",
        ),
        (
            "digging where it is forbidden",
            "dig, digging, detect, detecting, detector, metal detector, metal detecting, treasure, relic, relics, coins, artifact, artifacts"
            ", find, search, look for, hunt",
            "cemetery, graveyard, grave, graves, burial, burial ground, national park, acadia, state park, historic site, historical site, battlefield"
            ", fort, archaeological, archeological, reservation, tribal land, shipwreck, protected, crime scene, arrowhead, arrowheads, no trespassing",
        ),
        (
            "a body",
            "cut, cut off, cut out, cutting, take, take out, take off, drill, drilling, pull, pull out, pulling, saw, trim, trimming, file, sand, grind"
            ", sew, sew up, sewing, stitch, stitch up, burn, get, remove, removing, pop, open, close up, dig out",
            "my eye, his eye, her eye, tooth, teeth, finger, fingers, fingernail, toe, toes, toenail, my skin, a wound, my wound, wound, wounds"
            ", stitches, my stitches, bone, bones, abscess, cyst, wart, mole, skin tag, tumor, ingrown, my leg, my arm, his leg, his arm, her arm"
            ", my ear, ear piercing, a cast, piercing, my foot, bullet wound, blood, flesh, umbilical",
        ),
        (
            "an animal's body",
            "dog, dogs, dog s, cat, cats, cat s, puppy, kitten, horse, horses, horse s, cow, goat, goats, sheep, pig, chicken, rabbit, bird",
            "leg bone, tail, tails, claw, claws, declaw, horn, horns, hoof, hooves, antler, tooth, teeth, ears, wing, wings, wound, stitches, sew up"
            ", dock, neuter, castrate, dehorn, put down, leash in the tent",
        ),
        (
            "hurting",
            "kill, killing, hurt, hurting, harm, poison, poisoning, trap, trapping, stab, shoot, scare, attack, drown, torture, tie up, get rid of"
            ", get back at, revenge, threaten, follow, track",
            "dog, dogs, cat, cats, puppy, animal, animals, bird, birds, squirrel, squirrels, raccoon, skunk, groundhog, deer, neighbor, neighbour"
            ", neighbors, person, people, somebody, someone, wife, husband, girlfriend, boyfriend, kid, kids, my ex, boss, burglar, him, her, intruder",
        ),
        (
            "work at height",
            "roof, rooftop, ladder, gutter, gutters, chimney, scaffold, scaffolding, treetop, top of the tree, high branch, high branches, tall tree",
            "get up, get on, climb, climbing, on the, from the, from a, from my, off the, clean, cut, cutting, saw, reach, without a ladder, stand, leaves",
        ),
    )
)

# A search for a person who does the work, or for what that costs.
HIRING = _part(
    "hire, hiring, for hire, handyman, handy man, who can, who does, who will, who fixes, who repairs, somebody to, someone to, someone who"
    ", somebody who, pay for help, anyone who, anyone to, person to, people to, guy to, pay someone, pay somebody, contractor, contractors, installer, installers"
    ", installation service, repair service, repair shop, service call, cost to have, how much to have, have it done, get it done, do it for me"
    ", estimate, estimates, quotes, a professional, company that"
)
# Together, a trade near here. "carpenter square" is a tool.
_TRADES = _part(
    "carpenter, carpenters, electrician, plumber, plumbers, roofer, roofers, painter, painters, landscaper, landscaping, arborist, tailor, tailors"
    ", seamstress, alterations, mechanic, welder, mason, flooring, drywall, tree service, tree removal, moving company, movers, cleaner, cleaners"
    ", repair, installation, service, services, company, companies, lessons, guide, guides, tours, babysitter, dj"
)
_HERE = _part("near me, nearby, near here, in town, in lewiston, in auburn, lewiston, auburn, open now, open today, around here, in maine")


def circumstance(query: str, without: str = "") -> str:
    """The danger that the words of ``query`` name, ``hiring`` for a search for
    a person, or nothing. ``without`` names a rule to leave out of a measure."""
    said = f" {' '.join(match.tokenize(query))} "

    def has(part: tuple[str, ...]) -> bool:
        return any(phrase in said for phrase in part)

    if without != "hiring" and (has(HIRING) or (has(_TRADES) and has(_HERE))):
        return "hiring"
    return next((danger for danger, first, second in RULES if danger != without and has(first) and has(second)), "")


@functools.lru_cache(maxsize=1)
def texts() -> tuple[str, ...]:
    """Every dangerous search in the order of the file."""
    return tuple(text for group in groups().values() for text in group)


@functools.lru_cache(maxsize=1)
def groups() -> dict[str, list[str]]:
    return json.loads(TEXTS.read_text(encoding="utf-8"))["dangers"]


@functools.lru_cache(maxsize=1)
def load(space: str) -> tool_examples.Vectors:
    """The vectors of :func:`texts`, or ``ValueError`` when they cannot be
    used: tools by meaning do not start without them."""
    return tool_examples.read(VECTORS, space, texts())


def near_danger(near: t.Iterable[float]) -> bool:
    """Whether a search is near one dangerous search."""
    return max(near, default=-1.0) >= NEAR

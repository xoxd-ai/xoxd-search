# SPDX-License-Identifier: AGPL-3.0-or-later
"""The home page stage: the words and data the sign-in theme carries (TIN-9053).

Jess, December 10, 2026 (TIN-9053): the search home page takes the sign-in
look, with the phonetic line, the translate control, the heron and the photo
credit. Every string here is copied byte for byte from the sign-in theme's
catalogue, xoxd-ai/xoxd.ai ``05800d19feb562652fc65e791a8c1898fe722084``,
``keycloak/i18n/catalogue.mjs``: ``order``, ``locales``, ``phonetic`` and the
keys ``translate.action``, ``translate.speaks``, ``translate.choose``,
``wordmark.pause``, ``credit.falls`` and ``credit.photo`` of ``source`` and
``messages``. No sentence is written here.

``SLIDES`` is the sign-in's rotating set, ``SLIDES`` in
``keycloak/themes/xoxd/login/resources/js/xoxd.js`` at the same commit, in
its order. Jess, December 10, 2026 (TIN-9053): "The sign-in set, as is". The
sign-in loads five of the six from images.unsplash.com. This page loads
nothing from another host, so the image carries the bytes Unsplash served
for the sign-in's own address of each one, at its two widths (1920 and 1000
pixels, quality 70), fetched on December 10, 2026. ``theme/img/NOTICE``
names each file.

``context`` picks the page's words from the interface locale and lists the
languages the translate control may offer: the six, in catalogue order, that
the deploy's SearXNG has as interface locales. SearXNG at the pin has no
Somali interface, so Somali is in the phonetic line and not in the control.
It imports nothing from ``searx``.
"""

from __future__ import annotations

from collections.abc import Iterable

# The order of the phonetic line and the translate control.
ORDER = ["en", "so", "fr", "pt", "ar", "es"]

# Each language's own name and direction.
LOCALES = {
    "en": {"endonym": "English", "dir": "ltr"},
    "so": {"endonym": "Soomaali", "dir": "ltr"},
    "fr": {"endonym": "Français", "dir": "ltr"},
    "pt": {"endonym": "Português", "dir": "ltr"},
    "ar": {"endonym": "العربية", "dir": "rtl"},
    "es": {"endonym": "Español", "dir": "ltr"},
}

# translate.action, translate.speaks and translate.choose.
TRANSLATE = {
    "en": {"action": "Translate page", "speaks": "xoxd.ai speaks English", "choose": "Choose a language"},
    "so": {"action": "Turjun bogga", "speaks": "xoxd.ai wuxuu ku hadlaa Af-Soomaali", "choose": "Dooro luqad"},
    "fr": {"action": "Traduire la page", "speaks": "xoxd.ai parle français", "choose": "Choisir une langue"},
    "pt": {"action": "Traduzir a página", "speaks": "xoxd.ai fala português", "choose": "Escolher uma língua"},
    "ar": {"action": "ترجمة الصفحة", "speaks": "xoxd.ai يتحدث العربية", "choose": "اختر لغة"},
    "es": {"action": "Traducir la página", "speaks": "xoxd.ai habla español", "choose": "Elegir un idioma"},
}

# wordmark.pause: the name of the button that pauses every moving thing.
PAUSE = {
    "en": "xoxd.ai, pause animation",
    "so": "xoxd.ai, haki dhaqdhaqaaqa",
    "fr": "xoxd.ai, mettre l’animation en pause",
    "pt": "xoxd.ai, pausar a animação",
    "ar": "xoxd.ai، إيقاف الحركة مؤقتًا",
    "es": "xoxd.ai, pausar la animación",
}

# credit.falls: the photo credit.
CREDIT = {
    "en": "The Falls and Old Man, Auburn and Lewiston, Maine. Tichnor Brothers Collection, Boston Public Library, public domain.",
    "so": "“The Falls and Old Man”, Auburn iyo Lewiston, Maine. Ururinta Tichnor Brothers, Boston Public Library. Sawirkani xuquuq daabacaad ma leh.",
    "fr": "«\u00a0The Falls and Old Man\u00a0», Auburn et Lewiston, Maine. Collection Tichnor Brothers, Boston Public Library, domaine public.",
    "pt": "«The Falls and Old Man», Auburn e Lewiston, Maine. Coleção Tichnor Brothers, Boston Public Library, domínio público.",
    "ar": "«The Falls and Old Man»، أوبرن ولويستون، ولاية مين. مجموعة Tichnor Brothers، مكتبة بوسطن العامة، ملكية عامة.",
    "es": "«The Falls and Old Man», Auburn y Lewiston, Maine. Colección Tichnor Brothers, Boston Public Library, dominio público.",
}

# credit.photo: the credit of an Unsplash slide. {0} is the photographer and
# {1} Unsplash, each a link (the Unsplash guidelines).
CREDIT_PHOTO = {
    "en": "Photo by {0} on {1}",
    "so": "Sawirka waxaa qaaday {0}, waxaana laga helay {1}",
    "fr": "Photo de {0} sur {1}",
    "pt": "Fotografia de {0} no {1}",
    "ar": "الصورة بعدسة {0} على {1}",
    "es": "Foto de {0} en {1}",
}

# The sign-in's referral tag on every Unsplash link.
UNSPLASH_UTM = "utm_source=xoxd&utm_medium=referral"
UNSPLASH = "https://unsplash.com/"

# The rotating set, in the sign-in's order. ``path`` is the Unsplash photo id,
# ``by`` and ``user`` the photographer. The falls is the one public domain
# picture, credited by credit.falls.
SLIDES = [
    {"path": "photo-1653778319142-9f9770acd03c", "by": "Thomas Dewey", "user": "kellybrookme"},
    {"path": "photo-1593132808462-578ca7a387d9", "by": "Mark McGregor", "user": "mmcgregor"},
    {"local": "great-falls-lewiston-1930s-1280.webp", "credit": "credit.falls"},
    {"path": "photo-1716488707773-ee0a81b424f5", "by": "Mark Raptapolus", "user": "mraptap"},
    {"path": "photo-1552316291-18b75845df4e", "by": "Laurynas Me", "user": "laurynasm"},
    {"path": "photo-1724770646663-2a806ed04ca4", "by": "Jisca Lucia", "user": "wanderlandjournal"},
]

# The page opens on the falls, which the markup already paints, so the first
# paint is one picture with scripts on or off. The cycle then runs in the
# sign-in's order from there.
FIRST_SLIDE = next(i for i, s in enumerate(SLIDES) if "local" in s)


def slide_files(slide: dict) -> tuple[str, str]:
    """The two files of a slide in theme/img: wide (1920) and narrow (1000).
    The falls has one file of 1280 pixels for both."""
    if "local" in slide:
        return slide["local"], slide["local"]
    return f"unsplash-{slide['path']}-1920.webp", f"unsplash-{slide['path']}-1000.webp"


def slides(code: str) -> list[dict]:
    """The set as the script reads it, its credits in the page's language."""
    out = []
    for slide in SLIDES:
        wide, narrow = slide_files(slide)
        row = {"wide": wide, "narrow": narrow}
        if "local" in slide:
            row["credit"] = CREDIT[code]
        else:
            row["by"] = slide["by"]
            row["profile"] = f"{UNSPLASH}@{slide['user']}?{UNSPLASH_UTM}"
        out.append(row)
    return out


# How a speaker of each language says "xoxd.ai", letter by letter, in IPA.
PHONETIC = {
    "en": ["ɛks", "oʊ", "ɛks", "diː", "dɑt", "eɪ", "aɪ"],
    "so": ["ħa", "o", "ħa", "da", "ˈɖibiʕ", "a", "i"],
    "fr": ["iks", "o", "iks", "de", "pwɛ̃", "a", "i"],
    "pt": ["ʃiʃ", "ɔ", "ʃiʃ", "de", "ˈpõtu", "a", "i"],
    "ar": ["ʔiks", "ʔoː", "ʔiks", "diː", "ˈnuqtˤa", "ʔeː", "ʔaːj"],
    "es": ["ˈekis", "o", "ˈekis", "de", "ˈpunto", "a", "i"],
}


def page_code(locale: str) -> str:
    """The catalogue language for a SearXNG interface locale: ``pt-BR`` is
    ``pt``. A locale outside the six is ``en``."""
    code = (locale or "en").replace("_", "-").split("-")[0].lower()
    return code if code in LOCALES else "en"


def context(locale: str, offered: Iterable[str], locked: bool = False) -> dict:
    """What index.html and theme/xoxd-stage.js need for one page.

    ``locale`` is the interface locale the page renders in, ``offered`` the
    interface locales the deploy accepts and ``locked`` whether the deploy
    locks the locale. ``english`` is true when the page's language is not one
    of the six, so its stage words are English and marked so."""
    code = page_code(locale)
    base = (locale or "en").replace("_", "-").split("-")[0].lower()
    accepted = set(offered)
    choices = [] if locked else [c for c in ORDER if c in accepted]
    return {
        "lang": code,
        "english": base != code,
        "credit": CREDIT[code],
        "data": {
            "lang": code,
            "current": code if base == code and code in choices else "",
            "order": ORDER,
            "locales": LOCALES,
            "translate": TRANSLATE,
            "pause": PAUSE[code],
            "phonetic": PHONETIC,
            "choices": choices,
            "slides": slides(code),
            "first": FIRST_SLIDE,
            "photo": CREDIT_PHOTO[code],
            "unsplash": f"{UNSPLASH}?{UNSPLASH_UTM}",
        },
    }

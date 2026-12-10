# SPDX-License-Identifier: AGPL-3.0-or-later
"""The home page stage: the words and data the sign-in theme carries (TIN-9053).

Jess, December 10, 2026 (TIN-9053): the search home page takes the sign-in
look, with the phonetic line, the translate control, the heron and the photo
credit. Every string here is copied byte for byte from the sign-in theme's
catalogue, xoxd-ai/xoxd.ai ``05800d19feb562652fc65e791a8c1898fe722084``,
``keycloak/i18n/catalogue.mjs``: ``order``, ``locales``, ``phonetic`` and the
keys ``translate.action``, ``translate.speaks``, ``translate.choose``,
``wordmark.pause`` and ``credit.falls`` of ``source`` and ``messages``. Its
SOURCES name where each came from. No sentence is written here.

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
        },
    }

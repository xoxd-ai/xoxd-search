# SPDX-License-Identifier: AGPL-3.0-or-later
"""Make this your search engine: the OpenSearch values and the guide page
(TIN-9053).

Jess, December 10 2026: "lets add simple step by step guides or one click
installs (if possible) to get our search to be a user's default search engine
for chrome, firefox. ideally a native click button, accept perms / default
installed."

No web page can set a browser's default search engine. A page can only
advertise an OpenSearch description, and each browser then lets the person
pick it in its own settings. ``GUIDES`` holds those steps, one browser each,
at most four steps. The one-click path is a browser extension
(``extensions/``), and its buttons show only when a store address is set:
``XOXD_FIREFOX_ADDON_URL`` and ``XOXD_CHROME_EXTENSION_URL``, both empty by
default.

Wording: English only. ``WORDS`` is keyed by interface locale like
``stage.py``. Every other locale falls back to English and the page marks
that text ``lang="en"``. ``NEEDS_TRANSLATION`` names the locales the
translation pass still owes. No line here is machine translated.

It imports nothing from ``searx``.
"""

from __future__ import annotations

import os
import typing as t
from pathlib import Path

from xoxd_search import addons

# The OpenSearch 1.1 spec caps ShortName at 16 characters, and the page's
# <link rel="search"> title must match it (MDN, OpenSearch description
# format). The full name goes in LongName and Description.
SHORT_NAME = "Great Falls"
LONG_NAME = "Great Falls Metasearch"
DESCRIPTION = "Great Falls Metasearch, courtesy of xoxd.ai. Search many search engines at once."
KEYWORD = "gf"

# A browser default must be a GET address. The page's own form may POST.
SEARCH_PATH = "/search?q="
SUGGEST_PATH = "/autocompleter?q="

# Icons drawn from the xoxd.ai heron (theme/icons/NOTICE, tools/build_icons.py),
# served under the theme's static path. Firefox refuses a remote OpenSearch icon over 10
# kilobytes (MDN).
ICON_PATH = "/static/themes/simple/xoxd/icons/"
ICONS = {16: "search-16.png", 64: "search-64.png"}

# Where each extension's button points. Empty until a listing or a signed
# file exists. Jess, December 10 2026: "Chrome Web Store" and "Firefox,
# self-hosted", so the Firefox value is the signed file on this host.
STORE_ENV = {
    "firefox": "XOXD_FIREFOX_ADDON_URL",
    "chrome": "XOXD_CHROME_EXTENSION_URL",
}
# A store address must be on its store's host, so a typo in the Deployment
# never sends a visitor elsewhere. Firefox also takes a signed file that this
# host serves and has (addons.is_self_hosted). No other address on
# search.xoxd.ai counts.
STORE_PREFIX = {
    "firefox": "https://addons.mozilla.org/",
    "chrome": "https://chromewebstore.google.com/",
}

ORDER = ["firefox", "chrome", "edge", "safari-mac", "safari-ios", "firefox-android", "chrome-android"]

# The locales the translation pass still owes, in the stage catalogue's order.
NEEDS_TRANSLATION = ["so", "fr", "pt", "ar", "es"]

# English only for now (TRANSLATE: the translation pass picks these up).
# ``{name}`` is SHORT_NAME, the name a browser shows for the engine it read
# from this site. ``{long}`` is LONG_NAME, for a name the person types.
WORDS: dict[str, dict[str, t.Any]] = {
    "en": {
        "title": "Make this your search engine",
        "intro": (
            "No website can make itself your search engine. Your browser keeps that choice, "
            "and these steps change it. Each takes about a minute."
        ),
        "detected": "Showing the steps for {browser}.",
        "pick": "Choose your browser",
        "copy_button": "Copy",
        "copied_button": "Copied",
        "address_label": "Search address",
        "suggest_label": "Suggestions address",
        "one_click": "One click: add the extension, then confirm.",
        "steps_label": "Steps",
        "home_link": "Make this your search engine",
        "about_link": "Make Great Falls Metasearch your search engine",
        "other": (
            "Another browser? Look in its settings for Search engine and add this address. "
            "%s stands for what you type."
        ),
        "guides": {
            "firefox": {
                "browser": "Firefox",
                "lead": "Firefox can add this search from this page.",
                "store_button": "Add to Firefox",
                "store_note": "Firefox asks you to confirm the change.",
                "self_note": "Firefox asks you to allow this site to add it, then to confirm the change.",
                "steps": [
                    "Right-click the address bar at the top of this window. On a Mac, you can hold Control and click.",
                    "Choose Add “{name}”.",
                    "Open the menu ☰, choose Settings, then choose Search on the left.",
                    "Under Default Search Engine, choose {name}.",
                ],
                "fallback": (
                    "No Add item? In Settings, Search, find the Search Shortcuts table and click the Add "
                    "button below it. Name it {long} and paste this address. Then do step 4."
                ),
                "template": "search",
            },
            "chrome": {
                "browser": "Chrome",
                "lead": "Chrome adds this search once you search here.",
                "store_button": "Add to Chrome",
                "store_note": "For Chrome on Windows and Mac.",
                "steps": [
                    "Search for anything on this site once.",
                    "Open the menu ⋮ at the top right, choose Settings, then Search engine, then Manage search engines and site search.",
                    "Find {name} under Site search. If it is under Inactive shortcuts, choose Activate.",
                    "Choose ⋮ next to {name}, then Make default.",
                ],
                "fallback": (
                    "Not in the list? Next to Site search, choose Add. Name it {long}, use the shortcut gf "
                    "and paste this address."
                ),
                "template": "search",
            },
            "edge": {
                "browser": "Edge",
                "lead": "Edge adds this search once you search here.",
                "steps": [
                    "Search for anything on this site once.",
                    "Open the menu … at the top right, choose Settings, then Privacy, search, and services.",
                    "Choose Search and connected services, then Address bar and search.",
                    "Under Search engine used in the address bar, choose {name}.",
                ],
                "fallback": (
                    "Not in the list? Choose Manage search engines, then Add. Name it {long} and paste this address."
                ),
                "template": "search",
            },
            "safari-mac": {
                "browser": "Safari on Mac",
                "lead": (
                    "Safari offers only the search engines Apple lists, and no website can join that list. "
                    "You can open this site with every new window instead."
                ),
                "steps": [
                    "Open the home page of this site.",
                    "Choose Safari, then Settings, then General.",
                    "Next to Homepage, click Set to Current Page.",
                    "Set New windows open with to Homepage.",
                ],
                "template": "",
            },
            "safari-ios": {
                "browser": "Safari on iPhone and iPad",
                "lead": (
                    "Safari on iPhone and iPad also offers only the search engines Apple lists. "
                    "You can put this site on your Home Screen instead."
                ),
                "steps": [
                    "Open the home page of this site in Safari.",
                    "Tap Share. If you do not see Share, tap ⋯ first.",
                    "Tap Add to Home Screen.",
                    "Tap Add.",
                ],
                "template": "",
            },
            "firefox-android": {
                "browser": "Firefox for Android",
                "lead": "Firefox for Android adds a search by its address.",
                "steps": [
                    "Tap the search engine icon in the address bar, then Search Settings.",
                    "Tap Default search engine, then Add search engine.",
                    "Name it {long}. Paste the search address below into Search string URL and the suggestions address into Search Suggestion API. Tap Save.",
                    "Back in Default search engine, choose {long}.",
                ],
                "template": "search",
                "suggest": True,
            },
            "chrome-android": {
                "browser": "Chrome for Android",
                "lead": "Chrome for Android offers sites you search on.",
                "steps": [
                    "Search for anything on this site once.",
                    "Tap the menu ⋮ at the top right, then Settings.",
                    "Under Basics, tap Search engine.",
                    "Under Recently visited, choose {name}.",
                ],
                "template": "",
            },
        },
    },
}


def search_template(base_url: str, placeholder: str = "{searchTerms}") -> str:
    """The GET search address. Browsers' settings pages take ``%s``,
    OpenSearch and extensions ``{searchTerms}``."""
    return base_url.rstrip("/") + SEARCH_PATH + placeholder


def suggest_template(base_url: str, placeholder: str = "{searchTerms}") -> str:
    """The suggestions address: SearXNG's ``/autocompleter``, which answers
    in the OpenSearch suggestions JSON shape (``[query, [suggestions]]``)."""
    return base_url.rstrip("/") + SUGGEST_PATH + placeholder


def opensearch(base_url: str) -> dict[str, t.Any]:
    """What ``opensearch.xml`` fills in."""
    base = base_url.rstrip("/")
    return {
        "short_name": SHORT_NAME,
        "long_name": LONG_NAME,
        "description": DESCRIPTION,
        "search": search_template(base),
        "suggest": suggest_template(base),
        "form": base + "/",
        "images": [{"size": size, "url": base + ICON_PATH + name} for size, name in ICONS.items()],
    }


def store_links(env: t.Mapping[str, str] | None = None, addon_dir: Path | None = None) -> dict[str, str]:
    """Where each extension's button points, when the Deployment sets an
    address on its store's host, or for Firefox a signed file this host has.
    An empty or foreign value, or a signed file that is not there, shows no
    button."""
    env = os.environ if env is None else env
    directory = addons.addon_dir(env) if addon_dir is None else addon_dir
    out = {}
    for browser, key in STORE_ENV.items():
        value = env.get(key, "").strip()
        if value.startswith(STORE_PREFIX[browser]):
            out[browser] = value
        elif browser == "firefox" and addons.is_self_hosted(value, directory):
            out[browser] = value
    return out


def self_hosted(url: str) -> bool:
    return url.startswith(addons.SITE + addons.ROUTE)


def page_code(locale: str) -> str:
    """The wording language for an interface locale: English until the
    translation pass adds one."""
    code = (locale or "en").replace("_", "-").split("-")[0].lower()
    return code if code in WORDS else "en"


def links(locale: str) -> dict[str, t.Any]:
    """The link on the home page and the About page to the guide page."""
    code = page_code(locale)
    base = (locale or "en").replace("_", "-").split("-")[0].lower()
    return {"home": WORDS[code]["home_link"], "about": WORDS[code]["about_link"], "english": base != code}


def context(
    locale: str, base_url: str, env: t.Mapping[str, str] | None = None, addon_dir: Path | None = None
) -> dict[str, t.Any]:
    """What ``default_search.html`` and ``theme/xoxd-default-search.js`` need."""
    code = page_code(locale)
    base = (locale or "en").replace("_", "-").split("-")[0].lower()
    words = WORDS[code]
    fill = {"name": SHORT_NAME, "long": LONG_NAME}
    stores = store_links(env, addon_dir)
    guides = []
    for key in ORDER:
        g = words["guides"][key]
        guides.append(
            {
                "id": key,
                "browser": g["browser"],
                "lead": g["lead"],
                "steps": [s.format(**fill) for s in g["steps"]],
                "fallback": g.get("fallback", "").format(**fill),
                "template": search_template(base_url, "%s") if g["template"] == "search" else "",
                "suggest": suggest_template(base_url, "%s") if g.get("suggest") else "",
                "store": stores.get(key, ""),
                "store_button": g.get("store_button", ""),
                "store_note": (
                    g.get("self_note", "") if self_hosted(stores.get(key, "")) else g.get("store_note", "")
                ),
            }
        )
    return {
        "lang": code,
        "english": base != code,
        "words": {k: v for k, v in words.items() if k != "guides"},
        "guides": guides,
        "template": search_template(base_url, "%s"),
    }

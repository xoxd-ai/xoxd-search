# SPDX-License-Identifier: AGPL-3.0-or-later
"""DRAFT brand strings stay drafts until Jess edits them (TIN-8889 a265257f)."""

from __future__ import annotations

import re
from pathlib import Path

from xoxd_search import brand

ROOT = Path(__file__).absolute().parents[1]
TEMPLATES = ROOT / "third_party/searxng/searx/templates/simple"
INFOPAGE = ROOT / "third_party/searxng/searx/infopage"
# Waiting for her edit: nothing renders these.
UNWIRED = {"DISPLAY_NAME": brand.DISPLAY_NAME, "MOTTO": brand.MOTTO, "ABOUT": brand.ABOUT}
STRINGS = {**UNWIRED, **brand.PAGE_STRINGS}


def test_every_string_is_marked_draft_and_cites_its_source():
    assert brand.DRAFT is True
    assert set(brand.SOURCES) == set(STRINGS)
    text = (ROOT / "xoxd_search/brand.py").read_text()
    for name in STRINGS:
        before = text[: text.index(f"{name} = ")]
        assert "# DRAFT" in before.split("\n\n")[-1], name


def test_house_punctuation():
    for name, value in STRINGS.items():
        assert value.strip() == value and value, name
        for bad in ("—", " – ", " -- ", ";"):
            assert bad not in value, (name, bad)


def test_about_credits_searxng_and_its_licence_and_names_third_party_engines():
    assert "SearXNG" in brand.ABOUT
    assert "AGPL-3.0-or-later" in brand.ABOUT
    assert "third-party search engines" in brand.ABOUT
    assert "https://github.com/xoxd-ai/xoxd-search" in brand.ABOUT


def test_name_motto_and_about_are_not_wired_into_the_page_yet():
    webapp = (ROOT / "third_party/searxng/searx/webapp.py").read_text()
    # The page gets the placeholder lines and nothing else from the module.
    assert "from xoxd_search.brand import PAGE_STRINGS as XOXD_PAGE_STRINGS" in webapp
    assert webapp.count("xoxd_search.brand") == 1 and "xoxd_search import brand" not in webapp
    assert not set(UNWIRED) & set(brand.PAGE_STRINGS)
    settings = (ROOT / "third_party/searxng/searx/settings.yml").read_text()
    assert "xoxd_search" not in settings
    for path in TEMPLATES.rglob("*.html"):
        for name in re.findall(r"xoxd_brand\.(\w+)", path.read_text()):
            assert name in brand.PAGE_STRINGS, (path.name, name)


def test_each_placeholder_line_is_rendered_where_it_belongs():
    info = (TEMPLATES / "info.html").read_text()
    assert "{% if active_pagename == 'about' -%}" in info and "{{ xoxd_brand.STORAGE_NOTE }}" in info
    results = (TEMPLATES / "results.html").read_text()
    notice = results[results.index("{%- if unresponsive_engines %}") :]
    notice = notice[: notice.index("{%- endif %}")]
    assert "xoxd_brand.ENGINES_NOTICE" in notice and "unresponsive_engines|map('first')|unique|join(', ')" in notice
    # Above the first result, inside the result list.
    assert results.index('<div id="urls"') < results.index("xoxd-engines-notice") < results.index("{% for result in results %}")
    for name in ("simple_search.html", "search.html"):
        assert 'data-text="{{ xoxd_brand.BUSY_LINE }}"' in (TEMPLATES / name).read_text(), name


def test_placeholder_lines_make_no_retention_or_sharing_claim():
    for name, value in brand.PAGE_STRINGS.items():
        low = value.lower()
        for claim in ("hour", "minute", "second", "day", "delete", "never", "no stor", "not stor", "third", "share", "log"):
            assert claim not in low, (name, claim)
    assert "coming" in brand.STORAGE_NOTE


# Each upstream promise of no stored search data or no third-party sharing, by locale.
PROMISES = {
    "en": ("not storing information", "without storing search data", "never shares anything"),
    "de": ("Informationen über seine Benutzer zu sammeln", "ohne dabei Suchdaten zu speichern", "gibt niemals etwas an"),
    "fr": ("ne sauvegardant", "sans stocker aucune", "ne partage"),
    "it": ("non memorizza", "senza memorizzare i dati di ricerca", "non condivide mai nulla"),
    "id": ("tidak melacak", "menyimpan data pencarian", "tidak akan membagikan"),
    "fa_IR": ("ذخیره نمی", "بدون ذخیره داده های جستجو", "به اشتراک نمی گذارد"),
}


def test_about_pages_carry_no_storage_or_sharing_promise_in_any_locale():
    shipped = sorted(p.parent.name for p in INFOPAGE.glob("*/about.md"))
    assert shipped == sorted(PROMISES)
    for locale, phrases in PROMISES.items():
        text = (INFOPAGE / locale / "about.md").read_text()
        for phrase in phrases:
            assert phrase not in text, (locale, phrase)
        # The page still renders: its links and settings calls are intact.
        assert "'preferences')}}" in text and "{{get_setting('brand.public_instances')}}" in text

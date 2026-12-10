# SPDX-License-Identifier: AGPL-3.0-or-later
"""Brand strings: Jess's wording from TIN-8889 edc04c4a, two DRAFT placeholders
from e280c60f, and the About pages without the upstream promises."""

from __future__ import annotations

import re
from pathlib import Path

from xoxd_search import brand

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party/searxng/searx"
TEMPLATES = SEARX / "templates/simple"
INFOPAGE = SEARX / "infopage"
STRINGS = {
    "DISPLAY_NAME": brand.DISPLAY_NAME,
    "CREDIT": brand.CREDIT,
    "MOTTO": brand.MOTTO,
    "ABOUT": brand.ABOUT,
    "ENGINES_NOTICE": brand.ENGINES_NOTICE,
    "STORAGE_NOTE": brand.STORAGE_NOTE,
    "BUSY_LINE": brand.BUSY_LINE,
}


def test_her_strings_are_set_word_for_word():
    assert brand.DISPLAY_NAME == "Great Falls Metasearch"
    assert brand.CREDIT == "courtesy of xoxd.ai"
    assert brand.MOTTO == ""
    assert brand.ABOUT == "Great Falls Metasearch is run by xoxd.ai in Lewiston, Maine."
    assert brand.ENGINES_NOTICE == "{n} of {total} search engines did not answer."
    assert brand.engines_notice(2, 9) == "2 of 9 search engines did not answer."


def test_only_the_two_placeholders_are_marked_draft_and_every_string_cites_its_source():
    assert brand.DRAFTS == {"STORAGE_NOTE", "BUSY_LINE"}
    assert set(brand.SOURCES) == set(STRINGS)
    text = (ROOT / "xoxd_search/brand.py").read_text()
    for name in STRINGS:
        before = text[: text.index(f"\n{name} = ")].split("\n\n")[-1]
        assert ("# DRAFT" in before) == (name in brand.DRAFTS), name
    assert "DRAFT = True" not in text


def test_house_punctuation():
    for name, value in STRINGS.items():
        assert value.strip() == value, name
        for bad in ("—", " – ", " -- ", ";"):
            assert bad not in value, (name, bad)


def test_name_is_the_tab_title_and_the_wordmark_and_no_searxng_wordmark_shows():
    webapp = (SEARX / "webapp.py").read_text()
    assert "kwargs['instance_name'] = XOXD_PAGE_STRINGS['DISPLAY_NAME']" in webapp
    assert "kwargs['xoxd_brand'] = XOXD_PAGE_STRINGS" in webapp
    assert '<title>{% block title %}{% endblock %}{{ instance_name }}</title>' in (TEMPLATES / "base.html").read_text()
    assert 'instance_name: "Great Falls Metasearch"' in (SEARX / "settings.yml").read_text()
    index = (TEMPLATES / "index.html").read_text()
    search = (TEMPLATES / "search.html").read_text()
    header = (TEMPLATES / "page_with_header.html").read_text()
    for name, html in (("index", index), ("search", search), ("header", header)):
        assert "{{ xoxd_brand.DISPLAY_NAME }}" in html, name
        assert "{{ xoxd_brand.CREDIT }}" in html, name
        assert "searxng-wordmark" not in html and "img/searxng" not in html, name
    css = (ROOT / "theme/searxng-xoxd.css").read_text()
    assert re.search(r"\.index \.title \{\s*background: none;", css)
    for path in [*TEMPLATES.rglob("*.html"), ROOT / "xoxd_search/brand.py", SEARX / "settings.yml"]:
        assert "searchies" not in path.read_text().lower(), path.name


def test_no_motto_is_rendered():
    assert "MOTTO" not in brand.PAGE_STRINGS
    for path in TEMPLATES.rglob("*.html"):
        assert "MOTTO" not in path.read_text(), path.name


def test_templates_use_only_page_strings():
    settings = (SEARX / "settings.yml").read_text()
    assert "xoxd_search" not in settings
    for path in TEMPLATES.rglob("*.html"):
        for name in re.findall(r"xoxd_brand\.(\w+)", path.read_text()):
            assert name in brand.PAGE_STRINGS, (path.name, name)


def test_engines_notice_counts_the_engines_above_the_results():
    results = (TEMPLATES / "results.html").read_text()
    notice = results[results.index("{%- if unresponsive_engines %}") :]
    notice = notice[: notice.index("{%- endif %}")]
    assert "{{- xoxd_engines_notice -}}" in notice
    assert results.index('<div id="urls"') < results.index("xoxd-engines-notice") < results.index("{% for result in results %}")
    webapp = (SEARX / "webapp.py").read_text()
    assert "len({e.engine for e in result_container.unresponsive_engines})" in webapp
    assert "len({e.name for e in search_query.engineref_list})" in webapp


def test_footer_carries_no_compute_note():
    # Jess, December 10 2026, TIN-9053: the Modal Labs and GCP sentence is removed.
    base = (TEMPLATES / "base.html").read_text()
    footer = base[base.index("<footer>") : base.index("</footer>")]
    assert "xoxd-footer-note" not in footer
    assert "Modal Labs" not in base
    assert not hasattr(brand, "FOOTER")


def test_draft_lines_reach_no_visitor():
    # A DRAFT placeholder is not in the strings a template gets.
    assert not brand.DRAFTS & set(brand.PAGE_STRINGS)
    for path in TEMPLATES.rglob("*.html"):
        html = path.read_text()
        for name in brand.DRAFTS:
            assert name not in html, (path.name, name)
            assert STRINGS[name] not in html, (path.name, name)
        assert "xoxd-storage-note" not in html, path.name
    for path in INFOPAGE.glob("*/about.md"):
        for name in brand.DRAFTS:
            assert STRINGS[name] not in path.read_text(), (path.parent.name, name)
    # The busy line element stays, empty: the busy sign is the spinner alone.
    for name in ("simple_search.html", "search.html"):
        assert '<p id="xoxd-busy-line" class="xoxd-busy-line" data-text=""></p>' in (TEMPLATES / name).read_text(), name


def test_placeholder_lines_make_no_retention_or_sharing_claim():
    for name in brand.DRAFTS:
        low = STRINGS[name].lower()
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


def _first_paragraph(text: str) -> str:
    """The first paragraph after the heading, with Jinja comments removed."""
    body = re.sub(r"\{#.*?#\}\n?", "", text.split("\n", 1)[1])
    return body.strip().split("\n\n", 1)[0]


def test_about_pages_carry_no_storage_or_sharing_promise_in_any_locale():
    shipped = sorted(p.parent.name for p in INFOPAGE.glob("*/about.md"))
    assert shipped == sorted(PROMISES)
    for locale, phrases in PROMISES.items():
        text = (INFOPAGE / locale / "about.md").read_text()
        for phrase in phrases:
            assert phrase not in text, (locale, phrase)
        # The page still renders: its links and settings calls are intact.
        assert "'preferences')}}" in text and "{{get_setting('brand.public_instances')}}" in text


def test_every_about_page_opens_with_the_one_line():
    assert _first_paragraph((INFOPAGE / "en/about.md").read_text()) == brand.ABOUT
    for locale in PROMISES:
        text = (INFOPAGE / locale / "about.md").read_text()
        first = _first_paragraph(text)
        assert "\n" not in first and first.startswith("Great Falls Metasearch") and "xoxd.ai" in first, locale
        if locale != "en":
            assert "{# DRAFT: model translation" in text, locale


def test_english_about_page_makes_no_profile_or_logs_claim_and_names_the_site():
    # The build keeps each search and its results in a cache and counts hashed
    # addresses, so the upstream lines on profiles and logs are gone.
    text = (INFOPAGE / "en/about.md").read_text()
    assert text.split("\n", 1)[0] == "# About Great Falls Metasearch"
    assert "About SearXNG" not in text
    low = " ".join(text.lower().split())
    for phrase in ("generate a profile", "profile about you", "concern regarding logs", "regarding logs"):
        assert phrase not in low, phrase
    # The link label the remaining text uses still has its target.
    assert "[SearXNG sources]." in text and "[SearXNG sources]: {{GIT_URL}}" in text


def test_it_and_fa_ir_link_sentences_are_whole():
    it = (INFOPAGE / "it/about.md").read_text()
    assert "altri\n{{link('motori di ricerca', 'preferences')}}." in it
    assert "ricerca.  {{link(" not in it
    fa = (INFOPAGE / "fa_IR/about.md").read_text()
    assert "{{link('موتور جستجوها', 'preferences')}} را جمع می کند.\n" in fa


# The upstream lines on profiles and on logs, by locale. PR 8 took them out of
# the English page. The build caches each search and counts hashed addresses,
# so no shipped locale keeps them.
PROFILE_AND_LOGS = {
    "de": ("kein Profil", "Profil über Sie"),
    "fr": ("de suivi sur vous", "traces de recherche"),
    "id": ("profil tentang Anda", "pencatatan (*log*)"),
    "it": ("profilo dell'utente", "preoccupazione per i log"),
    "fa_IR": ("ردیابی نمیکند", "در مورد گزارش‌ها"),
}


def test_no_about_page_keeps_the_profile_or_logs_line():
    assert sorted(PROFILE_AND_LOGS) == sorted(set(PROMISES) - {"en"})
    for locale, phrases in PROFILE_AND_LOGS.items():
        text = (INFOPAGE / locale / "about.md").read_text()
        low = " ".join(text.split())
        for phrase in phrases:
            assert phrase not in low, (locale, phrase)
        # Every link label the page uses still has its target.
        found = re.findall(r"\]\s*\[([^\]]+)\]", text) + re.findall(r"(?<![\]\w])\[([^\]]+)\](?![:(\[])", text)
        labels = {" ".join(label.split()) for label in found}
        targets = set(re.findall(r"^\[([^\]]+)\]:", text, flags=re.M))
        assert labels <= targets, (locale, sorted(labels - targets))


def test_mark_credits_follow_house_punctuation():
    from xoxd_search import marks

    lines = [m["credit"] for m in marks.MARKS] + [marks.NOT_AFFILIATED] + [m["alt"] for m in marks.MARKS]
    for value in lines:
        assert value.strip() == value
        for bad in ("—", " – ", " -- ", ";"):
            assert bad not in value, (value, bad)

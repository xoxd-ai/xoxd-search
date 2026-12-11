# SPDX-License-Identifier: AGPL-3.0-or-later
"""The home page stage and the footer row (TIN-9053).

Jess, December 10, 2026: the home page takes the sign-in look, the results
and every other page keep the plain ground, one footer row links xoxd.ai, the
Great Falls Tool Bus and About, and the SearXNG credit moves to About."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from pathlib import Path

import jinja2
import markupsafe
import pytest

from xoxd_search import brand, default_engine, marks, site_meta, stage

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party/searxng/searx"
TEMPLATES = SEARX / "templates/simple"
STAGE_CSS = (ROOT / "theme/xoxd-stage.css").read_text()
STAGE_JS = (ROOT / "theme/xoxd-stage.js").read_text()
MAPPING = (ROOT / "theme/searxng-xoxd.css").read_text()
BASE = (TEMPLATES / "base.html").read_text()
INDEX = (TEMPLATES / "index.html").read_text()
HEAD = (TEMPLATES / "head_extra.html").read_text()
INFO = (TEMPLATES / "info.html").read_text()
WEBAPP = (SEARX / "webapp.py").read_text()
PHOTO = "img/great-falls-lewiston-1930s-1280.webp"

sys.path.insert(0, str(ROOT / "tools"))
import build_theme  # noqa: E402


def code(text: str) -> str:
    """CSS or script without its comments."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"^\s*//.*$", "", text, flags=re.M)


def block(css: str, opener: str) -> str:
    """The body of the first at-rule or rule that starts with ``opener``."""
    start = css.index(opener)
    depth, i = 0, css.index("{", start)
    for j in range(i, len(css)):
        depth += {"{": 1, "}": -1}.get(css[j], 0)
        if depth == 0:
            return css[i + 1 : j]
    raise AssertionError(opener)


def footer(html: str) -> str:
    """The footer's markup, without its Jinja comments."""
    return re.sub(r"\{#.*?#\}", "", html[html.index("<footer>") : html.index("</footer>")], flags=re.S)


def selectors(group: str) -> list[str]:
    """A selector list split at its top-level commas."""
    parts, depth, cur = [], 0, ""
    for ch in group:
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    return [*parts, cur]


def stage_built(template_name: str, endpoint: str) -> bool:
    """Whether webapp.py ``render()`` builds ``xoxd_stage`` for a template
    rendered from an endpoint: its own condition, read from the source."""
    render = next(n for n in ast.parse(WEBAPP).body if isinstance(n, ast.FunctionDef) and n.name == "render")
    gate = next(
        n
        for n in ast.walk(render)
        if isinstance(n, ast.If) and any("kwargs['xoxd_stage']" in ast.unparse(b) for b in n.body)
    )
    test = compile(ast.Expression(gate.test), "webapp.py", "eval")
    return bool(eval(test, {"template_name": template_name, "kwargs": {"endpoint": endpoint}}))  # noqa: S307


# SearXNG's Jinja set-up (webapp.py): Flask escapes .html, the default
# Undefined, trimmed blocks and loopcontrols.
ENV = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(SEARX / "templates")),
    autoescape=jinja2.select_autoescape(["html", "xml"]),
    trim_blocks=True,
    lstrip_blocks=True,
    extensions=["jinja2.ext.loopcontrols"],
)
SETTINGS = {"brand.issue_url": "https://github.com/xoxd-ai/xoxd-search/issues", "brand.custom.links": {}}
OFFERED = ["en", "ar", "es", "fr", "pt", "pt-BR", "de"]


class Prefs:
    def get_value(self, key):
        return {"simple_style": "auto", "center_alignment": False}.get(key)


def url_for(endpoint, **kw):
    return "/static/" + kw["filename"] if endpoint == "static" else "/" + endpoint + "/" + kw.get("pagename", "")


def render(template_name: str, endpoint: str, errors=(), **extra) -> str:
    """One page through the real templates, with what render() passes."""
    ctx = dict(
        url_for=url_for,
        _=lambda text, **kw: text,
        get_setting=lambda key, default=None: SETTINGS.get(key, default),
        preferences=Prefs(),
        endpoint=endpoint,
        errors=list(errors),
        locale_rfc5646="en",
        rtl=False,
        instance_name=brand.DISPLAY_NAME,
        xoxd_brand=brand.PAGE_STRINGS,
        xoxd_marks=marks.MARKS,
        xoxd_not_affiliated=marks.NOT_AFFILIATED,
        xoxd_engine_name=default_engine.SHORT_NAME,
        xoxd_engine_links=default_engine.links("en"),
        xoxd_share=site_meta.share(endpoint, "https://search.xoxd.ai/page", "https://search.xoxd.ai/", "https://search.xoxd.ai/static/x.png"),
        client_settings="",
        method="GET",
        current_language="auto",
        time_range="",
        safesearch="0",
        theme="simple",
        searxng_version="2026.9.2+fd29de6c55",
        searxng_git_url="https://github.com/xoxd-ai/xoxd-search",
        enable_metrics=False,
        link_token="t",
        opensearch_url="/opensearch.xml",
        request=type("Request", (), {"args": {}})(),
        donation_url="",
        body_class="",
    )
    if stage_built(template_name, endpoint):
        ctx["xoxd_stage"] = stage.context("en", OFFERED)
    ctx.update(extra)
    return ENV.get_template("simple/" + template_name).render(**ctx)


# --- the footer row ---------------------------------------------------------------


def test_footer_row_has_the_three_links_on_every_page():
    row = footer(BASE)
    links = re.findall(r'<li><a href="([^"]+)">([^<]+)</a></li>', row)
    assert links == [
        ("https://xoxd.ai", "xoxd.ai"),
        # The xoxd.ai footer's own address and label: xoxd-ai/xoxd.ai
        # src/lib/public-site.ts TOOL_BUS_SITE and SiteFooter.svelte.
        ("https://greatfallstoolbus.org", "Great Falls Tool Bus"),
        ("{{ url_for('info', pagename='about') }}", "{{ _('About') }}"),
    ]
    assert '<ul class="xoxd-footer-row">' in row
    # The home page and the result page both take base.html's footer, and no
    # template draws a footer of its own.
    for name in ("index.html", "results.html"):
        html = (TEMPLATES / name).read_text()
        assert html.startswith('{% extends "simple/base.html" %}'), name
        assert "<footer" not in html, name
    assert "{% block footer" not in BASE


def test_upstream_powered_by_row_is_gone_from_every_page():
    row = footer(BASE)
    for gone in ("Powered by", "SearXNG", "searxng_git_url", "Source code", "privacy-respecting"):
        assert gone not in row, gone
    for path in TEMPLATES.rglob("*.html"):
        if path.name == "info.html":
            continue
        assert "_('Powered by')" not in path.read_text(), path.name


def test_about_page_keeps_the_searxng_credit_and_the_source_link():
    about = INFO[INFO.index("{% if active_pagename == 'about' %}") :]
    about = about[: about.index("{% endif %}\n{% endblock %}")]
    assert "{{ _('Powered by') }} <a href=\"https://github.com/searxng/searxng\">SearXNG</a> {{ searxng_version }}" in about
    # AGPL-3.0: the source offer is this deploy's own source.
    assert '<a href="{{ searxng_git_url }}">{{ _(\'Source code\') }}</a>' in about
    assert "brand.issue_url" in about and "general.contact_url" in about
    assert "kwargs['searxng_git_url'] = GIT_URL" in WEBAPP
    # The page text above it still links the sources too.
    assert "[SearXNG sources]: {{GIT_URL}}" in (SEARX / "infopage/en/about.md").read_text()
    overlay = json.loads((ROOT / "third_party/searxng.vendor.json").read_text())["overlay_files"]
    assert "searx/templates/simple/info.html" in overlay


# --- the stage is the home page's alone ----------------------------------------------


def test_stage_loads_on_the_home_page_only():
    gate = HEAD[HEAD.index("{% if xoxd_stage is defined %}") :]
    gate = gate[: gate.index("{% endif %}")]
    assert "filename='xoxd/xoxd-stage.css'" in gate and "filename='xoxd/xoxd-stage.js'" in gate
    assert HEAD.count("xoxd-stage") == 2
    assert '<div class="xoxd-stage" aria-hidden="true">' in INDEX
    for path in TEMPLATES.rglob("*.html"):
        if path.name not in ("index.html", "head_extra.html"):
            assert "xoxd-stage" not in path.read_text(), path.name
    # The webapp builds the stage's words for index.html, and for no other
    # template, whatever the endpoint.
    assert "    if template_name == 'index.html':\n        kwargs['xoxd_stage'] = xoxd_stage_context(" in WEBAPP
    assert stage_built("index.html", "search") and stage_built("index.html", "index")
    assert not stage_built("results.html", "results") and not stage_built("preferences.html", "preferences")


def test_photo_rule_is_scoped_to_the_home_page_on_a_solid_ground():
    body = code(STAGE_CSS)
    assert body.count(PHOTO) == 1
    rule = body[: body.index(PHOTO)]
    selector = rule[rule.rindex("}") + 1 : rule.rindex("{")].strip()
    assert selector == ".index_endpoint .xoxd-stage__photo"
    # The photo is a CSS background over the stage's solid ground colour.
    assert "background: var(--xoxd-stage-ground);" in block(body, ".index_endpoint .xoxd-stage {")
    assert "background: url('" + PHOTO + "')" in block(body, ".index_endpoint .xoxd-stage__photo")
    assert PHOTO not in MAPPING and "xoxd-stage" not in MAPPING
    # Every rule outside the mode tokens, the faces and the keyframes is
    # scoped to the home page's body class.
    flat = re.sub(r"@keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", body)
    flat = re.sub(r"@font-face\s*\{[^{}]*\}", "", flat)
    for sel in re.findall(r"([^{}@;]+)\{[^{}]*\}", flat):
        sel = " ".join(sel.split())
        if sel.startswith(":root[data-theme='xoxd']") and "body" not in sel:
            continue  # the mode tokens
        for part in selectors(sel):
            assert "index_endpoint" in part, part


def test_stage_loads_nothing_from_another_origin():
    build_theme.check_local(STAGE_CSS)
    js = code(STAGE_JS)
    for absent in ("fetch(", "XMLHttpRequest", "EventSource", "http://", "https://", "import("):
        assert absent not in js, absent
    assert "@import" not in STAGE_CSS
    for name in ("noto-serif-display-latin-400-italic.woff2", "noto-serif-display-latin-ext-400-italic.woff2"):
        assert f"url('fonts/{name}')" in STAGE_CSS
        assert (ROOT / "theme/fonts" / name).is_file()
    # Each copied file sits beside its licence or credit.
    assert (ROOT / "theme/fonts/OFL-NotoSerifDisplay.txt").read_text().startswith("Copyright 2016 Google Inc.")
    assert "public domain" in (ROOT / "theme/img/NOTICE").read_text().lower()
    assert (ROOT / "theme" / PHOTO).is_file()


def test_stage_colours_are_tokens_in_both_modes():
    body = code(STAGE_CSS)
    # A mask reads only alpha, so its stops may be black; every colour is a token.
    no_mask = re.sub(r"(?:-webkit-)?mask-image:[^;]*;", "", body)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", no_mask)
    assert "oklch(" not in no_mask and "rgb(" not in no_mask
    assert "--xoxd-stage-ground: var(--color-surface-50);" in block(body, ":root[data-theme='xoxd'] {")
    dark = block(body, ":root[data-theme='xoxd'].theme-dark")
    assert "--xoxd-stage-ground: var(--color-surface-950);" in dark
    auto = block(block(body, "@media (prefers-color-scheme: dark)"), ":root[data-theme='xoxd'].theme-auto")
    assert auto.split() == dark.split()


def test_reduced_motion_stops_the_heron_and_both_cycles():
    reduced = block(code(STAGE_CSS), "@media (prefers-reduced-motion: reduce)")
    assert "display: none" in block(reduced, ".index_endpoint .xoxd-heron-lane")
    assert "animation: none" in block(reduced, ".index_endpoint .xoxd-phonetic__line,")
    assert "transition: none" in block(reduced, ".index_endpoint .xoxd-translate__label")
    # The phonetic animations run only when no reduction is asked for.
    moving = block(code(STAGE_CSS), "@media (prefers-reduced-motion: no-preference)")
    assert "xoxd-phonetic-fade" in moving and "xoxd-phonetic-ink" in moving
    rest = code(STAGE_CSS).replace(moving, "")
    assert "animation: xoxd-phonetic" not in rest
    # The script turns nothing while reduced, paused or hidden.
    js = code(STAGE_JS)
    assert 'const reduce = media("(prefers-reduced-motion: reduce)");' in js
    assert "const still = () => paused || reduce.matches || document.hidden;" in js
    assert "if (still() || rows.length < 2) return;" in js
    assert "if (flying || still() || forced.matches) return;" in js
    assert "if (still() || stopped || held || open) return;" in js


def test_home_page_without_scripts_is_a_search_form_on_the_photo():
    # The stage, the name and the form are markup; the script only adds.
    assert INDEX.index('<div class="xoxd-stage"') < INDEX.index("{% include 'simple/simple_search.html' %}")
    assert '<p class="xoxd-phonetic" id="xoxd-phonetic"></p>' in INDEX
    assert ".index_endpoint .xoxd-phonetic:empty" in STAGE_CSS
    assert '<script type="application/json" id="xoxd-stage-data">{{ xoxd_stage.data|tojson }}</script>' in INDEX


# --- the six languages ---------------------------------------------------------------


def test_six_locales_in_catalogue_order_with_arabic_right_to_left():
    six = ["en", "so", "fr", "pt", "ar", "es"]
    assert stage.ORDER == six
    for table in (stage.LOCALES, stage.TRANSLATE, stage.PAUSE, stage.CREDIT, stage.PHONETIC):
        assert list(table) == six
    assert {c: v["dir"] for c, v in stage.LOCALES.items()} == {c: "rtl" if c == "ar" else "ltr" for c in six}
    for code_ in six:
        assert set(stage.TRANSLATE[code_]) == {"action", "speaks", "choose"}
        assert len(stage.PHONETIC[code_]) == 7  # x, o, x, d, the dot, a, i
    # Byte for byte from the sign-in catalogue, spot checked.
    assert stage.CREDIT["en"] == (
        "The Falls and Old Man, Auburn and Lewiston, Maine. Tichnor Brothers Collection, Boston Public Library, public domain."
    )
    assert stage.CREDIT["fr"].startswith("« The Falls and Old Man »")
    assert stage.PAUSE["en"] == "xoxd.ai, pause animation"
    assert stage.TRANSLATE["ar"]["choose"] == "اختر لغة"


def test_context_offers_only_interface_locales_searxng_has():
    # SearXNG at the pin has no Somali interface (searx/data/locales.json).
    names = json.loads((SEARX / "data/locales.json").read_text())["LOCALE_NAMES"]
    offered = list(names) + [""]
    assert "so" not in names
    ctx = stage.context("fr", offered)
    assert ctx["data"]["choices"] == ["en", "fr", "pt", "ar", "es"]
    assert ctx["data"]["current"] == "fr" and ctx["credit"] == stage.CREDIT["fr"] and not ctx["english"]
    ar = stage.context("ar", offered)
    assert ar["lang"] == "ar" and ar["data"]["pause"] == stage.PAUSE["ar"]
    assert stage.context("pt-BR", offered)["lang"] == "pt"
    # A locale outside the six shows the English words, marked as English.
    de = stage.context("de", offered)
    assert de["english"] and de["credit"] == stage.CREDIT["en"] and de["data"]["current"] == ""
    assert '{% if xoxd_stage.english %} lang="en" dir="ltr"{% endif %}' in INDEX
    # A locked locale: no control.
    assert stage.context("en", offered, locked=True)["data"]["choices"] == []
    json.dumps(ctx["data"])  # the script's data block is plain JSON


def test_arabic_page_is_right_to_left():
    # SearXNG marks Arabic right to left; the stage uses logical sides, so it
    # mirrors with the page.
    rtl = json.loads((SEARX / "data/locales.json").read_text())["RTL_LOCALES"]
    assert "ar" in rtl
    assert '{% if rtl %} dir="rtl"{% endif %}' in BASE
    css = code(STAGE_CSS)
    assert "inset-inline-start" in css and not re.search(r"(?<![-\w])(left|right):", css.replace("left: 0;", ""))


def test_translate_control_sets_the_searxng_locale_preference():
    js = code(STAGE_JS)
    assert "document.cookie = `locale=${encodeURIComponent(items[i].code)}; max-age=${COOKIE_MAX_AGE}; path=/; samesite=lax${secure}`;" in js
    assert "const COOKIE_MAX_AGE = 60 * 60 * 24 * 365 * 5;" in js
    assert "COOKIE_MAX_AGE = 60 * 60 * 24 * 365 * 5" in (SEARX / "preferences.py").read_text()
    assert "window.location.reload();" in js
    assert "const codes = (DATA.choices || [])" in js


# --- index.html from every endpoint that renders it ------------------------------


@pytest.mark.parametrize(
    "errors",
    [
        pytest.param((), id="search-with-no-query"),
        # index_error for a SearxParameterException (400) and for any other
        # search error (500): both append "search error" and render index.html.
        pytest.param(("search error",), id="index-error-400"),
        pytest.param(("search error",), id="index-error-500"),
    ],
)
def test_index_renders_from_the_search_endpoint(errors):
    html = render("index.html", "search", errors=errors)
    # The stage, its words, its stylesheet and script, and the body class
    # its rules are scoped to.
    assert '<body class="search_endpoint index_endpoint" >' in html
    assert "/static/xoxd/xoxd-stage.css" in html and "/static/xoxd/xoxd-stage.js" in html
    assert f'<p class="xoxd-photo-credit">{stage.CREDIT["en"]}</p>' in html
    data = re.search(r'<script type="application/json" id="xoxd-stage-data">(.*?)</script>', html).group(1)
    assert json.loads(data)["pause"] == stage.PAUSE["en"]
    if errors:
        assert '<div class="dialog-error" role="alert">' in html and "<li>search error</li>" in html
    else:
        assert "dialog-error" not in html


def test_home_page_and_results_render():
    home = render("index.html", "index")
    assert '<body class="index_endpoint" >' in home and "/static/xoxd/xoxd-stage.css" in home
    # A page without the stage has neither its files nor its class.
    about = render("info.html", "info", **about_page("search-syntax"))
    assert '<body class="info_endpoint" >' in about and "xoxd-stage" not in about


# --- the footer and the About credit, rendered -------------------------------------


def about_page(name: str) -> dict:
    page = type("Page", (), {"title": name, "html": "<p>page text</p>"})
    return {"all_pages": [(name, "en", page)], "active_page": page, "active_pagename": name, "pagename": name}


def test_searxng_credit_renders_on_about_only():
    about = render("info.html", "info", **about_page("about"))
    other = render("info.html", "info", **about_page("search-syntax"))
    credit = 'Powered by <a href="https://github.com/searxng/searxng">SearXNG</a>'
    assert credit in about and '<a href="https://github.com/xoxd-ai/xoxd-search">Source code</a>' in about
    assert "xoxd-searxng-credit" not in other and "Powered by" not in other
    assert "Source code" not in other


def test_footer_is_the_row_and_the_ruled_sentence():
    html = render("index.html", "index")
    foot = html[html.index("<footer>") + len("<footer>") : html.index("</footer>")]
    links = re.findall(r'<li><a href="([^"]+)">([^<]+)</a></li>', foot)
    assert links == [
        ("https://xoxd.ai", "xoxd.ai"),
        ("https://greatfallstoolbus.org", "Great Falls Tool Bus"),
        ("/info/about", "About"),
    ]
    # Jess, December 10 2026, TIN-9053: the compute sentence is removed. The row is the whole footer.
    rest = re.sub(r'<ul class="xoxd-footer-row">.*?</ul>', "", foot, flags=re.S)
    assert rest.split() == []
    assert "Modal Labs" not in html


# --- the pause button --------------------------------------------------------------


def test_pause_button_is_named_and_stops_the_wing_beat():
    js = code(STAGE_JS)
    # The button's name is the catalogue's wordmark.pause, in the page's language.
    assert 'button.setAttribute("aria-label", DATA.pause || "");' in js
    assert stage.context("fr", OFFERED)["data"]["pause"] == stage.PAUSE["fr"]
    # The wing beat is SMIL: CSS cannot pause it, so the button stops the SVG's
    # own clock for every heron in the sky (WCAG 2.2.2).
    assert "<animate " in js
    assert "if (paused) svg.pauseAnimations();" in js and "else svg.unpauseAnimations();" in js
    click = js[js.index('button.addEventListener("click"') :]
    click = click[: click.index("});")]
    assert 'document.querySelectorAll(".xoxd-heron__bird").forEach(beat);' in click
    # A heron never starts while paused.
    assert "if (flying || still() || forced.matches) return;" in js


# --- the words are the catalogue's ---------------------------------------------------

# sha256 of the stage words as canonical JSON (sorted keys, no spaces, UTF-8),
# taken from xoxd-ai/xoxd.ai 05800d19feb562652fc65e791a8c1898fe722084
# keycloak/i18n/catalogue.mjs by a node import of order, locales, phonetic and
# the keys translate.action, translate.speaks, translate.choose, wordmark.pause
# and credit.falls. Any edit to a string in stage.py changes it.
CATALOGUE_SHA256 = "215265c7ad9041cfe7373e315fccdea317bef4837469742df53f9f344380d960"


def test_stage_words_match_the_catalogue_digest():
    words = {
        "order": stage.ORDER,
        "locales": stage.LOCALES,
        "translate": stage.TRANSLATE,
        "pause": stage.PAUSE,
        "credit": stage.CREDIT,
        "phonetic": stage.PHONETIC,
    }
    canonical = json.dumps(words, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert hashlib.sha256(canonical.encode()).hexdigest() == CATALOGUE_SHA256


def test_stage_script_names_no_protocol_relative_url():
    js = code(STAGE_JS)
    # A string, template or attribute value that starts with // loads from
    # another host over the page's own scheme.
    assert not re.search(r"""["'`(=]\s*//""", js)
    assert not re.search(r"""["'`(=]\s*//""", code(STAGE_CSS))


def test_translate_lines_take_the_sign_in_sizes():
    # SearXNG's root is 0.9em: the sign-in's 0.6875rem and 0.75rem, divided by
    # 0.9, are its 11 and 12 pixels again.
    css = code(STAGE_CSS)
    assert "font-size: calc(0.6875rem / 0.9);" in block(css, ".index_endpoint .xoxd-translate__head {")
    tail = css[css.index(".index_endpoint .xoxd-translate__head {") :]
    assert "font-size: calc(0.75rem / 0.9);" in block(tail, ".index_endpoint .xoxd-translate__tail {")


# --- the rotating set: the sign-in's SLIDES, as is ------------------------------------

# The SLIDES list of xoxd-ai/xoxd.ai 05800d19feb562652fc65e791a8c1898fe722084
# keycloak/themes/xoxd/login/resources/js/xoxd.js, lines 32 to 39, in order.
SIGN_IN_SLIDES = [
    {"path": "photo-1653778319142-9f9770acd03c", "by": "Thomas Dewey", "user": "kellybrookme"},
    {"path": "photo-1593132808462-578ca7a387d9", "by": "Mark McGregor", "user": "mmcgregor"},
    {"local": "great-falls-lewiston-1930s-1280.webp", "credit": "credit.falls"},
    {"path": "photo-1716488707773-ee0a81b424f5", "by": "Mark Raptapolus", "user": "mraptap"},
    {"path": "photo-1552316291-18b75845df4e", "by": "Laurynas Me", "user": "laurynasm"},
    {"path": "photo-1724770646663-2a806ed04ca4", "by": "Jisca Lucia", "user": "wanderlandjournal"},
]

# sha256 of every picture the page may show. The falls and the plate are the
# sign-in's own blobs (4f14b1fd and d1b0c77f at 05800d19). The Unsplash files
# are the bytes images.unsplash.com served on December 10, 2026. The marks are
# the files fetched once from the chamber's and the city's sites.
PICTURES = {
    "great-falls-lewiston-1930s-1280.webp": "51fcb1b807a335d146144e28da30c23dbe99ec7ff63697c852f13bac8936d81d",
    "hand-tools-plate-1922.jpg": "a1998919690240d2e4edf73915e878da4faf581ca8db4dd0c5fc17ce55dec49a",
    "unsplash-photo-1653778319142-9f9770acd03c-1920.webp": "c4f2aa2c91f230ab3af1e698847ce93b78793f72f92ff77fba6837d91bb2aba3",
    "unsplash-photo-1653778319142-9f9770acd03c-1000.webp": "3593c0b8285677c07d1b994cfabf4bc52bafd0f8c0d2fb90da57959fdddaac05",
    "unsplash-photo-1593132808462-578ca7a387d9-1920.webp": "162d27d11ad842824c9f3756bbb3fe46c2b276a255a8919621836aa9f5d40f28",
    "unsplash-photo-1593132808462-578ca7a387d9-1000.webp": "83a6cdf54c4c3e4f73b83339f5f2f6645470717e78690d53850ab0a41773c276",
    "unsplash-photo-1716488707773-ee0a81b424f5-1920.webp": "4284784aa2ae481831fab64734194a5ba104c9be1598a29b3ec39bf907d749c4",
    "unsplash-photo-1716488707773-ee0a81b424f5-1000.webp": "1aed57045345110062c6859947fc2cbe62d1dfa7565b140a94acef6c0cb59d7a",
    "unsplash-photo-1552316291-18b75845df4e-1920.webp": "edea0dcdc7107e3132674f312a156aed843579aa3548bc675cd87243cd5dc0ad",
    "unsplash-photo-1552316291-18b75845df4e-1000.webp": "7b29751047aa3decbe1bec7c9016956ecf3b4b03eb67e93ddcf04ee7beaa4dc8",
    "unsplash-photo-1724770646663-2a806ed04ca4-1920.webp": "14ae4612a9c8f7b125bcb494a6b9c6c52dc51d6eb7c4645b8043001850d9d120",
    "unsplash-photo-1724770646663-2a806ed04ca4-1000.webp": "cd11f4a24ec5829c36174a51b3de0ccc7d8c290114c8d8dc8d862879e6ed2697",
    "lewiston-auburn-chamber-logo.png": "188c3191970faa8d220c89e4d21d76a21df0eae06c73a44463203caafa1330a2",
    "city-of-lewiston-logo.png": "724adcaba80ea3fb39a6cec9aa770c4b6b9640fa7ce9b2427a3b6875791466c4",
}

# sha256 of credit.photo in the six languages as canonical JSON, taken by a
# node import of the same catalogue.mjs at 05800d19.
CREDIT_PHOTO_SHA256 = "8a9f2af978f2174e4502e67c543540e67feac1d898ededb800928e5e8b9d6d13"


def test_slides_are_the_sign_in_set_in_its_order():
    assert stage.SLIDES == SIGN_IN_SLIDES
    # The page opens on the falls, which the markup paints with scripts off.
    assert stage.FIRST_SLIDE == 2 and "local" in stage.SLIDES[stage.FIRST_SLIDE]
    canonical = json.dumps(stage.CREDIT_PHOTO, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert hashlib.sha256(canonical.encode()).hexdigest() == CREDIT_PHOTO_SHA256
    assert list(stage.CREDIT_PHOTO) == stage.ORDER
    assert stage.CREDIT_PHOTO["en"] == "Photo by {0} on {1}"


def test_every_picture_ships_in_the_image_byte_for_byte():
    # The test sees only the files //theme:stage_img lists, so a file missing
    # from that list, and so from the image layer, fails here.
    named = {f for slide in stage.SLIDES for f in stage.slide_files(slide)}
    named |= {"hand-tools-plate-1922.jpg"} | {m["file"] for m in marks.MARKS}
    assert named == set(PICTURES)
    for name, digest in PICTURES.items():
        path = ROOT / "theme/img" / name
        assert path.is_file(), name
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, name
    for m in marks.MARKS:
        assert PICTURES[m["file"]] == m["sha256"]
    notice = (ROOT / "theme/img/NOTICE").read_text()
    for name in PICTURES:
        assert name in notice, name
    for slide in stage.SLIDES:
        if "by" in slide:
            assert f"Photo by {slide['by']} on Unsplash, https://unsplash.com/@{slide['user']}" in notice
    assert "https://unsplash.com/license" in notice
    # The image layer that carries them.
    layer = (ROOT / "image/BUILD.bazel").read_text()
    assert 'srcs = ["//theme:stage_img"],' in layer and '":theme_stage_img",' in layer


def test_slides_data_carries_each_credit_in_the_page_language():
    fr = stage.context("fr", OFFERED)["data"]
    assert fr["first"] == stage.FIRST_SLIDE and fr["photo"] == stage.CREDIT_PHOTO["fr"]
    assert fr["unsplash"] == "https://unsplash.com/?utm_source=xoxd&utm_medium=referral"
    rows = fr["slides"]
    assert len(rows) == 6
    assert rows[2] == {
        "wide": "great-falls-lewiston-1930s-1280.webp",
        "narrow": "great-falls-lewiston-1930s-1280.webp",
        "credit": stage.CREDIT["fr"],
    }
    assert rows[0] == {
        "wide": "unsplash-photo-1653778319142-9f9770acd03c-1920.webp",
        "narrow": "unsplash-photo-1653778319142-9f9770acd03c-1000.webp",
        "by": "Thomas Dewey",
        "profile": "https://unsplash.com/@kellybrookme?utm_source=xoxd&utm_medium=referral",
    }


def test_slides_turn_like_the_sign_in_and_load_only_what_shows():
    js = code(STAGE_JS)
    assert "const SLIDE_SECONDS = 14;" in js
    # Pictures come from img/ beside the script, the image's own files.
    assert 'new URL("img/", document.currentScript.src)' in js
    # Nothing turns or loads while paused, reduced or hidden.
    tick = js[js.index("window.setInterval(() => {\n      if (still()) return;\n      const n = next();") :]
    tick = tick[: tick.index("}, SLIDE_SECONDS * 1000);")]
    assert "if (!nodes[n].hasAttribute(\"data-ready\")) return prepare(n);" in tick
    assert "show(index);" in tick and "prepare(next());" in tick
    assert "if (!still()) prepare(next());" in js
    # Only the shown slide and the next one are ever fetched: no slide is
    # painted at build time but the falls, which the markup already paints.
    assert js.count("node.style.backgroundImage") == 1
    # The credit swaps with the slide: credit.falls or credit.photo with links.
    assert 'if (part === "{0}") credit.appendChild(link(slide.profile, slide.by));' in js
    assert 'else if (part === "{1}") credit.appendChild(link(DATA.unsplash, "Unsplash"));' in js
    assert "credit.textContent = slide.credit;" in js


def test_slide_motion_follows_the_pause_and_reduced_motion():
    css = code(STAGE_CSS)
    moving = block(css, "@media (prefers-reduced-motion: no-preference)")
    assert "transition: opacity 2.4s ease-in-out;" in block(moving, ".index_endpoint .xoxd-slide {")
    assert "animation: xoxd-drift 22s ease-out forwards;" in block(moving, ".index_endpoint .xoxd-slide.is-active {")
    assert "[data-xoxd-paused] .index_endpoint .xoxd-slide.is-active," in moving
    rest = css.replace(moving, "")
    assert "animation: xoxd-drift" not in rest and "transition: opacity" not in rest
    reduced = block(css, "@media (prefers-reduced-motion: reduce)")
    slide = block(reduced, ".index_endpoint .xoxd-slide {")
    assert "transition: none;" in slide and "animation: none;" in slide
    assert "transform: scale(1.02);" in block(css, "@keyframes xoxd-drift")


def test_plate_loads_after_the_page():
    css = code(STAGE_CSS)
    plate = "url('img/hand-tools-plate-1922.jpg')"
    assert css.count(plate) == 1
    assert plate in block(css, ".index_endpoint .xoxd-stage[data-plate] .xoxd-stage__plate {")
    assert "url(" not in block(css, ".index_endpoint .xoxd-stage__plate {")
    assert 'const set = () => stage.setAttribute("data-plate", "true");' in code(STAGE_JS)
    assert '<div class="xoxd-stage__plate"></div>' in INDEX


# --- the marks: chamber and city, home page only ---------------------------------------


def test_marks_row_renders_on_the_home_page_with_alt_and_links():
    home = render("index.html", "index")
    row = home[home.index('<ul class="xoxd-marks">') :]
    row = row[: row.index("</ul>")]
    links = re.findall(r'<a class="xoxd-mark xoxd-mark--(\w+)" href="([^"]+)" rel="noopener"><img src="([^"]+)" alt="([^"]+)"', row)
    assert links == [
        ("light", "https://lametrochamber.com/", "/static/xoxd/img/lewiston-auburn-chamber-logo.png",
         "Lewiston Auburn Metropolitan Chamber of Commerce"),
        ("dark", "https://www.lewistonmaine.gov/", "/static/xoxd/img/city-of-lewiston-logo.png",
         "City of Lewiston, Maine logo"),
    ]
    # Jess: "Chamber and city, no state seal".
    assert len(marks.MARKS) == 2
    for m in marks.MARKS:
        assert "seal" not in m["file"] and "maine-state" not in m["file"]
    # Each mark is between 40 and 56 pixels tall on its ground.
    css = code(STAGE_CSS)
    assert "height: 40px;" in block(css, ".index_endpoint .xoxd-mark img {")
    assert "padding: 6px 10px;" in block(css, ".index_endpoint .xoxd-mark {")
    assert "var(--color-surface-50)" in block(css, ".index_endpoint .xoxd-mark--light {")
    assert "var(--color-surface-950)" in block(css, ".index_endpoint .xoxd-mark--dark {")


def test_marks_show_on_the_home_page_only_and_about_credits_them():
    assert "xoxd_marks" in INDEX
    for path in TEMPLATES.rglob("*.html"):
        if path.name not in ("index.html", "info.html"):
            assert "xoxd_marks" not in path.read_text(), path.name
    about = render("info.html", "info", **about_page("about"))
    other = render("info.html", "info", **about_page("search-syntax"))
    for m in marks.MARKS:
        # Jinja escapes the apostrophe, as SearXNG's autoescape does.
        assert f"<p>{markupsafe.escape(m['credit'])}</p>" in about
        assert "not yet confirmed" in m["credit"] and "December 10, 2026" in m["credit"]
        assert m["credit"] not in other
    assert marks.NOT_AFFILIATED in about and "xoxd-marks" not in about.replace("xoxd-marks-credit", "")
    assert "kwargs['xoxd_marks'] = XOXD_MARKS" in WEBAPP


@pytest.mark.parametrize("name", ["info.html", "404.html"])
def test_pages_without_the_stage_render_and_carry_none_of_it(name):
    extra = about_page("about") if name == "info.html" else {}
    html = render(name, name.split(".")[0], **extra)
    assert "</html>" in html
    for absent in ("xoxd-stage", "xoxd-slide", "xoxd-marks\"", "xoxd-stage-data", "img/unsplash-"):
        assert absent not in html, absent

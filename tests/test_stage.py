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
import pytest

from xoxd_search import brand, stage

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
    # Jess, TIN-8889 edc04c4a: the footer sentence stays, under the row.
    assert brand.FOOTER == "Backend infrastructure may include offsite burst compute provided by Modal Labs and GCP."
    rest = re.sub(r'<ul class="xoxd-footer-row">.*?</ul>', "", foot, flags=re.S)
    assert rest.split() == f'<p class="xoxd-footer-note">{brand.FOOTER}</p>'.split()
    assert foot.index("xoxd-footer-row") < foot.index("xoxd-footer-note")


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

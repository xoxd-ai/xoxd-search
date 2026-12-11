# SPDX-License-Identifier: AGPL-3.0-or-later
"""Make this your search engine (TIN-9053): the OpenSearch description, the
guide page at /default-search, its links and the store buttons."""

from __future__ import annotations

import ast
import re
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import jinja2

from xoxd_search import brand, default_engine, marks, site_meta

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party/searxng/searx"
TEMPLATES = SEARX / "templates/simple"
WEBAPP = (SEARX / "webapp.py").read_text()
BASE = (TEMPLATES / "base.html").read_text()
HEAD = (TEMPLATES / "head_extra.html").read_text()
SCRIPT = (ROOT / "theme/xoxd-default-search.js").read_text()
MAPPING = (ROOT / "theme/searxng-xoxd.css").read_text()
OS = "{http://a9.com/-/spec/opensearch/1.1/}"
SITE = "https://search.xoxd.ai/"
STORES = {
    "XOXD_FIREFOX_ADDON_URL": "https://addons.mozilla.org/en-US/firefox/addon/great-falls-metasearch/",
    "XOXD_CHROME_EXTENSION_URL": "https://chromewebstore.google.com/detail/great-falls-metasearch/abc",
}

ENV = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(SEARX / "templates")),
    autoescape=jinja2.select_autoescape(["html", "xml"]),
    trim_blocks=True,
    lstrip_blocks=True,
    extensions=["jinja2.ext.loopcontrols"],
)


class Prefs:
    def get_value(self, key):
        return {"simple_style": "auto", "center_alignment": False}.get(key)


def url_for(endpoint, **kw):
    if endpoint == "static":
        return "/static/" + kw["filename"]
    path = {"index": "/", "opensearch": "/opensearch.xml", "default_search": "/default-search"}.get(endpoint)
    path = path or "/" + endpoint + "/" + kw.get("pagename", "")
    return SITE.rstrip("/") + path if kw.get("_external") else path


def render(template_name: str, endpoint: str, **extra) -> str:
    """One page through the real templates, with what webapp.render() passes."""
    ctx = dict(
        url_for=url_for,
        _=lambda text, **kw: text,
        get_setting=lambda key, default=None: {"brand.custom.links": {}}.get(key, default),
        preferences=Prefs(),
        endpoint=endpoint,
        errors=[],
        locale_rfc5646="en",
        rtl=False,
        instance_name=brand.DISPLAY_NAME,
        xoxd_brand=brand.PAGE_STRINGS,
        xoxd_marks=marks.MARKS,
        xoxd_not_affiliated=marks.NOT_AFFILIATED,
        xoxd_engine_name=default_engine.SHORT_NAME,
        xoxd_engine_links=default_engine.links("en"),
        xoxd_share=site_meta.share(endpoint, SITE + "page", SITE, SITE + "static/x.png"),
        client_settings="",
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
    ctx.update(extra)
    return ENV.get_template("simple/" + template_name).render(**ctx)


def opensearch_xml(autocomplete: str = "duckduckgo") -> ET.Element:
    text = render("opensearch.xml", "opensearch", autocomplete=autocomplete, xoxd_engine=default_engine.opensearch(SITE))
    assert text.startswith('<?xml version="1.0" encoding="utf-8"?>')
    return ET.fromstring(text.encode())


def guide_page(env=None, locale="en") -> str:
    return render("default_search.html", "default_search", xoxd_engine=default_engine.context(locale, SITE, env or {}))


# --- OpenSearch ---------------------------------------------------------------------


def test_short_name_fits_the_spec_and_the_full_name_is_long_name():
    doc = opensearch_xml()
    short = doc.find(OS + "ShortName").text
    assert short == default_engine.SHORT_NAME == "Great Falls"
    assert len(short) <= 16  # OpenSearch 1.1
    assert doc.find(OS + "LongName").text == brand.DISPLAY_NAME == default_engine.LONG_NAME
    assert brand.DISPLAY_NAME in doc.find(OS + "Description").text
    assert "SearXNG" not in doc.find(OS + "Description").text


def test_search_address_is_get_and_absolute_and_suggestions_are_json():
    doc = opensearch_xml()
    urls = {u.get("rel"): u for u in doc.findall(OS + "Url")}
    results = urls["results"]
    assert results.get("method") == "GET" and results.get("type") == "text/html"
    assert results.get("template") == "https://search.xoxd.ai/search?q={searchTerms}"
    assert not list(results)  # no POST <Param>
    suggest = urls["suggestions"]
    assert suggest.get("type") == "application/x-suggestions+json" and suggest.get("method") == "GET"
    assert suggest.get("template") == "https://search.xoxd.ai/autocompleter?q={searchTerms}"
    assert urls["self"].get("template") == "https://search.xoxd.ai/opensearch.xml"
    # Without autocomplete the description names no suggestions address.
    off = opensearch_xml(autocomplete="")
    assert "suggestions" not in {u.get("rel") for u in off.findall(OS + "Url")}


def test_template_never_sends_post_whatever_the_form_method():
    template = (TEMPLATES / "opensearch.xml").read_text()
    assert "opensearch_method" not in template and "POST" not in template and "<Param" not in template
    route = WEBAPP[WEBAPP.index("def opensearch():") : WEBAPP.index("@app.route('/manifest.json'")]
    assert "get_value('method')" not in route
    assert "xoxd_default_engine.opensearch(url_for('index', _external=True))" in route


def test_icons_are_absolute_small_and_from_the_favicon_art():
    doc = opensearch_xml()
    images = doc.findall(OS + "Image")
    assert [(i.get("width"), i.get("height"), i.get("type")) for i in images] == [
        ("16", "16", "image/png"),
        ("64", "64", "image/png"),
    ]
    for image, size in zip(images, (16, 64)):
        assert image.text == f"https://search.xoxd.ai/static/themes/simple/xoxd/icons/search-{size}.png"
    for size in (16, 32, 48, 64, 128):
        data = (ROOT / f"theme/icons/search-{size}.png").read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", data[16:24]) == (size, size)
        # Firefox refuses a remote OpenSearch icon over 10 kilobytes (MDN).
        assert len(data) < 10 * 1024
    assert "favicon.svg" in (ROOT / "theme/icons/NOTICE").read_text()
    image = (ROOT / "image/BUILD.bazel").read_text()
    assert 'srcs = ["//theme:search_icons"],' in image and 'prefix = APP + "/searx/static/themes/simple/xoxd/icons",' in image


def test_every_page_advertises_the_engine_by_its_short_name():
    assert '<link title="{{ xoxd_engine_name }}" type="application/opensearchdescription+xml" rel="search" href="{{ opensearch_url }}">' in BASE
    assert "kwargs['xoxd_engine_name'] = xoxd_default_engine.SHORT_NAME" in WEBAPP
    for name, endpoint in (("index.html", "index"), ("default_search.html", "default_search")):
        extra = {"xoxd_engine": default_engine.context("en", SITE, {})} if name == "default_search.html" else {}
        if name == "index.html":
            from xoxd_search import stage

            extra["xoxd_stage"] = stage.context("en", ["en"])
        html = render(name, endpoint, **extra)
        assert '<link title="Great Falls" type="application/opensearchdescription+xml" rel="search"' in html, name


def view(name: str, **names):
    """Run a view function's own source from webapp.py with stand-ins for what
    it reads from Flask. Flask is not in the test environment, so this pins
    the route bodies, not the URL map or webapp.render()."""
    tree = ast.parse(WEBAPP)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    node.decorator_list = []
    module = ast.Module(body=[node], type_ignores=[])
    calls = []

    def fake_render(template_name, **kwargs):
        calls.append((template_name, kwargs))
        return render(template_name, name, **kwargs)

    class Preferences:
        def get_value(self, key):
            return {"locale": "en", "autocomplete": "duckduckgo"}[key]

    namespace = {
        "render": fake_render,
        "url_for": url_for,
        "sxng_request": type("SxngRequest", (), {"preferences": Preferences()})(),
        "xoxd_default_engine": default_engine,
        "Response": lambda response, status, mimetype: {"body": response, "status": status, "mimetype": mimetype},
    }
    namespace.update(names)
    exec(compile(module, "webapp.py", "exec"), namespace)
    return namespace[name](), calls


def test_opensearch_route_body_renders_a_get_description():
    resp, calls = view("opensearch")
    assert [c[0] for c in calls] == ["opensearch.xml"]
    assert resp["status"] == 200 and resp["mimetype"] == "application/opensearchdescription+xml"
    doc = ET.fromstring(resp["body"].encode())
    urls = {u.get("rel"): u for u in doc.findall(OS + "Url")}
    assert urls["results"].get("template") == "https://search.xoxd.ai/search?q={searchTerms}"
    assert urls["results"].get("method") == "GET"
    assert urls["suggestions"].get("template") == "https://search.xoxd.ai/autocompleter?q={searchTerms}"
    assert doc.find(OS + "ShortName").text == "Great Falls"


def test_default_search_route_body_renders_every_guide_and_reads_the_store_env(monkeypatch):
    for key in STORES:
        monkeypatch.delenv(key, raising=False)
    html, calls = view("default_search")
    assert [c[0] for c in calls] == ["default_search.html"]
    ids = re.findall(r'<section class="xoxd-engine__guide" id="guide-([a-z-]+)"', html)
    assert ids == default_engine.ORDER
    assert 'id="copy-other" readonly value="https://search.xoxd.ai/search?q=%s"' in html
    assert "Add to Firefox" not in html

    monkeypatch.setenv("XOXD_FIREFOX_ADDON_URL", STORES["XOXD_FIREFOX_ADDON_URL"])
    html, _ = view("default_search")
    assert f'href="{STORES["XOXD_FIREFOX_ADDON_URL"]}"' in html and "Add to Chrome" not in html


# --- the guide page -----------------------------------------------------------------


def test_route_and_template_are_the_forks_own():
    assert "@app.route('/default-search', methods=['GET'])\ndef default_search():" in WEBAPP
    assert "'default_search.html'" in WEBAPP
    assert "xoxd_default_engine.context(" in WEBAPP
    import json

    overlay = json.loads((ROOT / "third_party/searxng.vendor.json").read_text())["overlay_files"]
    assert "searx/templates/simple/default_search.html" in overlay
    assert "searx/templates/simple/opensearch.xml" in overlay


def test_page_has_every_guide_in_the_markup_for_scripts_off():
    html = guide_page()
    assert "<h1 id=\"xoxd-engine-title\">Make this your search engine</h1>" in html
    assert "<title>Make this your search engine - Great Falls Metasearch</title>" in html
    ids = re.findall(r'<section class="xoxd-engine__guide" id="guide-([a-z-]+)"', html)
    assert ids == default_engine.ORDER == [
        "firefox",
        "chrome",
        "edge",
        "safari-mac",
        "safari-ios",
        "firefox-android",
        "chrome-android",
    ]
    # No guide is hidden in the markup; only the script hides any.
    for section in re.findall(r'<section class="xoxd-engine__guide"[^>]*>', html):
        assert "hidden" not in section
    # The browser list is plain links to each guide.
    assert re.findall(r'<a href="#guide-([a-z-]+)" data-guide=', html) == ids


def test_each_guide_has_at_most_four_steps_in_plain_words():
    ctx = default_engine.context("en", SITE, {})
    for guide in ctx["guides"]:
        assert 1 <= len(guide["steps"]) <= 4, guide["id"]
        for step in guide["steps"]:
            assert "{" not in step and "}" not in step, step
    by = {g["id"]: g for g in ctx["guides"]}
    # The browser offers the engine after a visit; the steps say so.
    assert by["firefox"]["steps"][1] == "Choose Add “Great Falls”."
    for key in ("chrome", "edge", "chrome-android"):
        assert by[key]["steps"][0] == "Search for anything on this site once.", key
    assert "Make default" in by["chrome"]["steps"][3]
    assert "Search engine used in the address bar" in by["edge"]["steps"][3]
    assert "Add search engine" in by["firefox-android"]["steps"][1]
    # Safari says plainly that it cannot be done.
    for key in ("safari-mac", "safari-ios"):
        assert "only the search engines Apple lists" in by[key]["lead"], key


def test_copy_fields_carry_the_get_template_where_a_step_needs_it():
    html = guide_page()
    template = "https://search.xoxd.ai/search?q=%s"
    for key in ("firefox", "chrome", "edge", "firefox-android"):
        assert f'<input type="text" id="copy-{key}" readonly value="{template}"' in html, key
    assert 'id="copy-firefox-android-suggest" readonly value="https://search.xoxd.ai/autocompleter?q=%s"' in html
    assert 'id="copy-other" readonly value="https://search.xoxd.ai/search?q=%s"' in html
    for key in ("safari-mac", "safari-ios", "chrome-android"):
        assert f'id="copy-{key}"' not in html, key
    # Each copy button waits for the script, and each field has a label.
    buttons = re.findall(r"(<button [^>]*data-copy=[^>]*>)([^<]*)</button>", html)
    assert len(buttons) == 6
    for button, label in buttons:
        assert " hidden " in button and 'aria-live="polite"' in button
        assert 'data-copied-text="Copied"' in button and label == "Copy"
    for field in re.findall(r'<input type="text" id="(copy-[a-z-]+)"', html):
        assert f'<label for="{field}">' in html, field


def test_store_buttons_show_only_when_their_store_is_set():
    html = guide_page()
    assert "Add to Firefox" not in html and "Add to Chrome" not in html
    assert "xoxd-engine__store" not in html

    html = guide_page(STORES)
    assert f'<a class="button xoxd-engine__store-button" href="{STORES["XOXD_FIREFOX_ADDON_URL"]}" rel="noopener">Add to Firefox</a>' in html
    assert f'<a class="button xoxd-engine__store-button" href="{STORES["XOXD_CHROME_EXTENSION_URL"]}" rel="noopener">Add to Chrome</a>' in html
    # Each button sits in its own browser's guide.
    firefox = html[html.index('id="guide-firefox"') : html.index('id="guide-chrome"')]
    chrome = html[html.index('id="guide-chrome"') : html.index('id="guide-edge"')]
    assert "Add to Firefox" in firefox and "Add to Chrome" not in firefox
    assert "Add to Chrome" in chrome and "Windows and Mac" in chrome

    only = guide_page({"XOXD_FIREFOX_ADDON_URL": STORES["XOXD_FIREFOX_ADDON_URL"]})
    assert "Add to Firefox" in only and "Add to Chrome" not in only


def test_a_store_address_off_its_store_shows_no_button():
    assert default_engine.store_links({}) == {}
    assert default_engine.store_links({"XOXD_FIREFOX_ADDON_URL": "  "}) == {}
    assert default_engine.store_links(
        {"XOXD_FIREFOX_ADDON_URL": "https://example.test/addon", "XOXD_CHROME_EXTENSION_URL": "http://chromewebstore.google.com/x"}
    ) == {}
    assert default_engine.store_links(STORES) == {
        "firefox": STORES["XOXD_FIREFOX_ADDON_URL"],
        "chrome": STORES["XOXD_CHROME_EXTENSION_URL"],
    }
    assert set(default_engine.STORE_ENV.values()) == set(STORES)


def test_script_makes_no_request_and_stores_nothing():
    code = re.sub(r"^\s*//.*$", "", SCRIPT, flags=re.M)
    for absent in (
        "fetch(",
        "XMLHttpRequest",
        "EventSource",
        "sendBeacon",
        "WebSocket",
        "localStorage",
        "sessionStorage",
        "indexedDB",
        "document.cookie",
        "http://",
        "https://",
        "import(",
    ):
        assert absent not in code, absent
    assert "navigator.userAgent" in code
    # Every guide id the script can pick is a guide the page has.
    picked = set(re.findall(r'return "([a-z-]+)";', code))
    assert picked == set(default_engine.ORDER)


def test_script_loads_on_the_guide_page_only():
    gate = HEAD[HEAD.index("{% if endpoint == 'default_search' %}") :]
    gate = gate[: gate.index("{% endif %}")]
    assert "filename='xoxd/xoxd-default-search.js'" in gate
    assert HEAD.count("xoxd-default-search.js") == 1
    assert '"//theme:xoxd-default-search.js",' in (ROOT / "image/BUILD.bazel").read_text()


def test_home_page_and_about_link_to_the_guide():
    from xoxd_search import stage

    home = render("index.html", "index", xoxd_stage=stage.context("en", ["en"]))
    assert '<p class="xoxd-engine-link"><a href="/default-search">Make this your search engine</a></p>' in home
    # Under the search box, inside the stage's centre column.
    assert home.index('id="search"') < home.index("xoxd-engine-link") < home.index("xoxd-photo-credit")
    page = type("Page", (), {"title": "About", "html": "<p>About</p>"})()
    about = render(
        "info.html",
        "info",
        all_pages=[("about", "en", page)],
        active_page=page,
        active_pagename="about",
        pagename="about",
    )
    assert '<a href="/default-search">Make Great Falls Metasearch your search engine</a>' in about
    # The footer row keeps its three links.
    footer = BASE[BASE.index("<footer>") : BASE.index("</footer>")]
    assert "default_search" not in footer


def test_other_locales_get_english_marked_as_english():
    assert default_engine.page_code("fr") == "en"
    assert default_engine.context("fr", SITE, {})["english"] is True
    assert default_engine.context("en-US", SITE, {})["english"] is False
    html = guide_page(locale="fr")
    assert '<div class="xoxd-engine" lang="en" dir="ltr">' in html
    assert default_engine.links("ar")["english"] is True
    # The translation pass owes the stage catalogue's other five languages.
    assert set(default_engine.WORDS) == {"en"}
    assert default_engine.NEEDS_TRANSLATION == ["so", "fr", "pt", "ar", "es"]


def test_house_punctuation_in_every_line():
    def strings(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for v in value.values():
                yield from strings(v)
        elif isinstance(value, list):
            for v in value:
                yield from strings(v)

    lines = list(strings(default_engine.WORDS)) + [default_engine.DESCRIPTION]
    assert lines
    for line in lines:
        assert line.strip() == line, line
        for bad in ("—", " – ", " -- ", ";"):
            assert bad not in line, (line, bad)


def test_phone_targets_reach_44_pixels():
    phone = MAPPING[MAPPING.rindex("@media screen and (max-width: 600px)") :]
    for selector in (".xoxd-engine__pick a,", ".xoxd-engine__store-button,", ".xoxd-engine__copy-row button {"):
        assert selector in phone, selector
    assert "min-height: 44px;" in phone
    stage_css = (ROOT / "theme/xoxd-stage.css").read_text()
    link = stage_css[stage_css.index(".index_endpoint .xoxd-engine-link a {") :]
    assert "min-height: 44px;" in link[: link.index("}")]


def test_ios_browsers_other_than_safari_get_every_guide():
    code = re.sub(r"^\s*//.*$", "", SCRIPT, flags=re.M)
    ios = code[code.index("if (/iPhone|iPad|iPod/.test(ua)") :]
    ios = ios[: ios.index("if (/Android/.test(ua))")]
    # Chrome, Firefox, Edge and Opera on iOS are not told they are Safari.
    for token in ("CriOS", "FxiOS", "EdgiOS", "OPiOS"):
        assert token in ios, token
    assert re.search(r'if \(/CriOS\\/\|FxiOS\\/\|EdgiOS\\/\|OPiOS\\/[^)]*\.test\(ua\)\) return "";\n\s*return "safari-ios";', ios)
    by = {g["id"]: g for g in default_engine.context("en", SITE, {})["guides"]}
    assert by["safari-ios"]["browser"] == "Safari on iPhone and iPad"
    assert by["safari-ios"]["steps"][1] == "Tap Share. If you do not see Share, tap ⋯ first."


def test_firefox_fallback_names_the_add_button_under_search_shortcuts():
    by = {g["id"]: g for g in default_engine.context("en", SITE, {})["guides"]}
    fallback = by["firefox"]["fallback"]
    assert "Search Shortcuts table" in fallback and "Add" in fallback
    assert "Default Search Engine" not in fallback


def test_self_hosted_firefox_button_shows_only_with_the_signed_file(tmp_path):
    # Jess, December 10 2026: "Firefox, self-hosted". The button points at the
    # signed file on this host, and only while the image has that file.
    url = "https://search.xoxd.ai/addons/firefox/great-falls-metasearch-1.0.0.xpi"
    env = {"XOXD_FIREFOX_ADDON_URL": url, "XOXD_ADDON_DIR": str(tmp_path)}
    html = guide_page(env)
    assert "Add to Firefox" not in html and "xoxd-engine__store" not in html

    (tmp_path / "great-falls-metasearch-1.0.0.xpi").write_bytes(b"PK\x03\x04")
    html = guide_page(env)
    firefox = html[html.index('id="guide-firefox"') : html.index('id="guide-chrome"')]
    assert f'<a class="button xoxd-engine__store-button" href="{url}" rel="noopener">Add to Firefox</a>' in firefox
    assert "Firefox asks you to allow this site to add it, then to confirm the change." in firefox
    assert "Add to Chrome" not in html

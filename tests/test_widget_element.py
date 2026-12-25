# SPDX-License-Identifier: AGPL-3.0-or-later
"""The dedicated site search element, <xoxd-gftb-search> (TIN-8889).

Jess asked for "a dedicated local widget" (Linear TIN-8889, ``45f91eba``).
These tests hold the element's script, its demo page and headers, the embed
lines, the colours' contrast and the routes. The search states themselves run
in ``tests/widget_element.test.cjs`` with ``node --test tests/``, on a fake
fetch and a fake clock.

The JSON the element reads, ``/widget/gftb/search``, is unchanged; its tests
are in ``test_widget.py``.
"""

from __future__ import annotations

import ast
import hashlib
import html.parser
import re
from pathlib import Path

from xoxd_search import widget

ROOT = Path(__file__).absolute().parents[1]
WEBAPP = (ROOT / "third_party/searxng/searx/webapp.py").read_text()
AGENTS = (ROOT / "AGENTS.md").read_text()
FILES = ROOT / "xoxd_search/widget"
SCRIPT = (FILES / "gftb-search.js").read_text()
DEMO_CSS = (FILES / "gftb-demo.css").read_text()
STATES = (ROOT / "tests/widget_element.test.cjs").read_text()

# The files the club's pages embed today, as merged in xoxd-search 30. The
# element is a new file beside them; these two do not change.
OLD_FILES = {
    "gftb-widget.js": "27ba69ca69300e1e30cfb1bc8e9ea54279001c17daa2977905cadaee430d576d",
    "gftb-widget.css": "f8ae1e0cbe58697eee48489c39e55d6af2b2cbc95f0d642bf347fb2cde0101bc",
}


def _route(name, namespace):
    tree = ast.parse(WEBAPP)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    node.decorator_list = []
    exec(compile(ast.Module(body=[node], type_ignores=[]), "webapp.py", "exec"), namespace)
    return namespace[name]


def _response(response="", status=200, mimetype=None, headers=None):
    return {"body": response, "status": status, "mimetype": mimetype, "headers": headers or {}}


class _Tags(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.inline: list[str] = []
        self._tag = ""

    def handle_starttag(self, tag, attrs):
        self._tag = tag
        self.tags.append((tag, {k: v or "" for k, v in attrs}))

    def handle_data(self, data):
        if self._tag in ("script", "style") and data.strip():
            self.inline.append(data)

    def handle_endtag(self, tag):
        self._tag = ""


def _parse(text):
    p = _Tags()
    p.feed(text)
    p.close()
    return p


# --- routes and files -----------------------------------------------------------


def test_the_old_widget_files_are_untouched():
    for name, prefix in OLD_FILES.items():
        assert hashlib.sha256((FILES / name).read_bytes()).hexdigest() == prefix, name


def test_the_element_and_the_demo_have_their_routes():
    assert "@app.route('/widget/gftb/demo', methods=['GET'])\ndef xoxd_widget_demo():" in WEBAPP
    assert widget.DEMO_PATH == "/widget/gftb/demo"
    assert widget.ELEMENT_SCRIPT_PATH == "/widget/gftb-search.js"
    serve = _route("xoxd_widget_asset", {"Response": _response, "xoxd_widget": widget})
    js = serve("gftb-search.js")
    assert js["status"] == 200 and js["mimetype"] == "text/javascript" and js["body"] == SCRIPT.encode()
    assert js["headers"]["Cross-Origin-Resource-Policy"] == "cross-origin"
    assert js["headers"]["Cache-Control"] == "public, max-age=3600"
    css = serve("gftb-demo.css")
    assert css["status"] == 200 and css["mimetype"] == "text/css" and css["body"] == DEMO_CSS.encode()
    for name in ("gftb-demo.html", "gftb-search.JS", "demo", "gftb-search.js.map"):
        assert serve(name)["status"] == 404, name


def test_the_demo_route_serves_the_page_with_its_headers():
    got = _route("xoxd_widget_demo", {"Response": _response, "xoxd_widget": widget})()
    assert got["status"] == 200 and got["mimetype"] == "text/html"
    h = got["headers"]
    assert h["Cache-Control"] == "public, max-age=300"
    assert h["X-Content-Type-Options"] == "nosniff"
    assert h["Referrer-Policy"] == "no-referrer"
    assert h["Cross-Origin-Opener-Policy"] == "same-origin"
    csp = dict(d.strip().split(" ", 1) for d in h["Content-Security-Policy"].split(";"))
    assert csp["default-src"] == "'none'"
    for d in ("script-src", "style-src", "connect-src", "img-src", "form-action"):
        assert csp[d] == "'self'", d
    assert csp["base-uri"] == "'none'" and csp["frame-ancestors"] == "'none'"
    assert "unsafe" not in h["Content-Security-Policy"]


def test_the_demo_page_has_no_inline_code_and_loads_only_this_host():
    body = widget.demo_page()[0].decode()
    p = _parse(body)
    assert p.inline == []
    assert not any(k.startswith("on") or k == "style" for _, a in p.tags for k in a)
    for tag, a in p.tags:
        for key in ("src", "href"):
            if key in a and tag in ("script", "link"):
                assert a[key].startswith("/widget/"), (tag, a)
    assert ("script", {"src": widget.ELEMENT_SCRIPT_PATH, "defer": ""}) in p.tags
    assert ("link", {"rel": "stylesheet", "href": "/widget/" + widget.DEMO_STYLE_NAME}) in p.tags
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in body
    assert '<html lang="en">' in body


def test_the_demo_runs_the_element_with_a_plain_form_inside():
    p = _parse(widget.demo_page()[0].decode())
    names = [t for t, _ in p.tags]
    assert names.count(widget.ELEMENT_TAG) == 1
    form = next(a for t, a in p.tags if t == "form")
    assert form["action"] == "/search" and form["method"] == "post" and form["role"] == "search"
    fields = {a["name"]: a.get("value", "") for t, a in p.tags if t == "input"}
    assert fields == {"q": "", "engines": "gftb"}


def test_the_demo_shows_the_embed_lines_for_search_xoxd_ai():
    body = widget.demo_page()[0].decode()
    element, script = widget.element_lines()
    assert html_escape(element + "\n" + script) in body
    assert "{{EMBED}}" not in body


def html_escape(text):
    import html as h

    return h.escape(text, quote=False)


def test_agents_md_shows_the_element_lines_byte_for_byte():
    element, script = widget.element_lines()
    assert "\n" + element + "\n" + script + "\n" in AGENTS


def test_the_element_lines_post_the_stable_gftb_request_with_scripts_off():
    element, script = widget.element_lines()
    p = _parse(element)
    assert p.tags[0] == (widget.ELEMENT_TAG, {"limit": "5"})
    form = p.tags[1][1]
    assert form["action"] == "https://search.xoxd.ai/search" and form["method"] == "post"
    inputs = [a for t, a in p.tags if t == "input"]
    assert {a["name"]: a.get("value", "") for a in inputs} == {"q": "", "engines": "gftb"}
    q = next(a for a in inputs if a["name"] == "q")
    label = next(a for t, a in p.tags if t == "label")
    assert label["for"] == q["id"] and "required" in q and q["maxlength"] == str(widget.MAX_QUERY_CHARS)
    assert _parse(script).tags == [("script", {"src": "https://search.xoxd.ai/widget/gftb-search.js", "defer": ""})]


# --- the script ------------------------------------------------------------------


def _code(text):
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def test_the_script_asks_only_its_forms_origin_and_keeps_nothing():
    code = _code(SCRIPT)
    assert not re.search(r"https?://", code)
    assert 'var PATH = "' + widget.SEARCH_PATH + '"' in SCRIPT
    assert "new URL(form ? form.action : \"\", doc.baseURI).origin" in SCRIPT
    assert 'credentials: "omit"' in SCRIPT and 'referrerPolicy: "no-referrer"' in SCRIPT
    assert 'cache: "no-store"' in SCRIPT
    for banned in (
        "document.cookie",
        "localStorage",
        "sessionStorage",
        "indexedDB",
        "sendBeacon",
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "new Function",
        "XMLHttpRequest",
        "import(",
        "@import",
        "url(",
        "@font-face",
        "<img",
        "new Image",
        "window.open",
    ):
        assert banned not in code, banned
    assert code.count(".fetch(") == 1


def test_the_script_cancels_debounces_and_limits():
    assert "new env.AbortController()" in SCRIPT and "ctrl.abort()" in SCRIPT
    assert "signal: own.signal" in SCRIPT
    assert "var DEBOUNCE_MS = 250;" in SCRIPT
    assert "var SLOW_MS = 2500;" in SCRIPT and "var TIMEOUT_MS = 10000;" in SCRIPT
    assert "var MAX_LIMIT = 10;" in SCRIPT and widget.MAX_RESULTS == 10
    assert f"var MAX_QUERY_CHARS = {widget.MAX_QUERY_CHARS};" in SCRIPT


def test_every_state_has_words():
    for state in ("short", "loading", "slow", "notready", "error", "timeout"):
        assert re.search(rf"\b{state}: \"[^\"]{{6,}}\"", SCRIPT), state
    assert '" pages found."' in SCRIPT and '"1 page found."' in SCRIPT
    assert '"No page matches “"' in SCRIPT


def test_the_script_is_reachable_by_keyboard_and_screen_readers():
    assert 'attachShadow({ mode: "open" })' in SCRIPT
    assert 'status.setAttribute("role", "status")' in SCRIPT
    assert 'status.setAttribute("aria-live", "polite")' in SCRIPT
    assert 'box.setAttribute("role", "search")' in SCRIPT
    assert 'label.htmlFor = "q"' in SCRIPT
    assert 'input.setAttribute("aria-describedby", "hint status")' in SCRIPT
    assert 'input.setAttribute("aria-controls", "list")' in SCRIPT
    assert '"aria-busy"' in SCRIPT
    assert 'event.key === "Escape"' in SCRIPT and 'event.key === "ArrowDown"' in SCRIPT
    assert 'event.key === "ArrowUp"' in SCRIPT
    assert "tabindex" not in SCRIPT.lower()
    assert ":focus-visible{outline:3px solid" in SCRIPT
    # Results are links built with textContent, https only.
    assert 'u.protocol === "https:"' in SCRIPT


def test_the_script_falls_back_to_the_plain_form():
    assert "form.submit();" in SCRIPT
    assert 'fallback.hidden = !(form && (view.state === "error" || view.state === "timeout"));' in SCRIPT
    assert "lightQ.value = norm(input.value);" in SCRIPT


def test_the_styles_are_scoped_to_the_shadow_root_and_fit_320_px():
    assert "shadow.adoptedStyleSheets = [sheet];" in SCRIPT
    assert "flex-wrap:wrap" in SCRIPT and "min-width:0" in SCRIPT
    assert "overflow-wrap:anywhere" in SCRIPT
    # No rule of the element names a page selector: it lives in its shadow root.
    assert "document.head" not in SCRIPT and "document.styleSheets" not in SCRIPT


def _lum(hex_colour):
    rgb = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _ratio(a, b):
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_the_default_colours_meet_wcag_aa_contrast():
    tokens = dict(re.findall(r"--xoxd-gftb-(\w+):(#[0-9a-f]{6})", SCRIPT))
    assert set(tokens) == {"fg", "bg", "muted", "accent", "error", "border"}
    bg = tokens["bg"]
    for text in ("fg", "muted", "accent", "error"):
        assert _ratio(tokens[text], bg) >= 4.5, text
    # The button's words sit on the accent.
    assert _ratio(bg, tokens["accent"]) >= 4.5
    # The input's border is a control boundary: 3 to 1 (WCAG 1.4.11).
    assert _ratio(tokens["border"], bg) >= 3


def test_the_demo_stylesheet_loads_nothing_and_meets_contrast():
    body = _code(DEMO_CSS)
    assert "url(" not in body and "@import" not in body and "@font-face" not in body
    assert _ratio("#1b1b1b", "#ffffff") >= 4.5 and _ratio("#0b5cad", "#ffffff") >= 4.5
    assert _ratio("#1b1b1b", "#f4f4f4") >= 4.5


def test_the_state_tests_cover_each_state():
    for words in ("loading", "slow", "timeout", "error", "empty", "notready", "short", "idle", "results"):
        assert f'"{words}"' in STATES, words
    assert "aborted, true" in STATES and "DEBOUNCE_MS" in STATES and "clampLimit" in STATES

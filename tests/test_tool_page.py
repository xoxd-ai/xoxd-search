# SPDX-License-Identifier: AGPL-3.0-or-later
"""The public site search page for the Great Falls Tool Bus (TIN-8889).

``/gftb-search`` on search.xoxd.ai searches the club's public pages and says
what it searches. These tests hold the routes, the headers, the plain form
that works with scripts off, the words, the stylesheet's contrast in both
modes and the absence of inline code and other hosts.
"""

from __future__ import annotations

import ast
import html.parser
import re
from pathlib import Path

from xoxd_search import tool_page

ROOT = Path(__file__).absolute().parents[1]
WEBAPP = (ROOT / "third_party/searxng/searx/webapp.py").read_text()
AGENTS = (ROOT / "AGENTS.md").read_text()
PAGE = (ROOT / "xoxd_search/tool_page/gftb-search.html").read_text()
STYLE = (ROOT / "xoxd_search/tool_page/gftb-search.css").read_text()


def _route(name, namespace):
    tree = ast.parse(WEBAPP)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    node.decorator_list = []
    exec(compile(ast.Module(body=[node], type_ignores=[]), "webapp.py", "exec"), namespace)
    return namespace[name]


def _response(response="", status=200, mimetype=None, headers=None):
    return {"body": response, "status": status, "mimetype": mimetype, "headers": headers or {}}


class _Page(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.inline: list[str] = []
        self.text: list[str] = []
        self._tag = ""

    def handle_starttag(self, tag, attrs):
        self._tag = tag
        self.tags.append((tag, {k: v or "" for k, v in attrs}))

    def handle_endtag(self, tag):
        self._tag = ""

    def handle_data(self, data):
        if self._tag in ("script", "style") and data.strip():
            self.inline.append(data)
        elif data.strip():
            self.text.append(data.strip())


def _parse():
    p = _Page()
    p.feed(PAGE)
    p.close()
    return p


def _serve(name):
    return _route(name, {"Response": _response, "xoxd_tool_page": tool_page})()


# --- routes and headers -----------------------------------------------------------


def test_the_routes_are_in_the_webapp_overlay():
    assert "@app.route('/gftb-search', methods=['GET'])\ndef xoxd_gftb_search_page():" in WEBAPP
    assert "@app.route('/gftb-search.css', methods=['GET'])\ndef xoxd_gftb_search_style():" in WEBAPP
    assert "from xoxd_search import tool_page as xoxd_tool_page" in WEBAPP
    assert tool_page.PATH == "/gftb-search" and tool_page.STYLE_PATH == "/gftb-search.css"


def test_the_page_is_served_with_cache_and_security_headers():
    got = _serve("xoxd_gftb_search_page")
    assert got["status"] == 200 and got["mimetype"] == "text/html"
    assert got["body"] == PAGE.encode()
    h = got["headers"]
    assert h["Cache-Control"] == "public, max-age=300"
    assert h["X-Content-Type-Options"] == "nosniff"
    assert h["Referrer-Policy"] == "no-referrer"
    assert h["Cross-Origin-Opener-Policy"] == "same-origin"
    assert "Set-Cookie" not in h
    csp = dict(d.strip().split(" ", 1) for d in h["Content-Security-Policy"].split(";"))
    assert csp["default-src"] == "'none'"
    for d in ("script-src", "style-src", "connect-src", "img-src", "form-action"):
        assert csp[d] == "'self'", d
    assert csp["base-uri"] == "'none'" and csp["frame-ancestors"] == "'none'"
    assert "unsafe" not in h["Content-Security-Policy"]


def test_the_stylesheet_is_served_and_cached_an_hour():
    got = _serve("xoxd_gftb_search_style")
    assert got["status"] == 200 and got["mimetype"] == "text/css" and got["body"] == STYLE.encode()
    assert got["headers"]["Cache-Control"] == "public, max-age=3600"
    assert got["headers"]["X-Content-Type-Options"] == "nosniff"


# --- the page ---------------------------------------------------------------------


def test_the_page_has_no_inline_code_and_loads_only_this_host():
    p = _parse()
    assert p.inline == []
    assert not any(k.startswith("on") or k == "style" for _, a in p.tags for k in a)
    loads = [(t, a.get("src") or a.get("href")) for t, a in p.tags if t in ("script", "link", "img", "iframe")]
    assert loads == [("link", tool_page.STYLE_PATH), ("script", tool_page.SCRIPT_PATH)]
    assert ("script", {"src": "/widget/gftb-search.js", "defer": ""}) in p.tags


def test_the_plain_form_posts_the_stable_gftb_request_with_scripts_off():
    p = _parse()
    assert [t for t, _ in p.tags].count("xoxd-gftb-search") == 1
    form = next(a for t, a in p.tags if t == "form")
    assert form == {
        "action": "/search",
        "method": "post",
        "role": "search",
        "aria-label": "Search the Great Falls Tool Bus site",
    }
    inputs = [a for t, a in p.tags if t == "input"]
    assert {a["name"]: a.get("value", "") for a in inputs} == {"q": "", "engines": "gftb"}
    q = next(a for a in inputs if a["name"] == "q")
    label = next(a for t, a in p.tags if t == "label")
    assert label["for"] == q["id"] and q["type"] == "search" and "required" in q and q["maxlength"] == "200"
    assert next(a for t, a in p.tags if t == "button")["type"] == "submit"
    assert "@app.route('/search', methods=['GET', 'POST'])" in WEBAPP


def test_the_page_says_what_it_searches_and_where_the_tools_are():
    text = " ".join(_parse().text)
    assert "Search the Great Falls Tool Bus site" in text
    assert "public pages of greatfallstoolbus.org" in text
    assert "It does not search the members site, so it does not list tools to borrow." in text
    links = [a["href"] for t, a in _parse().tags if t == "a"]
    assert "https://members.greatfallstoolbus.org/tools" in links
    # The page makes no claim about what the service keeps: those words are
    # Jess's to write (brand.DRAFTS, TIN-8889 e280c60f).
    for claim in ("not stored", "never stored", "no log", "not logged", "private", "anonymous", "track"):
        assert claim not in text.lower(), claim


def test_the_page_is_for_phones_and_screen_readers():
    assert '<html lang="en">' in PAGE
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in PAGE
    p = _parse()
    names = [t for t, _ in p.tags]
    assert names.count("h1") == 1 and "main" in names and "header" in names and "footer" in names
    assert "tabindex" not in PAGE


def test_the_footer_matches_the_site_row():
    links = [a["href"] for t, a in _parse().tags if t == "a"]
    assert links[-3:] == ["https://xoxd.ai", "https://greatfallstoolbus.org", "/about"]
    assert "Great Falls Metasearch" in PAGE and "courtesy of xoxd.ai" in PAGE


# --- the stylesheet -----------------------------------------------------------------


def _lum(hex_colour):
    rgb = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _ratio(a, b):
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _modes():
    light = dict(re.findall(r"--(\w+): (#[0-9a-f]{6});", STYLE.split("@media")[0]))
    dark = dict(re.findall(r"--(\w+): (#[0-9a-f]{6});", STYLE.split("@media (prefers-color-scheme: dark)")[1].split("}\n}")[0]))
    return {"light": light, "dark": dark}


def test_both_modes_meet_wcag_aa_contrast():
    for mode, c in _modes().items():
        assert set(c) == {"fg", "bg", "muted", "accent", "error", "border"}, mode
        for text in ("fg", "muted", "accent", "error"):
            assert _ratio(c[text], c["bg"]) >= 4.5, (mode, text)
        assert _ratio(c["bg"], c["accent"]) >= 4.5, (mode, "button")
        assert _ratio(c["border"], c["bg"]) >= 3, (mode, "border")


def test_the_stylesheet_loads_nothing_and_sets_the_elements_colours():
    body = re.sub(r"/\*.*?\*/", "", STYLE, flags=re.S)
    assert "url(" not in body and "@import" not in body and "@font-face" not in body
    for token in ("fg", "bg", "muted", "accent", "error", "border"):
        assert f"--xoxd-gftb-{token}: var(--{token});" in body, token
    assert "flex-wrap: wrap" in body and "min-width: 0" in body
    assert ":focus-visible" in body and "outline: 3px solid" in body


def test_agents_md_names_the_page():
    assert "### Site search page" in AGENTS
    assert "`/gftb-search`" in AGENTS

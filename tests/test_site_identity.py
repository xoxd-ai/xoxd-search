# SPDX-License-Identifier: AGPL-3.0-or-later
"""The site's own icons, description, share tags and alt text (TIN-9053).

Jess saw that the favicon and the alt text had not gone live: the page icons
were upstream's SearXNG mark, the description was upstream's and no page had
share tags. The heron (tools/build_icons.py) now draws every page icon, every
page carries the site's description and share tags, and no tag a crawler or
a share preview reads carries the visitor's query."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import re
import struct
import zlib
from html.parser import HTMLParser
from pathlib import Path

import jinja2
import pytest

from xoxd_search import brand, default_engine, marks, site_meta, stage

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party/searxng/searx"
TEMPLATES = SEARX / "templates/simple"
IMG = SEARX / "static/themes/simple/img"
ICONS = ROOT / "theme/icons"
WEBAPP = (SEARX / "webapp.py").read_text()
BASE = (TEMPLATES / "base.html").read_text()
SITE = "https://search.xoxd.ai/"


def load_tool():
    spec = importlib.util.spec_from_file_location("build_icons", ROOT / "tools/build_icons.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TOOL = load_tool()

# tools/build_icons.py made these with librsvg 2.57.1 and fontTools 4.61.1.
# Run it again after a change to the heron, the fonts or the layout, then
# update the digests.
PINS = {
    "third_party/searxng/searx/static/themes/simple/img/favicon.svg": "3a5b62792b5f31750a7d6fb8c8936946355e71427d38bad7b1ba0f28f52f32c3",
    "third_party/searxng/searx/static/themes/simple/img/favicon.png": "9e2faa7528809305e8b13210a76ef7e2c8d9af213210264c48ce5bc8ba28620c",
    "third_party/searxng/searx/static/themes/simple/img/favicon.ico": "ba41d81eb9744a1b9bf401465ef98f84d621b6276a7afc7fe67faee19363ae71",
    "third_party/searxng/searx/static/themes/simple/img/apple-touch-icon.png": "2ca47dcc5171485c4504d627357b5f85e2b8e8a521465636f5af968ea1666f00",
    "third_party/searxng/searx/static/themes/simple/img/192.png": "079ba200978979cd0fe7ede2d97f4025eed4c75c111ed52d855e2b913b49ea44",
    "third_party/searxng/searx/static/themes/simple/img/512.png": "5220bbf095941640ab0d5b392311ebae43f71cb27d303eb5a0a53c1468c4ec7c",
    "theme/icons/heron-square.svg": "a75310f234d993fcc99fd0af98965b31c7bf895a659661b847f111dceee0a371",
    "theme/icons/heron-maskable.svg": "8d43a783ca82e8ebab72a73cd898d8a0b03e7f813507e176d55ed3d7bfe90751",
    "third_party/searxng/searx/static/themes/simple/img/maskable-512.png": "ecba59b1bd60b1d5520daad9b698aca3f5e6bb47a95f4fc85e19c6e99375cfae",
    "theme/icons/share-card.svg": "38c0e4856f64f57160959661a976fe1940640c912c91e61a607329d9b5ef8470",
    "theme/icons/share-card.png": "eb9bd00391daa8ed1d975867cb9b2d11910263d8a5357487711b1590890bedc7",
}


def size(png: bytes) -> tuple[int, int]:
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", png[16:24])


def rgba(png: bytes) -> tuple[int, int, list[bytes]]:
    """Decode an 8-bit RGB or RGBA PNG into RGBA rows. librsvg writes an
    opaque picture as RGB."""
    pos, idat, width = 8, b"", 0
    while pos < len(png):
        length, kind = struct.unpack(">I4s", png[pos : pos + 8])
        body = png[pos + 8 : pos + 8 + length]
        if kind == b"IHDR":
            width, height, depth, colour = struct.unpack(">IIBB", body[:10])
            assert depth == 8 and colour in (2, 6)
            bpp = 4 if colour == 6 else 3
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    raw, stride, rows, prev = zlib.decompress(idat), width * bpp, [], bytes(width * bpp)
    for y in range(height):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        prev = line
        if bpp == 3:
            line = b"".join(bytes(line[x * 3 : x * 3 + 3]) + b"\xff" for x in range(width))
        rows.append(bytes(line))
    return width, height, rows


def ico_entries(data: bytes) -> list[tuple[int, int, bytes]]:
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    assert (reserved, kind) == (0, 1)
    out = []
    for n in range(count):
        w, h, colours, _, planes, bits, length, offset = struct.unpack("<BBBBHHII", data[6 + 16 * n : 22 + 16 * n])
        assert (colours, planes, bits) == (0, 1, 32)
        out.append((w or 256, h or 256, data[offset : offset + length]))
    return out


# --- the icons ----------------------------------------------------------------------


def test_icon_outputs_are_pinned():
    for path, digest in PINS.items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest, path


def test_svg_icons_are_what_the_generator_writes():
    assert (IMG / "favicon.svg").read_text() == TOOL.tab_svg()
    assert (ICONS / "heron-square.svg").read_text() == TOOL.square_svg()
    assert (ICONS / "heron-maskable.svg").read_text() == TOOL.maskable_svg()
    # The tile the PNGs render from is unchanged (//tests:extensions_test pins it).
    assert (ICONS / "heron-tile.svg").read_text() == TOOL.tile_svg()


def test_tab_variant_drops_only_the_legs():
    assert TOOL.TAB_BODY == TOOL.BODY[2:]
    for leg in TOOL.BODY[:2]:
        assert leg not in TOOL.tab_svg() and leg in TOOL.tile_svg()


def test_favicon_ico_is_the_tab_variant_at_16_32_and_48_pixels():
    data = (IMG / "favicon.ico").read_bytes()
    entries = ico_entries(data)
    assert [(w, h) for w, h, _ in entries] == [(16, 16), (32, 32), (48, 48)]
    for w, h, png in entries:
        assert size(png) == (w, h)
    # The writer is the tool's own: it rebuilds the same bytes from the PNGs.
    assert TOOL.ico([png for _, _, png in entries]) == data


def test_every_page_icon_has_its_size():
    expected = {
        IMG / "favicon.png": (256, 256),
        IMG / "192.png": (192, 192),
        IMG / "512.png": (512, 512),
        IMG / "apple-touch-icon.png": (180, 180),
        IMG / "maskable-512.png": (512, 512),
        ICONS / "share-card.png": (1200, 630),
    }
    for path, wh in expected.items():
        assert size(path.read_bytes()) == wh, path


def test_maskable_icon_keeps_the_heron_inside_the_safe_zone():
    # W3C Web App Manifest: a launcher may cut away anything outside a circle
    # at the centre whose radius is 40 percent of the width.
    w, h, rows = rgba((IMG / "maskable-512.png").read_bytes())
    paper = bytes(int(TOOL.PAPER[i : i + 2], 16) for i in (1, 3, 5)) + b"\xff"
    r = TOOL.MASKABLE_SAFE_RADIUS * w
    outside = inside_ink = 0
    for y, row in enumerate(rows):
        for x in range(w):
            px = row[x * 4 : x * 4 + 4]
            if math.hypot(x + 0.5 - w / 2, y + 0.5 - h / 2) > r:
                outside += 1
                assert px == paper, (x, y, px)
            elif px != paper:
                inside_ink += 1
    assert outside and inside_ink > w * h // 20
    # Paper to every edge: no rounded corner and no rim for a launcher to cut.
    svg = TOOL.maskable_svg()
    assert '<rect width="128" height="128"' in svg and "rx=" not in svg


def test_apple_touch_icon_is_opaque_because_ios_shows_transparency_as_black():
    w, h, rows = rgba((IMG / "apple-touch-icon.png").read_bytes())
    assert all(row[x * 4 + 3] == 255 for row in rows for x in range(w))


def test_tab_icon_reads_at_16_pixels_on_light_and_dark_tabs():
    _, _, png = ico_entries((IMG / "favicon.ico").read_bytes())[0]
    w, h, rows = rgba(png)
    # An opaque dark tile: the same on a light tab and a dark tab.
    assert all(rows[y][x * 4 + 3] == 255 for y in range(2, 14) for x in range(2, 14))
    light = sum(1 for row in rows for x in range(16) if min(row[x * 4 : x * 4 + 3]) > 180)
    # The full drawing at 16 pixels (theme/icons/search-16.png) has 25 light
    # pixels. Without the legs the bird fills more of the tile.
    _, _, full = rgba((ICONS / "search-16.png").read_bytes())
    full_light = sum(1 for row in full for x in range(16) if min(row[x * 4 : x * 4 + 3]) > 180)
    assert light > full_light and 30 <= light <= 110, (light, full_light)


def test_share_card_words_are_outlines_of_the_pinned_fonts():
    svg = (ICONS / "share-card.svg").read_text()
    assert "<text" not in svg and 'viewBox="0 0 1200 630"' in svg
    for font, digest in ((TOOL.SERIF_FONT, TOOL.SERIF_SHA256), (TOOL.MONO_FONT, TOOL.MONO_SHA256)):
        assert hashlib.sha256(font.read_bytes()).hexdigest() == digest, font
    assert TOOL.SHARE_SIZE == site_meta.SHARE_IMAGE_SIZE
    assert site_meta.SHARE_IMAGE == "xoxd/icons/share-card.png"


def test_share_card_is_mostly_dark_paper_with_light_words():
    w, h, rows = rgba((ICONS / "share-card.png").read_bytes())
    light = sum(1 for row in rows[::5] for x in range(0, w, 5) if min(row[x * 4 : x * 4 + 3]) > 180)
    total = (h // 5 + 1) * (w // 5)
    assert 0.04 < light / total < 0.3, light / total


# --- the routes ---------------------------------------------------------------------


def function(name: str) -> str:
    start = WEBAPP.index(f"def {name}(")
    end = WEBAPP.find("\n@app.", start)
    head = WEBAPP.rfind("\n\n\n", 0, start)
    return WEBAPP[head:end]


def test_favicon_ico_route_serves_the_icon_file():
    body = function("favicon")
    assert "@app.route('/favicon.ico')" in body
    assert "'favicon.ico'," in body and "'favicon.png'" not in body
    assert "mimetype='image/vnd.microsoft.icon'" in body


def test_apple_touch_icon_routes_serve_the_heron():
    body = function("apple_touch_icon")
    assert "@app.route('/apple-touch-icon.png')" in body
    assert "@app.route('/apple-touch-icon-precomposed.png')" in body
    assert "'apple-touch-icon.png'," in body and "mimetype='image/png'" in body


def test_opensearch_images_are_the_heron():
    assert default_engine.ICON_PATH == "/static/themes/simple/xoxd/icons/"
    for name in default_engine.ICONS.values():
        assert (ICONS / name).exists() and name.startswith("search-")


def test_base_links_the_heron_and_no_upstream_png():
    assert "url_for('favicon')" in BASE
    assert "filename='img/favicon.svg'" in BASE and 'type="image/svg+xml"' in BASE
    assert "filename='img/apple-touch-icon.png'" in BASE
    assert "img/favicon.png" not in BASE


# --- the rendered pages -------------------------------------------------------------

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
        return "/static/themes/simple/" + kw["filename"]
    path = {"index": "/", "favicon": "/favicon.ico", "manifest": "/manifest.json"}.get(endpoint)
    return path or "/" + endpoint + "/" + kw.get("pagename", "")


def render(template_name: str, endpoint: str, page_url: str, **extra) -> str:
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
        xoxd_share=site_meta.share(endpoint, page_url, SITE, SITE + "static/themes/simple/" + site_meta.SHARE_IMAGE),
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


class Head(HTMLParser):
    """The <title>, the <meta> tags and the <link> tags of a page's head."""

    def __init__(self):
        super().__init__()
        self.meta, self.links, self.title, self._in_title, self._in_head = {}, [], "", False, False
        self.html_attrs = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html":
            self.html_attrs = a
        elif tag == "head":
            self._in_head = True
        elif tag == "title":
            self._in_title = True
        elif tag == "meta" and self._in_head:
            key = a.get("property") or a.get("name")
            if key:
                self.meta[key] = a.get("content")
        elif tag == "link" and self._in_head:
            self.links.append(a)

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "head":
            self._in_head = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def head(html: str) -> Head:
    parser = Head()
    parser.feed(html)
    return parser


def about_page(name: str) -> dict:
    page = type("Page", (), {"title": "About Great Falls Metasearch", "html": "<p>page text</p>"})
    return {"all_pages": [(name, "en", page)], "active_page": page, "active_pagename": name, "pagename": name}


SHARE_TAGS = ("og:title", "og:description", "og:type", "og:url", "og:site_name", "og:image", "twitter:card")


@pytest.mark.parametrize(
    "template,endpoint,url,extra",
    [
        ("index.html", "index", SITE, {"xoxd_stage": stage.context("en", ["en"])}),
        ("info.html", "info", SITE + "info/en/about", about_page("about")),
        ("404.html", "404", SITE + "nowhere", {}),
    ],
)
def test_every_page_has_the_description_and_share_tags(template, endpoint, url, extra):
    h = head(render(template, endpoint, url, **extra))
    assert h.meta["description"] == site_meta.DESCRIPTION
    for tag in SHARE_TAGS:
        assert h.meta.get(tag), tag
    assert h.meta["og:title"] == h.meta["og:site_name"] == "Great Falls Metasearch"
    assert h.meta["og:type"] == "website" and h.meta["og:url"] == url
    assert h.meta["og:image"] == SITE + "static/themes/simple/xoxd/icons/share-card.png"
    assert (h.meta["og:image:width"], h.meta["og:image:height"]) == ("1200", "630")
    assert h.meta["twitter:card"] == "summary_large_image"
    assert "SearXNG" not in h.meta["description"]
    assert "Great Falls Metasearch" in h.title
    assert h.meta["robots"] == "noarchive"


def test_result_page_shares_the_site_and_never_the_query():
    secret = "my private words"
    # base.html is the head of results.html; 404.html carries it with less context.
    html = render("404.html", "results", SITE + "search", q=secret)
    h = head(html)
    assert h.meta["og:url"] == SITE and h.meta["og:title"] == "Great Falls Metasearch"
    assert h.meta["robots"] == "noindex, noarchive"
    head_html = html[: html.index("</head>")]
    assert secret not in head_html
    share = site_meta.share("results", SITE + "search", SITE, SITE + "x.png")
    assert share["url"] == SITE and share["title"] == brand.DISPLAY_NAME


def test_results_template_keeps_the_query_out_of_its_head():
    results = (TEMPLATES / "results.html").read_text()
    # The RSS <link rel="alternate"> carried the query in its address and title.
    assert "{% block meta %}" not in results and "application/rss+xml" not in results
    assert "Searx search" not in results
    # The query is in the tab title only when the visitor turns on
    # query_in_title, upstream's preference, off by default.
    assert "{% block title %}{% if query_in_title %}{{- q|e }} - {% endif %}{% endblock %}" in results
    settings = (SEARX / "settings.yml").read_text()
    assert "\n  query_in_title: false\n" in settings


def test_webapp_builds_the_share_tags_from_the_address_without_its_query():
    assert "from xoxd_search import site_meta as xoxd_site_meta" in WEBAPP
    assert "kwargs['xoxd_share'] = xoxd_site_meta.share(" in WEBAPP
    assert "sxng_request.base_url," in WEBAPP


def test_description_claims_no_more_than_the_about_page():
    d = site_meta.DESCRIPTION
    about = (SEARX / "infopage/en/about.md").read_text()
    assert brand.ABOUT in about
    assert "run by xoxd.ai in Lewiston, Maine" in d and "Great Falls Metasearch" in d
    assert "aggregating the results of other" in about and "gathers results from other search engines" in d
    # One sentence and no privacy claim: the build caches every search.
    assert d.endswith(".") and d.count(". ") == 0
    for claim in ("track", "privacy", "private", "anonymous", "never", "Auburn"):
        assert claim.lower() not in d.lower(), claim


def test_html_carries_the_visitor_locale_and_direction():
    assert '<html data-theme="xoxd"' in BASE and 'lang="{{ locale_rfc5646 }}"' in BASE
    assert '{% if rtl %} dir="rtl"{% endif %}' in BASE
    ar = head(render("404.html", "404", SITE, locale_rfc5646="ar", rtl=True))
    assert ar.html_attrs["lang"] == "ar" and ar.html_attrs["dir"] == "rtl"
    en = head(render("404.html", "404", SITE))
    assert en.html_attrs["lang"] == "en" and "dir" not in en.html_attrs


# --- the manifest -------------------------------------------------------------------


@pytest.mark.parametrize("style,ground", [("auto", "#f7f3fc"), ("light", "#f7f3fc"), ("dark", "#020103"), ("black", "#020103")])
def test_manifest_names_the_site_and_the_heron(style, ground):
    colors = site_meta.manifest_colors(style)
    text = render(
        "manifest.json",
        "manifest",
        SITE + "manifest.json",
        theme_color=colors["theme_color"],
        background_color=colors["background_color"],
        xoxd_manifest_name=site_meta.NAME,
        xoxd_manifest_short_name=site_meta.SHORT_NAME,
        xoxd_manifest_description=site_meta.DESCRIPTION,
    )
    m = json.loads(text[text.index("{\n") :])
    assert m["name"] == "Great Falls Metasearch" and m["short_name"] == "Great Falls"
    assert len(m["short_name"]) <= 12
    assert m["start_url"] == "/" and m["display"] == "standalone"
    assert m["theme_color"] == m["background_color"] == ground
    assert [(i["src"], i["sizes"], i["type"]) for i in m["icons"]] == [
        ("/static/themes/simple/img/favicon.svg", "any", "image/svg+xml"),
        ("/static/themes/simple/img/192.png", "192x192", "image/png"),
        ("/static/themes/simple/img/512.png", "512x512", "image/png"),
        ("/static/themes/simple/img/maskable-512.png", "512x512", "image/png"),
    ]
    assert [i.get("purpose") for i in m["icons"]] == [None, None, None, "maskable"]


def test_manifest_colours_are_the_site_grounds():
    css = (ROOT / "third_party/xoxd_theme/theme/theme-xoxd.css").read_text()
    assert "--color-surface-50: oklch(97% 0.012 305deg);" in css
    assert "--color-surface-950: oklch(8% 0.012 305deg);" in css
    # The same sRGB values as the heron's ink and paper.
    assert site_meta.MANIFEST_COLORS["light"]["background_color"] == TOOL.INK
    assert site_meta.MANIFEST_COLORS["dark"]["background_color"] == TOOL.PAPER
    body = function("manifest")
    assert "xoxd_site_meta.manifest_colors(" in body and "get_setting(f'brand.pwa_colors" not in body


# --- alt text and names -------------------------------------------------------------

IMG_TAG = re.compile(r"<img\b(.*?)>", re.S)


def test_every_img_in_the_templates_has_an_alt():
    missing = []
    for path in sorted(TEMPLATES.rglob("*.html")):
        for match in IMG_TAG.finditer(path.read_text()):
            if not re.search(r"\balt=", match.group(1)):
                missing.append(f"{path.relative_to(TEMPLATES)}: {match.group(0)[:80]}")
    assert not missing, missing


def test_result_favicon_is_decorative():
    macros = (TEMPLATES / "macros.html").read_text()
    assert 'src="{{ favicon_url(result.parsed_url.netloc) }}" alt="" aria-hidden="true">' in macros


def render_result(template_name: str, **fields) -> str:
    """One result through its real result template."""
    from urllib.parse import urlparse

    result = dict(fields)
    # As searx.result_types: no page address, no parsed_url.
    result["parsed_url"] = urlparse(result["url"]) if result.get("url") else None
    result.setdefault("engines", ["e"])
    ctx = dict(
        result=result,
        index=1,
        favicons=None,
        favicon_resolver="",
        results_on_new_tab=False,
        cache_url="https://web.archive.org/web/",
        image_proxify=lambda u: u,
        get_pretty_url=lambda parsed: [parsed.netloc],
        icon=lambda *a, **k: "",
        icon_small=lambda *a, **k: "",
        _=lambda text, **kw: text,
    )
    return ENV.get_template("simple/result_templates/" + template_name).render(**ctx)


@pytest.mark.parametrize("template", ["default.html", "videos.html", "products.html", "map.html", "packages.html"])
@pytest.mark.parametrize("title", ["A titled result", ""])
def test_result_thumbnail_is_a_hidden_duplicate_of_the_title_link(template, title):
    # The thumbnail link goes where the title link goes. It is hidden and
    # out of the tab order, and its picture has an empty alt, so nothing is
    # read twice and no focusable link is left without a name.
    url = "https://example.org/page"
    html = render_result(
        template, url=url, title=title, thumbnail="https://img.example.org/t.jpg", content="c", template=template
    )
    thumb = re.search(r'<a href="([^"]+)" class="thumbnail_link"([^>]*)><img class="thumbnail"([^>]*)>', html)
    assert thumb, html
    href, link_attrs, img_attrs = thumb.groups()
    assert href == url
    assert 'aria-hidden="true"' in link_attrs and 'tabindex="-1"' in link_attrs
    assert ' alt="" ' in img_attrs + " "
    assert re.search(r'<h3 dir="auto"><a href="' + re.escape(url) + r'"[^>]*>' + re.escape(title) + "</a></h3>", html)
    # The address link before it names the result when the engine gives no title.
    assert re.search(r'<a href="' + re.escape(url) + r'" class="url_header"[^>]*>.*example\.org', html, re.S)


@pytest.mark.parametrize("title,name", [("A <b>video</b> title", "A video title"), ("", "www.youtube.com")])
def test_embedded_video_frame_is_named_by_the_result_title(title, name):
    html = render_result(
        "videos.html", url="https://www.youtube.com/watch?v=x", title=title,
        iframe_src="https://www.youtube-nocookie.com/embed/x", content="c",
    )
    frames = re.findall(r"<iframe\b[^>]*>", html)
    assert len(frames) == 1
    assert f'title="{name}"' in frames[0], frames[0]


@pytest.mark.parametrize("title", ["A titled picture", ""])
def test_image_thumbnail_is_hidden_beside_its_title_and_source(title):
    html = render_result(
        "images.html", url="https://example.org/p", title=title, img_src="https://img.example.org/full.jpg",
        thumbnail_src="https://img.example.org/t.jpg",
    )
    link = html[html.index("<a ") : html.index("</a>")]
    img = re.search(r'<img class="image_thumbnail"[^>]*>', link, re.S).group(0)
    assert 'alt=""' in img and 'aria-hidden="true"' in img
    # The link keeps its name: the title span, then the source host.
    assert f'<span class="title">{title}</span>' in link
    assert '<span class="source">example.org</span>' in link


def test_image_detail_link_is_named_when_the_result_has_no_title():
    images = (TEMPLATES / "result_templates/images.html").read_text()
    # The full-size link holds only the picture, so its alt is its name.
    assert 'alt="{{ result.title | striptags or source_host }}">' in images


@pytest.mark.parametrize(
    "url,img_src,host",
    [
        ("https://example.org/p", "https://img.example.net/full.jpg", "example.org"),
        ("", "https://img.example.net/full.jpg", "img.example.net"),
        ("", "//cdn.example.net:8443/a/b.jpg", "cdn.example.net:8443"),
        ("", "https://user@img.example.net/full.jpg", "img.example.net"),
    ],
)
def test_untitled_image_without_a_page_address_is_named_by_the_picture_host(url, img_src, host):
    # TIN-9053 review: 14 of 198 image results had no title and no url, so the
    # main link and the full-size link had no accessible name.
    html = render_result("images.html", url=url, title="", img_src=img_src, thumbnail_src=img_src)
    link = html[html.index("<a ") : html.index("</a>")]
    assert f'<span class="source">{host}</span>' in link
    full = re.search(r'<a class="result-images-source"[^>]*>\s*<img [^>]*>', html, re.S).group(0)
    assert f'alt="{host}"' in full, full


def test_engine_tooltip_has_no_empty_link():
    prefs = (TEMPLATES / "preferences.html").read_text()
    assert '{%- if about.website -%}<p><a href="{{about.website}}" rel="noreferrer">{{about.website}}</a></p>{%- endif -%}' in prefs


def test_weather_symbol_says_the_weather():
    weather = (TEMPLATES / "answer/weather.html").read_text()
    assert 'title="{{ data.summary }}" alt="{{ data.summary }}"' in weather


def test_icon_only_controls_have_names():
    images = (TEMPLATES / "result_templates/images.html").read_text()
    for cls, name in (("close", "Close"), ("previous", "Previous image"), ("next", "Next image")):
        assert f'class="result-detail-{cls}" href="#" aria-label="{{{{ _(\'{name}\') }}}}"' in images, cls
    engines = (TEMPLATES / "preferences/engines.html").read_text()
    assert "<span role=\"img\" aria-label=\"{{ _('No HTTPS') }}\">{{- icon_big('alert', 'No HTTPS') -}}</span>" in engines
    for name in ("search.html", "simple_search.html"):
        text = (TEMPLATES / name).read_text()
        assert "aria-label=\"{{ _('clear') }}\"" in text and "aria-label=\"{{ _('search') }}\"" in text
    assert "aria-label=\"{{ _('Back to top') }}\"" in (TEMPLATES / "results.html").read_text()
    assert "aria-label=\"{{ _('Close') }}\" title=\"{{ _('Close') }}\">×</a>" in BASE


def test_catalogue_icons_are_hidden_from_assistive_technology():
    icons = (TEMPLATES / "icons.html").read_text()
    svgs = re.findall(r"'<svg [^>]*>", icons)
    assert svgs and all('aria-hidden="true"' in s for s in svgs)


def test_home_page_stage_is_decorative_and_marks_have_alt():
    index = (TEMPLATES / "index.html").read_text()
    assert '<div class="xoxd-stage" aria-hidden="true">' in index
    assert '<div class="xoxd-heron-lane"></div></div>' in index
    for mark in marks.MARKS:
        assert mark["alt"]
        # The alt names the organization. A screen reader already says "image".
        assert not mark["alt"].lower().rstrip(".").endswith("logo"), mark["alt"]


def test_share_card_alt_names_the_bird_as_drawn():
    # A great blue heron drawn in white ink (theme/icons/NOTICE), not a white heron.
    alt = site_meta.SHARE_IMAGE_ALT
    assert "great blue heron" in alt and "white ink" in alt
    assert "white heron" not in alt
    assert "great blue heron" in (ICONS / "NOTICE").read_text().replace("\n", " ")
    h = head(render("404.html", "404", SITE + "nowhere"))
    assert h.meta["og:image:alt"] == h.meta["twitter:image:alt"] == alt


def test_new_strings_are_in_the_catalogue_template_with_no_translation_yet():
    used = set()
    for path in TEMPLATES.rglob("*.html"):
        used |= set(re.findall(r"_\('([^']+)'\)", path.read_text()))
    assert set(site_meta.NEW_STRINGS) <= used
    # messages.pot is what the translation pass reads. Each string has one
    # entry there, with an empty msgstr as every template entry has.
    pot = (SEARX / "translations/messages.pot").read_text()
    for msgid in site_meta.NEW_STRINGS:
        assert pot.count(f'\nmsgid "{msgid}"\n') == 1, msgid
        assert f'\nmsgid "{msgid}"\nmsgstr ""\n' in pot, msgid
    assert pot.endswith('msgstr ""\n\n')
    for po in (SEARX / "translations").glob("*/LC_MESSAGES/messages.po"):
        msgids = set(re.findall(r'^msgid "(.*)"$', po.read_text(errors="replace"), re.M))
        assert not set(site_meta.NEW_STRINGS) & msgids, po


# --- the image ----------------------------------------------------------------------


def test_the_image_ships_the_share_card_and_the_overlay_ships_the_page_icons():
    image = (ROOT / "image/BUILD.bazel").read_text()
    assert 'name = "theme_share_card"' in image and 'srcs = ["//theme:share_card"]' in image
    layer = image[image.index('name = "theme_layer"') :]
    assert '":theme_share_card",' in layer[: layer.index(")")]
    overlay = set(json.loads((ROOT / "third_party/searxng.vendor.json").read_text())["overlay_files"])
    for name in ("favicon.svg", "favicon.png", "favicon.ico", "apple-touch-icon.png", "192.png", "512.png", "maskable-512.png"):
        assert f"searx/static/themes/simple/img/{name}" in overlay, name
        assert (IMG / name).exists(), name

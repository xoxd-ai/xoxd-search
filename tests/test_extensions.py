# SPDX-License-Identifier: AGPL-3.0-or-later
"""The two search extensions (TIN-9053): a manifest and icons each, nothing
else, and the one key that sets the search engine. The icons are the xoxd.ai
heron (Jess, December 10 2026: "xoxd.ai heron"), and the zips build the same
bytes every time."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import struct
import zipfile
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[1]
EXT = ROOT / "extensions"
SEARCH = "https://search.xoxd.ai/search?q={searchTerms}"
SUGGEST = "https://search.xoxd.ai/autocompleter?q={searchTerms}"
ICONS = {"16": "icons/icon-16.png", "32": "icons/icon-32.png", "48": "icons/icon-48.png", "128": "icons/icon-128.png"}
# Keys that would let the package do more than set the search engine.
POWERS = {
    "permissions",
    "optional_permissions",
    "host_permissions",
    "optional_host_permissions",
    "background",
    "content_scripts",
    "content_security_policy",
    "web_accessible_resources",
    "externally_connectable",
    "action",
    "browser_action",
    "page_action",
    "chrome_url_overrides",
    "commands",
    "omnibox",
    "options_ui",
    "options_page",
    "side_panel",
    "sidebar_action",
    "devtools_page",
    "declarative_net_request",
    "user_scripts",
}


def manifest(browser: str) -> dict:
    return json.loads((EXT / browser / "manifest.json").read_text())


@pytest.mark.parametrize("browser", ["firefox", "chrome"])
def test_manifest_sets_the_default_engine_and_nothing_else(browser):
    m = manifest(browser)
    assert m["manifest_version"] == 3
    assert m["name"] == "Great Falls Metasearch"
    assert m["version"].count(".") == 2
    assert 0 < len(m["description"]) <= 132  # the Chrome limit
    assert m["icons"] == ICONS
    assert not POWERS & set(m), sorted(POWERS & set(m))
    allowed = {"manifest_version", "name", "version", "description", "icons", "chrome_settings_overrides"}
    if browser == "firefox":
        allowed.add("browser_specific_settings")
    assert set(m) == allowed
    overrides = m["chrome_settings_overrides"]
    assert set(overrides) == {"search_provider"}  # no homepage or startup pages
    provider = overrides["search_provider"]
    assert provider["name"] == "Great Falls Metasearch"
    assert provider["keyword"] == "gf"
    assert provider["search_url"] == SEARCH
    assert provider["suggest_url"] == SUGGEST
    assert provider["encoding"] == "UTF-8"
    assert provider["is_default"] is True
    # A GET address only: no POST parameters.
    assert not [k for k in provider if k.endswith("_post_params")]


def test_favicon_follows_each_browser_rule():
    # Firefox MV3 wants a path inside the package, Chrome an absolute address.
    firefox = manifest("firefox")["chrome_settings_overrides"]["search_provider"]["favicon_url"]
    assert firefox in ICONS.values()
    chrome = manifest("chrome")["chrome_settings_overrides"]["search_provider"]["favicon_url"]
    # The heron, as the image serves it (theme/icons, //image:theme_search_icons).
    assert chrome == "https://search.xoxd.ai/static/themes/simple/xoxd/icons/search-32.png"


def test_firefox_declares_its_id_its_updates_and_collects_nothing():
    gecko = manifest("firefox")["browser_specific_settings"]["gecko"]
    assert set(gecko) == {"id", "update_url", "strict_min_version", "data_collection_permissions"}
    assert gecko["id"] == "great-falls-metasearch@xoxd.ai"
    # Self-hosted: Firefox reads this host's update manifest, over HTTPS.
    assert gecko["update_url"] == "https://search.xoxd.ai/addons/firefox/updates.json"
    # Built-in data consent needs Firefox 140.
    assert gecko["strict_min_version"] == "140.0"
    assert gecko["data_collection_permissions"] == {"required": ["none"]}


@pytest.mark.parametrize("browser", ["firefox", "chrome"])
def test_package_is_a_manifest_and_icons_only(browser):
    files = sorted(p.relative_to(EXT / browser).as_posix() for p in (EXT / browser).rglob("*") if p.is_file())
    assert files == sorted(["manifest.json", *ICONS.values()])
    for size, path in ICONS.items():
        data = (EXT / browser / path).read_bytes()
        assert struct.unpack(">II", data[16:24]) == (int(size), int(size))
        # The same bytes as the theme's heron icons, except Chrome's 128,
        # which is the padded store icon.
        if browser == "chrome" and size == "128":
            assert data == (EXT / "store/chrome-store-icon-128.png").read_bytes()
        else:
            assert data == (ROOT / f"theme/icons/search-{size}.png").read_bytes()


# tools/build_icons.py made these with librsvg 2.57.1. Run it again after a
# change to the drawing and pin the new hashes here.
ICON_SHA256 = {
    "theme/icons/search-16.png": "b0b3179c9b2c05e42d9e24001545aab06f4c545b39a64128f33695623b4e75e6",
    "theme/icons/search-32.png": "d046d0eb8512d57323cf78cfcc74225f4e464b14697acd33ff8983df883d764c",
    "theme/icons/search-48.png": "b78ee8f9025d4f14f612c4fb11639810ff111da4c63dc2a6e1d77f9f25346332",
    "theme/icons/search-64.png": "4a4c6edf777c33f1d42171299c750f7f141065bab27596ecb40f1eb75cc4e71d",
    "theme/icons/search-128.png": "215b3bf22f0aa7047a6065b8f378051ecf3879494304cd9fd6c7de880a06ff2d",
    "theme/icons/heron-tile.svg": "accdc0c06580b79d78dacc9eaf1798457f1a5105b02b07cf66873e93f94fb322",
    "theme/icons/heron-store.svg": "da6021f261ac0d15503f02180db4c631b33eb1083cea9b8982a894a69ed43d87",
    "extensions/store/chrome-store-icon-128.png": "c5af738da581e18d409c9b999682ef2db286c196ce305405f0738864d345d710",
}


def load_tool(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_icon_outputs_are_pinned():
    for path, digest in ICON_SHA256.items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest, path


def test_icon_sources_are_what_the_generator_writes_from_the_heron():
    tool = load_tool("build_icons")
    assert (ROOT / "theme/icons/heron-tile.svg").read_text() == tool.tile_svg()
    assert (ROOT / "theme/icons/heron-store.svg").read_text() == tool.store_svg()
    # The xoxd.ai drawing at e815e5a2, src/lib/stage/stage.json "heron".
    assert "e815e5a2916d67c3d5369b34be177be497cf1e68" in (ROOT / "tools/build_icons.py").read_text()
    assert len(tool.BODY) == 5 and tool.NEAR_UP.startswith("M126 55 C130 42")
    notice = " ".join((ROOT / "theme/icons/NOTICE").read_text().split())
    assert "stage.json" in notice and "MIT License" in notice and "e815e5a2" in notice


def rgba(png: bytes) -> tuple[int, int, list[bytes]]:
    """Decode an 8-bit RGBA PNG into rows, enough to read its alpha."""
    pos, idat, width = 8, b"", 0
    while pos < len(png):
        length, kind = struct.unpack(">I4s", png[pos : pos + 8])
        body = png[pos + 8 : pos + 8 + length]
        if kind == b"IHDR":
            width, height, depth, colour = struct.unpack(">IIBB", body[:10])
            assert (depth, colour) == (8, 6)
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    raw, stride, rows, prev = zlib.decompress(idat), width * 4, [], bytes(width * 4)
    for y in range(height):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - 4] if i >= 4 else 0
            b = prev[i]
            c = prev[i - 4] if i >= 4 else 0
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
        rows.append(bytes(line))
        prev = line
    return width, height, rows


def test_store_icon_is_96_pixels_of_art_in_16_pixels_of_transparent_padding():
    # developer.chrome.com, Supplying images: 128x128 PNG, the icon 96x96,
    # 16 pixels per side transparent.
    w, h, rows = rgba((EXT / "store/chrome-store-icon-128.png").read_bytes())
    assert (w, h) == (128, 128)
    for y in range(128):
        for x in range(128):
            alpha = rows[y][x * 4 + 3]
            if x < 16 or x >= 112 or y < 16 or y >= 112:
                assert alpha == 0, (x, y)
    assert rows[64][64 * 4 + 3] == 255


def test_small_icon_keeps_an_opaque_tile_for_light_and_dark_toolbars():
    w, h, rows = rgba((ROOT / "theme/icons/search-16.png").read_bytes())
    assert (w, h) == (16, 16)
    # Only the rounded corners and the rim's soft edge let the toolbar through.
    opaque = sum(1 for row in rows for x in range(16) if row[x * 4 + 3] == 255)
    assert opaque >= 180, opaque
    assert all(rows[y][x * 4 + 3] == 255 for y in range(2, 14) for x in range(2, 14))
    # Light ink on dark paper: some pixels are bright, most are dark.
    light = sum(1 for row in rows for x in range(16) if min(row[x * 4 : x * 4 + 3]) > 180)
    assert 12 <= light <= 100, light


def test_zips_are_built_the_same_way_every_time(tmp_path):
    tool = load_tool("package_extensions")
    a, b = tmp_path / "a", tmp_path / "b"
    assert tool.main(["x", str(a)]) == 0 and tool.main(["x", str(b)]) == 0
    names = sorted(p.name for p in a.iterdir())
    assert names == [
        "SHA256SUMS",
        "great-falls-metasearch-chrome-1.0.0.zip",
        "great-falls-metasearch-firefox-1.0.0.zip",
    ]
    for name in names:
        assert (a / name).read_bytes() == (b / name).read_bytes(), name
    for browser in ("chrome", "firefox"):
        with zipfile.ZipFile(a / f"great-falls-metasearch-{browser}-1.0.0.zip") as zf:
            infos = zf.infolist()
            assert [i.filename for i in infos] == sorted(["manifest.json", *ICONS.values()])
            assert {i.date_time for i in infos} == {(1980, 1, 1, 0, 0, 0)}
            assert {i.external_attr >> 16 for i in infos} == {0o100644}
            assert json.loads(zf.read("manifest.json")) == manifest(browser)
    sums = (a / "SHA256SUMS").read_text().splitlines()
    assert [line.split("  ")[1] for line in sums] == names[1:]
    for line in sums:
        digest, name = line.split("  ")
        assert hashlib.sha256((a / name).read_bytes()).hexdigest() == digest


def test_readme_has_the_listing_text_and_the_owner_steps():
    readme = (EXT / "README.md").read_text()
    for needed in (
        "Single purpose",
        "Privacy practices",
        "tools/package_extensions.py",
        "tools/build_icons.py",
        "web-ext lint",
        "web-ext sign --channel unlisted",
        "Google Search Console",
        "Domain property",
        "addons.mozilla.org",
        "application/x-xpinstall",
        "update_url",
        "updates.json",
        "can never change",
        "extensions/signed/",
        "XOXD_FIREFOX_ADDON_URL",
        "XOXD_CHROME_EXTENSION_URL",
        "1280x800",
        "PUBLISHER_EMAIL",
    ):
        assert needed in readme, needed
    assert "—" not in readme
    # The owner fills the contact fields: no address goes in the repository.
    assert "@sulliwood" not in readme and "jess@" not in readme

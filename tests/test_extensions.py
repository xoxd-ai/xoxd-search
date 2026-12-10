# SPDX-License-Identifier: AGPL-3.0-or-later
"""The two search extensions (TIN-9053): a manifest and icons each, nothing
else, and the one key that sets the search engine."""

from __future__ import annotations

import json
import struct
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
    assert chrome.startswith("https://search.xoxd.ai/")


def test_firefox_declares_its_id_and_collects_nothing():
    gecko = manifest("firefox")["browser_specific_settings"]["gecko"]
    assert set(gecko) == {"id", "strict_min_version", "data_collection_permissions"}
    assert gecko["id"] == "great-falls-metasearch@xoxd.ai"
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
        # The same bytes as the theme's icons, drawn from the favicon art.
        assert data == (ROOT / f"theme/icons/search-{size}.png").read_bytes()


def test_readme_has_the_listing_text_and_the_owner_steps():
    readme = (EXT / "README.md").read_text()
    for needed in (
        "Single purpose:",
        "Privacy answers:",
        "Collects or uses user data: no.",
        "zip -X -r",
        "web-ext lint",
        "Google Search Console",
        "addons.mozilla.org",
        "Partner Center",
        "XOXD_FIREFOX_ADDON_URL",
        "XOXD_CHROME_EXTENSION_URL",
    ):
        assert needed in readme, needed
    assert "—" not in readme

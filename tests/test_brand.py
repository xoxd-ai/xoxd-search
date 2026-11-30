# SPDX-License-Identifier: AGPL-3.0-or-later
"""DRAFT brand strings stay drafts until Jess edits them (TIN-8889 a265257f)."""

from __future__ import annotations

from pathlib import Path

from xoxd_search import brand

ROOT = Path(__file__).absolute().parents[1]
STRINGS = {"DISPLAY_NAME": brand.DISPLAY_NAME, "MOTTO": brand.MOTTO, "ABOUT": brand.ABOUT}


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


def test_drafts_are_not_wired_into_the_page_yet():
    for rel in ("searx/webapp.py", "searx/templates/simple/base.html", "searx/settings.yml"):
        assert "xoxd_search.brand" not in (ROOT / "third_party/searxng" / rel).read_text()
        assert "xoxd_search import brand" not in (ROOT / "third_party/searxng" / rel).read_text()

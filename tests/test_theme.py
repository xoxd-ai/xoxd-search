# SPDX-License-Identifier: AGPL-3.0-or-later
"""The bundled theme: xoxd_theme tokens, local fonts, SearXNG mapping (TIN-8889)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import build_theme  # noqa: E402

TOKENS = ROOT / "third_party/xoxd_theme/theme/theme-xoxd.css"
FONTS = ROOT / "third_party/xoxd_theme/theme/fonts.css"
MAPPING = ROOT / "theme/searxng-xoxd.css"


def bundle() -> str:
    return build_theme.build(TOKENS.read_text(), FONTS.read_text(), MAPPING.read_text())


def test_bundle_carries_tokens_fonts_and_mapping_with_local_urls():
    css = bundle()
    assert "[data-theme='xoxd']" in css
    assert "url('fonts/FiraCodeNerdFontMono-Regular.woff2')" in css
    assert "url('/fonts/" not in css
    assert ":root[data-theme='xoxd'].theme-dark" in css
    assert "@media (prefers-color-scheme: dark)" in css


def test_every_colour_the_mapping_uses_is_a_declared_token():
    declared = set(re.findall(r"(--color-[a-z0-9-]+)\s*:", TOKENS.read_text()))
    mapping = MAPPING.read_text()
    # The mapping sets SearXNG's own --color-* variables to xoxd tokens and
    # may then read them back, so a variable it declares counts as declared.
    remapped = set(re.findall(r"(--color-[a-z0-9-]+)\s*:", mapping))
    used = set(re.findall(r"var\((--color-[a-z0-9-]+)\)", mapping))
    assert used, "the mapping names no token"
    assert used <= declared | remapped, sorted(used - declared - remapped)
    assert remapped - declared, "the mapping remaps no SearXNG variable"
    # No literal colour: every value is a token reference.
    body = re.sub(r"/\*.*?\*/", "", mapping, flags=re.S)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", body)
    assert "oklch(" not in body and "rgb(" not in body


def test_old_custom_css_traits_are_gone():
    css = bundle()
    for gone in ("googleapis", "Crimson Pro", "--trans-blue", "--trans-pink"):
        assert gone not in css


@pytest.mark.parametrize(
    "bad",
    [
        "@import url('https://fonts.googleapis.com/css2?family=Inter');",
        "a{background:url(https://cdn.test/x.png)}",
        "a{background:url(//cdn.test/x.png)}",
        "a{background:url('/abs.png')}",
    ],
)
def test_build_refuses_remote_or_absolute_urls(bad):
    with pytest.raises(ValueError):
        build_theme.build(TOKENS.read_text(), FONTS.read_text(), bad)


def test_suggest_script_debounces_and_encodes():
    js = (ROOT / "theme/xoxd-suggest.js").read_text()
    m = re.search(r"DEBOUNCE_MS = (\d+);", js)
    assert m and 50 <= int(m.group(1)) < 300  # sooner than upstream's 300 milliseconds
    assert "encodeURIComponent(text)" in js and "AbortController" in js
    assert "./suggest?q=" in js


def test_suggest_script_honours_the_autocomplete_preference():
    js = (ROOT / "theme/xoxd-suggest.js").read_text()
    gate = js.index("if (!settings.autocomplete) return;")
    assert 'querySelector("script[client_settings]")' in js
    assert gate < js.index("./suggest?q=")  # no request before the preference check

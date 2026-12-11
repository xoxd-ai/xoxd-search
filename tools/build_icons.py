# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draw the search icons from the xoxd.ai heron (TIN-9053).

Jess, December 10 2026, on the icon: "xoxd.ai heron", for the extension and
the search description, so search and the site share one mark.

The heron is the xoxd.ai site's own drawing (keycloak/README.md there: "the
site's own drawing"). Its paths are copied byte for byte from
src/lib/stage/stage.json, key ``heron``, in xoxd-ai/xoxd.ai at commit
e815e5a2916d67c3d5369b34be177be497cf1e68 (the last commit to touch that
file on main c34254667b5728bfc3de4d574dd058b54cc2241a). That repository is
MIT licensed, copyright 2026 Jess Sullivan. The icon takes the wings-up pose,
tilted to climb, in the paper and ink of the site's favicon.svg on a rounded
tile, so it reads on light and dark toolbars alike.

Run from the repository root, with fontTools and brotli for the share card:

    nix shell --impure --expr 'let p = (builtins.getFlake "nixpkgs").legacyPackages.x86_64-linux;
      in p.python3.withPackages (ps: [ ps.fonttools ps.brotli ])' -c python3 tools/build_icons.py

It writes theme/icons/heron-tile.svg and heron-store.svg, renders the PNGs
with rsvg-convert (librsvg; 2.57.1 on sting made the committed files),
copies them into the two extension packages and writes the Chrome Web Store
icon to extensions/store/chrome-store-icon-128.png. //tests:extensions_test and
//tests:default_engine_test pin every output's sha256.

``site_icons`` then writes the page icons over upstream's SearXNG mark in the
vendored theme (TIN-9053): favicon.svg (the tab variant), favicon.png,
favicon.ico (16, 32 and 48 pixels of the tab variant), apple-touch-icon.png
(180), 192.png, 512.png and maskable-512.png (the manifest's maskable icon,
the heron inside the 40 percent safe circle), and the 1200 by 630 share card
in theme/icons.
fontTools 4.61.1 (nixpkgs) on sting drew the card's words. //tests:site_identity_test pins
every output.
"""

from __future__ import annotations

import hashlib
import math
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
ICONS = ROOT / "theme" / "icons"
EXT = ROOT / "extensions"
STORE_ICON = EXT / "store" / "chrome-store-icon-128.png"
# The vendored SearXNG theme's image directory: overlay files (TIN-9053).
IMG = ROOT / "third_party" / "searxng" / "searx" / "static" / "themes" / "simple" / "img"

# xoxd.ai src/lib/stage/stage.json at e815e5a2, "heron": the wings-up pose.
NEAR_UP = "M126 55 C130 42 132 28 128 18 C116 6 98 -4 80 -12 L78 -6 L70 -6 L70 0 L62 2 C72 22 84 40 98 57 Z"
FAR_UP = "M134 52 C140 40 144 28 144 18 C134 8 120 0 104 -6 L102 -1 L95 -1 L95 4 L88 6 C98 22 110 38 122 53 Z"
BODY = [
    "M76 61 L10 65.4 L9.4 67 L76 64.4 Z",
    "M74 63 L14 70.4 L13.8 72 L74 66 Z",
    "M66 58 C78 51 104 48 124 49 C136 50 144 53 147 58 C148 64 142 68 130 69 C110 71 88 69 72 65 L62 63 Z",
    "M136 54 C144 47 154 44 162 44 C168 44 172 46 174 49 L206 53.6 L174 55 C170 62 164 70 154 72 C146 73 140 70 138 64 Z",
    "M164 44.6 C158 41.6 151 41.2 146 42.6 C152 42.6 157 44 160 46 Z",
]
FAR_OPACITY = 0.5

# xoxd.ai static/favicon.svg: paper #020103, ink #f7f3fc, corner 12 of 64.
PAPER = "#020103"
INK = "#f7f3fc"
CORNER = 12 / 64
# A faint rim so the dark tile keeps its edge on a dark toolbar.
RIM = "#5a5163"

TILT = -28  # degrees: the bird climbs to the upper right
SIZES = [16, 32, 48, 64, 128]
EXTENSION_SIZES = [16, 32, 48, 128]

# The tab variant (tab_svg): the body without its two leg paths, which come
# first in BODY, and 8 units of margin in place of 9.
TAB_BODY = BODY[2:]
TAB_MARGIN = 8
ICO_SIZES = [16, 32, 48]

# The share card's inputs. The fonts are the ones the site already ships,
# pinned by sha256: theme/fonts (fonts/NOTICE) and third_party/xoxd_theme.
SHARE_SIZE = (1200, 630)
SHARE_ADDRESS = "search.xoxd.ai"
SERIF_FONT = ROOT / "theme" / "fonts" / "noto-serif-display-latin-400-italic.woff2"
SERIF_SHA256 = "1fff3599e152c3401a0d0672dae1a107546823cf08b91d96404bde50eafc2363"
MONO_FONT = ROOT / "third_party" / "xoxd_theme" / "fonts" / "FiraCodeNerdFontMono-Regular.woff2"
MONO_SHA256 = "34d7df7258d66982d7c9a989f29751c2c0c943eb5d7cf7350008e5ecb1680ca2"


def _points(paths: list[str]) -> list[tuple[float, float]]:
    nums = [float(n) for d in paths for n in re.findall(r"-?\d+(?:\.\d+)?", d)]
    return list(zip(nums[0::2], nums[1::2]))


def _bird(box: float, margin: float, body: list[str] | None = None) -> str:
    """The heron group, tilted and fitted into a square of ``box`` units with
    ``margin`` on every side. Control points bound the curves, so the fit is
    safe. ``body`` defaults to the whole drawing, legs included."""
    body_paths = BODY if body is None else body
    pts = _points([NEAR_UP, FAR_UP, *body_paths])
    a = math.radians(TILT)
    rot = [(x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)) for x, y in pts]
    xs, ys = [p[0] for p in rot], [p[1] for p in rot]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    s = (box - 2 * margin) / max(w, h)
    tx = margin + ((box - 2 * margin) - w * s) / 2 - min(xs) * s
    ty = margin + ((box - 2 * margin) - h * s) / 2 - min(ys) * s
    body = "\n".join(f'    <path d="{d}"/>' for d in body_paths)
    return (
        f'  <g transform="translate({tx:.3f} {ty:.3f}) scale({s:.5f}) rotate({TILT})" fill="{INK}">\n'
        f'    <path opacity="{FAR_OPACITY}" d="{FAR_UP}"/>\n'
        f"{body}\n"
        f'    <path d="{NEAR_UP}"/>\n'
        "  </g>\n"
    )


def tile_svg() -> str:
    """The icon: the heron on the favicon's rounded tile, full bleed."""
    box = 128
    r = box * CORNER
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {box} {box}" role="img" aria-label="Great Falls Metasearch">\n'
        "  <!-- tools/build_icons.py: the xoxd.ai heron, xoxd-ai/xoxd.ai src/lib/stage/stage.json at e815e5a2, MIT -->\n"
        f'  <rect x="1" y="1" width="{box - 2}" height="{box - 2}" rx="{r - 1:.2f}" fill="{PAPER}" stroke="{RIM}" stroke-width="2"/>\n'
        + _bird(box, 9)
        + "</svg>\n"
    )


def store_svg() -> str:
    """The Chrome Web Store icon: 96 pixels of art inside 16 pixels of
    transparent padding on each side, 128 in all (developer.chrome.com,
    Supplying images)."""
    inner = tile_svg().split("\n", 1)[1].rsplit("</svg>", 1)[0]
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" role="img" aria-label="Great Falls Metasearch">\n'
        '  <g transform="translate(16 16) scale(0.75)">\n'
        f"{inner}"
        "  </g>\n"
        "</svg>\n"
    )


def tab_svg() -> str:
    """The browser tab icon: the tile with the legs left off and a smaller
    margin. At 16 pixels the trailing legs and the bill are thinner than a
    pixel, and they shrank the body to a blur. Without the legs the body
    and wings fill the tile."""
    box = 128
    r = box * CORNER
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {box} {box}" role="img" aria-label="Great Falls Metasearch">\n'
        "  <!-- tools/build_icons.py: the xoxd.ai heron, tab variant without legs, xoxd-ai/xoxd.ai src/lib/stage/stage.json at e815e5a2, MIT -->\n"
        f'  <rect x="1" y="1" width="{box - 2}" height="{box - 2}" rx="{r - 1:.2f}" fill="{PAPER}" stroke="{RIM}" stroke-width="2"/>\n'
        + _bird(box, TAB_MARGIN, TAB_BODY)
        + "</svg>\n"
    )


def square_svg() -> str:
    """The Apple touch icon: a full square of paper with no corner and no
    rim, because iOS rounds the corners itself and shows a transparent pixel
    as black. The heron keeps clear of the corners iOS cuts."""
    box = 128
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {box} {box}" role="img" aria-label="Great Falls Metasearch">\n'
        "  <!-- tools/build_icons.py: the xoxd.ai heron, xoxd-ai/xoxd.ai src/lib/stage/stage.json at e815e5a2, MIT -->\n"
        f'  <rect width="{box}" height="{box}" fill="{PAPER}"/>\n'
        + _bird(box, 18)
        + "</svg>\n"
    )


# The maskable icon's safe zone: a circle at the centre whose radius is 40
# percent of the icon's width (W3C Web App Manifest, "maskable" purpose).
# A launcher may cut away everything outside it.
MASKABLE_SAFE_RADIUS = 0.4


def maskable_margin(box: float) -> float:
    """The margin that fits the heron's whole box, corners included, inside
    the safe circle. Control points bound the curves, so the fit is safe."""
    pts = _points([NEAR_UP, FAR_UP, *BODY])
    a = math.radians(TILT)
    rot = [(x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)) for x, y in pts]
    w = max(p[0] for p in rot) - min(p[0] for p in rot)
    h = max(p[1] for p in rot) - min(p[1] for p in rot)
    scale = 2 * MASKABLE_SAFE_RADIUS * box / math.hypot(w, h)
    return (box - max(w, h) * scale) / 2


def maskable_svg() -> str:
    """The manifest's maskable icon: paper to every edge, because a launcher
    fills its own shape with the icon, and the heron inside the safe zone."""
    box = 128
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {box} {box}" role="img" aria-label="Great Falls Metasearch">\n'
        "  <!-- tools/build_icons.py: the xoxd.ai heron, maskable, xoxd-ai/xoxd.ai src/lib/stage/stage.json at e815e5a2, MIT -->\n"
        f'  <rect width="{box}" height="{box}" fill="{PAPER}"/>\n'
        + _bird(box, maskable_margin(box))
        + "</svg>\n"
    )


def _num(v: float) -> str:
    r = round(v, 1)
    t = f"{0.0 if r == 0 else r:.1f}"
    return t[:-2] if t.endswith(".0") else t


def _font(path: Path, sha256: str):
    """Open a pinned font. A changed file stops the build."""
    from fontTools.ttLib import TTFont  # nixpkgs python3Packages.fonttools and brotli

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != sha256:
        raise SystemExit(f"{path}: sha256 {digest}, expected {sha256}")
    return TTFont(str(path))


def text_path(font, text: str, size: float, x: float, y: float) -> tuple[str, float]:
    """``text`` as one SVG path in ``font`` at ``size`` pixels, its baseline
    starting at (x, y), and its advance width. No kerning: the share card
    needs no more than the glyph advances."""
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.pens.transformPen import TransformPen

    glyphs = font.getGlyphSet()
    cmap = font.getBestCmap()
    scale = size / font["head"].unitsPerEm
    pen = SVGPathPen(glyphs, ntos=_num)
    cursor = 0.0
    for ch in text:
        name = cmap[ord(ch)]
        glyphs[name].draw(TransformPen(pen, (scale, 0, 0, -scale, x + cursor, y)))
        cursor += font["hmtx"][name][0] * scale
    return pen.getCommands(), cursor


def text_width(font, text: str, size: float) -> float:
    cmap = font.getBestCmap()
    return sum(font["hmtx"][cmap[ord(ch)]][0] for ch in text) * size / font["head"].unitsPerEm


def share_svg() -> str:
    """The share card, 1200 by 630 pixels (the Open Graph image size most
    previews crop to): the heron on the left, the name in Noto Serif Display
    Italic, the home page's face, and the address in FiraCode, the page's
    mono face. The words are outlines, so the card renders the same on any
    machine."""
    w, h = SHARE_SIZE
    serif = _font(SERIF_FONT, SERIF_SHA256)
    mono = _font(MONO_FONT, MONO_SHA256)
    left, right = 500, 1120
    lines = ["Great Falls", "Metasearch"]
    size = min(124.0, (right - left) / max(text_width(serif, t, 1) for t in lines))
    paths = []
    for n, line in enumerate(lines):
        d, _ = text_path(serif, line, size, left, 268 + n * size * 1.08)
        paths.append(f'  <path fill="{INK}" d="{d}"/>\n')
    d, _ = text_path(mono, SHARE_ADDRESS, 34, left + 6, 268 + size * 1.08 + 92)
    paths.append(f'  <path fill="{INK}" opacity="0.72" d="{d}"/>\n')
    bird = _bird(360, 0)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="Great Falls Metasearch, {SHARE_ADDRESS}">\n'
        "  <!-- tools/build_icons.py: the xoxd.ai heron (xoxd-ai/xoxd.ai src/lib/stage/stage.json at e815e5a2, MIT),"
        " Noto Serif Display Italic and FiraCode (SIL OFL 1.1) as outlines -->\n"
        f'  <rect width="{w}" height="{h}" fill="{PAPER}"/>\n'
        f'  <rect x="24" y="24" width="{w - 48}" height="{h - 48}" rx="24" fill="none" stroke="{RIM}" stroke-width="2"/>\n'
        f'  <g transform="translate(92 135)">\n{bird}  </g>\n'
        + "".join(paths)
        + "</svg>\n"
    )


def ico(pngs: list[bytes]) -> bytes:
    """A Windows icon file holding each PNG as is (PNG entries, which every
    browser reads). Width and height 256 are written as 0."""
    head = struct.pack("<HHH", 0, 1, len(pngs))
    offset = 6 + 16 * len(pngs)
    entries, data = b"", b""
    for png in pngs:
        width, height = struct.unpack(">II", png[16:24])
        entries += struct.pack("<BBBBHHII", width % 256, height % 256, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    return head + entries + data


def render(svg: Path, size: int, out: Path, height: int | None = None) -> None:
    h = size if height is None else height
    subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(h), str(svg), "-o", str(out)], check=True)


def site_icons() -> None:
    """The page icons SearXNG serves, drawn from the heron in place of
    upstream's mark (TIN-9053): theme/img/favicon.svg, favicon.png,
    favicon.ico, apple-touch-icon.png, 192.png, 512.png and maskable-512.png
    in the vendored tree, which /favicon.ico, /apple-touch-icon.png and
    /manifest.json serve. Then the share card in theme/icons."""
    (IMG / "favicon.svg").write_text(tab_svg())
    square = ICONS / "heron-square.svg"
    square.write_text(square_svg())
    tile = ICONS / "heron-tile.svg"
    render(tile, 256, IMG / "favicon.png")
    render(tile, 192, IMG / "192.png")
    render(tile, 512, IMG / "512.png")
    render(square, 180, IMG / "apple-touch-icon.png")
    maskable = ICONS / "heron-maskable.svg"
    maskable.write_text(maskable_svg())
    render(maskable, 512, IMG / "maskable-512.png")
    with tempfile.TemporaryDirectory() as tmp:
        pngs = []
        for size in ICO_SIZES:
            out = Path(tmp) / f"tab-{size}.png"
            render(IMG / "favicon.svg", size, out)
            pngs.append(out.read_bytes())
    (IMG / "favicon.ico").write_bytes(ico(pngs))
    share = ICONS / "share-card.svg"
    share.write_text(share_svg())
    render(share, SHARE_SIZE[0], ICONS / "share-card.png", SHARE_SIZE[1])


def main() -> int:
    if not shutil.which("rsvg-convert"):
        print("rsvg-convert not found: nix shell nixpkgs#librsvg", file=sys.stderr)
        return 1
    tile = ICONS / "heron-tile.svg"
    store = ICONS / "heron-store.svg"
    tile.write_text(tile_svg())
    store.write_text(store_svg())
    for size in SIZES:
        render(tile, size, ICONS / f"search-{size}.png")
    (EXT / "store").mkdir(exist_ok=True)
    render(store, 128, STORE_ICON)
    for browser in ("firefox", "chrome"):
        for size in EXTENSION_SIZES:
            shutil.copyfile(ICONS / f"search-{size}.png", EXT / browser / "icons" / f"icon-{size}.png")
    # Chrome wants the package's 128 icon padded as the store icon is.
    shutil.copyfile(STORE_ICON, EXT / "chrome" / "icons" / "icon-128.png")
    site_icons()
    return 0


if __name__ == "__main__":
    sys.exit(main())

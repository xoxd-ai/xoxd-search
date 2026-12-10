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

Run from the repository root:

    python3 tools/build_icons.py

It writes theme/icons/heron-tile.svg and heron-store.svg, renders the PNGs
with rsvg-convert (librsvg; 2.57.1 on sting made the committed files),
copies them into the two extension packages and writes the Chrome Web Store
icon to extensions/store/chrome-store-icon-128.png. //tests:extensions_test and
//tests:default_engine_test pin every output's sha256.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
ICONS = ROOT / "theme" / "icons"
EXT = ROOT / "extensions"
STORE_ICON = EXT / "store" / "chrome-store-icon-128.png"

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


def _points(paths: list[str]) -> list[tuple[float, float]]:
    nums = [float(n) for d in paths for n in re.findall(r"-?\d+(?:\.\d+)?", d)]
    return list(zip(nums[0::2], nums[1::2]))


def _bird(box: float, margin: float) -> str:
    """The heron group, tilted and fitted into a square of ``box`` units with
    ``margin`` on every side. Control points bound the curves, so the fit is
    safe."""
    pts = _points([NEAR_UP, FAR_UP, *BODY])
    a = math.radians(TILT)
    rot = [(x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)) for x, y in pts]
    xs, ys = [p[0] for p in rot], [p[1] for p in rot]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    s = (box - 2 * margin) / max(w, h)
    tx = margin + ((box - 2 * margin) - w * s) / 2 - min(xs) * s
    ty = margin + ((box - 2 * margin) - h * s) / 2 - min(ys) * s
    body = "\n".join(f'    <path d="{d}"/>' for d in BODY)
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


def render(svg: Path, size: int, out: Path) -> None:
    subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(size), str(svg), "-o", str(out)], check=True)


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
    return 0


if __name__ == "__main__":
    sys.exit(main())

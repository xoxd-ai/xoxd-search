# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build the two extension zips the same way every time (TIN-9053).

    python3 tools/package_extensions.py OUT_DIR

writes great-falls-metasearch-chrome-<version>.zip (the Chrome Web Store
upload) and great-falls-metasearch-firefox-<version>.zip (the file Mozilla
signs, unlisted) into OUT_DIR, then a SHA256SUMS file over every file in
OUT_DIR. Each zip holds its manifest.json at the top level and its icons,
in sorted order, every entry dated 1980-01-01 00:00 with mode 0644, so the
same sources give the same bytes. The zips are never committed
(extensions/.gitignore).
"""

from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
EXT = ROOT / "extensions"
EPOCH = (1980, 1, 1, 0, 0, 0)


def entries(browser: str) -> list[Path]:
    base = EXT / browser
    return sorted((p for p in base.rglob("*") if p.is_file()), key=lambda p: p.relative_to(base).as_posix())


def build(browser: str, out_dir: Path) -> Path:
    base = EXT / browser
    version = json.loads((base / "manifest.json").read_text())["version"]
    out = out_dir / f"great-falls-metasearch-{browser}-{version}.zip"
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in entries(browser):
            info = zipfile.ZipInfo(path.relative_to(base).as_posix(), date_time=EPOCH)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            info.create_system = 3
            zf.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return out


def sums(out_dir: Path) -> Path:
    lines = []
    for path in sorted(p for p in out_dir.iterdir() if p.is_file() and p.name != "SHA256SUMS"):
        lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n")
    target = out_dir / "SHA256SUMS"
    target.write_text("".join(lines))
    return target


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    out_dir = Path(argv[1])
    out_dir.mkdir(parents=True, exist_ok=True)
    for browser in ("chrome", "firefox"):
        print(build(browser, out_dir))
    print(sums(out_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

# SPDX-License-Identifier: AGPL-3.0-or-later
"""searx.version must import in the image, which has no git (TIN-8889).

The image's opaque whiteout removes the base's searx/version_frozen.py, so the
image ships its own. Without it searx/version.py runs ``git`` at import, which
raises FileNotFoundError where no git binary exists, and the webapp never
starts. These tests import the vendored version.py in a fresh interpreter with
an empty PATH, once with the frozen file and once without it.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
VERSION_PY = ROOT / "third_party/searxng/searx/version.py"
FROZEN = ROOT / "image/version_frozen.py"
PIN = json.loads((ROOT / "third_party/searxng.vendor.json").read_text())

PROBE = "import searx.version as v; print(v.VERSION_STRING, v.GIT_URL)"


def _tree(tmp_path: Path, frozen: bool) -> Path:
    pkg = tmp_path / "searx"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    shutil.copy(VERSION_PY, pkg / "version.py")
    if frozen:
        shutil.copy(FROZEN, pkg / "version_frozen.py")
    empty = tmp_path / "bin"
    empty.mkdir()
    return empty


def _run(tmp_path: Path, empty_bin: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(tmp_path)!r}); {PROBE}"],
        env={"PATH": str(empty_bin)},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_version_imports_without_git_when_frozen(tmp_path):
    proc = _run(tmp_path, _tree(tmp_path, frozen=True))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split() == ["2026.9.2+fd29de6c55", "https://github.com/xoxd-ai/xoxd-search"]


def test_version_import_fails_without_git_and_without_the_frozen_file(tmp_path):
    proc = _run(tmp_path, _tree(tmp_path, frozen=False))
    assert proc.returncode != 0
    assert "FileNotFoundError" in proc.stderr


def test_frozen_version_matches_the_vendored_pin():
    text = FROZEN.read_text()
    short = PIN["commit"][:10]
    date = PIN["commit_date"][:10].split("-")
    version = ".".join(str(int(x)) for x in date) + "+" + short
    assert f'VERSION_STRING = "{version}"' in text
    assert f'VERSION_TAG = "{version}"' in text
    assert f'DOCKER_TAG = "{version.replace("+", "-")}"' in text


def test_image_puts_the_frozen_file_in_the_searx_layer():
    build = (ROOT / "image/BUILD.bazel").read_text()
    block = re.search(r'pkg_tar\(\s*name = "searx_layer",.*?\n\)', build, re.S).group(0)
    assert '":version_frozen"' in block
    assert re.search(r'name = "version_frozen",\s*srcs = \["version_frozen.py"\],\s*prefix = APP \+ "/searx"', build)

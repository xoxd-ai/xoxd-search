# SPDX-License-Identifier: AGPL-3.0-or-later
"""`just test` is the one command, and it asks GF for the rows (TIN-8469).

A developer and a push of the same tree ask for the same rows of
.github/lanes.json, so whichever asks second gets the stored result. The
recipe starts no Bazel on the host. Any Bazel call the Justfile does make is
one batch call (R470, TIN-5770), and the default recipe only lists.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
JUSTFILE = (ROOT / "Justfile").read_text()
PLAN = json.loads((ROOT / ".github/lanes.json").read_text())


def _recipe(name: str) -> list[str]:
    lines = JUSTFILE.splitlines()
    header = re.compile(rf"^{re.escape(name)}( [^:]*)?:")
    start = next(i for i, line in enumerate(lines) if header.match(line))
    body = []
    for line in lines[start + 1 :]:
        if not line.startswith((" ", "\t")) or not line.strip():
            break
        body.append(line.strip())
    return body


def test_just_test_asks_gf_for_the_rows() -> None:
    body = "\n".join(_recipe("test"))
    assert (
        'exec gf-test -rows-only -include-builds -root {{quote(justfile_directory())}}'
        ' -from {{quote(invocation_directory())}} "$@"'
    ) in body
    assert not re.search(r"\bbazel\b", body)
    assert "[positional-arguments]\ntest *args:" in JUSTFILE


def test_default_lists_and_every_bazel_call_is_batch() -> None:
    assert _recipe("default") == ["@just --list"]
    calls = [
        line
        for line in JUSTFILE.splitlines()
        if re.search(r"\bbazel ", line) and not line.lstrip().startswith("#")
    ]
    assert calls
    for call in calls:
        assert re.search(r"\bbazel --batch (test|build) ", call), call


def test_the_rows_hold_this_test() -> None:
    targets = [t for row in PLAN["actions"].values() for t in row["targets"]]
    assert "//tests:justfile_test" in targets

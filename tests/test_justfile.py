# SPDX-License-Identifier: AGPL-3.0-or-later
"""`just test` is the one command, and it asks GF for the rows (TIN-8469).

A developer and a push of the same tree ask for the same rows of
.github/lanes.json, so whichever asks second gets the stored result. The
recipe starts no Bazel on the host. Any Bazel call the Justfile does make is
one batch call (R470, TIN-5770), and the default recipe only lists.
`just test-local` names exactly the targets of the rows.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
JUSTFILE = (ROOT / "Justfile").read_text()
PLAN = json.loads((ROOT / ".github/lanes.json").read_text())
BAZEL = re.compile(r"\bbazel(isk)?\b")


def _recipe(name: str) -> tuple[str, list[str]]:
    lines = JUSTFILE.splitlines()
    header = re.compile(rf"^{re.escape(name)}( [^:]*)?:")
    starts = [i for i, line in enumerate(lines) if header.match(line)]
    assert len(starts) == 1, name
    body = []
    for line in lines[starts[0] + 1 :]:
        if not line.startswith((" ", "\t")) or not line.strip():
            break
        body.append(line.strip())
    return lines[starts[0]], body


def test_the_shell_is_a_plain_bash() -> None:
    assert (
        'set shell := ["bash", "--noprofile", "--norc", "-eu", "-o", "pipefail", "-c"]'
        in JUSTFILE.splitlines()
    )
    assert JUSTFILE.count("set shell") == 1


def test_just_test_asks_gf_for_the_rows() -> None:
    header, body = _recipe("test")
    assert header == "test *args:"
    assert "[positional-arguments]\ntest *args:" in JUSTFILE
    assert body == [
        '@command -v gf-test >/dev/null || { echo "The installed GF package must include'
        ' gf-test and gf-reapi-credhelper." >&2; exit 2; }',
        '@exec gf-test -rows-only -include-builds -root {{quote(justfile_directory())}}'
        ' -from {{quote(invocation_directory())}} "$@"',
    ]


def test_default_lists_and_every_bazel_call_is_batch() -> None:
    header, body = _recipe("default")
    assert header == "default:"
    assert body == ["@just --list"]
    calls = [
        line
        for line in JUSTFILE.splitlines()
        if BAZEL.search(line) and not line.lstrip().startswith("#")
    ]
    assert calls
    for call in calls:
        assert re.search(r"\bbazel --batch (test|build) ", call), call


def test_test_local_names_exactly_the_row_targets() -> None:
    header, body = _recipe("test-local")
    assert header == "test-local:"
    calls = [line for line in body if BAZEL.search(line)]
    assert len(calls) == 2
    rows = PLAN["actions"].values()
    for command, call in zip(("test", "build"), calls):
        prefix = "cd {{quote(justfile_directory())}} && bazel --batch %s --config=offline " % command
        assert call.startswith(prefix), call
        want = sorted(t for row in rows if row["command"] == command for t in row["targets"])
        assert sorted(call[len(prefix) :].split()) == want


def test_the_rows_and_the_suite_hold_this_test() -> None:
    targets = [t for row in PLAN["actions"].values() for t in row["targets"]]
    assert "//tests:justfile_test" in targets
    suite = (ROOT / "tests/BUILD.bazel").read_text()
    block = suite[suite.index('name = "all"') :]
    block = block[: block.index(")")]
    assert '":justfile_test"' in block

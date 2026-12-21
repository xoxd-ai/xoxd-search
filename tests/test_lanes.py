# SPDX-License-Identifier: AGPL-3.0-or-later
"""The GF rows in .github/lanes.json run every test this repository has
(TIN-8469). GloriousFlywheel runs only the targets a row names, so a test that
//tests:all holds and no row names never runs. Each test sits in one row only,
so GF runs it once."""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
LANES = json.loads((ROOT / ".github/lanes.json").read_text())
BUILD = ast.parse((ROOT / "tests/BUILD.bazel").read_text())


def _calls(kind: str) -> list[ast.Call]:
    return [
        n.value
        for n in BUILD.body
        if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call) and getattr(n.value.func, "id", "") == kind
    ]


def _kw(call: ast.Call, name: str):
    return next(ast.literal_eval(k.value) for k in call.keywords if k.arg == name)


def _suite() -> set[str]:
    (suite,) = [c for c in _calls("test_suite") if _kw(c, "name") == "all"]
    return {"//tests" + t for t in _kw(suite, "tests")}


def _row_targets() -> list[str]:
    return [t for row in LANES["actions"].values() if row["command"] == "test" for t in row["targets"]]


def test_every_pytest_target_is_in_the_suite():
    assert {"//tests:" + _kw(c, "name") for c in _calls("pytest_test")} == _suite()


def test_the_rows_name_every_test_in_the_suite():
    assert set(_row_targets()) == _suite()


def test_no_test_is_in_two_rows():
    targets = _row_targets()
    assert sorted(t for t in set(targets) if targets.count(t) > 1) == []


BOOTSTRAP = "--@rules_python//python/config_settings:bootstrap_impl=script"


def test_every_row_starts_the_hermetic_python():
    # GF's executor has no python3 on PATH. A row without this flag exits 127.
    assert [n for n, row in LANES["actions"].items() if BOOTSTRAP not in row.get("bazel_options", [])] == []
    assert "common " + BOOTSTRAP in (ROOT / ".bazelrc").read_text().splitlines()

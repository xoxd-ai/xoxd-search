# SPDX-License-Identifier: AGPL-3.0-or-later
"""The vendored trees match their pins; only the listed overlay files differ (TIN-8889)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
TP = ROOT / "third_party"


def manifest(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text().splitlines():
        digest, name = line.split("  ", 1)
        out[name] = digest
    return out


def tree(base: Path) -> dict[str, str]:
    return {
        p.relative_to(base).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in base.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }


def test_searxng_pin_and_manifest_hash():
    meta = json.loads((TP / "searxng.vendor.json").read_text())
    assert meta["commit"] == "fd29de6c55e81524172744d9f36917c271dd01b9"
    man = TP / "searxng.upstream.sha256"
    assert hashlib.sha256(man.read_bytes()).hexdigest() == meta["file_manifest_sha256"]
    assert len(meta["archive"]["sha256"]) == 64


def test_only_overlay_files_differ_from_upstream():
    meta = json.loads((TP / "searxng.vendor.json").read_text())
    pristine = manifest(TP / "searxng.upstream.sha256")
    actual = tree(TP / "searxng")
    overlay = set(meta["overlay_files"])

    changed = {f for f, d in actual.items() if pristine.get(f) != d}
    missing = set(pristine) - set(actual)
    assert not missing, f"upstream files removed: {sorted(missing)}"
    assert changed == overlay, f"unlisted: {sorted(changed - overlay)}, listed but pristine: {sorted(overlay - changed)}"


def test_requirements_are_upstream_bytes():
    pristine = manifest(TP / "searxng.upstream.sha256")
    for name in ("requirements.txt", "requirements-server.txt", "LICENSE"):
        assert hashlib.sha256((TP / "searxng" / name).read_bytes()).hexdigest() == pristine[name]


def test_theme_is_byte_for_byte_the_pinned_module():
    meta = json.loads((TP / "xoxd_theme.vendor.json").read_text())
    assert meta["commit"] == "4161de6037454a11c1127f1a470456ab4f2d49d4"
    assert manifest(TP / "xoxd_theme.upstream.sha256") == tree(TP / "xoxd_theme")
    assert sorted(manifest(TP / "xoxd_theme.upstream.sha256")) == sorted(meta["paths"])


def test_no_hosted_runner_workflow_and_no_onnx_model():
    assert not (ROOT / ".github/workflows").exists()
    names = {p.name.lower() for p in ROOT.rglob("*") if ".git" not in p.parts}
    assert not any(n.endswith(".onnx") for n in names)
    pg_cache = (TP / "searxng/searx/plugins/pg_cache.py").read_text()
    for gone in ("onnxruntime", "MiniLM", "vector(384)", "tokenizers"):
        assert gone not in pg_cache

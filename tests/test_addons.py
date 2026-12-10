# SPDX-License-Identifier: AGPL-3.0-or-later
"""The self-hosted Firefox add-on (TIN-9053): the signed file and
updates.json at /addons/firefox/, the guide's "Add to Firefox" button, and
both states, with the signed file absent and present.

Jess, December 10 2026: "Firefox, self-hosted"."""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

from xoxd_search import addons, default_engine

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party/searxng/searx"
WEBAPP = (SEARX / "webapp.py").read_text()
SITE = "https://search.xoxd.ai/"
XPI = "great-falls-metasearch-1.0.0.xpi"
XPI_URL = "https://search.xoxd.ai/addons/firefox/" + XPI


def signed(directory: Path, *versions: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for v in versions:
        (directory / f"great-falls-metasearch-{v}.xpi").write_bytes(b"PK\x03\x04 signed " + v.encode())
    return directory


def route(name: str, directory: Path):
    """Run the route's own source from webapp.py with stand-ins for Flask."""
    tree = ast.parse(WEBAPP)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "xoxd_firefox_addon")
    node.decorator_list = []

    def response(response, status, mimetype, headers=None):
        return {"body": response, "status": status, "mimetype": mimetype, "headers": headers or {}}

    namespace = {"Response": response, "xoxd_addons": addons}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "webapp.py", "exec"), namespace)
    import os

    old = os.environ.get(addons.ADDON_DIR_ENV)
    os.environ[addons.ADDON_DIR_ENV] = str(directory)
    try:
        return namespace["xoxd_firefox_addon"](name)
    finally:
        if old is None:
            del os.environ[addons.ADDON_DIR_ENV]
        else:
            os.environ[addons.ADDON_DIR_ENV] = old


def test_the_route_is_the_forks_own_and_under_the_manifest_update_url():
    assert "@app.route('/addons/firefox/<name>', methods=['GET'])\ndef xoxd_firefox_addon(name):" in WEBAPP
    assert "from xoxd_search import addons as xoxd_addons" in WEBAPP
    gecko = json.loads((ROOT / "extensions/firefox/manifest.json").read_text())["browser_specific_settings"]["gecko"]
    assert gecko["update_url"] == addons.UPDATES_URL == "https://search.xoxd.ai/addons/firefox/updates.json"
    assert gecko["id"] == addons.ADDON_ID


def test_absent_signed_file_gives_404_for_both_addresses(tmp_path):
    for directory in (tmp_path / "missing", tmp_path):
        for name in ("updates.json", XPI):
            resp = route(name, directory)
            assert resp["status"] == 404, (directory, name)
    assert addons.updates(tmp_path) is None


def test_present_signed_file_is_served_as_xpinstall_with_cache_headers(tmp_path):
    signed(tmp_path, "1.0.0")
    resp = route(XPI, tmp_path)
    assert resp["status"] == 200
    assert resp["mimetype"] == "application/x-xpinstall"
    assert resp["body"] == (tmp_path / XPI).read_bytes()
    assert resp["headers"] == {"Cache-Control": "public, max-age=86400"}


def test_updates_json_lists_every_signed_version_with_its_hash(tmp_path):
    signed(tmp_path, "1.0.0", "1.0.10", "1.0.2")
    (tmp_path / "notes.txt").write_text("not an add-on")
    (tmp_path / "great-falls-metasearch-1.0.xpi").write_bytes(b"bad name")
    resp = route("updates.json", tmp_path)
    assert resp["status"] == 200 and resp["mimetype"] == "application/json"
    assert resp["headers"] == {"Cache-Control": "public, max-age=300"}
    doc = json.loads(resp["body"])
    entries = doc["addons"]["great-falls-metasearch@xoxd.ai"]["updates"]
    # Numeric order, not text order: 1.0.10 after 1.0.2.
    assert [e["version"] for e in entries] == ["1.0.0", "1.0.2", "1.0.10"]
    for e in entries:
        name = f"great-falls-metasearch-{e['version']}.xpi"
        assert e["update_link"] == "https://search.xoxd.ai/addons/firefox/" + name
        assert e["update_hash"] == "sha256:" + hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
        assert set(e) == {"version", "update_link", "update_hash"}


def test_route_serves_nothing_but_signed_files_and_updates(tmp_path):
    signed(tmp_path, "1.0.0")
    (tmp_path / "secret.txt").write_text("x")
    for name in ("secret.txt", "..", "../etc/passwd", "great-falls-metasearch-1.0.0.zip", "other-1.0.0.xpi", ""):
        assert route(name, tmp_path)["status"] == 404, name


def test_guide_shows_add_to_firefox_only_when_the_signed_file_is_there(tmp_path):
    env = {"XOXD_FIREFOX_ADDON_URL": XPI_URL}
    # Configured, but the file is absent: no button.
    assert default_engine.store_links(env, tmp_path) == {}
    ctx = default_engine.context("en", SITE, env, tmp_path)
    assert all(g["store"] == "" for g in ctx["guides"])

    signed(tmp_path, "1.0.0")
    assert default_engine.store_links(env, tmp_path) == {"firefox": XPI_URL}
    firefox = default_engine.context("en", SITE, env, tmp_path)["guides"][0]
    assert firefox["id"] == "firefox" and firefox["store"] == XPI_URL
    assert firefox["store_note"] == "Firefox asks you to allow this site to add it, then to confirm the change."


def test_only_a_signed_file_on_this_host_counts(tmp_path):
    signed(tmp_path, "1.0.0")
    for value in (
        "https://search.xoxd.ai/",
        "https://search.xoxd.ai/default-search",
        "https://search.xoxd.ai/addons/firefox/updates.json",
        "https://search.xoxd.ai/addons/firefox/../addons/firefox/" + XPI,
        "https://search.xoxd.ai/static/" + XPI,
        "http://search.xoxd.ai/addons/firefox/" + XPI,
        "https://example.test/addons/firefox/" + XPI,
        "https://search.xoxd.ai.example.test/addons/firefox/" + XPI,
    ):
        assert default_engine.store_links({"XOXD_FIREFOX_ADDON_URL": value}, tmp_path) == {}, value
    # The Chrome button never takes this host.
    assert default_engine.store_links({"XOXD_CHROME_EXTENSION_URL": XPI_URL}, tmp_path) == {}


def test_image_ships_the_signed_directory_and_the_repo_keeps_no_unsigned_file():
    image = (ROOT / "image/BUILD.bazel").read_text()
    assert 'srcs = ["//extensions:signed"],' in image and 'prefix = APP + "/xoxd_addons",' in image
    assert addons.DEFAULT_DIR.name == "xoxd_addons"
    build = (ROOT / "extensions/BUILD.bazel").read_text()
    assert '["signed/great-falls-metasearch-*.xpi"]' in build and "allow_empty = True" in build

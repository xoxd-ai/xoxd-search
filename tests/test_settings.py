# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings rendering: the image's default settings.yml and the env config (TIN-8889)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from xoxd_search.config import Config

ROOT = Path(__file__).absolute().parents[1]
SETTINGS = ROOT / "third_party/searxng/searx/settings.yml"

# Engines upstream removed before the pin fd29de6c55: reddit in 702f702f9b
# ("requires authentication now"), podcastindex in f5be39e245. Jess, December
# 10 2026 (TIN-9053): "Add the engine files". They are overlay files, restored
# from the parents of those commits. The default settings do not name them.
RESTORED_ENGINES = ("reddit", "podcastindex")

# The env block blahaj's searxng module renders for the Deployment.
DEPLOYMENT_ENV = {
    "SEARXNG_PG_CACHE_URL": "postgresql://searxng:x@searxng-cache-rw:5432/searxng_cache",
    "XOXD_EMBED_URL": "https://models-switch.models.svc.cluster.local:8443/v1/embeddings",
    "XOXD_EMBED_MODEL": "bge-m3-q8_0",
    "XOXD_EMBED_TOKEN_FILE": "/var/run/xoxd/embed/token",
    "XOXD_EMBED_CA_FILE": "/var/run/xoxd/embed-ca/ca.crt",
    "XOXD_SUGGEST_MIN_HITS": "2",
    "XOXD_TWO_PHASE_HTML": "false",
}


# The plugins block of upstream searx/settings.yml at the pin fd29de6c55, in its
# order. Jess, December 10 2026 (TIN-9053), on which plugins to turn on: "All
# upstream defaults". pg_cache comes last, so it answers a cache hit after the
# other plugins' pre_search ran, and their post_search still adds answers.
UPSTREAM_PLUGINS = {
    "searx.plugins.calculator.SXNGPlugin": True,
    "searx.plugins.infinite_scroll.SXNGPlugin": False,
    "searx.plugins.hash_plugin.SXNGPlugin": True,
    "searx.plugins.self_info.SXNGPlugin": True,
    "searx.plugins.unit_converter.SXNGPlugin": True,
    "searx.plugins.ahmia_filter.SXNGPlugin": True,
    "searx.plugins.hostnames.SXNGPlugin": True,
    "searx.plugins.time_zone.SXNGPlugin": True,
    "searx.plugins.oa_doi_rewrite.SXNGPlugin": False,
    "searx.plugins.tor_check.SXNGPlugin": False,
    "searx.plugins.tracker_url_remover.SXNGPlugin": True,
}


def test_default_settings_register_pg_cache_and_keep_upstream_plugins():
    data = yaml.safe_load(SETTINGS.read_text())
    plugins = data["plugins"]
    assert list(plugins) == [*UPSTREAM_PLUGINS, "searx.plugins.pg_cache.SXNGPlugin"]
    assert {k: v["active"] for k, v in plugins.items()} == {
        **UPSTREAM_PLUGINS,
        "searx.plugins.pg_cache.SXNGPlugin": True,
    }
    for fqn in plugins:
        module = fqn.split(".")[2]
        assert (ROOT / f"third_party/searxng/searx/plugins/{module}.py").is_file(), fqn
    assert "autocomplete" in data["search"]
    assert data["server"]["image_proxy"] in (True, False)


def test_the_hand_written_plugins_match_the_upstream_plugin_modules():
    # xoxd-search#13 review (TIN-9053). searx/settings.yml is an overlay file,
    # so the tree holds no unmodified upstream copy to read the plugins block
    # from. The file manifest records every upstream file at the pin, so the
    # plugin modules upstream shipped are checked here without network.
    # UPSTREAM_PLUGINS was compared by hand with upstream settings.yml at
    # fd29de6c55, sha256 aff50d46, on December 10 2026.
    vendor = json.loads((ROOT / "third_party/searxng.vendor.json").read_text())
    assert "searx/settings.yml" in vendor["overlay_files"]
    manifest = (ROOT / "third_party/searxng.upstream.sha256").read_text().splitlines()
    shipped = sorted(
        m.group(1)
        for line in manifest
        if (m := re.fullmatch(r"[0-9a-f]{64}  searx/plugins/([a-z][a-z0-9_]*)\.py", line))
    )
    assert shipped == sorted(fqn.split(".")[2] for fqn in UPSTREAM_PLUGINS)
    assert "pg_cache" not in shipped


def test_deployment_env_renders_the_bge_m3_config():
    cfg = Config.from_env(DEPLOYMENT_ENV)
    assert cfg.embedding_enabled
    assert cfg.embed_model == "bge-m3-q8_0" and cfg.embed_dimensions == 1024
    assert cfg.embed_url.endswith(":8443/v1/embeddings")
    assert cfg.suggest_min_hits == 2 and cfg.two_phase_html is False
    assert cfg.pg_url.startswith("postgresql://")


def test_empty_env_is_a_working_local_only_config():
    cfg = Config.from_env({})
    assert not cfg.embedding_enabled and cfg.pg_url == ""
    assert cfg.embed_model == "bge-m3-q8_0" and cfg.suggest_enabled


def test_typeahead_embedder_is_off_by_default_and_reads_its_env():
    cfg = Config.from_env(DEPLOYMENT_ENV)
    assert not cfg.suggest_embedding_enabled and cfg.suggest_embed_url == ""
    assert cfg.suggest_embed_model == "multilingual-e5-small" and cfg.suggest_embed_dimensions == 384

    on = Config.from_env(
        {
            **DEPLOYMENT_ENV,
            "XOXD_SUGGEST_EMBED_URL": DEPLOYMENT_ENV["XOXD_EMBED_URL"],
            "XOXD_SUGGEST_EMBED_MODEL": "multilingual-e5-small-q8_0",
            "XOXD_SUGGEST_EMBED_TIMEOUT": "0.25",
            "XOXD_SUGGEST_EMBED_PREFIX": "",
        }
    )
    assert on.suggest_embedding_enabled and on.suggest_embed_prefix == ""
    client = on.suggest_embed_config()
    assert client.embed_model == "multilingual-e5-small-q8_0" and client.embed_dimensions == 384
    assert client.embed_timeout == 0.25 and client.embed_url == on.suggest_embed_url
    # The caller key, CA and TLS name are the main embedder's.
    assert client.embed_token_file == on.embed_token_file and client.embed_ca_file == on.embed_ca_file
    # The result cache's own space is unchanged.
    assert on.embed_model == "bge-m3-q8_0" and on.embed_dimensions == 1024


def test_runtime_builds_the_typeahead_embedder_only_when_set(monkeypatch):
    from xoxd_search import runtime

    for key in list(DEPLOYMENT_ENV) + ["XOXD_SUGGEST_EMBED_URL"]:
        monkeypatch.delenv(key, raising=False)
    runtime.reset()
    try:
        assert runtime.suggest_embedder() is None
        assert runtime.suggester().suggest_embedder is None
        runtime.reset()
        monkeypatch.setenv("XOXD_SUGGEST_EMBED_URL", "https://models-switch.models.svc:8443/v1/embeddings")
        small = runtime.suggest_embedder()
        assert small is not None and small.prefix == "query: "
        assert small.cfg.embed_model == "multilingual-e5-small" and small.cfg.embed_dimensions == 384
        assert runtime.suggester().suggest_embedder is small
        assert runtime.embedder() is None  # the bge-m3 client still needs XOXD_EMBED_URL
    finally:
        runtime.reset()


def test_every_engine_the_default_settings_name_has_a_module():
    """No shipped entry may name a missing module. The restored engines are present and unnamed."""
    engines_dir = ROOT / "third_party/searxng/searx/engines"
    data = yaml.safe_load(SETTINGS.read_text())
    named = {e["engine"] for e in data["engines"] if "engine" in e}
    missing = sorted(n for n in named if not (engines_dir / f"{n}.py").is_file())
    assert not missing, missing
    for restored in RESTORED_ENGINES:
        assert (engines_dir / f"{restored}.py").is_file()
        assert restored not in named and restored not in {e["name"] for e in data["engines"]}


@pytest.mark.parametrize(
    "env",
    [
        {"XOXD_SUGGEST_EMBED_DIMENSIONS": "1024"},
        {"XOXD_SUGGEST_EMBED_URL": "models-switch:8443"},
        {"XOXD_SUGGEST_EMBED_URL": "https://switch/v1/embeddings", "XOXD_SUGGEST_EMBED_MODEL": "bge-m3-q8_0"},
        {"XOXD_SUGGEST_EMBED_THRESHOLD": "0"},
        {"XOXD_SUGGEST_EMBED_TIMEOUT": "0"},
        {"XOXD_EMBED_DIMENSIONS": "384"},
        {"SEARXNG_PG_SEMANTIC_THRESHOLD": "1.5"},
        {"XOXD_EMBED_URL": "models-switch:8443"},
        {"XOXD_SUGGEST_MIN_HITS": "0"},
        {"XOXD_TWO_PHASE_HTML": "maybe"},
        {"XOXD_EMBED_SPACES": "bge-m3-q8_0-search"},
        {"XOXD_EMBED_SPACES": "=bge-m3-q8_0"},
        {"XOXD_EMBED_SPACES": "bge-m3-q8_0-search="},
        {"XOXD_EMBED_SPACES": "a b=bge-m3-q8_0"},
        {"XOXD_EMBED_SPACES": "x=bge-m3-q8_0,x=other"},
        # A chain: x reaches y, which is itself paired to z.
        {"XOXD_EMBED_SPACES": "x=y,y=z"},
        # The typeahead model may not be the main space under a pair either.
        {
            "XOXD_EMBED_MODEL": "bge-m3-q8_0-search",
            "XOXD_EMBED_SPACES": "bge-m3-q8_0-search=multilingual-e5-small",
            "XOXD_SUGGEST_EMBED_URL": "https://switch/v1/embeddings",
        },
    ],
)
def test_bad_env_is_refused(env):
    with pytest.raises(ValueError):
        Config.from_env(env)


def test_overlay_templates_render_the_theme_hooks():
    base = (ROOT / "third_party/searxng/searx/templates/simple/base.html").read_text()
    head = (ROOT / "third_party/searxng/searx/templates/simple/head_extra.html").read_text()
    assert '<html data-theme="xoxd"' in base
    assert '{% include "simple/head_extra.html" ignore missing %}' in base
    assert "xoxd/xoxd.css" in head and "xoxd/xoxd-suggest.js" in head
    assert "googleapis" not in head and "gstatic" not in head


def test_preferences_page_offers_the_saved_settings_as_a_link():
    tpl = ROOT / "third_party/searxng/searx/templates/simple"
    page = (tpl / "preferences.html").read_text()
    block = (tpl / "preferences/save_link.html").read_text()
    head = (tpl / "head_extra.html").read_text()
    # Above the Save button, outside the tabs, so every tab shows it.
    include = "{%- include 'simple/preferences/save_link.html' -%}"
    assert page.index("{{- tabs_close() -}}\n\n    {# footer") < page.index(include)
    assert page.index(include) < page.index("{%- include 'simple/preferences/footer.html' -%}")
    # The URL SearXNG restores preferences from, rendered by the server.
    assert "url_for('preferences', _external=True) -}}?preferences={{- preferences_url_params|e -}}" in block
    assert "readonly" in block and "<a " not in block
    # Every visible string goes through gettext, as upstream templates do.
    assert "{{- _('Save these settings as a link') -}}" in block
    for msgid in ("Copy", "Copied"):  # upstream msgids, already translated
        assert f"_('{msgid}')" in block
    assert not re.search(r">\s*[A-Za-z][^<{]*<", block), "a string outside gettext"
    # The copy button needs the script, so it starts hidden; the field works without it.
    assert re.search(r'<button id="xoxd-save-link-copy"[^>]*\bhidden\b', block)
    assert "{% if endpoint == 'preferences' %}" in head and "xoxd/xoxd-savelink.js" in head


def test_save_link_script_only_copies_the_rendered_field():
    js = (ROOT / "theme/xoxd-savelink.js").read_text()
    assert 'getElementById("xoxd-save-link")' in js and "navigator.clipboard" in js
    assert "button.hidden = false" in js and "dataset.copiedText" in js
    for absent in ("fetch(", "XMLHttpRequest", "document.cookie", "localStorage", "http://", "https://"):
        assert absent not in js


def test_embed_spaces_pair_a_served_id_with_a_stored_tag():
    """TIN-9155: the id the gateway serves and the tag stored with a vector."""
    assert Config.from_env({}).embed_spaces == ()
    assert Config.from_env({}).embed_space == "bge-m3-q8_0"
    flipped = Config.from_env(
        {
            "XOXD_EMBED_MODEL": "bge-m3-q8_0-search",
            "XOXD_EMBED_SPACES": " bge-m3-q8_0-search = bge-m3-q8_0 ,, bge-m3-q8_0=bge-m3-q8_0",
        }
    )
    assert flipped.embed_model == "bge-m3-q8_0-search" and flipped.embed_space == "bge-m3-q8_0"
    assert flipped.embed_spaces == (("bge-m3-q8_0", "bge-m3-q8_0"), ("bge-m3-q8_0-search", "bge-m3-q8_0"))
    # The pair set before the flip leaves the old id as it is.
    before = Config.from_env({"XOXD_EMBED_SPACES": "bge-m3-q8_0-search=bge-m3-q8_0"})
    assert before.embed_model == before.embed_space == "bge-m3-q8_0"
    # An id with no pair is its own space.
    alone = Config.from_env({"XOXD_EMBED_MODEL": "bge-m3-q8_0-search"})
    assert alone.embed_space == "bge-m3-q8_0-search"
    # The typeahead client has no pairs.
    assert flipped.suggest_embed_config().embed_spaces == ()

# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings rendering: the image's default settings.yml and the env config (TIN-8889)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from xoxd_search.config import Config

ROOT = Path(__file__).absolute().parents[1]
SETTINGS = ROOT / "third_party/searxng/searx/settings.yml"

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


def test_default_settings_register_pg_cache_and_keep_upstream_plugins():
    data = yaml.safe_load(SETTINGS.read_text())
    plugins = data["plugins"]
    assert plugins["searx.plugins.pg_cache.SXNGPlugin"] == {"active": True}
    for upstream in ("searx.plugins.calculator.SXNGPlugin", "searx.plugins.tracker_url_remover.SXNGPlugin"):
        assert upstream in plugins
    assert "autocomplete" in data["search"]
    assert data["server"]["image_proxy"] in (True, False)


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


@pytest.mark.parametrize(
    "env",
    [
        {"XOXD_EMBED_DIMENSIONS": "384"},
        {"SEARXNG_PG_SEMANTIC_THRESHOLD": "1.5"},
        {"XOXD_EMBED_URL": "models-switch:8443"},
        {"XOXD_SUGGEST_MIN_HITS": "0"},
        {"XOXD_TWO_PHASE_HTML": "maybe"},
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

# SPDX-License-Identifier: AGPL-3.0-or-later
"""The onion engines ahmia and torch (TIN-9053).

The search.xoxd.ai deploy sends a few engines through Tor, each with
``using_tor_proxy: true``, and leaves ``outgoing.using_tor_proxy`` off. Upstream
loads ahmia_filter only on the global switch. The overlay loads it when one
active engine declares Tor, so torch results are filtered too.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party/searxng/searx"


def _load_filter(monkeypatch, settings):
    """searx/plugins/ahmia_filter.py over stub searx modules and ``settings``."""

    def get_setting(name, default=None):
        value = settings
        for part in name.split("."):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        return value

    class Plugin:
        def __init__(self, plg_cfg):
            pass

    searx = types.ModuleType("searx")
    searx.get_setting = get_setting
    data = types.ModuleType("searx.data")
    data.ahmia_blacklist_loader = lambda: ["blacklisted-md5"]
    plugins = types.ModuleType("searx.plugins")
    plugins.Plugin, plugins.PluginInfo = Plugin, lambda **kw: kw
    babel = types.ModuleType("flask_babel")
    babel.gettext = lambda text: text
    for name, mod in (("searx", searx), ("searx.data", data), ("searx.plugins", plugins), ("flask_babel", babel)):
        monkeypatch.setitem(sys.modules, name, mod)
    spec = importlib.util.spec_from_file_location("ahmia_filter_under_test", SEARX / "plugins" / "ahmia_filter.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _engines(*extra):
    return [{"name": "duckduckgo", "engine": "duckduckgo"}, *extra]


def test_the_filter_loads_when_one_engine_uses_tor(monkeypatch):
    torch = {"name": "torch", "engine": "xpath", "categories": "onions", "using_tor_proxy": True}
    mod = _load_filter(monkeypatch, {"outgoing": {"using_tor_proxy": False}, "engines": _engines(torch)})
    assert mod.tor_in_use() is True
    assert mod.SXNGPlugin(None).init(None) is True
    assert mod.ahmia_blacklist == ["blacklisted-md5"]


def test_the_filter_loads_on_the_global_switch(monkeypatch):
    mod = _load_filter(monkeypatch, {"outgoing": {"using_tor_proxy": True}, "engines": _engines()})
    assert mod.SXNGPlugin(None).init(None) is True


def test_the_filter_stays_off_without_tor(monkeypatch):
    mod = _load_filter(monkeypatch, {"outgoing": {"using_tor_proxy": False}, "engines": _engines()})
    assert mod.SXNGPlugin(None).init(None) is False


def test_an_inactive_tor_engine_does_not_load_the_filter(monkeypatch):
    # load_engines marks an engine that failed to load inactive.
    torch = {"name": "torch", "engine": "xpath", "using_tor_proxy": True, "inactive": True}
    mod = _load_filter(monkeypatch, {"outgoing": {"using_tor_proxy": False}, "engines": _engines(torch)})
    assert mod.tor_in_use() is False


def test_the_filter_drops_a_blacklisted_onion(monkeypatch):
    from hashlib import md5
    from urllib.parse import urlparse

    host = "abcdefghijklmnop.onion"
    mod = _load_filter(monkeypatch, {"outgoing": {"using_tor_proxy": True}, "engines": _engines()})
    mod.ahmia_blacklist_loader = lambda: [md5(host.encode()).hexdigest()]
    plugin = mod.SXNGPlugin(None)
    assert plugin.init(None) is True

    class Result(dict):
        is_onion = True

    bad = Result(parsed_url=urlparse(f"http://{host}/page"))
    bad.parsed_url = bad["parsed_url"]
    good = Result(parsed_url=urlparse("http://qrstuvwxyz234567.onion/"))
    good.parsed_url = good["parsed_url"]
    assert plugin.on_result(None, None, bad) is False
    assert plugin.on_result(None, None, good) is True


def test_the_blacklist_data_file_ships():
    hashes = (SEARX / "data" / "ahmia_blacklist.txt").read_text(encoding="utf-8").split()
    assert len(hashes) > 1000
    assert all(len(h) == 32 for h in hashes[:100])


def test_the_upstream_onion_engines_are_in_the_image_settings():
    import yaml

    engines = {e["name"]: e for e in yaml.safe_load((SEARX / "settings.yml").read_text())["engines"]}
    assert engines["ahmia"]["engine"] == "ahmia" and engines["ahmia"]["categories"] == "onions"
    assert engines["torch"]["engine"] == "xpath" and engines["torch"]["categories"] == "onions"
    assert (SEARX / "engines" / "ahmia.py").is_file()

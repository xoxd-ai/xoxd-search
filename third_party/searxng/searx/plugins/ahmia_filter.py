# SPDX-License-Identifier: AGPL-3.0-or-later
# pylint: disable=missing-module-docstring

import typing as t
from hashlib import md5

from flask_babel import gettext  # pyright: ignore[reportUnknownVariableType]

from searx.data import ahmia_blacklist_loader
from searx import get_setting
from searx.plugins import Plugin, PluginInfo

if t.TYPE_CHECKING:
    import flask
    from searx.search import SearchWithPlugins
    from searx.extended_types import SXNG_Request
    from searx.result_types import Result
    from searx.plugins import PluginCfg

ahmia_blacklist: list[str] = []


def tor_in_use() -> bool:
    """True when every engine goes through Tor, or one engine does on its own.

    xoxd-search overlay (TIN-9053): upstream checks the global switch only. The
    search.xoxd.ai deploy sends just a few engines through Tor, with
    ``using_tor_proxy`` on each, so the filter must load for those too."""
    if get_setting("outgoing.using_tor_proxy"):
        return True
    return any(
        isinstance(engine, dict) and engine.get("using_tor_proxy") is True and engine.get("inactive") is not True
        for engine in get_setting("engines", None) or ()
    )


@t.final
class SXNGPlugin(Plugin):
    """Filter out onion results that appear in Ahmia's blacklist (See https://ahmia.fi/blacklist)."""

    id = "ahmia_filter"

    def __init__(self, plg_cfg: "PluginCfg") -> None:
        super().__init__(plg_cfg)
        self.info = PluginInfo(
            id=self.id,
            name=gettext("Ahmia blacklist"),
            description=gettext("Filter out onion results that appear in Ahmia's blacklist."),
            preference_section="general",
        )

    def on_result(
        self, request: "SXNG_Request", search: "SearchWithPlugins", result: "Result"
    ) -> bool:  # pylint: disable=unused-argument
        if not getattr(result, "is_onion", False) or not getattr(result, "parsed_url", False):
            return True
        result_hash = md5(result["parsed_url"].hostname.encode()).hexdigest()
        return result_hash not in ahmia_blacklist

    def init(self, app: "flask.Flask") -> bool:  # pylint: disable=unused-argument
        global ahmia_blacklist  # pylint: disable=global-statement
        if not tor_in_use():
            # disable the plugin
            return False
        ahmia_blacklist = ahmia_blacklist_loader()
        return True

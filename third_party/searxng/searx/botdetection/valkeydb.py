# SPDX-License-Identifier: AGPL-3.0-or-later
"""Providing a Valkey database for the botdetection methods.

Kubernetes-hardened fork: graceful degradation when Valkey is unavailable
instead of raising ValueError. Returns None so callers can fail-open.

xoxd-search (TIN-9053): the client comes from searx.valkeydb.client(), so
botdetection reconnects, times out and pauses with the rest of the process.
The client set at init is used only when searx.valkeydb has no Valkey URL.
"""

import logging

import valkey

__all__ = ["set_valkey_client", "get_valkey_client"]

logger = logging.getLogger(__name__)

CLIENT: valkey.Valkey | None = None
"""Global Valkey DB connection (Valkey client object)."""


def set_valkey_client(valkey_client: valkey.Valkey):
    global CLIENT  # pylint: disable=global-statement
    CLIENT = valkey_client


def get_valkey_client() -> valkey.Valkey | None:
    """Returns the Valkey client, or None if unavailable.

    Upstream raises ValueError when CLIENT is None, which crashes the
    ip_limit filter. This fork returns None so the limiter can degrade
    gracefully (skip rate limiting rather than 500).
    """
    from searx import valkeydb as shared  # pylint: disable=import-outside-toplevel

    if shared._VALKEY_URL:  # pylint: disable=protected-access
        return shared.client()
    if CLIENT is None:
        logger.debug("No Valkey connection available for botdetection")
        return None
    try:
        CLIENT.ping()
        return CLIENT
    except Exception:  # pylint: disable=broad-except
        logger.warning("Valkey ping failed in botdetection, returning None")
        return None

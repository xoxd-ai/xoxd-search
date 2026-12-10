# SPDX-License-Identifier: AGPL-3.0-or-later
"""The self-hosted Firefox add-on: the signed file and its update manifest
(TIN-9053).

Jess, December 10 2026, on the stores: "Firefox, self-hosted". Mozilla signs
the add-on as unlisted and search.xoxd.ai serves the signed file itself. The
add-on's manifest names ``UPDATES_URL`` in
``browser_specific_settings.gecko.update_url``, and Firefox reads it to find
a newer version (Extension Workshop, Updating your extension).

The signed files live in ``extensions/signed/`` in the repository, one
``great-falls-metasearch-<version>.xpi`` per version, and the image copies
them to ``ADDON_DIR``. ``updates.json`` is not a file: :func:`updates` builds
it from the files present, with each file's sha256. With no signed file the
two addresses answer 404 and the guide shows no button.

It imports nothing from ``searx``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import typing as t
from pathlib import Path

# The add-on id is fixed at the first signed upload and can never change.
ADDON_ID = "great-falls-metasearch@xoxd.ai"
SITE = "https://search.xoxd.ai"
ROUTE = "/addons/firefox/"
UPDATES_NAME = "updates.json"
UPDATES_URL = SITE + ROUTE + UPDATES_NAME
FILE_RE = re.compile(r"^great-falls-metasearch-(\d+)\.(\d+)\.(\d+)\.xpi$")

# Firefox offers its install prompt only for this type (Extension Workshop,
# Self-distribution: "must serve the signed add-on xpi file with
# Content-Type: application/x-xpinstall").
XPI_TYPE = "application/x-xpinstall"
# A version's file never changes once Mozilla signed it, so it caches for a
# day. The update manifest stays short so a new version is seen soon.
XPI_CACHE = "public, max-age=86400"
UPDATES_CACHE = "public, max-age=300"

# In the image: /usr/local/searxng/xoxd_addons, next to this package.
ADDON_DIR_ENV = "XOXD_ADDON_DIR"
DEFAULT_DIR = Path(__file__).absolute().parents[1] / "xoxd_addons"


def addon_dir(env: t.Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get(ADDON_DIR_ENV) or DEFAULT_DIR)


def signed_files(directory: Path) -> dict[tuple[int, int, int], Path]:
    """The signed files by version, oldest first. Any other name is ignored."""
    found = {}
    if directory.is_dir():
        for path in directory.iterdir():
            m = FILE_RE.match(path.name)
            if m and path.is_file():
                found[tuple(int(n) for n in m.groups())] = path
    return dict(sorted(found.items()))


def file_url(name: str) -> str:
    return SITE + ROUTE + name


def is_self_hosted(url: str, directory: Path) -> bool:
    """True when ``url`` names a signed file this host serves and the file is
    there. Nothing else on search.xoxd.ai counts."""
    if not url.startswith(SITE + ROUTE):
        return False
    name = url[len(SITE + ROUTE) :]
    return bool(FILE_RE.match(name)) and (directory / name).is_file()


def updates(directory: Path) -> dict[str, t.Any] | None:
    """The update manifest for the files present, or None with none."""
    files = signed_files(directory)
    if not files:
        return None
    entries = []
    for version, path in files.items():
        entries.append(
            {
                "version": ".".join(str(n) for n in version),
                "update_link": file_url(path.name),
                "update_hash": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    return {"addons": {ADDON_ID: {"updates": entries}}}


def serve(name: str, directory: Path) -> tuple[bytes, str, str] | None:
    """The body, content type and Cache-Control for ``/addons/firefox/<name>``,
    or None for a 404."""
    if name == UPDATES_NAME:
        doc = updates(directory)
        if doc is None:
            return None
        return (json.dumps(doc, indent=2) + "\n").encode(), "application/json", UPDATES_CACHE
    if not FILE_RE.match(name):
        return None
    path = directory / name
    if not path.is_file():
        return None
    return path.read_bytes(), XPI_TYPE, XPI_CACHE

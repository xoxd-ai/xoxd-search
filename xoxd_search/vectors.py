# SPDX-License-Identifier: AGPL-3.0-or-later
"""Query vectors in Valkey, shared by every pod. Linear TIN-9053.

The key is a hash of the space tag (``Config.embed_space``) and the
normalised query text, so Valkey never holds the text. Two gateway ids paired
to one space share their keys. TIN-9155. The value is the vector as little-endian float16, 2
bytes a value, the precision the ``halfvec`` column keeps. A key lives
``embed_vector_ttl`` seconds.

Every Valkey error fails open: the lookup then embeds as before, and a vector
that is not kept is lost silently.
"""

from __future__ import annotations

import hashlib
import logging
import math
import struct
import typing as t

from .embed import normalize_query

log = logging.getLogger("xoxd_search.vectors")

PREFIX = "xoxd:qvec:v1:"


def vector_key(space: str, text: str) -> str:
    digest = hashlib.sha256(f"{space}\n{normalize_query(text)}".encode()).hexdigest()[:32]
    return PREFIX + digest


def pack(vec: t.Sequence[float]) -> bytes:
    return struct.pack(f"<{len(vec)}e", *vec)


def unpack(raw: bytes, dimensions: int) -> list[float] | None:
    """The vector, or ``None`` when ``raw`` is not one unit vector of
    ``dimensions`` float16 values."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) != 2 * dimensions:
        return None
    vec = list(struct.unpack(f"<{dimensions}e", raw))
    norm = math.sqrt(sum(x * x for x in vec))
    # float16 keeps about 3 significant digits.
    if not math.isfinite(norm) or abs(norm - 1.0) > 1e-2:
        return None
    return vec


class VectorCache:
    def __init__(self, valkey: t.Any, space: str, dimensions: int, ttl: int):
        self.valkey = valkey
        self.space = space
        self.dimensions = dimensions
        self.ttl = ttl

    def get(self, text: str) -> list[float] | None:
        try:
            raw = self.valkey.get(vector_key(self.space, text))
        except Exception as exc:  # pylint: disable=broad-except
            log.debug("vector get failed: %s", exc.__class__.__name__)
            return None
        return None if raw is None else unpack(raw, self.dimensions)

    def put(self, text: str, vec: t.Sequence[float]) -> None:
        if len(vec) != self.dimensions:
            return
        try:
            self.valkey.setex(vector_key(self.space, text), self.ttl, pack(vec))
        except Exception as exc:  # pylint: disable=broad-except
            log.debug("vector put failed: %s", exc.__class__.__name__)

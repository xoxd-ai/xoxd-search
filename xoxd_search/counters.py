# SPDX-License-Identifier: AGPL-3.0-or-later
"""In-process cache counters, logged as one line per interval.

Each Granian worker counts its own lookups. Every ``interval`` seconds the
next counted event logs one line with the counts since the last line, then
starts again from 0. No metrics endpoint is added. The line carries counts
only, never a query. Linear TIN-9053.
"""

from __future__ import annotations

import logging
import threading
import time
import typing as t

log = logging.getLogger("xoxd_search.counters")

EXACT_HIT = "exact_hit"
SEMANTIC_HIT = "semantic_hit"
MISS = "miss"
# Why a miss had no semantic lookup.
SKIP_LATE = "skip_late"  # the vector came after embed_request_budget
SKIP_INFLIGHT = "skip_inflight"  # every in-flight slot was taken
SKIP_REFUSED = "skip_refused"  # a 429, or inside a Retry-After window
SKIP_FAILED = "skip_failed"  # failed, timed out or the failure pause
SKIP_BACKLOG = "skip_backlog"  # the background embed backlog was full
SKIP_POOL = "skip_pool"  # no PostgreSQL connection within the pool wait
STORE_DROPPED = "store_dropped"  # store backlog full or no connection
VECTOR_HIT = "vector_hit"  # the query vector came from Valkey
# A visitor turned on a plugin in PER_VISITOR_PLUGINS: no lookup and no store,
# so it is neither a hit nor a miss and stays out of hit_rate.
PER_VISITOR = "per_visitor"
# The search sent an onion engine: no lookup and no store either (TIN-9053).
ONION_SEARCH = "onion_search"

NAMES = (
    EXACT_HIT,
    SEMANTIC_HIT,
    MISS,
    SKIP_LATE,
    SKIP_INFLIGHT,
    SKIP_REFUSED,
    SKIP_FAILED,
    SKIP_BACKLOG,
    SKIP_POOL,
    STORE_DROPPED,
    VECTOR_HIT,
    PER_VISITOR,
    ONION_SEARCH,
)


class Counters:
    def __init__(
        self,
        interval: float = 300.0,
        clock: t.Callable[[], float] = time.monotonic,
        sink: t.Callable[[str], None] | None = None,
    ):
        self.interval = interval
        self._clock = clock
        self._sink = sink or (lambda line: log.info("%s", line))
        self._lock = threading.Lock()
        self._counts = dict.fromkeys(NAMES, 0)
        self._since = clock()

    def add(self, name: str, n: int = 1) -> None:
        line = None
        with self._lock:
            self._counts[name] = self._counts.get(name, 0) + n
            now = self._clock()
            if self.interval > 0 and now - self._since >= self.interval:
                line = format_line(self._counts, now - self._since)
                self._counts = dict.fromkeys(NAMES, 0)
                self._since = now
        if line is not None:
            self._sink(line)

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return dict(self._counts)


def format_line(counts: t.Mapping[str, int], seconds: float) -> str:
    lookups = counts.get(EXACT_HIT, 0) + counts.get(SEMANTIC_HIT, 0) + counts.get(MISS, 0)
    hits = counts.get(EXACT_HIT, 0) + counts.get(SEMANTIC_HIT, 0)
    rate = f"{hits / lookups:.3f}" if lookups else "none"
    fields = " ".join(f"{name}={counts.get(name, 0)}" for name in NAMES)
    return f"cache counters over {seconds:.0f}s: {fields} hit_rate={rate}"

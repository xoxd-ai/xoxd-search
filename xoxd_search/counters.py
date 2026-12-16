# SPDX-License-Identifier: AGPL-3.0-or-later
"""In-process cache counters, logged as one line per interval.

Each Granian worker counts its own lookups and the time of each search embed
call. The first counted event of a window starts a daemon timer for the
window's end. The timer logs one line with the counts and the embed times of
the window, then starts again from 0. A window in which nothing was counted
logs nothing. The interval is at least ``MIN_INTERVAL`` seconds, so a process
logs at most one line a minute. No metrics endpoint is added. The line
carries counts and milliseconds only, never a query or a vector. Linear
TIN-9053, TIN-8889.

The logger ``xoxd_search.counters`` is set to INFO, because SearXNG sets the
root logger to WARNING when ``debug`` is off (``searx/__init__.py``,
``LOG_LEVEL_PROD``). The root handler has no level of its own, so an INFO
record from a logger set to INFO reaches the pod log.
"""

from __future__ import annotations

import logging
import threading
import time
import typing as t

log = logging.getLogger("xoxd_search.counters")
log.setLevel(logging.INFO)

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
# The search sent a site engine whose index is in memory, such as gftb: no
# lookup and no store (TIN-8889).
SITE_SEARCH = "site_search"
# A miss whose semantic lookup ran: its vector came in time, and no stored row
# of the same space and filters was under semantic_threshold. Counted with MISS.
SEMANTIC_MISS = "semantic_miss"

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
    SITE_SEARCH,
    SEMANTIC_MISS,
)

# The shortest interval between two lines of one process, in seconds.
MIN_INTERVAL = 60.0
# Embed times kept per window. Past it the p50 reads the first ones and the
# max and the call count still see every call.
MAX_SAMPLES = 2048

# A scheduler takes (seconds, callback) and runs the callback once, later.
Scheduler = t.Callable[[float, t.Callable[[], None]], None]


def _daemon_timer(seconds: float, fn: t.Callable[[], None]) -> None:
    timer = threading.Timer(seconds, fn)
    timer.daemon = True
    timer.name = "xoxd-counters"
    timer.start()


class Counters:
    def __init__(
        self,
        interval: float = MIN_INTERVAL,
        clock: t.Callable[[], float] = time.monotonic,
        sink: t.Callable[[str], None] | None = None,
        schedule: Scheduler | None = None,
    ):
        # 0 turns the line off. Any other value is at least MIN_INTERVAL.
        self.interval = 0.0 if interval <= 0 else max(float(interval), MIN_INTERVAL)
        self._clock = clock
        self._sink = sink or (lambda line: log.info("%s", line))
        self._schedule = schedule or _daemon_timer
        self._lock = threading.Lock()
        self._counts = dict.fromkeys(NAMES, 0)
        self._embed_ms: list[float] = []
        self._embed_calls = 0
        self._embed_max = 0.0
        self._since = clock()
        self._armed = False

    def _moved_locked(self) -> bool:
        return self._embed_calls > 0 or any(self._counts.values())

    def _arm_locked(self, now: float) -> None:
        """Start the window at its first event and set its timer once."""
        if self.interval <= 0 or self._armed:
            return
        if not self._moved_locked() and now - self._since >= self.interval:
            # An idle stretch is not part of the window: it starts now. The
            # last line was at least an interval ago, so the rate holds.
            self._since = now
        self._armed = True
        try:
            self._schedule(max(self._since + self.interval - now, 0.0), self.flush)
        except Exception:  # pylint: disable=broad-except
            # No timer (the interpreter is shutting down): the next event past
            # the interval logs the line instead.
            self._armed = False

    def add(self, name: str, n: int = 1) -> None:
        with self._lock:
            self._arm_locked(self._clock())
            self._counts[name] = self._counts.get(name, 0) + n
        self._flush_if_due()

    def embed_time(self, seconds: float) -> None:
        """One search embed call that asked the gateway, in seconds."""
        ms = max(float(seconds), 0.0) * 1000.0
        with self._lock:
            self._arm_locked(self._clock())
            self._embed_calls += 1
            self._embed_max = max(self._embed_max, ms)
            if len(self._embed_ms) < MAX_SAMPLES:
                self._embed_ms.append(ms)
        self._flush_if_due()

    def _take_locked(self, now: float) -> str | None:
        if self.interval <= 0 or now - self._since < self.interval or not self._moved_locked():
            return None
        line = format_line(
            self._counts, now - self._since, embed_ms=self._embed_ms, embed_calls=self._embed_calls, embed_max=self._embed_max
        )
        self._counts = dict.fromkeys(NAMES, 0)
        self._embed_ms = []
        self._embed_calls = 0
        self._embed_max = 0.0
        self._since = now
        return line

    def _flush_if_due(self) -> None:
        # A fallback for a timer that did not run on time.
        with self._lock:
            line = self._take_locked(self._clock())
        if line is not None:
            self._sink(line)

    def flush(self) -> str | None:
        """The timer's callback: log the window's line when it is due and a
        counter moved. Returns the line logged, or ``None``."""
        with self._lock:
            self._armed = False
            now = self._clock()
            line = self._take_locked(now)
            if line is None and self._moved_locked():
                # Not due yet (a timer that fired early): wait for the rest.
                self._arm_locked(now)
        if line is not None:
            self._sink(line)
        return line

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return dict(self._counts)


def p50(samples: t.Sequence[float]) -> float | None:
    """The lower median, or ``None`` with no sample."""
    if not samples:
        return None
    ordered = sorted(samples)
    return ordered[(len(ordered) - 1) // 2]


def format_line(
    counts: t.Mapping[str, int],
    seconds: float,
    embed_ms: t.Sequence[float] = (),
    embed_calls: int | None = None,
    embed_max: float | None = None,
) -> str:
    lookups = counts.get(EXACT_HIT, 0) + counts.get(SEMANTIC_HIT, 0) + counts.get(MISS, 0)
    hits = counts.get(EXACT_HIT, 0) + counts.get(SEMANTIC_HIT, 0)
    rate = f"{hits / lookups:.3f}" if lookups else "none"
    fields = " ".join(f"{name}={int(counts.get(name, 0))}" for name in NAMES)
    calls = len(embed_ms) if embed_calls is None else embed_calls
    mid = p50(embed_ms)
    top: float | None = None
    if calls and (embed_ms or embed_max is not None):
        top = embed_max if embed_max is not None else max(embed_ms)
    embed = (
        f"embed_calls={int(calls)} "
        f"embed_ms_p50={'none' if mid is None else f'{mid:.0f}'} "
        f"embed_ms_max={'none' if top is None else f'{top:.0f}'}"
    )
    return f"cache counters over {seconds:.0f}s: {fields} {embed} hit_rate={rate}"

# SPDX-License-Identifier: AGPL-3.0-or-later
"""One log line per search that asked its engines: each engine's time and each
engine that did not answer. Linear TIN-9053.

SearXNG keeps each answering engine's time in ``ResultContainer.timings`` and
sends it only in the ``Server-Timing`` header. Engines that failed, timed out
or were suspended are in ``unresponsive_engines`` with no time. The line puts
both in the pod log, so a slow search can be traced to an engine.

The line carries engine names, seconds and SearXNG's error words. It never
carries the query, the visitor's address or a result.

``XOXD_ENGINE_TIMING_LOG``: ``true`` (the default) logs the line, ``false``
does not. The logger ``xoxd_search.timing`` is set to INFO, because SearXNG
sets the root logger to WARNING when ``debug`` is off.
"""

from __future__ import annotations

import logging
import os
import typing as t

log = logging.getLogger("xoxd_search.timing")

ENV = "XOXD_ENGINE_TIMING_LOG"


def enabled(env: t.Mapping[str, str] | None = None) -> bool:
    raw = (os.environ if env is None else env).get(ENV, "").strip().lower()
    if raw in ("", "1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{ENV} must be true or false, not {raw!r}")


def line(
    elapsed: float | None,
    timeout: float | None,
    timings: t.Iterable[t.Any],
    unresponsive: t.Iterable[t.Any],
) -> str | None:
    """The log line, or None when no engine was asked.

    ``timings`` holds ``(engine, total, load)`` tuples and ``unresponsive``
    holds ``(engine, error_type, suspended)`` tuples, as SearXNG's
    ``Timing`` and ``UnresponsiveEngine``. Engines are listed slowest first."""
    answered = sorted(((str(tm[0]), float(tm[1])) for tm in timings), key=lambda x: (-x[1], x[0]))
    failed = sorted((str(u[0]), str(u[1]), bool(u[2])) for u in unresponsive)
    if not answered and not failed:
        return None
    parts = ["engine timings:"]
    parts.append(f"total={elapsed:.3f}s" if elapsed is not None else "total=?")
    if timeout is not None:
        parts.append(f"timeout={timeout:.1f}s")
    parts.append(f"answered={len(answered)}")
    parts.append(f"failed={len(failed)}")
    if answered:
        parts.append("times=" + ",".join(f"{name}:{secs:.3f}" for name, secs in answered))
    if failed:
        parts.append(
            "unresponsive="
            + ",".join(f"{name}:{error}{' (suspended)' if suspended else ''}" for name, error, suspended in failed)
        )
    return " ".join(parts)


_level_set = False


def log_search(elapsed, timeout, timings, unresponsive, env: t.Mapping[str, str] | None = None) -> str | None:
    """Log ``line(...)`` at INFO when ``enabled()``. Returns the line logged.
    Never raises: a bad value or a failure here must not fail a search."""
    global _level_set  # pylint: disable=global-statement
    try:
        if not enabled(env):
            return None
        text = line(elapsed, timeout, timings, unresponsive)
        if text is None:
            return None
        if not _level_set:
            log.setLevel(logging.INFO)
            _level_set = True
        log.info("%s", text)
        return text
    except Exception as exc:  # pylint: disable=broad-except
        log.warning("engine timing line not logged: %s", exc.__class__.__name__)
        return None

# SPDX-License-Identifier: AGPL-3.0-or-later
"""In-memory stand-ins for PostgreSQL, Valkey and the embedding gateway.

FakeDB answers exactly the statements xoxd_search sends (it matches them by
identity against the module constants) over a dict of rows, so the tests check
the filters and the ordering those statements ask for, not a mock's echo.
"""

from __future__ import annotations

import contextlib
import json
import math
import re
import typing as t

from xoxd_search import cache, migrate, suggest


def parse_vec(text: str | None) -> list[float] | None:
    if text is None:
        return None
    return [float(x) for x in text.strip("[]").split(",")]


def cosine_distance(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return 1.0 - dot / (na * nb)


def unit(vec: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in vec))
    return [x / n for x in vec]


def axis(i: int, dims: int = 1024, tilt: float = 0.0, j: int | None = None) -> list[float]:
    """A unit vector along axis i, tilted toward axis j by ``tilt``."""
    v = [0.0] * dims
    v[i] = 1.0
    if j is not None:
        v[j] = tilt
    return unit(v)


class Result:
    def __init__(self, rows: list[tuple] | None = None):
        self.rows = rows or []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


class FakeDB:
    def __init__(self):
        self.rows: dict[str, dict[str, t.Any]] = {}
        self.ledger: dict[int, str] = {}
        self.statements: list[str] = []
        self.locks: list[str] = []

    @contextlib.contextmanager
    def connection(self):
        yield FakeConn(self)


class FakeConn:
    def __init__(self, db: FakeDB):
        self.db = db

    @contextlib.contextmanager
    def transaction(self):
        yield self

    def execute(self, sql: str, params: t.Any = None) -> Result:  # noqa: C901
        db = self.db
        db.statements.append(sql)
        if sql == cache.EXACT_SQL:
            (key,) = params
            row = db.rows.get(key)
            if row and row["live"]:
                # ``remaining`` is the row's seconds to live; a test sets it.
                return Result([(json.dumps(row["results"]), row["count"], row.get("remaining", row["ttl"]))])
            return Result()
        if sql == cache.HIT_SQL:
            (key,) = params
            if key in db.rows:
                db.rows[key]["hits"] += 1
            return Result()
        if sql == cache.SEMANTIC_SQL:
            vec = parse_vec(params["vec"])
            cands = []
            for key, row in db.rows.items():
                if (
                    row["vec"] is not None
                    and row["live"]
                    and row["model"] == params["model"]
                    and row["categories"] == params["categories"]
                    and row["language"] == params["language"]
                    and row["pageno"] == params["pageno"]
                    and row["safesearch"] == params["safesearch"]
                    and row["time_range"] == params["time_range"]
                    and row["engines"] == params["engines"]
                ):
                    cands.append((cosine_distance(row["vec"], vec), key, row))
            cands.sort(key=lambda c: c[0])
            return Result([(k, json.dumps(r["results"]), r["count"], d) for d, k, r in cands[:1]])
        if sql == cache.STORE_SQL:
            p = params
            old = db.rows.get(p["key"], {})
            vec = parse_vec(p["vec"])
            db.rows[p["key"]] = {
                "query": p["query"],
                "categories": p["categories"],
                "language": p["language"],
                "pageno": p["pageno"],
                "safesearch": p["safesearch"],
                "time_range": p["time_range"],
                "engines": p["engines"],
                "count": p["count"],
                "results": json.loads(p["results"]),
                "svec": old.get("svec"),
                "smodel": old.get("smodel"),
                "vec": vec if vec is not None else old.get("vec"),
                "model": p["model"] if p["model"] is not None else old.get("model"),
                "ttl": p["ttl"],
                "hits": old.get("hits", 0),
                "live": True,
                "remaining": p["ttl"],
            }
            return Result()
        if sql == cache.VECTOR_SQL:
            row = db.rows.get(params["key"])
            if row is not None and row["vec"] is None:
                row["vec"] = parse_vec(params["vec"])
                row["model"] = params["model"]
            return Result()
        if sql == suggest.PREFIX_SQL:
            pattern = params["prefix"]
            assert pattern.endswith("%")
            raw = re.sub(r"\\(.)", r"\1", pattern[:-1])
            groups: dict[str, list[dict]] = {}
            for row in db.rows.values():
                q = row["query"].lower()
                if (
                    q.startswith(raw)
                    and row["live"]
                    and (params["language"] == "all" or row["language"] in (params["language"], "all"))
                    and row["safesearch"] >= params["safesearch"]
                ):
                    groups.setdefault(q, []).append(row)
            assert "min_hits" not in params  # distinct askers are counted in Valkey
            out = []
            for low, rows in groups.items():
                hits = sum(r["hits"] for r in rows)
                out.append((min(r["query"] for r in rows), hits, low))
            out.sort(key=lambda o: (-o[1], o[2]))
            return Result([(q, h) for q, h, _ in out[: params["limit"]]])
        if sql == suggest.NEIGHBOUR_SQL:
            vec = parse_vec(params["vec"])
            near = []
            for row in db.rows.values():
                if (
                    row["vec"] is None
                    or not row["live"]
                    or row["model"] != params["model"]
                    or row["safesearch"] < params["safesearch"]
                ):
                    continue
                near.append((cosine_distance(row["vec"], vec), row))
            near.sort(key=lambda n: n[0])
            near = near[:32]
            return Result(
                [
                    (r["query"], d)
                    for d, r in near
                    if d < params["threshold"]
                ]
            )
        if sql == cache.SUGGEST_INDEX_SQL:
            row = db.rows.get(params["key"])
            if row is not None:
                row["svec"] = parse_vec(params["vec"])
                row["smodel"] = params["model"]
            return Result()
        if sql == suggest.SUGGEST_NEIGHBOUR_SQL:
            vec = parse_vec(params["vec"])
            near = []
            for row in db.rows.values():
                if (
                    row.get("svec") is None
                    or not row["live"]
                    or row.get("smodel") != params["model"]
                    or row["safesearch"] < params["safesearch"]
                ):
                    continue
                near.append((cosine_distance(row["svec"], vec), row))
            near.sort(key=lambda n: n[0])
            return Result([(r["query"], d) for d, r in near[:32] if d < params["threshold"]])
        # migrations
        if sql.startswith("SELECT pg_advisory_lock"):
            db.locks.append("lock")
            return Result()
        if sql.startswith("SELECT pg_advisory_unlock"):
            db.locks.append("unlock")
            return Result()
        if sql == migrate.LEDGER_SQL:
            return Result()
        if sql.startswith("SELECT version, sha256 FROM xoxd_schema_migrations"):
            return Result(sorted(db.ledger.items()))
        if sql.startswith("INSERT INTO xoxd_schema_migrations"):
            version, _name, sha = params
            db.ledger[version] = sha
            return Result()
        # A migration body: recorded, not interpreted.
        return Result()


class FakeValkey:
    """setex lists in ``data``; the salt, HyperLogLogs and counters apart."""

    def __init__(self):
        self.data: dict[str, tuple[int, str]] = {}
        self.strings: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.counters: dict[str, int] = {}
        self.expiries: dict[str, int] = {}
        self.gets = 0
        # pfcount calls outside a pipeline, and pipeline executions.
        self.round_trips = 0

    def get(self, key):
        self.gets += 1
        if key in self.strings:
            return self.strings[key].encode()
        hit = self.data.get(key)
        if not hit:
            return None
        return hit[1] if isinstance(hit[1], bytes) else hit[1].encode()

    def set(self, key, value, nx=False):
        if nx and key in self.strings:
            return None
        self.strings[key] = value
        return True

    def setex(self, key, ttl, value):
        self.data[key] = (ttl, value)

    def pfadd(self, key, *members):
        before = len(self.sets.setdefault(key, set()))
        self.sets[key].update(members)
        return int(len(self.sets[key]) > before)

    def pfcount(self, key):
        self.round_trips += 1
        return len(self.sets.get(key, ()))

    def pipeline(self, transaction=True):
        return FakePipeline(self, transaction)

    def incr(self, key):
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    def expire(self, key, ttl):
        self.expiries[key] = ttl
        return True


class ResponseError(Exception):
    """valkey.exceptions.ResponseError: Valkey answered with an error reply."""


class ReadOnlyError(ResponseError):
    pass


class ReadOnlyValkey(FakeValkey):
    """A replica, or a primary under MISCONF: reads answer, writes are refused."""

    def __init__(self, salt: bool = True):
        super().__init__()
        if salt:
            self.strings["xoxd:clients:salt:v1"] = "ab" * 32

    def _refuse(self, *a, **k):
        raise ReadOnlyError("READONLY You can't write against a read only replica.")

    set = setex = pfadd = incr = expire = _refuse


class FakePipeline:
    """Queues pfcount calls and answers them in one ``execute`` round trip."""

    def __init__(self, valkey: FakeValkey, transaction: bool):
        self.valkey = valkey
        self.transaction = transaction
        self.queued: list[str] = []

    def pfcount(self, key):
        self.queued.append(key)
        return self

    def execute(self):
        self.valkey.round_trips += 1
        out = [len(self.valkey.sets.get(k, ())) for k in self.queued]
        self.queued = []
        return out


class FakeGateway:
    """The models-switch /v1/embeddings route, answering from a table.

    ``refuse`` is a list of ``(status, retry_after)`` the next calls answer
    with, as the switch does past the caller row's caps."""

    def __init__(self, table: dict[str, list[float]], fail: bool = False):
        self.table = table
        self.fail = fail
        self.refuse: list[tuple[int, float | None]] = []
        self.requests: list[tuple[str, dict, dict]] = []

    def __call__(self, url, body, headers, timeout):
        payload = json.loads(body)
        self.requests.append((url, payload, headers))
        if self.refuse:
            from xoxd_search.embed import GatewayRefused

            status, retry_after = self.refuse.pop(0)
            raise GatewayRefused(status, retry_after)
        if self.fail:
            raise TimeoutError("gateway timed out")
        vec = self.table[payload["input"][0]]
        return json.dumps(
            {
                "model": payload["model"],
                "object": "list",
                "usage": {"prompt_tokens": 3, "total_tokens": 3},
                "data": [{"embedding": vec, "index": 0, "object": "embedding"}],
            }
        ).encode()

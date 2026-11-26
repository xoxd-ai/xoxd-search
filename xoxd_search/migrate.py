# SPDX-License-Identifier: AGPL-3.0-or-later
"""Schema migrations of the result cache.

Each file in ``migrations/`` runs once, in its own transaction, under a session
advisory lock so two pods starting together do not race. The version, name and
sha256 of each applied file go to ``xoxd_schema_migrations``. A file whose bytes
changed after it was applied is refused: write a new migration instead.

Run by hand:  python -m xoxd_search.migrate   (reads SEARXNG_PG_CACHE_URL)
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import re
import typing as t
from pathlib import Path

log = logging.getLogger("xoxd_search.migrate")

MIGRATIONS_DIR = Path(__file__).with_name("migrations")
LOCK_KEY = 0x786F7864  # "xoxd"
_NAME = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")

LEDGER_SQL = """
CREATE TABLE IF NOT EXISTS xoxd_schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
"""


class MigrationError(RuntimeError):
    pass


@dataclasses.dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.sql.encode()).hexdigest()


def load(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    out = []
    for path in sorted(directory.glob("*.sql")):
        m = _NAME.match(path.name)
        if not m:
            raise MigrationError(f"bad migration file name {path.name}")
        out.append(Migration(int(m.group(1)), m.group(2), path.read_text(encoding="utf-8")))
    versions = [m.version for m in out]
    if versions != list(range(1, len(out) + 1)):
        raise MigrationError(f"migration versions must run 1..n with no gap, got {versions}")
    return out


class Connection(t.Protocol):
    def execute(self, query: str, params: t.Any = None) -> t.Any: ...

    def transaction(self) -> t.ContextManager[t.Any]: ...


def apply(conn: Connection, migrations: list[Migration] | None = None) -> list[int]:
    """Apply every pending migration. Returns the versions applied now."""
    migrations = load() if migrations is None else migrations
    done: list[int] = []
    conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
    try:
        conn.execute(LEDGER_SQL)
        applied = dict(conn.execute("SELECT version, sha256 FROM xoxd_schema_migrations").fetchall())
        for mig in migrations:
            if mig.version in applied:
                if applied[mig.version] != mig.sha256:
                    raise MigrationError(
                        f"migration {mig.version:04d}_{mig.name} changed after it was applied; write a new one"
                    )
                continue
            with conn.transaction():
                conn.execute(mig.sql)
                conn.execute(
                    "INSERT INTO xoxd_schema_migrations (version, name, sha256) VALUES (%s, %s, %s)",
                    (mig.version, mig.name, mig.sha256),
                )
            log.info("applied migration %04d_%s", mig.version, mig.name)
            done.append(mig.version)
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
    return done


def main() -> int:  # pragma: no cover - operator entry point
    import os

    import psycopg

    logging.basicConfig(level=logging.INFO)
    with psycopg.connect(os.environ["SEARXNG_PG_CACHE_URL"], autocommit=True) as conn:
        applied = apply(conn)
    print(f"applied: {applied or 'none'}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

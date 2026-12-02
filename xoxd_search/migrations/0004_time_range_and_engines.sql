-- 0004: the time range and the engine list join the cache filters (TIN-8889).
--
-- A search with a time range, or one that asks its own set of engines, must
-- never be answered by a row stored without them. The exact key already
-- hashes both. These two columns let the semantic lookup match them too.
--
-- Both columns default to the empty text, so an image without this
-- migration's code writes rows that no new search matches by meaning, and a
-- rollback needs no schema step. No backfill runs: every row expires within
-- 24 hours.
ALTER TABLE searxng_cache ADD COLUMN time_range TEXT NOT NULL DEFAULT '';
ALTER TABLE searxng_cache ADD COLUMN engines TEXT NOT NULL DEFAULT '';

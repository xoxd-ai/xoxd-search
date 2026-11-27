-- 0001: the searxng_cache table as the k8s-overlay-v2 plugin and the blahaj
-- postgresql-cache init script created it (MiniLM, vector(384)). On a live
-- database every statement is a no-op; on a new one it builds the old shape so
-- 0002 runs the same steps everywhere.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS searxng_cache (
    query_hash TEXT PRIMARY KEY,
    query TEXT NOT NULL,
    categories TEXT NOT NULL DEFAULT 'general',
    language TEXT NOT NULL DEFAULT 'en',
    pageno INTEGER NOT NULL DEFAULT 1,
    result_count INTEGER NOT NULL DEFAULT 0,
    results_json JSONB NOT NULL,
    query_embedding vector(384),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL DEFAULT NOW() + INTERVAL '5 minutes'
);

ALTER TABLE searxng_cache ADD COLUMN IF NOT EXISTS hit_count INTEGER NOT NULL DEFAULT 0;

-- The name blahaj modules/postgresql-cache gives it, so a live database keeps
-- one index on expires_at, not two. 0001 has not been applied anywhere yet.
CREATE INDEX IF NOT EXISTS idx_cache_expires ON searxng_cache (expires_at);

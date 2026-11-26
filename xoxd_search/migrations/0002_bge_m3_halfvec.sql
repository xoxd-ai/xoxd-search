-- 0002: move the semantic key from all-MiniLM-L6-v2 vector(384) to bge-m3
-- halfvec(1024) with an HNSW cosine index (TIN-8889).
--
-- The 384-dimension vectors live in another space and cannot be converted, so
-- the column and its index go. Rows keep their exact-hash answers; a row gets
-- a bge-m3 vector the next time a search stores it. Every row expires within
-- 24 hours (the longest category TTL), so no backfill runs.
--
-- halfvec and halfvec_cosine_ops need pgvector 0.7.0 or later. The CNPG
-- standard image carries pgvector 0.8.
DROP INDEX IF EXISTS idx_cache_embedding;
DROP INDEX IF EXISTS idx_searxng_cache_embedding;
ALTER TABLE searxng_cache DROP COLUMN IF EXISTS query_embedding;

ALTER TABLE searxng_cache ADD COLUMN query_embedding halfvec(1024);
ALTER TABLE searxng_cache ADD COLUMN IF NOT EXISTS embed_model TEXT;
ALTER TABLE searxng_cache ADD COLUMN IF NOT EXISTS safesearch SMALLINT NOT NULL DEFAULT 0;

CREATE INDEX idx_searxng_cache_embedding_hnsw ON searxng_cache
    USING hnsw (query_embedding halfvec_cosine_ops) WITH (m = 16, ef_construction = 64);

-- Typeahead prefix lookups over cached queries.
CREATE INDEX IF NOT EXISTS idx_searxng_cache_query_prefix ON searxng_cache
    (lower(query) text_pattern_ops);

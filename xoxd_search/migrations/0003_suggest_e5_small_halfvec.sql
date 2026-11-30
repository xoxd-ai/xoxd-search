-- 0003: a second vector space for the typeahead only (TIN-8889).
--
-- The typeahead embeds on every keystroke pause, so it gets a small
-- multilingual embedder of its own: 384 dimensions, unit-length vectors,
-- halfvec with an HNSW cosine index. The candidate is multilingual-e5-small.
-- The result cache keeps its bge-m3 halfvec(1024) key in query_embedding. The
-- two spaces never mix: each has its own column, model column and index.
--
-- Both columns are nullable and nothing reads them until
-- XOXD_SUGGEST_EMBED_URL is set, so an image without this migration's code
-- runs against the table unchanged. No backfill runs: a row gets its small
-- vector the next time a search stores it, and every row expires within 24
-- hours.
ALTER TABLE searxng_cache ADD COLUMN suggest_embedding halfvec(384);
ALTER TABLE searxng_cache ADD COLUMN suggest_embed_model TEXT;

CREATE INDEX idx_searxng_cache_suggest_embedding_hnsw ON searxng_cache
    USING hnsw (suggest_embedding halfvec_cosine_ops) WITH (m = 16, ef_construction = 64);

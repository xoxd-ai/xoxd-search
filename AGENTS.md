# AGENTS.md: xoxd-search

SearXNG for search.xoxd.ai, which supersedes search.hewow.gay. Linear: TIN-8889.

## Read first

- This repository adopts GloriousFlywheel. Read `GROUND.md` at GloriousFlywheel
  main before anything else. Its rules outrank this file.
- Jess's rulings for this build are on TIN-8889: "search.xoxd.ai" and
  "Onion + bridge", refined to "Onion now, bridge later" (`bcf956f6`, which
  governs). The onion and SOCKS egress ship now. The obfs4 bridge stays off.
- This repository is public: Jess, TIN-8889 `bf8968c1`, "Make search public".
  The footer's Source code link is `searx.version.GIT_URL`, which
  `image/version_frozen.py` sets to `https://github.com/xoxd-ai/xoxd-search`.
  `//tests:version_test` holds it there.

## What is here

| Path | What it holds |
|---|---|
| `third_party/searxng/` | SearXNG at upstream `fd29de6c55`, with the overlay applied |
| `third_party/searxng.vendor.json` | The pin, the archive sha256 and the list of overlay files |
| `third_party/searxng.upstream.sha256` | The sha256 of every pristine upstream file |
| `third_party/xoxd_theme/` | xoxd-theme `4161de6`: tokens, faces and fonts, byte for byte |
| `xoxd_search/` | Result cache, embedding client, typeahead and migrations. It imports nothing from `searx` |
| `theme/` | The SearXNG mapping onto the xoxd tokens, the typeahead script and the busy sign script |
| `image/` | The rules_oci image |
| `tests/` | pytest, one Bazel `py_test` per file, and `//tests:smoke_test` |
| `.github/lanes.json` | The GF ActionPlan/v5 rows. There is no GitHub Actions workflow |

## Rules

- Vendored trees change only through `tools/vendor.sh` from a local git
  checkout, in a commit of their own. `//tests:vendor_test` fails when a file
  outside `overlay_files` differs from the manifest.
- An overlay change to an upstream file adds that file to `overlay_files`.
- The cache schema changes only by a new file in `xoxd_search/migrations/`.
  An applied migration is never edited: the runner refuses a changed sha256.
- The embedding space is bge-m3 (`bge-m3-q8_0`), 1024 dimensions, halfvec,
  HNSW cosine. A different model needs a new column, a migration and a new
  `embed_model` value, never a silent swap.
- The page loads no third-party font, script or stylesheet. `//tests:theme_test`
  refuses a remote `url()` or an `@import`.
- No dataset or model download on sting. No GitHub hosted runner.
- Commits are signed with the configured identity and cite TIN-8889. No AI
  attribution.

## Checks

```bash
bazel test --config=offline //tests:all   # resolves from the repository cache only
bazel build //image:image                 # pulls the base by digest; run it on the GF cell
```

## Runtime contract

The Deployment (blahaj `tofu/stacks/searxng`) sets these variables:

| Variable | Meaning |
|---|---|
| `SEARXNG_PG_CACHE_URL` | The cache database. Unset: cache and cached suggestions are off |
| `XOXD_PG_POOL_TIMEOUT` | Seconds a request waits for a pool connection, default 0.5. Past it the cache fails open: the search runs its engines and stores nothing |
| `XOXD_EMBED_URL` | `https://models-xoxd.models.svc.cluster.local:443/v1/embeddings`, dialled with TLS server name `models.xoxd.ai` (`XOXD_EMBED_TLS_SERVER_NAME`) |
| `XOXD_EMBED_MODEL` | `bge-m3-q8_0` |
| `XOXD_EMBED_TOKEN_FILE` | The `searxng-cache` caller key, mounted from a Secret |
| `XOXD_EMBED_CA_FILE` | The CA of the switch's in-cluster TLS listener. Unset: the image's system trust store. blahaj does not set it today, so the listener must present a publicly trusted certificate for `models.xoxd.ai`. Unproven: if it does not, every embed fails and the semantic key and neighbours stay off (exact hits still answer) |
| `XOXD_SUGGEST_MIN_HITS` | Distinct clients that must search a query's exact text before the typeahead offers it, default 2. Counted in Valkey (`xoxd_search/clients.py`); without Valkey no cached query is offered |
| `XOXD_SUGGEST_RATE_PER_MINUTE` | `/suggest` requests per client and minute, default 60. Over it: 429. The `/autocompleter` merge shares the limit |
| `XOXD_TWO_PHASE_HTML` | `false`. The SSE path loses slow-engine results (see `searx/stream.py`) |
| `XOXD_EMBED_REQUEST_BUDGET` | Seconds a search waits for its vector, default 0: it waits the whole `XOXD_EMBED_TIMEOUT`. Set, a late vector still reaches the stored row |
| `XOXD_CACHE_STORE_ASYNC` | Store results off the request thread, default `false` |
| `XOXD_SEARCH_DEADLINE` | Seconds from search start, cache lookup included, after which the page answers with the engines that answered. Default 0: off. Late engines are dropped, as on an engine timeout |
| `XOXD_BACKGROUND_BACKLOG` | Background embeds or stores held per process, default 32. Past it the work is skipped |
| `XOXD_REFRESH_AHEAD_SHARE` | The last share of a general row's hour in which an exact hit also starts one background search that stores the row anew, default 0.25. 0: off |

The image sets `GRANIAN_WORKERS=2`, `GRANIAN_BLOCKING_THREADS=16` and
`GRANIAN_BACKPRESSURE=16` (`image/BUILD.bazel`, `//tests:image_test`). A
Deployment env entry overrides them. Two workers hold two copies of the app,
so the pod's memory limit must allow about twice one worker's resident size.

The embed call has one deadline, `XOXD_EMBED_TIMEOUT` (default 0.8 seconds),
for DNS, connect, TLS, send and read together. A watchdog timer shuts the
socket down when the deadline passes. A gateway that trickles the TLS
handshake, the status line, the headers or a chunk-size line so cannot hold
the call open. A host name resolves on a daemon thread that the call waits on
until the deadline. A lookup that outlives the call ends on that thread,
bounded by the resolver's own timeout. Each thread keeps one keep-alive
connection to the switch and sends `Host: models.xoxd.ai`
(`XOXD_EMBED_TLS_SERVER_NAME`).

`xoxd_search/brand.py` holds DRAFT display name, motto and about text for
Jess's edit (TIN-8889 `a265257f`). Nothing renders them until a change wires
them in after her edit. The page does render the three DRAFT placeholder lines
in `PAGE_STRINGS` (TIN-8889 `e280c60f`): the storage note on About, the line
above the results that names engines that did not answer, and the busy line.
None of them states what the service keeps.

## Search page

- The busy sign is `theme/xoxd-busy.js` and the `.xoxd-busy` rules. It only
  decorates the submit: one page comes back, after the last engine. It makes
  no request, never cancels the submit and shows no spinner under
  `prefers-reduced-motion`. Without scripts the form is a plain submit.
- The About pages in `searx/infopage/*/about.md` are overlay files. The
  upstream promises of no stored search data and no third-party sharing are
  removed in every shipped locale. `//tests:brand_test` holds them out.

## Cache schema rollout and rollback

0002 drops the MiniLM `vector(384)` column and adds `halfvec(1024)`. The two
images cannot share the table:

- During a rollout, a pod of the old image writes or queries `vector(384)`
  against the new column. Its semantic reads and its stores fail, and it falls
  back to engine searches. Exact hits still work. Roll with `maxSurge` and keep
  the overlap short.
- A rollback to the old image does not undo 0002. Applied migrations are never
  edited, and the old image has no runner. Before a rollback, either restore
  the cache database from its last CNPG backup taken before 0002, or apply a
  reviewed `0003` that drops the `halfvec(1024)` column and its HNSW index and
  adds `query_embedding vector(384)` back. The cache rows expire within 24
  hours, so dropping the table and letting the old image rebuild it is also
  safe.

## Unproven here

- Refresh-ahead has not run in a live app. `pg_cache._refresh_ahead` starts a
  plain `Search` on a background thread under a copy of the request context.
  The tests cover the cache side on `FakeDB` only. Each process refreshes a
  key once at a time, so two workers or two pods can each refresh the same
  row. A refresh in which engines failed still replaces the row when it has
  any result.
- The SQL in `xoxd_search/migrations/` has not run against PostgreSQL with
  pgvector: `halfvec`, `halfvec_cosine_ops`, HNSW, the `ESCAPE` clause and
  `SET hnsw.iterative_scan`. Every cache and suggest test runs on `FakeDB`.
  The proof is a pgvector-backed test on the GF cell.
- No test boots `searx.webapp`. `//tests:version_test` proves `searx.version`
  imports without git; the full app import needs the image's venv.
- `//image:image` is built only on the GF cell, which pulls the base by digest.


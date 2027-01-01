# AGENTS.md: xoxd-search

SearXNG for search.xoxd.ai, which supersedes search.hewow.gay. Linear: TIN-8889.

## Read first

- This repository adopts GloriousFlywheel. Read `GROUND.md` at GloriousFlywheel
  main before anything else. Its rules outrank this file.
- Jess's rulings for this build are on TIN-8889: "search.xoxd.ai" and
  "Onion + bridge", refined to "Onion now, bridge later" (`bcf956f6`, which
  governs). The onion and SOCKS egress ship now. The obfs4 bridge stays off.
- This repository is public: Jess, TIN-8889 `bf8968c1`, "Make search public".
  The About page's Source code link is `searx.version.GIT_URL`, which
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
| `theme/` | The SearXNG mapping onto the xoxd tokens and the typeahead, busy sign and save-link scripts |
| `docs/design/` | Design notes with open questions for Jess. No code follows from them until she answers |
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
- The `embed_model` column holds a space tag, not a route name. The gateway
  id in `XOXD_EMBED_MODEL` names the route that embeds. Its pair in
  `XOXD_EMBED_SPACES` names the tag stored with each vector and matched by
  every lookup. An id with no pair is a space of its own. A pair is for one
  model's weights served under two ids, never for a different model. See
  "Embed id flip" (TIN-9155).
- The typeahead has a second space of its own: `suggest_embedding`,
  halfvec(384), HNSW cosine, with its model in `suggest_embed_model`
  (migration 0003). It is off until `XOXD_SUGGEST_EMBED_URL` is set. The two
  spaces never mix. See "Typeahead embedder".
- A deploy's settings must name only engines the image has. `reddit` and
  `podcastindex` left upstream before the pin and come back as keyed overlay
  files. See "Engines removed upstream".
- The page loads no third-party font, script or stylesheet. `//tests:theme_test`
  refuses a remote `url()` or an `@import`.
- No dataset or model download on sting. No GitHub hosted runner.
- Commits are signed with the configured identity and cite TIN-8889. No AI
  attribution.

## Checks

```bash
just test                      # asks the GF cell for every row of .github/lanes.json but publish-xoxd-search
just test //tests:cache_test   # or one target a row names
just test-local                # the same row targets with bazel --batch --config=offline on this host, non-qualifying
```

`just test` runs `gf-test -rows-only` from GloriousFlywheel. Nothing builds
on the host, and whichever asks second for the same tree gets the stored
result. `//tests:justfile_test` holds the recipe to that. gf-test skips a row
that exports files and prints `not sent` for it.

GF's linux executor has no `python3` on PATH. `.bazelrc` and every row set
`--@rules_python//python/config_settings:bootstrap_impl=script`, so a py_test
or py_binary starts the hermetic interpreter. `//tests:lanes_test` fails a row
without it. It also fails when a test is in no row, in two rows or outside
`//tests:all`, so a new test joins the suite and one row in the same change.
A row holds at most 32 targets, or GF refuses the plan. `tests-local` holds
the tests of the Tool Bus tools and the local search, `tests` the others.

## Image publication

The row `publish-xoxd-search` has GF build the image and store it by digest.
Its target `//image:xoxd_search_publication` writes the manifest, the config
and the 4 added layers of `//image:image` as regular files
(`image/publication.bzl`). The manifest keeps its bytes, so GF records the
digest that `//image:push` pushes. The build fails when the number of added
layers or the base differs from the pins in `image/BUILD.bazel`.
`//tests:publication_test` holds this.

- Base index: `sha256:57d64e9839127a753276bc3064cef4ed2e7ef3dde4bfce5cf48cd046edd8c694`
- Base manifest, linux/amd64, 17 layers: `sha256:fe9e66b6081c6b88167113dde56ea3f28032f38f802e438dc0ede7fa17f11969`

Times are shown on `xoxd_search/zone.py`, which reads the system's time zone
data. The base has it: `usr/share/zoneinfo/America/New_York` is in its first
layer, `sha256:8dc45396...`, read on January 1, 2027. The tests take it from
the `tzdata` wheel. With neither, the module does not import and the service
does not start, so look for that file before a base change.

A base change moves the index digest in `MODULE.bazel`, the base label and
`base_manifest` in `image/BUILD.bazel` and these two lines, the layer count
included. GF pins the base layers in its own configuration, so that pin moves
too. GF compares the layers only on the default head: a pull request with a new
base passes while GF's pin is still old. Then the row on main fails with `image
does not extend the installed public base` until the pin moves. If the pin
moves first, GF refuses main's image until the base change lands. Move both
together.

## Runtime contract

The Deployment (blahaj `tofu/stacks/searxng`) sets these variables:

| Variable | Meaning |
|---|---|
| `SEARXNG_PG_CACHE_URL` | The cache database. Unset: cache and cached suggestions are off |
| `XOXD_PG_POOL_MAX` | Connections one process may hold. Unset: `GRANIAN_BLOCKING_THREADS` when that is set, else 5. See "PG pool sizing" |
| `XOXD_PG_POOL_TIMEOUT` | Seconds a request waits for a pool connection, default 0.5. Past it the cache fails open: the search runs its engines and stores nothing |
| `XOXD_EMBED_URL` | `https://models-xoxd.models.svc.cluster.local:443/v1/embeddings`, dialled with TLS server name `models.xoxd.ai` (`XOXD_EMBED_TLS_SERVER_NAME`) |
| `XOXD_EMBED_MODEL` | `bge-m3-q8_0`. The gateway id sent in each embed call |
| `XOXD_EMBED_SPACES` | Comma separated `served=space` pairs, empty by default. A vector from `served` is stored and looked up under the tag `space`. An id with no pair is its own space. See "Embed id flip" |
| `XOXD_EMBED_TOKEN_FILE` | The `searxng-cache` caller key, mounted from a Secret |
| `XOXD_EMBED_CA_FILE` | The CA of the switch's in-cluster TLS listener. Unset: the image's system trust store. blahaj does not set it today, so the listener must present a publicly trusted certificate for `models.xoxd.ai`. Unproven: if it does not, every embed fails and the semantic key and neighbours stay off (exact hits still answer) |
| `XOXD_SUGGEST_EMBED_URL` | The typeahead embedder's route. Unset, the default: typeahead neighbours use the bge-m3 space |
| `XOXD_SUGGEST_EMBED_MODEL` | The gateway's model id for the small space, default `multilingual-e5-small` |
| `XOXD_SUGGEST_EMBED_PREFIX` | Text put before each input, default `query: ` with its space. Set it empty when the gateway row adds the prefix |
| `XOXD_SUGGEST_EMBED_TIMEOUT` | One deadline for a typeahead embed call, default 0.3 seconds |
| `XOXD_SUGGEST_EMBED_THRESHOLD` | Cosine distance under which a cached query is a neighbour in the small space, default 0.1 |
| `XOXD_SUGGEST_MIN_HITS` | Distinct clients that must search a query's exact text before the typeahead offers it, default 2. Counted in Valkey (`xoxd_search/clients.py`); without Valkey no cached query is offered |
| `XOXD_SUGGEST_RATE_PER_MINUTE` | `/suggest` requests per client and minute, default 60. Over it: 429. The `/autocompleter` merge shares the limit. When Valkey refuses the count's write with READONLY, MISCONF or OOM, the request is answered without the limit and the process logs a warning, at most one a minute. Any other Valkey error answers 429 |
| `XOXD_VALKEY_CONNECT_TIMEOUT` | Seconds the Valkey client waits to connect, default 1. valkey-py's own default is 5. A timeout counts as "Valkey unavailable" (`searx/valkeydb.py`) |
| `XOXD_VALKEY_TIMEOUT` | Seconds the Valkey client waits for each reply, default 1 |
| `XOXD_VALKEY_RETRY_PAUSE` | Seconds after a failed Valkey reconnect in which the process does not dial again, default 5. Callers see no Valkey and fail open |
| `XOXD_TWO_PHASE_HTML` | `false`, and it stays off: Jess, TIN-8889, "Keep the full wait". The SSE path loses slow-engine results (see `searx/stream.py`) |
| `XOXD_EMBED_REQUEST_BUDGET` | Seconds a search waits for its vector, default 0: it waits the whole `XOXD_EMBED_TIMEOUT`. Set, a late vector still reaches the stored row |
| `XOXD_CACHE_STORE_ASYNC` | Store results off the request thread, default `false` |
| `XOXD_SEARCH_DEADLINE` | Seconds from search start, cache lookup included, after which the page answers with the engines that answered. Default 0: off, and it stays 0 under "Keep the full wait". Late engines are dropped, as on an engine timeout |
| `XOXD_BACKGROUND_BACKLOG` | Background embeds or stores held per process, default 32. Past it the work is skipped |
| `XOXD_EMBED_MAX_INFLIGHT` | Embed calls one process holds in flight, default 1, the caller row's cap. See "Embed client under the caps" |
| `XOXD_EMBED_RETRY_AFTER_MAX` | The longest `Retry-After` honoured on a 429 or 503, default 30 seconds |
| `XOXD_EMBED_VECTOR_TTL` | Seconds Valkey keeps a query vector, default 900. 0: off |
| `XOXD_COUNTER_INTERVAL` | Seconds between cache counter lines in the log, default 60 and never under 60. A window in which nothing was counted logs no line. 0: no line. See "Cache log lines" |
| `XOXD_ENGINE_TIMING_LOG` | `true`, the default: one `engine timings:` line per search that asked engines, with each answering engine's seconds, slowest first, and each engine that did not answer with its error. No query, address or result. `false`: no line. See `xoxd_search/timing.py` |
| `XOXD_REFRESH_AHEAD_SHARE` | The last share of a general row's hour in which an exact hit also starts one background search that stores the row anew, default 0.25. 0: off |
| `XOXD_FIREFOX_ADDON_URL` | Where "Add to Firefox" on `/default-search` points. Empty by default. Self-hosted, Jess's ruling: `https://search.xoxd.ai/addons/firefox/great-falls-metasearch-<version>.xpi`, which shows the button only while the image has that signed file. An addons.mozilla.org page also counts. Any other value shows nothing |
| `XOXD_ADDON_DIR` | Where the signed Firefox files are. Unset: `/usr/local/searxng/xoxd_addons`, which the image fills from `extensions/signed/` |
| `XOXD_CHROME_EXTENSION_URL` | The extension's chromewebstore.google.com page, for "Add to Chrome". The same rules |
| `XOXD_TRANSLATOR_URL` | The live translation rooms' public https address. Empty by default: no page links the translator and the feedback form offers search alone. See "Pilot banner and feedback form" |
| `XOXD_FEEDBACK_ORIGIN` | Where the feedback form posts, default `https://forms.xoxd.ai`. A local test points it at a fake |
| `XOXD_GFTB_MAX_PAGES` | Pages one site search crawl reads from the club's sitemap, default 200. 1 to 1000; any other value stops the crawl and logs why. See "Great Falls Tool Bus site search" |
| `XOXD_GFTB_WIDGET_ORIGIN` | The one origin whose pages may read the site search widget's JSON, default `https://greatfallstoolbus.org`. Empty: none. A wildcard, a list, a path, a port, `http` and the members host are refused at start. See "Site search widget" |
| `XOXD_LOCAL` | `true`, the default: the local block and strip, "LA" as Lewiston-Auburn and the local suggestions. `false` turns all of it off. See "Near you in Lewiston-Auburn" |
| `XOXD_LOCAL_TIMEOUT` | Seconds the local lookups may hold a result page, both together, default 0.2, at most 1. Past it the page shows no local part |
| `XOXD_LOCAL_TOOL_NEAR` | `false`, the default. `true`: a search that no word rule answers may show the kind of tool whose example searches are nearest in meaning. It needs the next two and `xoxd_search/tool_examples.vec`, and the process does not start without them. See "Near you in Lewiston-Auburn" |
| `XOXD_LOCAL_TOOL_FLOOR` | The least mean cosine similarity, 0 to 1, of the two nearest example searches of the kind shown. No default. Measured for the file in the tree: `0.70` |
| `XOXD_LOCAL_TOOL_GAP` | How far that mean must lead the same mean of every other kind and of the counter-examples, 0 to 1. No default. Measured for the file in the tree: `0.05` |
| `XOXD_LOCAL_TOOL_LANGS` | The languages that may open the block by meaning, comma separated from `en`, `es`, `fr`, `pt`, `so` and `ar`. Default `en`: nobody has reviewed the others. A visitor's search language or a word that only examples of another language have keeps it shut |
| `XOXD_LOCAL_NEAR_DISTANCE` | Cosine distance past which a neighbour in the local index is not shown, default 0.45. Not measured on live queries. See "Local index" |
| `XOXD_MCP_PUBLIC_URL` | The https address of a hosted MCP server, for `/agents`, `/agents.md` and `/llms.txt`. Empty by default: there is none, and the pages say that the server runs on the reader's own machine. A value with credentials, a query or a fragment, or one that is not https, counts as empty. See "For agents" |
| `XOXD_FEEDBACK_INTENT` | The handler lane the form sends, default `services`. A value the bounds copy does not list is `services` |

The image sets `GRANIAN_WORKERS=2`, `GRANIAN_BLOCKING_THREADS=16` and
`GRANIAN_BACKPRESSURE=16` (`image/BUILD.bazel`, `//tests:image_test`). A
Deployment env entry overrides them. Two workers hold two copies of the app,
so the pod's memory limit must allow about twice one worker's resident size.

### PG pool sizing

Each Granian worker is one process with its own pool of `XOXD_PG_POOL_MAX`
connections. Every search takes one for its exact lookup, and a semantic
lookup takes one again after its vector arrives. The typeahead pools (8 and
4 threads) and the background writers (2 stores, 2 typeahead vectors and 1
refresh) draw from the same pool. A thread that finds no free connection
waits `XOXD_PG_POOL_TIMEOUT` and then fails open: the search runs its engines
and stores nothing.

Unset, `XOXD_PG_POOL_MAX` takes `GRANIAN_BLOCKING_THREADS`, 16 in the image,
so no search waits for a connection another request thread holds (TIN-9053).
The pool opens one connection and grows only under load. The pool logs a
warning at start when `XOXD_PG_POOL_MAX` is under `GRANIAN_BLOCKING_THREADS`
(`runtime.pool_sizing_note`).

The database sees at most replicas times `GRANIAN_WORKERS` times `XOXD_PG_POOL_MAX`
connections from the search pods. The cache jobs and the superuser reserve
need room under `max_connections` too. Set `XOXD_PG_POOL_MAX` in the
Deployment next to any `GRANIAN_BLOCKING_THREADS` override:

| Replicas | Workers | Pool | Connections |
|---|---|---|---|
| 2 | 2 | 5 | 20 |
| 2 | 2 | 16, the default under the image | 64 |
| 8, the HPA default maximum | 2 | 5 | 80 |
| 8, the HPA default maximum | 2 | 16 | 256 |

The blahaj `postgresql-cache` module sets `max_connections = 100`. Not
verified for the live CNPG cluster. At 100, a pool of 16 fits two replicas
and not eight, the blahaj HPA default maximum. The honey deploy runs 2
replicas with the HPA off. Turning the HPA on needs `XOXD_PG_POOL_MAX` set
lower, a cap on replicas or a pooler.

The embed call has one deadline, `XOXD_EMBED_TIMEOUT` (default 0.8 seconds),
for DNS, connect, TLS, send and read together. A watchdog timer shuts the
socket down when the deadline passes. A gateway that trickles the TLS
handshake, the status line, the headers or a chunk-size line so cannot hold
the call open. A host name resolves on a daemon thread that the call waits on
until the deadline. A lookup that outlives the call ends on that thread,
bounded by the resolver's own timeout. Each thread keeps one keep-alive
connection to the switch and sends `Host: models.xoxd.ai`
(`XOXD_EMBED_TLS_SERVER_NAME`).

### Embed client under the caps

The `searxng-cache` caller row allows 1 request in flight and 120 a minute.
Jess, December 10 2026, TIN-9053: "Keep caps, fix the client". The row is
shared by searches and the typeahead.

- Each process holds at most `XOXD_EMBED_MAX_INFLIGHT` calls. A call past it
  gets no vector at once and never reaches the gateway. A caller whose text
  is in flight shares that call and waits no longer than its deadline.
- A 429 or 503 stops calls for its `Retry-After`, 1 second without one, at
  most `XOXD_EMBED_RETRY_AFTER_MAX`. A 429 never counts toward the failure
  pause. A 503 still does.
- Two workers on each of two pods still make four processes. Four calls can
  so meet the gateway's one slot, and the refused ones wait out their
  `Retry-After`.
- A query vector is kept in Valkey under `xoxd:qvec:v1:` and a sha256 of the
  space tag and the normalised text, as float16, for `XOXD_EMBED_VECTOR_TTL`.
  Every Valkey error fails open. The rows in PostgreSQL already keep each
  stored query's text and vector for up to 24 hours. The Valkey key also
  covers searches whose results were not stored, so it widens what is kept
  by vectors of those queries for 15 minutes. A vector can be partly
  inverted to its text.
- `xoxd_search/counters.py` counts exact hits, semantic hits, misses, the
  reason a miss had no semantic lookup, dropped stores, Valkey vector hits
  and searches that skip the cache for a per-visitor plugin. Each process logs one `cache counters` line per
  `XOXD_COUNTER_INTERVAL`, counts and milliseconds only. See "Cache log lines".

`xoxd_search/brand.py` holds Jess's wording from TIN-8889 `edc04c4a`: the name
"Great Falls Metasearch" with the credit "courtesy of xoxd.ai", no motto, the
engines notice "{n} of {total} search engines did not answer." and the About
line. The tab title and the wordmark show
the name, whatever the deploy's `instance_name` says. Two lines stay DRAFT
placeholders (TIN-8889 `e280c60f`): the storage note after the About text and
the busy line. Neither states what the service keeps. Neither renders:
`PAGE_STRINGS` leaves out every name in `DRAFTS`, so the busy sign is the
spinner alone and About ends with its page text. `//tests:brand_test` holds
both out until Jess writes the final words.

## Health paths

Two paths, TIN-9053. Both answer `text/plain`.

| Path | 200 body | Failure | What it proves |
|---|---|---|---|
| `GET /healthz` | `OK` | no answer | The worker answers HTTP. Nothing else. The Kubernetes probes read it |
| `GET /readyz` | `OK` | 503, `NOT READY <exception class>` | The worker renders the home page through `_render_index()`, the code of `GET /` |

`/readyz` runs the same before-request hooks as a visitor's request:
preferences and the proxy fix. The limiter, when it is on, lets `/readyz`
pass as it lets `/healthz` pass (`searx.limiter.HEALTH_PATHS`), because the
Cloudflare load balancer monitor polls it without a browser's headers. It
then renders `index.html` with the stage, the theme, the translations and
the link token.
It sends `Cache-Control: no-store`. It proves that a page renders in the
worker that answered, now.

It does not prove that a search works. It starts no search and asks no
engine, no PostgreSQL and no embed gateway. It does not check the other
Granian worker, the static files or the path from the load balancer. It asks
Valkey for the link token, as every page does. With Valkey down the pages
render, so `/readyz` answers 200. A hung Valkey costs it the client's timeout
once per `XOXD_VALKEY_RETRY_PAUSE`.

The load balancer monitor should read `GET /readyz`, expect status 200 and
body `OK`. Another seat points it there. Until then it reads `/healthz`.

### Valkey outage

Valkey is optional. With it down, never reached or hung:

- Every page renders. `link_token.get_token()` returns the fixed token
  `12345678` and never raises. `botdetection` takes its client from
  `searx.valkeydb.client()`, so it shares the timeouts and the retry pause.
- `/autocompleter` and `/suggest` answer 200. A backend that raises anything,
  a saved backend whose engine is not loaded among them, gives no words.
- A Valkey that answers reads and refuses writes (a READONLY replica,
  MISCONF or OOM) leaves `/suggest` answering 200 from what it can read. The
  rate limit lets the request through without its count, as search does
  without Valkey (`clients.RateLimiter`), and logs the warning `suggest rate
  limit off`, at most one a minute per process. Any other error reply, such
  as NOPERM or WRONGTYPE, and a timeout still refuse.
- The query vector cache turns off while `client()` is `None` and comes back
  with the next client. A search during the pause asks Valkey nothing.
- The first request after Valkey hangs pays the ping and one reconnect, about
  2 seconds at the defaults. Then one request per retry pause pays one
  reconnect, about 1 second. A refused connection costs nothing measurable.
- `searx/valkeydb.py` builds and pings a client of its own and publishes it
  only when it answered. One thread dials at a time. Any error while building
  or pinging counts as unavailable.
- When the ping answers and the count of `/widget/gftb/search` times out or
  loses its connection, that route answers without its limit and asks Valkey
  nothing for one retry pause. The replies that valkey-py raises as a
  `ConnectionError` do the same: LOADING, `max number of clients reached` and
  the login errors, such as NOAUTH and WRONGPASS. Each pause logs one warning, `widget rate limit
  off`, with the error's class and no address or query. After any other error
  reply, such as WRONGTYPE, OOM or READONLY, the request is allowed too and the
  next one asks again. The same holds for every failure when
  `XOXD_VALKEY_RETRY_PAUSE` is 0. Those log one line for each error class in
  the life of a process. The pause is the route's own
  (`ip_limit.widget_allowed`), so the limits of `/search` do not change.

## Home page stage and footer row

Jess's rulings of December 10, 2026 (TIN-9053): "Home page only", "Footer
row", "Follow the device" and the four extras.

- The home page is the sign-in look of xoxd-ai/xoxd.ai `keycloak/` at
  `05800d19`: the rotating photo set, the tool plate, the mist, the name in
  Noto Serif Display Italic, the credit, the phonetic line, the translate
  control, the heron and the photo credit.
- The photo set is the sign-in's `SLIDES`, in its order (Jess, December 10
  2026, "The sign-in set, as is"): five Unsplash photos and the 1930s falls.
  The sign-in loads the five from images.unsplash.com. This page loads
  nothing from another host, so `theme/img` carries the bytes that address
  served, at 1920 and 1000 pixels (`theme/img/NOTICE`). The markup paints the
  falls as a CSS background, so the page opens on it with scripts on or off.
  `xoxd-stage.js` turns to the next slide every 14 seconds with the
  sign-in's 2.4 second fade and slow drift, and swaps the photo credit to
  match: `credit.falls`, or `credit.photo` with the photographer and
  Unsplash as links. It fetches a picture only when it is next, so the first
  paint is the falls alone (166876 bytes). The tool plate loads after the
  page's load event. Nothing turns, and nothing more is fetched, while the
  pause button is on, under `prefers-reduced-motion` or in a hidden tab.
- The chamber and city marks are a row of two links under the photo credit
  on the home page only (Jess, December 10 2026, "Chamber and city, no state
  seal"). `xoxd_search/marks.py` holds their files, links, alt text and
  credits. The About page credits each one. Neither file came with a licence
  or brand terms, so each credit says the organization's permission is not
  yet confirmed. The translator link waits for `XOXD_TRANSLATOR_URL`: Jess,
  December 10 2026, "Add it when it is live".
  The webapp builds the stage on every render of `index.html`: the home
  page, `/search` with no query and the search error page, which upstream
  renders from the `search` endpoint. `head_extra.html` links
  `theme/xoxd-stage.css` and `theme/xoxd-stage.js` only when the stage is
  there, and `base.html` gives that page the `index_endpoint` body class.
  Every stage rule is scoped to `body.index_endpoint`. Results and every
  other page keep the plain ground.
- The mode follows the device, as on every other page. Every stage colour is
  an xoxd_theme token: the dark mist is surface-950 and primary-950, the
  light mist surface-50 and primary-100.
- The words are `xoxd_search/stage.py`, copied byte for byte from the
  sign-in catalogue. The webapp passes `stage.context()` to `index.html` as
  `xoxd_stage`. No sentence is written here.
- The translate control sets SearXNG's own `locale` preference cookie and
  reloads. It offers the six, in catalogue order, that SearXNG has as
  interface locales. SearXNG at the pin has no Somali interface, so Somali is
  in the phonetic line and not in the control.
- The phonetic line is the pause button for every moving thing (WCAG 2.2.2),
  named by the catalogue's `wordmark.pause`. It stops the CSS crossing and
  the heron's SMIL wing beat (`pauseAnimations()` on its SVG). Under
  `prefers-reduced-motion` the heron does not fly and neither cycle turns.
- With scripts off the home page is the photo, the name, the credit, the
  form and the photo credit.
- One footer row on every page, with four links: xoxd.ai, Great Falls Tool Bus
  (`https://greatfallstoolbus.org`, the xoxd.ai footer's `TOOL_BUS_SITE`),
  Use with AI agents (`/agents`; Jess, TIN-8889, January 1, 2027, "add clear
  footer or config notes somewhere") and About. The translator, when it is set,
  stands before Use with AI agents. The upstream "Powered by SearXNG" row is gone. Its credit, the
  Source code link, the issue tracker and the deploy's optional links are
  on the About page, in `info.html`. SearXNG is AGPL-3.0-or-later, and that
  link is the source offer. Jess removed the sentence on Modal Labs and GCP
  that stood under the row (December 10 2026, TIN-9053). Nothing else of the
  upstream footer is left.
- `theme/img/NOTICE` names each picture, its source and licence: the falls
  and the plate are public domain, the five photos are under the Unsplash
  License, and the marks are their owners'. Noto Serif Display is SIL
  OFL 1.1 (`theme/fonts/OFL-NotoSerifDisplay.txt`). The mono face is the
  existing `third_party/xoxd_theme` FiraCode, the same bytes as the
  sign-in's. `//tests:stage_test` holds all of this.

## Search page

- The result page header gives the name its own width on one line, with the
  credit under it (`#search_logo` in `theme/searxng-xoxd.css`). Upstream's
  3rem logo column let it run over the box. With the deploy's centre
  alignment it sits in the margin before the box from 94em, and the two are
  centred together between 79.75em and 94em. Under 50em the name has a row
  of its own beside About and Preferences, and the box takes the full width
  under it. `//tests:ux_test` holds the rules.
- The busy sign is `theme/xoxd-busy.js` and the `.xoxd-busy` rules. It only
  decorates the submit: one page comes back, after the last engine. It makes
  no request, never cancels the submit and shows no spinner under
  `prefers-reduced-motion`. Without scripts the form is a plain submit.
- The About pages in `searx/infopage/*/about.md` are overlay files. Each opens
  with the line "Great Falls Metasearch is run by xoxd.ai in Lewiston, Maine."
  The five non-English lines are model drafts, marked by a Jinja comment. The
  upstream promises of no stored search data and no third-party sharing are
  removed in every shipped locale. `//tests:brand_test` holds them out.
- The English About page is headed "About Great Falls Metasearch". Every
  shipped locale drops the upstream lines that the site "doesn't generate a
  profile about you" and on logs: the build keeps each search and its results
  in a cache and counts hashed addresses.
- The busy sign sets `aria-busy="true"` on the form. The busy line under the
  box is empty and is not a live region.
- A search form sends `language=auto` unless the visitor chose a language: a
  saved setting, a settings link or a `language` field on the request. The
  deploy's `default_lang` then no longer picks the search language.
  `searx/webadapter.py` maps `auto` to the browser's `Accept-Language` tag,
  or to `all` when the request has no such header. Nothing in the vendored
  tree detects the query's language, so a Somali query from an `en-US`
  browser still runs as `en-US`. Searching it as Somali needs query
  detection or `all`, a separate change. A locked `language` setting still
  wins. A URL search with no `language` field still uses the preference.
- With no language cookie, the settings page shows `auto` selected too:
  `render()` fills `current_language` for `preferences.html` as well. Saving
  the page untouched stores `auto` in the cookie.
- Each result title and snippet carries `dir="auto"`. `code.html` does not.
- No template carries the `challenge-platform` script seen on the live page.
  It probably comes from the Cloudflare edge. Not verified.

## Pilot banner and feedback form

Jess, December 13 2026, TIN-8889: a banner looking for pilot testers and
feedback, and a feedback form identical to the xoxd.ai form. The words are
`xoxd_search/pilot.py` `STRINGS`, the drafted copy as given, in en, so, fr,
pt, ar and es. `tests/fixtures/pilot-copy.json` holds the copy as delivered
and `//tests:pilot_test` compares them. Every non-English line is a machine
draft.

- The banner is `elements/xoxd_pilot.html`, under the box on the home page
  and at the top of the result column. It is in the markup from the first
  paint, so nothing moves. Its markup, rules and script stay under 2
  kilobytes. Close posts to `/pilot/close`, which sets the cookie
  `xoxd_pilot=closed` for a year and sends the visitor back.
  `theme/xoxd-pilot.js` sets the same cookie and removes the banner with no
  reload. With the cookie set, no page renders the banner.
- `/feedback` is the form. Its link is the banner's and the About page's.
  The fields are the tool, the message and the email. The browser posts the
  xoxd.ai body to `XOXD_FEEDBACK_ORIGIN` plus `/api/waitlist`:
  `organization` is the fixed `search.xoxd.ai`, `build` is the tool's English
  label, a colon and the message, `scale` is 1, `code_access` false, the
  honeypot `website` and `intent` from `XOXD_FEEDBACK_INTENT`.
- `xoxd_search/waitlist-bounds.json` is a byte copy of xoxd.ai
  `src/lib/waitlist-bounds.json` (contract 1.2.0), pinned by `BOUNDS_SHA256`.
  `theme/xoxd-feedback.js` reads every limit, the email pattern and every
  word from the page. It validates as xoxd.ai does: one sentence per field,
  `aria-invalid`, `aria-describedby`, focus on the first bad field, a filled
  honeypot told "sent" with nothing sent, a 15 second timeout and three
  failure lines (unreachable, timeout, refused).
- `theme/altcha/` is xoxd.ai's verification widget and its MIT licence,
  byte for byte. It loads on `/feedback` only.
- The form's rules are xoxd.ai `src/app.css` `.services-intake`, mapped onto
  the SearXNG colour variables so both modes follow the device.

Not live until the handler changes. The forms.xoxd.ai handler
(glorious-build-infra) allows the origins `https://glorious.build` and
`https://xoxd.ai` only. A preflight from `https://search.xoxd.ai` answered 403
on December 13 2026, so a live submit shows the "could not reach" line until
that repository adds the origin. A `feedback` lane needs bounds 1.3.0 there,
then this copy, then `XOXD_FEEDBACK_INTENT=feedback`.

## Default search engine

Jess, December 10 2026, TIN-9053: step by step guides or one click installs
to make this the browser's search engine.

- No page can set a browser's default engine. `opensearch.xml` advertises
  the engine: ShortName "Great Falls" (16 characters at most, and the
  `<link rel="search">` title must match it), LongName "Great Falls
  Metasearch", a GET search address whatever the form method, the
  `/autocompleter` suggestions address and absolute icons from
  `theme/icons`. `xoxd_search/default_engine.py` holds the values.
- `/default-search` is the fork's own route and `default_search.html`, linked
  under the home page box and from About. Every guide is in the markup.
  `theme/xoxd-default-search.js` reads the user agent and shows that
  browser's guide first. Chrome, Firefox, Edge and Opera on iPhone and iPad
  match no guide, so they see every guide. It makes no request and stores
  nothing. The words
  are English only, in `default_engine.WORDS`, and `NEEDS_TRANSLATION` names
  the locales the translation pass owes.
- `extensions/` holds the Firefox and Chrome packages: a manifest and icons
  each, `chrome_settings_overrides.search_provider` with `is_default`.
  `extensions/README.md` has the store text and the steps only Jess can do.
  The buttons show when the two store variables above are set.
- Jess, December 10 2026, on the stores: "Chrome Web Store" and "Firefox,
  self-hosted". Mozilla signs the Firefox add-on unlisted, and this image
  serves it: `/addons/firefox/<name>.xpi` as `application/x-xpinstall` and
  `/addons/firefox/updates.json`, built from the files in
  `extensions/signed/` (`xoxd_search/addons.py`). With no signed file both
  answer 404. The add-on id `great-falls-metasearch@xoxd.ai` can never
  change.
- The icons are the xoxd.ai heron (Jess: "xoxd.ai heron").
  `tools/build_icons.py` draws them and `theme/icons/NOTICE` credits the
  drawing. `tools/package_extensions.py` builds the two zips the same way
  every time. The zips are never committed.
- `//tests:default_engine_test`, `//tests:extensions_test` and
  `//tests:addons_test` hold this.
  Flask is not in the test environment. The test runs the bodies of
  `opensearch()` and `default_search()` from `webapp.py` with stand-ins for
  `render`, `url_for` and the request. The URL map and `webapp.render()`
  stay unpinned.

## For agents

Jess, TIN-8889, January 1, 2027: "properly expose our full search capabilities
via MCP and agent skills" and a "llms.txt and agents.md section" for people
whose agents use a remote MCP broker.

- `/llms.txt` is the short index, `/agents.md` the notes, and `/agents` the same
  notes as a page, linked from every footer. `/AGENTS.md` redirects to
  `/agents.md` with a 308. All come from `xoxd_search/agent_docs.py`. The two
  files are public and cached for an hour. The words are English only.
- `xoxd_search/agent_contract.json` holds the four tools with their arguments
  and limits. `mcp-server/tools.json` is the same object. A test on each side
  pins its sha256, so a change is made to both copies and both pins. Once
  published, a tool or an argument is only added. A rename keeps the old name
  for at least 90 days.
- The set-up lines are the `SNIPPET_` constants in `agent_docs.py`. The README
  and the skill carry the same text.
- The pages name a hosted MCP address only when `XOXD_MCP_PUBLIC_URL` is set.
- They name no quota number and do not say how long anything is kept. What the
  service keeps is Jess's to write (`brand.STORAGE_NOTE`).
- `/search?format=json` keeps SearXNG's shape and holds no local item. A program
  reads those at `/local/search.json`. See "Near you in Lewiston-Auburn".
- `//tests:agent_docs_test` holds the paths, tools, snippets and the page.

## Page icons, share tags and alt text

TIN-9053. Jess saw that the favicon and the alt text had not gone live.

- Every page icon is the heron. `tools/build_icons.py` writes them over
  upstream's mark in the vendored `static/themes/simple/img`: favicon.svg,
  favicon.png, favicon.ico (16, 32 and 48 pixels), apple-touch-icon.png
  (180), 192.png, 512.png and maskable-512.png. They are overlay files and
  ship in layer 2. maskable-512.png is the manifest's `maskable` icon: paper
  to every edge, the whole heron inside the safe circle of 40 percent of the
  width (`build_icons.MASKABLE_SAFE_RADIUS`).
  favicon.svg and favicon.ico are a tab variant without the legs, which are
  thinner than a pixel at 16 pixels.
- `/favicon.ico` serves the icon file, and `/apple-touch-icon.png` and
  `/apple-touch-icon-precomposed.png` the touch icon. `/manifest.json` names
  the site, the heron icons and the page grounds (`xoxd_search/site_meta.py`).
- Every page carries the description and Open Graph and Twitter card tags
  from `site_meta.share`. The description says only what About says. A result
  page shares the home page under the site name, and its head carries no
  RSS link, so no head tag holds the query. Result pages add `noindex` to the
  robots meta, on top of the `X-Robots-Tag` header from `settings.yml`.
- The share card is `theme/icons/share-card.png`, 1200 by 630, with the words
  as font outlines. Regenerating it needs fontTools and brotli (see the
  tool's docstring).
- Every `<img>` in the templates has an alt. A result's favicon is
  decorative. A thumbnail is hidden beside its title link. An image result
  with no title and no page address is named by the host of the picture.
  Three new strings, `site_meta.NEW_STRINGS`, have entries in
  `searx/translations/messages.pot` and no translation yet.
- `//tests:site_identity_test` holds all of this.

## Typeahead embedder

The candidate model is `multilingual-e5-small` (intfloat, MIT licence, 384
dimensions, about 118 million parameters). No model is downloaded by this
repository or on sting. The typeahead uses the small space only when
`XOXD_SUGGEST_EMBED_URL` is set. The gateway must then serve:

- `POST /v1/embeddings` with body `{"model": "<id>", "input": ["<text>"]}` and
  the OpenAI reply shape, as the bge-m3 route does.
- One vector of 384 float values per input, mean pooled and L2 normalized. The
  client refuses a vector whose length is not 384 or whose norm is not 1.
- The model id in `XOXD_SUGGEST_EMBED_MODEL`, allowed for the caller row
  `searxng-cache`. The client sends the same caller key, CA file and TLS name
  as the bge-m3 client.
- An answer inside `XOXD_SUGGEST_EMBED_TIMEOUT`. Three failures in a row pause
  the client for 60 seconds, and the typeahead then offers prefix matches only.

When the small embedder is down, paused or slow, the typeahead answers with
its lexical sources, the prefix matches and the autocomplete backend, and
shows no error. It never falls back to bge-m3. The neighbour source waits at
most `XOXD_SUGGEST_EMBED_TIMEOUT` plus 0.2 seconds for its SQL
(`NEIGHBOUR_SQL_MARGIN`). It runs in a pool of its own, so hung embed calls
never hold the lexical workers. A list without its neighbours is not kept in
Valkey. `//tests:suggest_test` covers a failed and a slow embedder.

E5 models expect a task prefix. The client sends `query: ` before the text on
both sides, the typed text and the stored query, which is the E5 form for
matching like with like. The gateway must embed the input as sent.

A search that runs its engines stores its row first. The small vector is then
written by a background thread, at most 32 waiting, so it adds nothing to the
search. Rows stored before the variable was set have no small vector. They
gain one when a search stores them again, and every row expires within 24
hours.

Unproven: the default threshold 0.1 is not measured on live queries, and no
latency of the small model on the gateway is measured.

## Engines removed upstream

Upstream removed two engines before the pin `fd29de6c55`: `reddit` in
`702f702f9b` ("requires authentication now") and `podcastindex` in
`f5be39e245` (podcastindex.org added a proof-of-work challenge). Jess,
December 10 2026 (TIN-9053): "Add the engine files". Both are overlay files,
first restored byte for byte from the parent of each removal commit, then
moved to the official, keyed APIs:

| Engine | Settings keys | API |
|---|---|---|
| `reddit` | `client_id`, `client_secret` of a reddit script app | Application-only OAuth token, then `oauth.reddit.com/search` |
| `podcastindex` | `api_key`, `api_secret` from api.podcastindex.org | `api/1.0/search/byterm`, signed per request |

Without its keys an engine's `setup` refuses, which logs a load error. So the
image's default `settings.yml` names neither, and a deploy names each one only
when it has the keys. `//tests:engines_test` holds both engines and
`//tests:settings_test` holds the default settings.

A key missing from the settings is read from the environment:
`XOXD_REDDIT_CLIENT_ID`, `XOXD_REDDIT_CLIENT_SECRET`,
`XOXD_PODCASTINDEX_API_KEY` and `XOXD_PODCASTINDEX_API_SECRET`. blahaj mounts
them from a Secret, so its settings ConfigMap holds no key.
A wrong reddit id or secret raises `SearxEngineAccessDeniedException`, so
SearXNG suspends the engine. A new reddit app needs reddit's approval for API
access before its keys work.

The image enables the upstream default plugins. `oa_doi_rewrite` is off by
default but a visitor can turn it on and pick a DOI resolver. The cache key
holds no preference, so `pg_cache` neither reads nor stores a row for a search
with that plugin on (`PER_VISITOR_PLUGINS`). Such a search counts as
`per_visitor`, never as a miss, and leaves the Valkey vector cache alone.
`//tests:latency_test` holds it.

### Great Falls Tool Bus site search

Jess chose "Site search via search.xoxd.ai" for greatfallstoolbus.org
(Linear TIN-3814, `2c94aef3`). The engine `gftb` answers from the pages
that `https://greatfallstoolbus.org/sitemap.xml` lists, and from the club's
tools and notices. This section is about the pages, `xoxd_search/gftb.py`. See
"Tools and notices" for the rest. `searx/engines/gftb.py` is the
overlay adapter.

- The stable request is `GET /search?q=<text>&engines=gftb`. `!gftb` works
  too. An explicit `engines` list loads a disabled engine
  (`searx/webadapter.py` `parse_generic`).
- It does not join general results. The image's `settings.yml` sets
  `disabled: true`, so a search without `engines=gftb` sends exactly what it
  sent before. The club pages answer a site search box. Mixed into every
  general search they would outrank the web for any word the site uses. A
  visitor can still turn it on in preferences.
- `members.greatfallstoolbus.org` holds private and public pages.
  The page crawler refuses it by exact host on every path. Every request dials `greatfallstoolbus.org:443` itself, and a
  sitemap entry or a redirect only gives a path after `gftb.canonical`
  accepts it. Userinfo, a port, a trailing dot, another scheme and any other
  host are refused.
- Bounds: `XOXD_GFTB_MAX_PAGES` pages, 200 unless set and never over 1000
  (`config.GFTB_MAX_PAGES_CEILING`), in sitemap order, 1 MiB a page, 512 KiB for the sitemap, 3 redirects, 10
  seconds a request and 120 seconds a crawl. The request deadline covers the
  DNS lookup, the connect, the TLS handshake and the whole reply. A watchdog
  holds the socket itself and shuts it at the deadline, so a reply that drips
  one byte at a time is cut. A lookup that outlives its request ends on a
  daemon thread, bounded by the resolver's own timeout.
- A path or query outside ASCII, such as `/café/`, is sent percent encoded
  as UTF-8. An escape already in the URL is kept.
- The index lives in the memory of each Granian worker. Each one crawls at
  start on a daemon thread and again about every 24 hours, plus up to 10
  minutes at random. Two replicas of two workers make four crawls a day of
  13 requests each. They can differ for up to a day after the site changes.
- A search reads the last good index and never waits on a crawl. A pod
  restart costs one crawl per worker, about 1.5 seconds on December 16 2026.
  Until it ends the engine answers with no results.
- A refresh that cannot read the sitemap, or reads no page, keeps the last
  good index and tries again after 15 minutes. A page that fails keeps its
  last good copy. A body shorter than its `Content-Length`, or cut by the
  deadline, is a failure. Any error on one page fails that page alone. A
  page that left the sitemap leaves the index.
- The crawler uses `http.client`, not SearXNG's network. It ignores
  `outgoing.proxies` and goes direct even under `tor_egress_all`.
- A description or a title suffix that most pages share is left out of
  scoring. The live site gives every page the same description, which holds
  "tool library".
- `pg_cache` neither reads nor stores a row for a search that sends `gftb`
  (`SITE_ENGINES`). It counts `site_search`. The index is in memory, so a
  row saves no time, and a row would serve a page after the club changed it.
- `//tests:gftb_test` holds the host rule, the bounds, the last good copy and
  the ranking with a fake site. Its last tests run the real `https_get`
  against a plain HTTP server on 127.0.0.1: a dripping reply, a short or cut
  body, a slow DNS lookup and a path outside ASCII. A fake site of 120
  pages is indexed whole, and `XOXD_GFTB_MAX_PAGES` cuts it.
- The crawler sends its requests one after another with no pause between
  them, and it does not read `robots.txt`.

### Tools and notices

Jess asked for tool search to be integrated (TIN-8889). The members site
publishes its public tool list and its notices as two JSON feeds.
`xoxd_search/toolbus.py` reads them, `xoxd_search/match.py` matches and
`xoxd_search/local.py` ranks. The engine, `/widget/gftb/search` and
`/gftb-search` all return tools from the same copy.

- Two paths of `members.greatfallstoolbus.org` are ever requested:
  `/tools/cards.json` and `/notices.json`, by exact match. Every other path of
  that host is refused before a connection opens. No redirect is followed.
  The site's `robots.txt` allowed every path when read by hand on January 1
  2027. The service does not read that file.
- The one tool list is on the members site (Jess, `7e1a79cd`, "Members
  pages"). Each tool links to its page there. This service makes no tool page.
- Kept of a tool: name, category, use, description, availability line and
  link. Kept of a notice: title, text, day, link and the place and times of
  its event. Any other key is dropped as the feed is read.
- A text is cut to 4,000 characters, then each sentence with an email address,
  a telephone number, a Tool ID, a street address or a storage place is
  dropped (`toolbus.without_contacts`). It works by pattern and drops too much
  rather than too little. An address without a number or a street word, or a
  neighbor's bare name, is not recognized. A notice's title and its event's
  place may hold a street address. They are still held to the rest.
- Each Granian worker reads both feeds at start and then every 5 to 6 minutes,
  or 2 to 3 after a failure, with 8 seconds and 1 MiB a feed. A feed that
  fails keeps its last good copy. After 30 minutes without a read the results
  stop saying whether a tool is available. A notice goes after its day.
- The matcher is a port of the members site's `src/lib/tools/search.ts`, and
  `//tests:toolbus_test` runs that file's table of queries. `local.py` first
  drops words around the tool, such as "borrow", "near me" and "Lewiston", and
  a slip such as "borow". A query with a word left over needs a sure match on
  the name, so a general search does not list tools by chance.
- "and" and the other joining words are never in the index. In the label
  "Build and fix" the word made "land for rent" list 23 of 25 tools.
- The matcher stops after 0.1 seconds, or 0.8 of a shorter deadline, and
  ranks what it has read. It reads the words of names first.
- An event's text says its day, time and place, on the club's clock.
- `local.lookup(query, lang, limit, deadline_s)` is the one interface to local
  results. `strong` is true when an item scores `local.STRONG` or more: it
  answers the query itself. "drill" is strong. "apache drill" is not. A word
  that means much else (`local.GENERAL`), such as "router", "square" or
  "metal", is not strong alone. It is when the query is the tool's own name or
  asks to borrow: "dry bag", "borrow a router". A new
  source is a provider in its own file and one line in `local.PROVIDERS`. One
  that could not finish raises `local.Incomplete` with the items it has.
- `gftb` stays `disabled: true` in the general search. Turning it on there
  would switch the result cache off for every search (`SITE_ENGINES`).
- The club site's own footer search (gftb-site `src/lib/site-search.ts`) drops
  any result that is not on `greatfallstoolbus.org`. It shows no tool in place
  until that file accepts the members tool address. With nothing else found it
  opens the search page, which lists the tool.
- `//tests:toolbus_test` and `//tests:local_test` hold all of this on recorded
  feeds.

### Local index

The stored half of the local search (TIN-8889): tools, events, notices and
news of Lewiston-Auburn in the cache database, kept fresh outside the web
processes. `xoxd_search/local_index.py` is the provider
`local_index:stored_items` of `local.lookup`.

- Migration 0005 makes `local_docs` and `local_source_state`. It adds pg_trgm
  when it may. When it may not, it raises a WARNING that says so and the code
  answers by full text and neighbours. `python -m xoxd_search.migrate` prints
  the warning.
- `xoxd_search/sources/registry.py` lists every source with its terms, robots
  rule, interval, stale time, contact and licence note. Each reader is one
  function. A source that is off names its reason and is never asked. Auburn
  Public Library, The Maine Monitor, the Bangor Daily News, maine.gov and the LA
  Metro Chamber need a permission first. Auburn's news, parking and trash pages
  have no feed.
- Lewiston Public Library comes from the event list of its site's JSON API, in
  the order of the last change, so one page holds all that is to come. The City
  of Auburn's calendar is the JSON its public calendar page loads.
- Each coming day of an event is a row, up to 400 days ahead and 60 days for
  one event. `sources/series.py` reads daily, weekly, monthly and yearly rules.
  A rule it does not read gives the first day alone. An event held every day
  meets the cap of 60, so a day after that may say that nothing is listed. A
  library event has one page for all its days, so each row's link ends in "#"
  and the day. Each statement gives the first day it may of one title and
  source, so a list shows an event once.
- One date no calendar holds drops its row and not the source. Titles and
  places are cut at 200 characters, and a character PostgreSQL does not store is
  cut out.
- A calendar title that says "closed", "cancelled" or the like is a notice, so
  no list of events holds it. The paragraph of a library or an
  Auburn event that has a mail address, a phone number or an extension is left
  out whole, since a name stands beside it. So is one with a mail or phone link,
  whose words may be the name alone.
- The City of Lewiston's Alert Center is read every 30 minutes. An alert goes at
  most 3 hours after the feed last held it, so a parking ban that is over does
  not stay. The feed was empty on January 1, 2027, also while the site showed an
  alert of April 2026. That it carries parking bans is not proven.
- News keeps the headline, an excerpt of at most 200 characters and the link.
  No author, picture, full text or model summary is stored. Obituaries, death
  notices, letters and police logs are skipped. Mail addresses, phone numbers
  and bare links are cut from every text.
- `sources/fetch.py` reads each host's `robots.txt` on every run and asks
  nothing it closes to `xoxd-search-local`. A robots file that cannot be read
  closes the host for that run. It keeps the file's crawl delay, at most 30
  seconds. It follows redirects on the same host only.
- The members host is read through `toolbus.feed_body` alone, so the rule of
  "Tools and notices" holds here too: the two exact feed paths, no redirect
  and no other request. That host's `robots.txt` is not read.
- A feed with rows and no usable one is a failure. Its last good rows stay and
  the status names it. News dated more than an hour ahead is not usable.
- `embed` in the registry says whose text may go to the embedder. The City of
  Lewiston closes its feed path to named AI crawlers, so its text stays out.
  The Sun Journal's and the Maine Morning Star's stay out too. The registry says
  why. A row whose vector fails is followed by one call for a known text. When
  that one answers, the row is skipped and the next row is asked for. A refusal
  or a fault of the network ends the step. Both calls count toward the 60 of a
  run. The step ends after 5 skipped rows, after 180 seconds or when the run is 400 seconds
  old, so a half outage leaves the job inside its 480 seconds. The rows come in
  no fixed order, so the same bad ones do not stand before all others. The days
  of one event share one call and one vector.
- `python -m xoxd_search.ingest` runs the due readers once. A failed source
  keeps its last good rows until they expire. So does one that answers with no
  item at all. The status names it under `empty`, and it is no failure. Only a
  source with `min_items` fails, at the second empty answer in a row. Exit 0: a due source answered or
  none was due. Exit 1: every due source failed. Exit 2: no database.
  `--status` prints the run state, `--dry-run` needs no database, `--force`
  ignores the intervals and `--source NAME` picks one.
- `GET /local/status.json` gives each source's last success, item count,
  failures and `stale`. `ok` is false when a source that is on is stale.
  `failing` names each source whose last read failed and `empty` each one whose
  last answer held no current item. It answers 503 when the state cannot be read.
- Rights: the web role needs SELECT on the two tables. The ingest role needs
  SELECT, INSERT, UPDATE and DELETE on both. The migration role owns them.
- Three legs, joined by reciprocal rank: full text, trigrams over the title
  for a misspelling and bge-m3 neighbours. The neighbours are asked only when
  words gave no sure match and the query names this area, asks for events or
  news or asks to borrow, in what is left of the deadline. Any other search
  never asks the embedder. They share the caller row's one slot with searches,
  so a busy embedder costs that leg alone. A neighbour alone never reaches `local.STRONG`.
- `strong` follows the rules of `local.py` and `match.py`, by the same
  functions as the copy in memory. Job words, a trigram and a neighbour find
  an item and never make it strong. A headline is strong only when the query
  says "news" or names this area. Titles of the library and of Auburn are
  everyday words, such as "Teen Video Games" and "Library CLOSED for Memorial
  Day". They are strong only when the query says the whole title, names this
  area, asks for events or has a word for a public meeting, the library or the
  city's offices. "video games" with "teen", "near me" or "events" is not enough,
  and neither is "working group" alone or a "group" of another sort.
- A search may name a sort of event: "storytime", "story time", "book club".
  The sorts are read from the titles in the index. The query ends in the word
  that the name in a title ends in, and all its other words are in that name.
  Without "library" in the query, that word must be one for a gathering, such
  as "club" or "night", or a whole sort in one word, such as "playdate". So
  "bugs near me" does not show "CLAY LOVE BUGS". Such events are strong and show
  the soonest first (`local_index._names_kind`). "storytime january 12" shows
  the one of that day. "kids events lewiston" goes by the source's own tags.
  "library hours" shows a closing of the next 7 days, or of the day it names,
  and else the strip: no source lists the hours.
- A query that names one of the two cities is not answered by the other. An
  item belongs to the cities in its title, its place and its source
  (`local_index._CITY_OF`), and one of the other city alone is never strong. A
  list starts with the city that was named. A body of both, "LA" or "LACFB" in
  the title, belongs to both.
- Closings answer by date, the soonest first.
- The deadline holds when the database says nothing: a watchdog shuts the
  connection's socket. That, any other database error and a pool that gives no
  connection count as failures in a statement that had 0.05 seconds or more.
  One alone changes nothing, and lookups that were under way together count as
  one. Two in a row rest the index for 2 seconds and each further one for
  twice as long, up to 30. An answer starts the count again. A missing table
  rests it for 30 seconds at once.
- `local.lookup` asks memory first, gives each provider but the last at
  most 0.6 of the time left and keeps back a fifth of the deadline. So the tools in memory
  reach the page in time while the database is stopped.
- Every statement leaves out expired rows and events that have ended.
- "LA events" and "news" have no word to match. They list the next events or
  the newest news, with every source in turn. "this
  weekend" is Friday from 5 PM to Sunday, "tonight" starts at 5 PM. A query
  that names days gets those days and after them the next
  events, none of which is strong. With none on those days the next ones are
  still those after them, not those after today. A day with no year that was
  over 60 days ago or less names none, so the list starts today. `local_index.days_asked` gives a caller the
  days. "live music" and "concerts" list the events with a word for music in
  the title. Slips in "events", "weekend", "tonight", "tomorrow", "concert",
  "lewiston" and "auburn" are put right. "lewistown" is a town of its own and
  stays. "weeknd" is the singer, unless "this" or "next" stands before it or the
  query asks for events. "gig" alone is not strong, and "tool concert" is the
  band. Government meetings come after public
  events, in a list and in a word search, unless the query says "meeting",
  "council" or the like. "the weekend" alone
  lists events and is not strong.
- News goes by place first: headlines with the city that was asked for, then
  either city, then a town of `local_index.NEARBY`, then those that name one
  of them in the excerpt, then the rest. `NEARBY` is a short list reviewed by
  hand. Poland, Durham, Leeds and Wales are not in it, since each is as often
  another place.
- `sources/jobs.py` holds, by kind of tool, the jobs it does and its other
  names, so "make holes in a wall" finds the drill and "power saw" the circular
  saw. A phrase of it has two parts or more, so "zipper broke on my coat" finds
  the sewing machine and "zipper" alone nothing. Only gentle kinds have phrases:
  the sewing machine, karaoke, the slow cooker, the level, the square and the
  dry bag. Phrases are not in the stored words. A new drill on the list needs no
  edit. `sources/trouble.py` closes every tool block, a tool by its own name
  included, for a person who is hurt, stuck, lost or without a home. "help"
  alone closes nothing. `tests/relevance/shut.jsonl` holds rows that stay empty
  and `answered.jsonl` rows that keep their tools. `local.club_items` keeps the
  rule too, so the widget, `/gftb-search`, the `gftb` engine and its bang give
  such a person no tool and say nothing about why. The table of
  `jobs.py` is this repository's, matched and embedded and never shown. A change
  to its jobs or other names changes the stored words, so the next ingest run
  drops those vectors and makes new ones.
- `sources/named.py` finds a tool by its whole name, or another name of it in
  `jobs.py`, in a longer search: "need a cordless drill tomorrow". Every word
  beside the name must be one of asking, of time or of this place or follow
  "for" and be listed for that kind. One unknown word closes it, so "sewing
  machine repair" and "level 2 charger" show nothing. A word such as "drill" or
  "level" must follow "borrow" or the like. "karaoke" counts alone. A time
  counts only when the search says "borrow", "need" or the like, since "crock pot
  8 hours" is a recipe. `Kind.never` closes more: a tent or a pack beside "night"
  or "home" may be for a person with no home. `tests/relevance/named.jsonl` holds
  its rows, marked as those of the author of the rule or of its reader. None of its words are in the stored copy.
- `//tests:local_pg_test` runs the SQL on a real PostgreSQL when
  `XOXD_TEST_PG_URL` is set, and is skipped in GF's rows. Run it by hand after
  any change to the SQL. `//tests:local_index_test`, `//tests:ingest_test` and
  `//tests:local_sources_test` need no database.

### Site search widget

Jess asked for tool search on the club's site, "perhraps even a dedicated
local widget" (TIN-8889, `45f91eba`). The code is `xoxd_search/widget.py`,
with the script and stylesheet in `xoxd_search/widget/`. A club page needs
these two lines, the stylesheet in its head and the form where the box goes:

```html
<link rel="stylesheet" href="https://search.xoxd.ai/widget/gftb.css">
<form class="xoxd-gftb" action="https://search.xoxd.ai/search" method="post" role="search" aria-label="Search the Great Falls Tool Bus site"><label for="xoxd-gftb-q">Search tools and pages</label><input id="xoxd-gftb-q" name="q" type="search" required maxlength="200" autocomplete="off"><input type="hidden" name="engines" value="gftb"><button type="submit">Search</button><script src="https://search.xoxd.ai/widget/gftb.js" defer></script></form>
```

- With scripts off the form posts `q` and `engines=gftb` to `/search`, the
  stable gftb request, and the visitor lands on the search page.
- With scripts on, `GET /widget/gftb.js` asks `GET /widget/gftb/search?q=`
  on the origin of the form's `action` and lists the pages under the form.
  The list is a polite live region with a status line, each result a link.
  Escape clears it. When the request fails the form posts as above.
- The JSON holds the club's pages, tools and notices, at most 10, each URL
  passed by the host rules again. `kind` says which one a result is: `page`,
  `tool`, `notice` or `event`. It sets no cookie and `Cache-Control: no-store`.
  The route logs nothing and stores no cache row. The script sends no
  cookie and no referrer, keeps nothing in storage and asks no other host.
  The stylesheet loads no file and styles only its own classes.
- One address may send 40 requests in 10 seconds and 600 in 10 minutes. Over
  either it gets 429 with `{"error": "too many requests"}`, `Retry-After: 60`
  and the CORS headers of a 200. A box that asks once per typing pause of 250
  milliseconds stays under the first. A refused request counts too, so a flood
  stays refused while it lasts. A preflight does not count. The numbers are
  `WIDGET_*` in `searx/botdetection/ip_limit.py`, in counters apart from those
  of `/search`, whose limits do not change.
- The address is the one the limiter reads for `/search`: `remote_addr` after
  `ProxyFix`, which takes X-Forwarded-For from `botdetection.trusted_proxies`
  only, then its network, /32 for IPv4 and /48 for IPv6. The pass list is not
  counted. Valkey holds a keyed hash of the network, for 10 minutes after the
  last request. The route asks `limiter.widget_allowed` itself, so the limit
  holds with `server.limiter` off. Without Valkey every request passes.
- CORS: the reply echoes `Access-Control-Allow-Origin` only when the
  request's `Origin` equals `XOXD_GFTB_WIDGET_ORIGIN` byte for byte, with
  `Vary: Origin`. No reply allows credentials. A preflight passes only a GET
  from that origin. The script and stylesheet carry
  `Cross-Origin-Resource-Policy: cross-origin` and cache for an hour.
- `//tests:widget_test` holds the endpoint, the CORS rule, the limit, the plain
  form and these two lines.

### Site search element

`<xoxd-gftb-search>` is the dedicated widget: one script,
`xoxd_search/widget/gftb-search.js`, that draws its own box and list in a
shadow root. It reads the same `/widget/gftb/search` JSON. The
two files above stay byte for byte for the pages that embed them. A page
needs these two lines where the box goes:

```html
<xoxd-gftb-search limit="5"><form action="https://search.xoxd.ai/search" method="post" role="search" aria-label="Search the Tool Bus site"><label for="xoxd-gftb-q">Search the Tool Bus site</label><input id="xoxd-gftb-q" name="q" type="search" required maxlength="200" autocomplete="off"><input type="hidden" name="engines" value="gftb"><button type="submit">Search</button></form></xoxd-gftb-search>
<script src="https://search.xoxd.ai/widget/gftb-search.js" defer></script>
```

- The visible label "Search the Tool Bus site" is final, and the element
  searches while the visitor types (Jess, TIN-8889, comment `b88082de`). The
  demo page's path and the other words stay as built until she writes others
  ("Both, I give wording later", comment `835a507b`). Each has one home:
  `DEMO_PATH`, `ELEMENT_LABEL` and `DEMO_WORDS` in `widget.py`, and `WORDS` in
  `gftb-search.js` for the element's own words. A new label or path also
  goes into this section, and the test fails until it does.
- With scripts off, or without custom elements, the form posts `q` and
  `engines=gftb` to `/search`.
- With scripts on it searches 250 milliseconds after the last keystroke, or
  at once on Enter, from 2 characters, cut to 200. A newer search aborts the
  older request and drops its reply. After 2.5 seconds the status says it is
  still searching. After 10 seconds it aborts and says so. An error status, a
  failed request or a reply that is not JSON says search is not available
  and offers a button that posts the plain form. A 429 is such a status. The
  next keystroke searches again.
- `limit` shows 1 to 10 results, 5 by default. The reply holds 10 at most.
- Every state has words in a polite live region: too short, searching, still
  searching, index loading, no match, the count, not available, stopped.
  Escape clears. The arrow keys move from the box into the links and back.
  While a link has focus no search runs, so the list and the status stay as
  they are and focus is never on a removed link. A text typed just before is
  searched for 250 milliseconds after focus leaves the list.
- The cut at 200 drops half an emoji rather than fail. An element moved in
  the page during a search stops its request and searches again.
- Its styles are a constructed stylesheet in the shadow root, or a `<style>`
  there where a browser has none. No page rule reaches it and none of its
  rules reach the page. A page may set `--xoxd-gftb-fg`, `-bg`, `-muted`,
  `-accent`, `-error` and `-border` on the element. The defaults meet WCAG
  AA contrast on white.
- It asks only the origin of the form's `action`, with no cookie, no
  referrer and `no-store`. It keeps nothing in storage and loads no file.
  The CORS rule above still decides which pages may read the JSON.
- `/widget/gftb/demo` runs the element against this host and shows the two
  lines. It loads its own script and `/widget/gftb-demo.css` only, under a
  Content-Security-Policy with `default-src 'none'` and no inline code, and
  may be cached for five minutes.
- `//tests:widget_element_test` holds the files, the routes, the headers, the
  lines and the contrast. The states run on a fake fetch and a fake clock in
  `tests/widget_element.test.cjs`: `node --test tests/`. No GF row runs it:
  `MODULE.bazel` has no node toolchain.

### Instant answers and the cache

Jess ruled on December 10 2026 (TIN-9053) that search turns on "All upstream
defaults" for plugins. Each answer source works as follows at the pin:

| Query form | Source | Note |
|---|---|---|
| `2+2*3` | `calculator` | Client side since upstream `fb089ae297`. The HTML page answers in the browser. JSON never carries it |
| `10 km to mi`, `3 km in m` | `unit_converter` | The target must be a unit symbol: `mi`, not `miles` |
| `user-agent`, `ip` | `self_info` | The query must start with the keyword. `what is my user agent` gets no answer |
| `md5 hello` | `hash_plugin` | |

`pg_cache` stores its row from `SearchWithPlugins.after_close`, after the
container closes. Before, its `post_search` read the ordered results, which
closed the container. The plugin set is a Python set, so its order differs by
process. Every plugin that ran after `pg_cache` lost its answer on a fresh
search.

A row keeps its engines' plain text answers and infoboxes after its results.
Each one is a dict with the key `xoxd_extra` and no top-level `url`, so
`restore_results` and older images skip it. `result_count` counts results
only. Only an exact hit shows them again. A semantic hit is a different
query, so its sums and conversions would be wrong. Plugin and answerer
answers are never stored. Plugins answer again on every hit, and `self_info`
answers with the visitor's address. A query whose first word names an
answerer (`random`, `avg` and the rest) reads no row.

### Near you in Lewiston-Auburn

Jess, January 1 2027, on a search with no local match: "Small local strip".
TIN-8889. One setting, `XOXD_LOCAL`, turns all of it off. A deploy whose
settings list their own plugins must name `searx.plugins.xoxd_local.SXNGPlugin`.
Without it only the local suggestions are on. A visitor can turn the plugin
off in the preferences, and then no query is read as local either.

- **Items.** They come from `xoxd_search.local.lookup(query, lang, limit,
  deadline_s)`. Without that module, when it raises and when it is late, the
  page has no block and no strip. `xoxd_search/local_block.py` holds the time
  limit, the words and the choice of block or strip.
- **Block or strip.** A strong match shows up to 4 items above the web
  results. A search for events or news as such takes any item of that kind. A
  query that names another place is not looked up at all. It, a bang and the tabs other than general and
  news get the strip: up to 2 events and the link to borrow tools. An onion
  search gets nothing, and so do page 2 and the JSON. An event that is over or
  has no date is shown nowhere. One that names no hour, a start at midnight,
  shows its day. Block and strip have one order: the soonest first, and
  government meetings after all others. Both stand in a row of their own before
  the sidebar, so a phone shows them before the Wikipedia box. There the block
  shows its first 2 items and the strip one event. A long title in the strip is
  shortened at a word and wraps.
- **Days.** A search for events that names days shows the events of those days
  and fills the block with the next ones, under the line "The next events:". With
  none on those days it says "Nothing is listed for those days. The next
  events:", or "for that day". It says so only when the query asks for events of
  any sort in both cities. For "concerts tomorrow" or "events in auburn
  tomorrow" the line is "The next events:". A month shows at most two of each
  source, so the calendar with the most days does not fill it.
- **Year.** A date that is not in this year or is more than 300 days away shows
  its year (`zone.names_year`).
- **One city.** "auburn events" shows Auburn's events alone when there are any.
  `xoxd_search/day_words.py` puts the words for a day, a week or a weekend in
  the other five languages into English, so "eventos hoy" asks for "events
  today". A weekday, a date such as "january 4" and a month are read in English
  only, and only beside a word for events. "friday" alone is a film, and "black
  friday" and "first friday" are names. "next" before a weekday is the week
  after this one. "this friday" is the next one to come and "friday night"
  starts at 5 PM.
- **The past.** "march 2020 events" and "concerts september 2019" ask for
  history: when the year makes every date of a search for events past, it goes
  out as typed and its page shows the strip. So do a date after "events of" and
  the dates of `day_words._REMEMBERED`, such as "september 11 events", when no
  year is named and the query does not name this area.
- **For programs.** `GET /local/search.json?q=&kind=&limit=` gives the items of a
  search as JSON (`xoxd_search/local_api.py`): up to 20, the event list of the
  block first for a search for events, else strong matches first. Each says
  whether its match is strong and whether it is on the days asked for. News has
  no excerpt there. It adds no tool by meaning. It has 4 lookups at a time of
  its own and shares the limit per address of the site search widget. A lookup
  that is off or late answers 503. So does one with no item to show when a
  provider failed, could not finish or had no time (`LocalAnswer.missed`). With
  items it answers 200 and `"partial": true`. An empty 200 means that every
  provider answered. A late embedder does not count, and neither does a site
  with no database set. `partial` is a key of the answer. `agent_contract.json`
  holds arguments only, so it stays as it was. `//tests:local_api_test` holds it.
- **Jobs and other names.** "cut plywood" and "power saw" show the saws under
  "Tools that may help". The query must be another name of the kind of tool, or
  start with a verb of one of its jobs in `xoxd_search/sources/jobs.py` and name
  a thing of the same job. Every other word must belong to it too, so "cutting
  board", "plywood", "slow cooker recipe", "best cordless drill" and "cut hair"
  show none. "tighten a bolt" and "clean up sawdust" show none until the Tool
  Bus lists a wrench and a vacuum.
- **Tools by meaning.** Off until `XOXD_LOCAL_TOOL_NEAR` is set. When no word
  rule opens the block, the page compares the search with the example searches
  in `xoxd_search/tool_examples.json`. The score of a kind is
  the mean of its two nearest examples, and the counter-examples are a kind like
  the others. "Tools that may help" opens for the best kind when its score is at
  the floor or above and leads every other kind by the gap.
  It starts no embed call: it takes the vector that the result cache already has
  for the search, or the one in the cached row on an exact hit. A late vector, a
  late database and a tool list that was not read yet leave the strip.
  A kind that nobody lists, such as the wrench or the table saw, counts as a
  counter-example. The rule before this one compared a search with the tools'
  own texts. Measured on January 1, 2027, no floor and margin of it found a need
  without a false block. 0.52 and 0.10 found 11 of 20 needs with 8 false of 38.
- **Languages that may open.** Only those of `XOXD_LOCAL_TOOL_LANGS`, English by
  default. `tool_examples.may_open` reads the search language and the words of
  the search, and examples of tools in other languages do not vote.
  Counter-examples in all six languages can keep the block shut.
- **The example searches.** They are this repository's own and hold no
  visitor's search. The five languages that are not English need a native
  reader. Their vectors ship as `xoxd_search/tool_examples.vec`, one byte a
  value, and not in `local_docs`: the texts, the vectors and the measured
  numbers then change in one commit, and no run of the reader can leave half of
  them in place. The file starts with a sha256 of the rest of it and names its
  embedding space and the sha256 of its texts. The process does not start on a
  changed byte, on another space or on changed texts. It is
  1.2 MB. A process reads it in about 50 ms, holds 5 MB more and compares a
  search in about 5 ms.
- **Turn tools by meaning on.** Set `XOXD_LOCAL_TOOL_NEAR=true`,
  `XOXD_LOCAL_TOOL_FLOOR=0.70` and `XOXD_LOCAL_TOOL_GAP=0.05`, and leave
  `XOXD_LOCAL_TOOL_LANGS` at `en`. The embedder and its space
  `bge-m3-q8_0` must be set too. A search such as "serve hot soup at a
  church supper" then shows "Tools that may help" above the web results, with up to
  four tools to borrow. Any other search keeps the page it has today. A late
  vector or a slow database also leaves the page as it is. Remove the first
  setting to turn it off.
- **What no example may ask for.** Demolition in a house that may hold lead or
  asbestos, a wall that may bear weight or hold wires, pallets for a fire, work
  at height, a job for a bit or a blade that nobody lists, and a night outside,
  which a person without a home may search for. English examples of these are
  counter-examples now or are gone. Search for more of them before a new example goes in.
- **The deny list.**
  `xoxd_search/sources/unsafe.py` is asked first. It keeps out gas, asbestos,
  lead, old finishes, paint, live wires, food preserving, weapons and tree
  felling in the site's six languages, and cutting tile or glass and a bare
  "cut metal" in English, which needs a blade or a bit that nobody
  lists. A search in any other language is not caught. The words that are not
  English need native review.
- **Links.** `xoxd_search/links.py` holds the LA Metro Chamber's name and home
  page for a search such as "chamber of commerce", until the Chamber gives a
  feed.
- **Places to run.** Result pages have 4 lookups at a time in each process, and
  the typeahead and `/local/search.json` have 4 each of their own, so neither
  takes those of a page.
- **Named engines.** A search with an `engines` field, such as the Tool Bus
  site search, goes out as typed. Every search link of its page carries the
  field again (`xoxd_search/named_engines.py`), and a category only when the
  form named one: SearXNG adds the engines of a named category to the named
  engines. A category tab has a form of its own and leaves the named engines.
  A first page with no result says so in our own words and links the same
  search on the whole web.
- **The cache.** SearXNG keeps its plugins in a set, so their order differs by
  process. `searx/plugins/xoxd_local.py` therefore works from `after_close`, on
  a hit and on a miss. It never touches the result container, so no local item
  and no local order is ever stored.
- **Place sense.** `xoxd_search/place.py` reads the query before the search
  starts. "LA events" asks the engines for "events Lewiston Auburn Maine", and
  a query made only of the words in `local_intents.json` gets "Lewiston Maine"
  added. The cache key holds the text the engines got. The box keeps the typed
  text, and the page links "Search Los Angeles instead" or "Search everywhere
  instead" (`place=any`). A query with a quote or a search operator goes out as
  typed. Lower case "la" is an article in four languages, so it counts only
  beside an English word of the list: "la events" is local and "la pizza" is
  not. "LA" beside a Los Angeles place or "Unified" is Los Angeles.
  "lisbon maine" and "lisbon falls" are near, "lisbon" alone is the capital and
  "lewistown" is another town.
  "L/A" and the word "Maine" are always this place. After a lower case "la"
  only a listed word, such as a month or "hours", keeps the query local.
- **Order.** When the query names no other place, results about Lewiston in
  Idaho or New York go below the last Maine result. "Lewiston Tribune" and
  "Lewiston-Porter" name the other two. The webapp orders a copy
  after the cache has stored its row.
- **Suggestions.** `local_seed.json` and local titles come first
  (`xoxd_search/local_suggest.py`). Neither holds a visitor's query.
- **Words.** Every line that is not English in `local_intents.json`,
  `local_seed.json`, `day_words.py`, `local_block.STRINGS` and the query set is a model draft
  marked `needs native review`. Somali `war` is left out of the list, because a
  search for the English word would then be read as local news.
- **Measure.** `python tests/relevance/score.py` scores the installed source
  against `tests/relevance/queries.jsonl`: a right item in the top 3, nDCG at
  10 and the share of other queries that get a local block. Run it before and
  after a change to a source or its ranking. `--queries
  tests/relevance/tools.jsonl` scores everyday words for the tools. Tune on its
  open rows, and score the held ones with `--held` once, at the end. Rows
  marked `written by another person` come from a reader who had not seen the
  table.
- **Measure the two numbers.** `tests/relevance/near_grid.py texts` prints each
  text to embed: the examples and the test queries that reach the vector. `grid`
  takes the file with a bge-m3 vector on each row and counts needs found, wrong
  tools and false blocks for each floor and gap on the open rows. It also scores
  each kind at the point chosen without that kind, a fairer guess than the best
  cell. `blind` scores rows that nobody has tuned on. Run it once for a set.
  `pack` writes `xoxd_search/tool_examples.vec`. `blind.jsonl` is spent: on
  January 1, 2027 it gave 36 of 77 needs found, no wrong tool and no false block
  of 158 at 0.70 and 0.05. With the unsafe examples taken out it gives 33.
  `relevance_test` holds that as a floor, with the
  vectors of its rows in `blind.vec`, which `keep` writes.

### Site search page

`/gftb-search` is a public page on search.xoxd.ai for the club site search
(TIN-8889). The code is `xoxd_search/tool_page.py`, with the page and its
stylesheet in `xoxd_search/tool_page/`.

- The path and the visible label "Search the Tool Bus site" are final (Jess,
  TIN-8889, comment `b88082de`). The other words stay as built until she
  writes others ("Both, I give wording later", comment `835a507b`). Each has
  one home in `tool_page.py`: `PATH`, `LABEL` and `WORDS`. A new path also
  goes into this section, and the test fails until it does.
- Search engines may list it (Jess, same comment, "Let engines list it").
  `add_default_headers` in `searx/webapp.py` leaves the default
  `X-Robots-Tag: noindex, nofollow` off this path alone, and the page has no
  robots meta. Every other route keeps the header, and so does an error reply
  on this path. The page names `https://search.xoxd.ai/gftb-search` as its
  canonical address, so a query string makes no second page. `/robots.txt`
  disallows `/stats`, `/image_proxy`, `/preferences` and addresses with a `q=`
  query, so engines may read the page. The repository serves no sitemap of its
  own.
- It says what it searches: the club's tools and notices, read every few
  minutes, and its public pages, read about once a day. It says each tool
  opens on the members site and links the Tools page there (Jess, TIN-8889
  `7e1a79cd`, "Members pages"). It makes no claim about what the service
  keeps.
- It holds the `<xoxd-gftb-search>` element around a plain form. With
  scripts off, or before `/widget/gftb-search.js` is served, the form posts
  `q` and `engines=gftb` to `/search`.
- It loads `/gftb-search.css` and `/widget/gftb-search.js` only, under a
  Content-Security-Policy with `default-src 'none'`, `'self'` for scripts,
  styles, connections, images and forms, and no inline code. The page caches
  for five minutes and the stylesheet for an hour. Neither sets a cookie.
- The mode follows the device. Both modes meet WCAG AA contrast, and the
  stylesheet sets the element's colours to match.
- `//tests:tool_page_test` holds the routes, the headers, the form, the words,
  the contrast and which routes engines may list.

## Cache log lines

SearXNG sets the root logger to WARNING when `debug` is off
(`searx/__init__.py`, `LOG_LEVEL_PROD`). An INFO line from a logger left at
its default so never reached the pod log: not the counters line and not the
startup line (TIN-8889, December 14 2026). The loggers `xoxd_search.counters`
and `xoxd_search.startup` are set to INFO, as `xoxd_search.timing` is. The
root handler has no level, so their INFO lines reach the log. Every other
`xoxd_search` INFO line, such as `embedding failed`, is still dropped.

- Each process logs one startup line when it first reads its config:
  `embed model <id> stores and reads vectors of space <tag>:` with
  `embed_request_budget`, `embed_timeout`, `embed_max_inflight`,
  `semantic_threshold`, `embed_vector_ttl` and `counter_interval`. Without
  `XOXD_EMBED_URL` it reads `embed off: ...`. Two Granian workers log it twice
  per pod.
- The first counted event of a window sets a daemon timer for the window's
  end. The timer logs `cache counters over <n>s:` with each counter, then
  `embed_calls`, `embed_ms_p50`, `embed_ms_max` and `hit_rate`. A window with
  no event logs nothing. A process logs at most one line per interval.
- The embed times cover each search embed that asked the gateway or waited
  on a call that did, late ones and failed ones included. `skip_inflight`,
  `skip_refused` (a 429 or its window) and the failure pause are not timed.
  Typeahead embeds are not timed.
- `semantic_miss` counts the misses whose semantic lookup ran and found no
  row under `semantic_threshold`. Every other miss carries one `skip_` reason
  or had no embedder.
- No line carries a query, a vector or an address. `//tests:counters_test`
  holds the shape and the rate.

## Semantic hits and the request budget

Read from `xoxd_search/cache.py` (`lookup`, `_embed_within_budget`, `store`)
and `xoxd_search/embed.py` at d3514429.

- A search first reads its exact key. Only on an exact miss does it ask for
  its own vector: from Valkey when the same whitespace-normalised text was
  embedded in the last `XOXD_EMBED_VECTOR_TTL`, else from the gateway on a
  background thread. The search waits `XOXD_EMBED_REQUEST_BUDGET` for it.
- The semantic lookup needs the new query's own vector inside the budget. A
  vector past it counts `skip_late`, and the search runs its engines. No
  lookup runs when the vector lands later. There is no late lookup.
- A late vector is still kept. The call goes on under `XOXD_EMBED_TIMEOUT`
  (0.8 seconds) from its own start. `store` writes the row, and the vector
  joins the row when the call ends (`_attach_vector`). It goes to Valkey too.
  The next near variant can so find that row, but only if its own vector
  comes back inside the budget.
- With a 250 millisecond budget a semantic hit so needs all of these. An
  earlier near variant is stored with its vector, in the same space,
  categories, language, page, safesearch, time range and engines, and has
  not expired. An in-flight slot is free: one per process, shared with the
  typeahead's bge-m3 neighbours while `XOXD_SUGGEST_EMBED_URL` is unset. No
  `Retry-After` window is open. The new vector is back inside 250
  milliseconds. The cosine distance is under 0.08.
- An embedder whose lone query p50 is 188 milliseconds in the pod, before
  the switch hop, leaves about 60 milliseconds for the hop, the queue on the
  one slot and any TLS handshake. Each of the four embed threads keeps its
  own keep-alive connection, so a call on a cold thread pays a handshake. I
  suspect half of the embeds or more come back late. Not measured: the
  counters line now gives `skip_late` and the embed p50 and max per window.
- A Valkey vector helps only the same text. The exact key lowercases the
  text and the Valkey key does not, so it mostly serves the same text under
  other filters, or after its row expired.

Options to raise the semantic hit rate. None is in this change:

| Option | What it takes | Cost |
|---|---|---|
| Raise `XOXD_EMBED_REQUEST_BUDGET`, for example to 0.4, or 0 for the whole 0.8 second timeout | An env change in blahaj | Every search that misses its exact key waits up to the budget before its engines start. Most searches are such misses |
| Late lookup: run the semantic lookup when a late vector lands while the engines still run, and answer from the row | Code in `pg_cache` and the search flow | The engines are already asked, so it saves page time only, never engine calls. It touches the search thread. Medium risk |
| Typeahead prefetch: keep the typeahead's bge-m3 vector of the typed text in the Valkey vector cache | Code in `suggest.py`. Valkey on and `XOXD_EMBED_VECTOR_TTL` above 0 | Helps only when the submitted text equals the last embedded prefix. More calls against the 120 a minute and the one slot. Vectors of typed prefixes kept 15 minutes |
| One embed thread per process (`EMBED_WORKERS` 1, as `embed_max_inflight` is 1) | Code in `cache.py` | Keeps one warm TLS connection. A caller sharing an in-flight call then waits on the pool queue |
| More embed slots: a higher caller row cap or one Granian worker | A gateway or blahaj change | Jess ruled "Keep caps, fix the client" (TIN-9053). One worker halves the request threads |
| Raise `SEARXNG_PG_SEMANTIC_THRESHOLD` | An env change | Looser variants answer with another query's results. `semantic_miss` shows whether the threshold is the limit at all |

## Embed id flip

TIN-9155, Jess: "build migration". The plan moves the search embeds from
`bge-m3-q8_0` to `bge-m3-q8_0-search`: the same weights and quantization
served from a second Deployment, so the vectors are one space. The scale
plan reads both fuzzy catalog entries as naming one file,
`bge-m3-q8_0.gguf` at sha256 `aa473d51`. This repository does not check it.

- `Config.embed_space` is the pair of `XOXD_EMBED_MODEL` in
  `XOXD_EMBED_SPACES`, else the id itself. The stored row, a late vector,
  the semantic lookup, the typeahead's bge-m3 neighbours and the Valkey
  vector key all use it. Only the embed call's `model` field uses the id.
- It fails closed. An id with no pair reads no vector stored under another
  id, and a pair that names another id does not count. A config whose pair
  leads to a tag that is itself paired elsewhere is refused at start, as is
  a typeahead model equal to the main id or its tag.
- No schema change and no data rewrite. Live rows carry `bge-m3-q8_0`, which
  stays the tag, so the cache and the Valkey vectors stay warm. An image from
  before this change runs against the same rows.
- Exact hits never read the tag, so they survive any flip.

The flip, in the blahaj `tofu/stacks/searxng` env:

1. Roll this image with `XOXD_EMBED_SPACES=bge-m3-q8_0-search=bge-m3-q8_0`
   and `XOXD_EMBED_MODEL` still `bge-m3-q8_0`. Nothing changes.
2. With the search entry admitted and the `searxng-cache` caller row moved to
   it, set `XOXD_EMBED_MODEL=bge-m3-q8_0-search`. The pod logs `embed model
   bge-m3-q8_0-search stores and reads vectors of space bge-m3-q8_0`.
3. A rollback sets `XOXD_EMBED_MODEL` back. Rows stored after the flip carry
   `bge-m3-q8_0` too, so that is warm as well.

Setting `XOXD_EMBED_MODEL` without the pair is safe: semantic lookups start
cold under the new tag and exact hits still answer. `//tests:cache_test`,
`//tests:settings_test` and `//tests:smoke_test` hold this. The smoke test
reads the env through `runtime.config()` and `runtime.result_cache()` on
fakes. It does not boot `searx.webapp`.

## Cache schema rollout and rollback

0004 adds `time_range` and `engines`, both text with an empty default. The
exact key hashes the time range and the sorted engine list, and the semantic
lookup matches both columns. A search with a time range or its own engines is
never answered by a row stored without them. The key of every live row changes
with this image, so the cache starts cold and refills within the hour. An image
from before 0004 writes empty values and runs against the table unchanged.

0003 adds two nullable columns and one index. An image from before 0003 runs
against the table unchanged, so a rollback needs no schema step.

0002 drops the MiniLM `vector(384)` column and adds `halfvec(1024)`. The two
images cannot share the table:

- During a rollout, a pod of the old image writes or queries `vector(384)`
  against the new column. Its semantic reads and its stores fail, and it falls
  back to engine searches. Exact hits still work. Roll with `maxSurge` and keep
  the overlap short.
- A rollback to the old image does not undo 0002. Applied migrations are never
  edited, and the old image has no runner. Before a rollback, either restore
  the cache database from its last CNPG backup taken before 0002, or apply a
  reviewed new migration that drops the `halfvec(1024)` column and its HNSW index and
  adds `query_embedding vector(384)` back. The cache rows expire within 24
  hours, so dropping the table and letting the old image rebuild it is also
  safe.

## Unproven here

- A cached row that fails to replay sends the search to its engines. Its
  results are stored once per `REPLAY_COOLDOWN` (300 seconds) per key and
  process, not on every hit (`ResultCache.replay_failed`). Results of which no
  row has a URL are never stored. The plugin test runs over stub `searx`
  modules, not the real result container.
- Refresh-ahead has not run in a live app. `pg_cache._refresh_ahead` starts a
  plain `Search` on a background thread under a copy of the request context.
  The tests cover the cache side on `FakeDB` only. Each process refreshes a
  key once at a time, so two workers or two pods can each refresh the same
  row. A refresh in which an engine did not answer and that has fewer results
  than the row leaves the row. A refresh that returns nothing, fails or is
  kept out so pauses that key's refreshes for 300 seconds in that process. A
  search in which an engine did not answer is stored for 300 seconds at most.
- The SQL in `xoxd_search/migrations/` has not run against PostgreSQL with
  pgvector: `halfvec`, `halfvec_cosine_ops`, HNSW, the `ESCAPE` clause and
  `SET hnsw.iterative_scan`. That includes 0003 and 0004. Every cache and suggest test runs on `FakeDB`.
  The proof is a pgvector-backed test on the GF cell.
- No test boots `searx.webapp`. `//tests:version_test` proves `searx.version`
  imports without git; the full app import needs the image's venv. The
  Valkey outage fixes were run on the pinned image's own code under
  bubblewrap, with the changed files laid over it (TIN-9053, xoxd-search
  PR body). `//tests:valkey_test` pins them with stand-ins.
- "Save these settings as a link" on the preferences page has not been seen
  in a browser. Its two new strings go through gettext and have no
  translation yet, so every locale shows them in English.
- `//image:image` is built only on the GF cell, which pulls the base by digest.


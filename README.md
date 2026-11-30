# xoxd-search

SearXNG for search.xoxd.ai, which supersedes search.hewow.gay (TIN-8889).

- SearXNG upstream `fd29de6c55`, vendored with its file manifest, carrying the
  k8s-overlay-v2 changes of `Jesssullivan/searxng`.
- A PostgreSQL result cache keyed by query and by bge-m3 meaning: halfvec(1024)
  with an HNSW cosine index, embedded through the models switch as caller
  `searxng-cache`. The migrations are in `xoxd_search/migrations/`.
- Typeahead: `/suggest` answers from cached queries and their bge-m3
  neighbours, held in Valkey; `/autocompleter` merges them with SearXNG's
  autocomplete backend. The page asks `/suggest` after 120 milliseconds.
- An optional second, smaller vector space for the typeahead alone
  (halfvec(384), candidate `multilingual-e5-small`), off until
  `XOXD_SUGGEST_EMBED_URL` is set.
- "Save these settings as a link" on the preferences page: the saved
  preferences as one URL, with a copy button.
- The xoxd theme from `xoxd-ai/xoxd-theme` tokens and fonts, served from the
  image with no third-party font host.
- A rules_oci image, `//image:image`, in place of the fork's GitHub Actions
  workflow.

The deployment is blahaj `tofu/stacks/searxng`. GloriousFlywheel runs the rows
in `.github/lanes.json`. `AGENTS.md` holds the rules and the runtime contract.

License: AGPL-3.0-or-later (`LICENSE`, the SearXNG licence). The vendored
xoxd-theme fonts are under the SIL Open Font License 1.1
(`third_party/xoxd_theme/fonts/OFL.txt`).

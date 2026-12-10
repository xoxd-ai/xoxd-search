# Signed Firefox add-on

Mozilla-signed files go here, one per version, named
`great-falls-metasearch-<version>.xpi`. Never an unsigned file. The image
serves them at `https://search.xoxd.ai/addons/firefox/` and builds
`updates.json` from them (`xoxd_search/addons.py`). Keep every old version:
`updates.json` lists them all. See `extensions/README.md`, "Firefox,
self-hosted". Linear: TIN-9053.

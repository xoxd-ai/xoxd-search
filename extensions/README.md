# Search extensions

Two browser extensions that make Great Falls Metasearch the browser's search
engine. Linear: TIN-9053.

Jess's rulings, December 10 2026:

| Question | Her answer |
|---|---|
| Stores | "Chrome Web Store" and "Firefox, self-hosted". No public Firefox listing and no Edge listing for now |
| Publisher | Her own address as the publishing account, with the publisher name shown as xoxd.ai |
| Icon | "xoxd.ai heron", for the extension and the search description |
| Driving | "I submit too": the seat fills and submits the store forms after she pays and accepts the terms |

Each extension is a `manifest.json` and four icons. It has no script, no
host permission and no `permissions` key. It collects no data. The only key
that does anything is `chrome_settings_overrides.search_provider`:

| Field | Value |
|---|---|
| `name` | Great Falls Metasearch |
| `keyword` | gf |
| `search_url` | `https://search.xoxd.ai/search?q={searchTerms}` |
| `suggest_url` | `https://search.xoxd.ai/autocompleter?q={searchTerms}` |
| `is_default` | true |

`//tests:extensions_test` holds all of this.

## What each browser does with it

| Browser | Result | Source |
|---|---|---|
| Firefox desktop 140 and later | Adds the engine. Firefox asks the person to confirm the default change the first time the add-on is installed | [MDN, chrome_settings_overrides](https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/manifest.json/chrome_settings_overrides): "On Firefox, this is opt-in and the user will only be asked the first time the extension is installed" |
| Firefox for Android | Not supported. The page's steps cover it | [browser-compat-data](https://github.com/mdn/browser-compat-data/blob/main/webextensions/manifest/chrome_settings_overrides.json), `firefox_android: false` |
| Chrome on Windows and Mac | Sets the default search engine | [Chrome, chrome_settings_overrides](https://developer.chrome.com/docs/extensions/reference/manifest/chrome-settings-override) |
| Chrome on Linux, ChromeOS and Android | Not supported. The page's steps cover them | the same Chrome page: "available on Windows and Mac" |
| Edge | Mirrors Chrome. No listing for now, by her ruling | browser-compat-data, `edge: mirror` |
| Safari | No such key. No path | browser-compat-data, `safari: false` |

The two manifests differ in three places:

- Firefox needs `browser_specific_settings.gecko`, with the add-on id and
  `data_collection_permissions` set to `none`. That key is required for
  every new add-on since November 3, 2025, and it needs Firefox 140
  ([Firefox built-in consent](https://extensionworkshop.com/documentation/develop/firefox-builtin-data-consent/)).
- Firefox also names `update_url`, the update manifest this host serves.
- In Manifest V3, Firefox wants `favicon_url` as a path inside the package
  and Chrome wants an absolute HTTPS address. Chrome's points at the heron
  the image serves, so deploy the image before the Chrome upload.

The Firefox add-on does nothing on Android. Its manifest has no
`gecko_android` key.

## Icons

The icons are the xoxd.ai heron, the site's own drawing of a great blue
heron in flight. `theme/icons/NOTICE` names its source and licence.
`tools/build_icons.py` draws them, run from the repository root:

```bash
python3 tools/build_icons.py
```

It needs `rsvg-convert` (librsvg). Without it: `nix shell nixpkgs#librsvg`.

| File | Size | Use |
|---|---|---|
| `theme/icons/search-16.png`, `search-64.png` | 16, 64 | OpenSearch description |
| `extensions/*/icons/icon-16.png` to `icon-48.png` | 16, 32, 48 | Toolbar and the add-ons page |
| `extensions/firefox/icons/icon-128.png` | 128, full tile | Firefox add-ons page |
| `extensions/chrome/icons/icon-128.png` | 128: 96 of art, 16 transparent on each side | Chrome install dialog and the store |
| `extensions/store/chrome-store-icon-128.png` | the same padded 128 | Store icon field on the dashboard |

The page favicon is still SearXNG's mark. Changing it touches the vendored
favicon files, the PWA manifest and the `/favicon.ico` route, so it is a
follow-up.

## Packaging

From the repository root:

```bash
python3 tools/package_extensions.py OUT_DIR
```

It writes `great-falls-metasearch-chrome-<version>.zip` and
`great-falls-metasearch-firefox-<version>.zip` with sorted entries, every
entry dated 1980-01-01 and mode 0644, then `SHA256SUMS` over every file in
`OUT_DIR`. Each zip holds its manifest at the top level. The zips are never
committed.

`web-ext` 8.10.0 from nixpkgs lints the Firefox package clean with
`--self-hosted`. Without that flag the linter refuses `update_url`, which
only a self-hosted add-on may carry:

```bash
nix shell nixpkgs#web-ext -c web-ext lint --self-hosted --source-dir extensions/firefox
```

## Firefox, self-hosted

Mozilla signs the add-on without listing it. search.xoxd.ai serves the
signed file and its update manifest.

Sources:

- [Self-distribution](https://extensionworkshop.com/documentation/publish/self-distribution/):
  the host "must serve the signed add-on xpi file with `Content-Type:
  application/x-xpinstall`". With `update_url` in the manifest, "Firefox
  installs any updates with a higher version number".
- [Updating your extension](https://extensionworkshop.com/documentation/manage/updating-your-extension/):
  `update_url` goes in `browser_specific_settings.gecko`. The update
  manifest must be on HTTPS. Each entry has `version`, `update_link` and an
  optional `update_hash` of `sha256:` and the hex digest. Firefox keeps the
  `update_url` of the installed version.
- [Signing and distribution overview](https://extensionworkshop.com/documentation/publish/signing-and-distribution-overview/):
  the Developer Hub upload and `web-ext sign` both take an unlisted,
  self-distributed add-on. "It can take up to 24 hours for your submission
  to be signed and published."
- [web-ext command reference](https://extensionworkshop.com/documentation/develop/web-ext-command-reference/):
  `web-ext sign` requires `--channel`, and `unlisted` signs for
  self-distribution. The keys come from `--api-key` and `--api-secret` or
  `WEB_EXT_API_KEY` and `WEB_EXT_API_SECRET`.
- Since Firefox 100 an add-on install needs a click by the person on the
  page ([bug 1766965](https://bugzilla.mozilla.org/show_bug.cgi?id=1766965)).
  The button on `/default-search` is such a link, on the same host as the
  file.

### What this image serves

| Address | Answer |
|---|---|
| `https://search.xoxd.ai/addons/firefox/great-falls-metasearch-<version>.xpi` | The signed file, `application/x-xpinstall`, `Cache-Control: public, max-age=86400` |
| `https://search.xoxd.ai/addons/firefox/updates.json` | Built from the signed files present: every version, its link and its `sha256:` hash. `application/json`, `Cache-Control: public, max-age=300` |
| Anything else under `/addons/firefox/` | 404 |

With no signed file, both addresses answer 404 and the guide shows no
"Add to Firefox" button. `xoxd_search/addons.py` holds the rules and
`//tests:addons_test` covers both states.

### What the person sees

Expected from the sources above, not yet seen in a live Firefox:

1. On `/default-search`, Firefox, they click "Add to Firefox".
2. Firefox asks whether to allow search.xoxd.ai to install an add-on. They
   allow it.
3. Firefox shows the add-on's install dialog. It lists no permission, since
   the add-on asks for none. They click Add.
4. Firefox asks once whether to make Great Falls Metasearch the default
   search engine. They agree.

### Signing steps

1. Raise `version` in `extensions/firefox/manifest.json`. Raise the Chrome
   manifest to the same version.
2. `python3 tools/package_extensions.py OUT_DIR`.
3. On addons.mozilla.org, signed in with the publishing account: Developer
   Hub, Submit a New Add-on, "On your own", then upload
   `great-falls-metasearch-firefox-<version>.zip`. For a later version, open
   the add-on and choose Upload New Version, "On your own". Tick Firefox
   only and leave Android unticked.
   The command line does the same with the account's API keys:
   `web-ext sign --channel unlisted --source-dir extensions/firefox`, with
   `WEB_EXT_API_KEY` and `WEB_EXT_API_SECRET` set. Never commit the keys.
4. When Mozilla has signed it, download the signed `.xpi` from the
   version's page.
5. Save it as `extensions/signed/great-falls-metasearch-<version>.xpi`.
   Keep every older version there.
6. Commit the file, build and deploy the image.
7. Set `XOXD_FIREFOX_ADDON_URL` in the Deployment to
   `https://search.xoxd.ai/addons/firefox/great-falls-metasearch-<version>.xpi`.
   The button then shows. A value on another host, or a file the image does
   not have, shows nothing.

A version bump is steps 1 to 7 again. Installed copies find the new version
through `updates.json` within about a day. Mozilla refuses a version number
it has signed before.

The add-on id `great-falls-metasearch@xoxd.ai` can never change. Firefox
ties every installed copy, its updates and its signing to that id. A new id
is a new add-on, and nobody who installed the old one would get it.

## Chrome Web Store

Sources: [Supplying images](https://developer.chrome.com/docs/webstore/images),
[Store listing tab](https://developer.chrome.com/docs/webstore/cws-dashboard-listing),
[Privacy practices tab](https://developer.chrome.com/docs/webstore/cws-dashboard-privacy),
[Privacy policy rule](https://developer.chrome.com/docs/webstore/program-policies/privacy)
and [Best listing](https://developer.chrome.com/docs/webstore/best-listing).

### Package tab

Upload `great-falls-metasearch-chrome-<version>.zip`.

### Store listing tab

| Field | Value |
|---|---|
| Name | Great Falls Metasearch. It comes from the manifest |
| Summary | Makes Great Falls Metasearch, courtesy of xoxd.ai, your search engine. It comes from the manifest `description`, 70 characters of the 132 allowed |
| Description | The text below |
| Category | Make Chrome Yours, then Functionality & UI. Tools is the fallback. Confirm the names in the dashboard's list |
| Language | English (United States) |
| Store icon | `chrome-store-icon-128.png`: 128 by 128 PNG, 96 of art and 16 transparent on each side. Required |
| Screenshots | At least one is required, up to 5, 1280x800 or 640x400, square corners, full bleed. Use the four `chrome-store-screenshot-*-1280x800.png` files |
| Small promo tile, marquee | Optional. None for now |
| Official URL | Pick xoxd.ai once Search Console has verified it. Optional |
| Homepage URL | https://search.xoxd.ai/default-search |
| Support URL | https://search.xoxd.ai/info/en/about |
| Mature content | Off |

Description:

```text
Great Falls Metasearch is run by xoxd.ai in Lewiston, Maine. It asks many
search engines at once and shows their results on one page.

This extension makes it the search engine of your address bar on Chrome for
Windows and Mac. Type in the address bar and press Enter to search with it.
Type gf and a space to pick it by its shortcut.

It adds no button, reads no page and collects nothing. Remove the extension
to go back to your old search engine.
```

### Privacy practices tab

| Field | Value |
|---|---|
| Single purpose | The extension sets Great Falls Metasearch (https://search.xoxd.ai) as the browser's search engine through `chrome_settings_overrides`. It does nothing else |
| Permission justification | None to give. The manifest asks for no permission and no host access. `chrome_settings_overrides` is a manifest key, not a permission. If the dashboard asks about it: "Sets search.xoxd.ai as the default search engine. This is the extension's only function." |
| Remote code | "No, I am not using remote code." The package holds no script |
| Data usage | Tick no data type. The package collects and sends nothing. Searches go to https://search.xoxd.ai as they do from the site itself |
| Certifications | Tick all three: no sale or transfer of user data, no use unrelated to the single purpose, no use for creditworthiness or lending |
| Privacy policy URL | See below |

Privacy policy: Chrome's rule reads "If your Product handles any user data,
then you must post an accurate and up to date privacy policy." The
extension handles none, so the rule does not require one. If the dashboard
still asks, no page fits yet. The About page at
https://search.xoxd.ai/info/en/about does not yet say what search keeps:
that statement is a DRAFT in `xoxd_search/brand.py`, `STORAGE_NOTE`, for
Jess to write. https://xoxd.ai/privacy covers the xoxd.ai site and not
search. Once the storage statement is on About, its address is the one to
give.

### Contact fields

The dashboard's account page asks for these. Jess fills them in the
dashboard. They are not kept here:

| Field | Value |
|---|---|
| Publisher display name | xoxd.ai |
| Contact email | `PUBLISHER_EMAIL`, the publishing account's address, verified in the dashboard |
| Physical address | `PUBLISHER_ADDRESS`, if the dashboard asks for one |

## Google Search Console

Chrome says the search domain in `chrome_settings_overrides` "must be
verified (via Google Search Console) by the same developer account
publishing the extension"
([chrome_settings_overrides](https://developer.chrome.com/docs/extensions/reference/manifest/chrome-settings-override)).
The same page says a verified domain covers its subdomains.

Least work: a Domain property for `xoxd.ai`, verified by one DNS TXT
record. It covers `search.xoxd.ai` and every other subdomain, and it lets
the store show xoxd.ai as the Official URL. A Domain property can only be
verified by DNS. A URL-prefix property for `https://search.xoxd.ai/` could
use an HTML file or a meta tag instead, but that needs a new image or route
for a token. DNS is on Cloudflare, so the TXT record is one entry in the
Cloudflare dashboard, and Search Console may offer to add it for her
([Verify your site ownership](https://support.google.com/webmasters/answer/9008080)).

## Order of work in the browser

Jess does the steps marked Jess. The seat does the rest, after hers.

1. Jess: open the Chrome Web Store developer dashboard with the publishing
   Google account, accept the developer agreement and pay the one-time
   registration fee ([register](https://developer.chrome.com/docs/webstore/register)).
2. Jess: in Google Search Console, with the same Google account, add a
   Domain property for `xoxd.ai` and copy the TXT record it shows.
3. Jess or the seat, by her choice: add that TXT record in Cloudflare DNS
   for `xoxd.ai`, or let Search Console add it through Cloudflare. Then
   press Verify.
4. Jess: on addons.mozilla.org, sign in with a Mozilla account for the
   publishing address and accept the developer agreement.
5. Deploy an image built from this branch, so the heron icons and
   `/addons/firefox/` are live.
6. Seat: in the Chrome dashboard, set the account's publisher name to
   xoxd.ai and the contact fields above, fill the Package, Store listing
   and Privacy practices tabs from this file, upload the icon and
   screenshots, and submit for review.
7. Seat: on addons.mozilla.org, submit the Firefox zip "On your own", as in
   Signing steps.
8. After Mozilla signs: the seat downloads the signed `.xpi`, commits it to
   `extensions/signed/`, and the image is built and deployed.
9. Set `XOXD_FIREFOX_ADDON_URL` to the signed file's address, and
   `XOXD_CHROME_EXTENSION_URL` (a `https://chromewebstore.google.com/`
   address) once the Chrome listing is live. The page at `/default-search`
   then shows "Add to Firefox" and "Add to Chrome".

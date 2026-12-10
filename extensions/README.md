# Search extensions

Two browser extensions that make Great Falls Metasearch the browser's search
engine. Linear: TIN-9053.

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
| Firefox desktop 140 and later | Adds the engine. Firefox asks the person to confirm the default change the first time the add-on is installed | [MDN, chrome_settings_overrides](https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/manifest.json/chrome_settings_overrides) and [browser-compat-data](https://github.com/mdn/browser-compat-data/blob/main/webextensions/manifest/chrome_settings_overrides.json) |
| Firefox for Android | Not supported. The page's steps cover it | browser-compat-data, `firefox_android: false` |
| Chrome on Windows and Mac | Sets the default search engine | [Chrome, chrome_settings_overrides](https://developer.chrome.com/docs/extensions/reference/manifest/chrome-settings-override) |
| Chrome on Linux, ChromeOS and Android | Not supported. The page's steps cover them | the same Chrome page: "available on Windows and Mac" |
| Edge | Mirrors Chrome. The Chrome package can go to the Edge Add-ons store | browser-compat-data, `edge: mirror` |
| Safari | No such key. No path | browser-compat-data, `safari: false` |

The two manifests differ in two places. Firefox needs
`browser_specific_settings.gecko`, with an add-on id and
`data_collection_permissions` set to `none`. That key is required for every
new add-on since November 3, 2025, and it needs Firefox 140
([Firefox built-in consent](https://extensionworkshop.com/documentation/develop/firefox-builtin-data-consent/)).
In Manifest V3, Firefox wants `favicon_url` as a path inside the package and
Chrome wants an absolute HTTPS address.

The add-on id `great-falls-metasearch@xoxd.ai` cannot change after the first
signed upload.

The Firefox add-on does nothing on Android. Its manifest has no
`gecko_android` key, and Firefox for Android does not support
`chrome_settings_overrides`. On addons.mozilla.org, leave Android unticked
under the platforms of the upload.

The icons are the fork's favicon art, SearXNG's mark, drawn at four sizes
(`theme/icons/NOTICE`). SearXNG is AGPL-3.0-or-later. A mark of Jess's own
can replace them before the listing.

## Packaging

From the repository root. Each zip holds the manifest at its top level.

```bash
(cd extensions/firefox && zip -X -r ../great-falls-metasearch-firefox-1.0.0.zip manifest.json icons)
(cd extensions/chrome && zip -X -r ../great-falls-metasearch-chrome-1.0.0.zip manifest.json icons)
```

`web-ext` is not installed on sting, so the build did not run it. Where it is
installed:

```bash
web-ext lint --source-dir extensions/firefox
web-ext build --source-dir extensions/firefox --artifacts-dir extensions/dist
```

Raise `version` in both manifests for every new upload.

## Store listing text

Name: Great Falls Metasearch

Summary, 132 characters at most:
Makes Great Falls Metasearch, courtesy of xoxd.ai, your search engine.

Description:
Great Falls Metasearch is run by xoxd.ai in Lewiston, Maine. It asks many
search engines at once and shows their results on one page. This extension
makes it the search engine of your address bar. It adds no button, reads no
page and collects nothing. Remove the extension to go back to your old
search engine.

Single purpose:
The extension sets Great Falls Metasearch (https://search.xoxd.ai) as the
browser's search engine through `chrome_settings_overrides`. It does
nothing else.

Permission justification: none. The manifest asks for no permission and no
host access.

Privacy answers:

- Collects or uses user data: no.
- Remote code: no. The package holds no script.
- Data sold or transferred: no.
- Firefox `data_collection_permissions`: `required: ["none"]`.
- Searches go to https://search.xoxd.ai as they do from the site itself. A
  privacy policy address, where a store asks for one, is Jess's to give.

Category: Search tools (Firefox), Tools (Chrome).

## What only Jess can do

1. Chrome Web Store: create a developer account and pay its one-time
   registration fee ([register](https://developer.chrome.com/docs/webstore/register)).
2. Verify `search.xoxd.ai` in Google Search Console with the same Google
   account. Chrome requires that the publishing account owns the domain a
   settings override names
   ([chrome_settings_overrides](https://developer.chrome.com/docs/extensions/reference/manifest/chrome-settings-override)).
3. Upload `great-falls-metasearch-chrome-1.0.0.zip`, paste the listing text
   and the privacy answers above, add screenshots and submit for review.
4. addons.mozilla.org: sign in with a Mozilla account, submit
   `great-falls-metasearch-firefox-1.0.0.zip` as a listed add-on and paste the
   same text. Tick Firefox only and leave Android unticked. Self-distribution
   instead: submit it as unlisted, or sign it with
   `web-ext sign --channel unlisted` and her AMO API keys, then host the
   signed file.
5. Microsoft Edge Add-ons: register in Partner Center with a Microsoft
   account. There is no fee
   ([register](https://learn.microsoft.com/en-us/microsoft-edge/extensions/publish/create-dev-account)).
   Submit the Chrome zip.
6. When a listing is live, set its address in the Deployment:
   `XOXD_FIREFOX_ADDON_URL` (an `https://addons.mozilla.org/` address) and
   `XOXD_CHROME_EXTENSION_URL` (an `https://chromewebstore.google.com/`
   address). The page at `/default-search` then shows "Add to Firefox" or
   "Add to Chrome". An empty or foreign value shows no button.

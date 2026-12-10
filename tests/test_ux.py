# SPDX-License-Identifier: AGPL-3.0-or-later
"""Search page fixes from the UX review: the busy sign, the landing pills, the
typeahead and the result page (TIN-8889 e280c60f, "One page, busy sign")."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from xoxd_search.config import Config

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party/searxng/searx"
TEMPLATES = SEARX / "templates/simple"
BUSY_JS = (ROOT / "theme/xoxd-busy.js").read_text()
SUGGEST_JS = (ROOT / "theme/xoxd-suggest.js").read_text()
CSS = (ROOT / "theme/searxng-xoxd.css").read_text()


def code(js: str) -> str:
    """The script without its comments."""
    return re.sub(r"^\s*//.*$", "", js, flags=re.M)


def block(css: str, opener: str) -> str:
    """The body of the first at-rule or rule that starts with ``opener``."""
    start = css.index(opener)
    depth, i = 0, css.index("{", start)
    for j in range(i, len(css)):
        depth += {"{": 1, "}": -1}.get(css[j], 0)
        if depth == 0:
            return css[i + 1 : j]
    raise AssertionError(opener)


# --- busy sign: one page, no early page, no result dropped ------------------------


def test_busy_script_only_decorates_the_submit():
    js = code(BUSY_JS)
    # It never cancels or replaces the navigation, and asks the server nothing.
    for absent in ("preventDefault", "fetch(", "XMLHttpRequest", "EventSource", "location", ".disabled", "innerHTML"):
        assert absent not in js, absent
    assert 'form.addEventListener("submit"' in js
    # form.submit() fires no event; the wrapper still runs the native submit.
    assert "const nativeSubmit = form.submit;" in js and "return nativeSubmit.call(form);" in js
    # A page restored from the back-forward cache is not left busy.
    assert 'window.addEventListener("pageshow", clear)' in js
    assert "if (event.defaultPrevented) clear();" in js
    # The sign clears 10 seconds after submit if no page arrived.
    assert "const SAFETY_MS = 10000;" in js


def test_busy_script_loads_on_every_page_and_the_line_is_empty_without_scripts():
    head = (TEMPLATES / "head_extra.html").read_text()
    tag = "<script defer src=\"{{ url_for('static', filename='xoxd/xoxd-busy.js') }}\"></script>"
    assert tag in head and head.index(tag) < head.index("{% if get_setting('search.autocomplete') %}")
    for name in ("simple_search.html", "search.html"):
        html = (TEMPLATES / name).read_text()
        form = html[html.index("<form") : html.index("</form>")]
        # Inside the form, empty in the markup: without scripts nothing shows.
        assert re.search(r'<p id="xoxd-busy-line" class="xoxd-busy-line" data-text="[^"]*"></p>', form), name
    assert "display: none" in block(CSS, ".xoxd-busy-line:empty")
    # The image ships the script beside the stylesheet.
    assert '"//theme:xoxd-busy.js",' in (ROOT / "image/BUILD.bazel").read_text()


def test_busy_sign_respects_reduced_motion():
    assert "animation: xoxd-busy-spin" in block(CSS, "form.xoxd-busy #send_search::after")
    reduced = block(CSS, "@media (prefers-reduced-motion: reduce)")
    assert "form.xoxd-busy #send_search::after" in reduced
    assert "animation: none" in reduced and "content: none" in reduced
    # No other rule in the mapping animates or transitions.
    rest = CSS.replace(reduced, "")
    assert rest.count("animation:") == 1 and "transition" not in rest


def test_the_full_wait_stays_and_the_early_page_stays_off():
    cfg = Config.from_env({})
    assert cfg.search_deadline == 0.0 and cfg.two_phase_html is False


# --- landing page -----------------------------------------------------------------


def test_pills_are_submit_buttons_inside_the_form():
    index = (TEMPLATES / "index.html").read_text()
    assert "category-pill" not in index and "/search?q=&categories=" not in index
    html = (TEMPLATES / "simple_search.html").read_text()
    form = html[html.index("<form") : html.index("</form>")]
    pill = '<button type="submit" name="categories" value="{{ category }}" class="category-pill">'
    assert pill in form
    # The search button comes first, so Enter in the box uses it, not a pill.
    assert form.index('id="send_search" type="submit"') < form.index(pill)
    # No hidden category field competes with the pill's own category.
    assert 'name="category_' not in form


def test_the_box_asks_for_a_search_key():
    for name in ("simple_search.html", "search.html"):
        assert '<input id="q" name="q" type="text" enterkeyhint="search"' in (TEMPLATES / name).read_text(), name


def test_a_pill_tapped_with_an_empty_box_gets_an_answer():
    # The browser names the empty box, with or without scripts. Before, the
    # landing page reloaded and looked the same.
    html = (TEMPLATES / "simple_search.html").read_text()
    assert re.search(r'<input id="q" name="q" type="text" enterkeyhint="search" required ', html)


# --- result page ------------------------------------------------------------------


def test_failed_engines_carry_no_bug_report_link_and_the_archive_link_says_so():
    msg = (TEMPLATES / "elements/engines_msg.html").read_text()
    assert "bug report" not in msg
    assert '<td class="engine-name">{{- engine_name -}}</td>' in msg
    macros = (TEMPLATES / "macros.html").read_text()
    assert "_('Archived copy'), \"cache_link\"" in macros and "_('cached')" not in macros


def test_skip_link_and_html_lang():
    base = (TEMPLATES / "base.html").read_text()
    body = base[base.index("<body") :]
    assert body.index('class="xoxd-skip-link" href="#urls"') < body.index("<main")
    assert '<div id="urls" role="main" tabindex="-1">' in (TEMPLATES / "results.html").read_text()
    tree = ast.parse((SEARX / "webapp.py").read_text())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_get_locale_rfc5646")
    scope: dict = {}
    exec(compile(ast.Module([fn], []), "webapp", "exec"), scope)  # pylint: disable=exec-used
    lang = scope["_get_locale_rfc5646"]
    assert lang("en") == "en" and lang("so") == "so"
    assert lang("zh-Hant-TW") == "zh-TW" and lang("pt-BR") == "pt-BR"


def test_focus_direction_and_phone_layout_rules():
    # The ring wraps the whole box, the field and both buttons: the field's own
    # ring stopped short of the search button.
    ring = block(CSS, ":root[data-theme='xoxd'] #search_view .search_box:focus-within {")
    assert "outline: 2px solid var(--color-primary-500);" in ring and "outline-offset: 2px;" in ring
    assert "outline: none;" in block(CSS, ":root[data-theme='xoxd'] #q:focus-visible {")
    buttons = block(CSS, ":root[data-theme='xoxd'] #clear_search:focus-visible,")
    assert "outline: 2px solid var(--color-primary-500);" in buttons
    assert ":root[data-theme='xoxd'] #send_search:focus-visible {" in CSS
    assert "unicode-bidi: plaintext" in block(CSS, ":root[data-theme='xoxd'] .result h3,")
    phone = block(CSS, "@media screen and (max-width: 600px)")
    # Upstream's "#main_results div#results" carries two ids: ours must too.
    scope = ":root[data-theme='xoxd'] #main_results div#results:not(.only_template_images)"
    assert "display: flex" in block(phone, scope + " {")
    assert "display: contents" in block(phone, scope + " #sidebar {")

    def order(sel: str) -> int:
        return int(re.search(r"order: (\d);", block(phone, scope + " " + sel)).group(1))

    assert order("#urls {") < order("#pagination {") < order("#engines_msg,")
    assert "min-height: 44px" in phone


# --- typeahead --------------------------------------------------------------------


def test_a_late_suggest_answer_does_not_replace_the_merged_list():
    js = code(SUGGEST_JS)
    # An item this script did not draw marks the merged list for that text.
    assert 'if (!("xoxdSuggest" in node.dataset)) foreign = true;' in js
    assert "if (foreign) mergedFor = input.value.trim();" in js
    assert "if (!items.length || mergedFor === text) return;" in js
    # Every draw goes through render with its text, the memo path included.
    assert js.count("render(text, ") == 2 and 'li.dataset.xoxdSuggest = "1";' in js


def test_suggest_starts_at_the_upstream_threshold():
    js = code(SUGGEST_JS)
    assert "MIN_CHARS_DEFAULT = 4;" in js and "settings.autocomplete_min" in js
    assert "if (text.length < minChars) return;" in js
    assert "'autocomplete_min': get_setting('search.autocomplete_min')," in (SEARX / "webapp.py").read_text()


def test_typeahead_list_has_listbox_semantics():
    js = code(SUGGEST_JS)
    for needle in (
        'list.setAttribute("role", "listbox");',
        'input.setAttribute("role", "combobox");',
        'input.setAttribute("aria-controls", list.id);',
        'node.setAttribute("role", "option");',
        'live.setAttribute("role", "status");',
        '"aria-expanded", box.classList.contains("open") ? "true" : "false"',
    ):
        assert needle in js, needle
    assert "clip-path: inset(50%)" in block(CSS, ".xoxd-visually-hidden")


# --- UX pass of December 9 (TIN-8889) -------------------------------------------

WEBAPP = (SEARX / "webapp.py").read_text()


def test_the_form_sends_auto_unless_the_visitor_chose_a_language():
    # The hidden field renders current_language, which render() fills.
    html = (TEMPLATES / "simple_search.html").read_text()
    assert '<input type="hidden" name="language" value="{{ current_language }}" >' in html
    # A saved setting, a settings link or a language field is the visitor's choice.
    pre = WEBAPP[WEBAPP.index("def pre_request") :]
    chosen = pre[pre.index("sxng_request.xoxd_language_chosen = (") : pre.index("preferences.parse_dict(sxng_request.cookies)")]
    for source in (
        "'language' in sxng_request.cookies",
        "'language' in sxng_request.form",
        "'language' in sxng_request.args",
        "'preferences' in sxng_request.form",
        "'preferences' in sxng_request.args",
    ):
        assert source in chosen, source
    # Otherwise the form sends "auto" in place of the deploy default. "auto"
    # follows the browser's header (see test_auto_follows_the_browser_header_not_the_query).
    # A locked language setting still wins.
    render = WEBAPP[WEBAPP.index("def render(") : WEBAPP.index("def pre_request")]
    body = render[render.index("if 'current_language' not in kwargs:") :]
    body = body[: body.index("# values from settings")]
    assert "if not getattr(sxng_request, 'xoxd_language_chosen', True) and 'language' not in sxng_request.preferences.cfg.lock:" in body
    assert "kwargs['current_language'] = 'auto'" in body
    # The result page keeps the language the search ran with.
    assert "current_language = selected_locale," in WEBAPP


def test_result_title_and_snippet_follow_their_own_direction():
    macros = (TEMPLATES / "macros.html").read_text()
    assert '<h3 dir="auto">{{ result_link(result.url, result.title|safe) }}</h3>' in macros
    for path in sorted((TEMPLATES / "result_templates").glob("*.html")):
        if path.name == "code.html":
            continue  # source code reads left to right
        html = path.read_text()
        assert '<p class="content">' not in html, path.name
    assert '<p class="content" dir="auto">' in (TEMPLATES / "result_templates/default.html").read_text()


def test_no_tineye_hint_on_the_landing_page():
    html = (TEMPLATES / "simple_search.html").read_text()
    assert "TinEye" not in html and "search-hint" not in html
    assert ".search-hint" not in CSS


def test_no_template_loads_a_challenge_script():
    for path in TEMPLATES.rglob("*.html"):
        html = path.read_text()
        assert "challenge-platform" not in html and "cdn-cgi" not in html, path.name


def test_busy_form_is_aria_busy_and_the_empty_line_is_no_live_region():
    js = code(BUSY_JS)
    assert 'form.setAttribute("aria-busy", "true");' in js
    assert 'form.removeAttribute("aria-busy");' in js
    for name in ("simple_search.html", "search.html"):
        html = (TEMPLATES / name).read_text()
        line = html[html.index('<p id="xoxd-busy-line"') :]
        line = line[: line.index("</p>")]
        assert "role=" not in line and "aria-live" not in line, name
    # The header comment matches: no line says the engines are being asked.
    assert "says the engines are" not in BUSY_JS


# --- What "auto" does in the vendored tree (TIN-9053) ----------------------------


def _client_pref_class(babel_stub):
    """searx.preferences.ClientPref, compiled from the vendored source."""
    source = (SEARX / "preferences.py").read_text()
    tree = ast.parse(source)
    node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ClientPref")
    node.decorator_list = []
    namespace = {"babel": babel_stub, "SXNG_Request": object, "__name__": "client_pref_under_test"}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "preferences.py", "exec"), namespace)  # noqa: S102
    return namespace["ClientPref"]


def _webadapter(monkeypatch):
    """searx/webadapter.py over stub searx modules: no engine, no network."""
    import collections
    import importlib.util
    import sys
    import types

    class SearxParameterException(Exception):
        pass

    class RawTextQuery:
        def __init__(self, query, disabled_engines):
            self.query, self.languages, self.specific = query, [], False
            self.timeout_limit = self.external_bang = None
            self.redirect_to_first_result = False

        def getQuery(self):  # noqa: N802 (upstream name)
            return self.query

    class SearchQuery:
        def __init__(self, query, engineref_list, lang, *args, **kwargs):
            self.query, self.engineref_list, self.lang = query, engineref_list, lang

    general = types.SimpleNamespace(name="stub")
    stubs = {
        "searx": types.ModuleType("searx"),
        "searx.exceptions": types.SimpleNamespace(SearxParameterException=SearxParameterException),
        "searx.webutils": types.SimpleNamespace(VALID_LANGUAGE_CODE=re.compile(r"^[a-z]{2,3}(-[a-zA-Z]{2})?$")),
        "searx.query": types.SimpleNamespace(RawTextQuery=RawTextQuery),
        "searx.engines": types.SimpleNamespace(categories={"general": [general]}, engines={}),
        "searx.search": types.ModuleType("searx.search"),
        "searx.search.models": types.SimpleNamespace(
            SearchQuery=SearchQuery, EngineRef=collections.namedtuple("EngineRef", "name category")
        ),
        "searx.preferences": types.SimpleNamespace(Preferences=object),
    }
    for name, mod in stubs.items():
        monkeypatch.setitem(sys.modules, name, mod)
    # The vendored regex is the one stubbed above.
    assert "VALID_LANGUAGE_CODE = re.compile(r'^[a-z]{2,3}(-[a-zA-Z]{2})?$')" in (SEARX / "webutils.py").read_text()
    spec = importlib.util.spec_from_file_location("webadapter_under_test", SEARX / "webadapter.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Locale:
    """The two attributes ClientPref reads from a babel.Locale."""

    def __init__(self, language, territory=None):
        self.language, self.territory = language, territory

    @classmethod
    def parse(cls, tag, sep="_"):
        parts = tag.split(sep)
        if not re.fullmatch(r"[a-z]{2,3}", parts[0]):
            raise ValueError(tag)
        return cls(parts[0], parts[1].upper() if len(parts) > 1 else None)


def _babel_stub():
    import types

    core = types.SimpleNamespace(UnknownLocaleError=LookupError)
    return types.SimpleNamespace(Locale=_Locale, core=core)


def _search_lang(monkeypatch, accept_language):
    import types

    webadapter = _webadapter(monkeypatch)
    ClientPref = _client_pref_class(_babel_stub())
    headers = {} if accept_language is None else {"Accept-Language": accept_language}
    client = ClientPref.from_http_request(types.SimpleNamespace(headers=headers))
    preferences = types.SimpleNamespace(
        cfg=types.SimpleNamespace(lock=[]),
        client=client,
        engines=types.SimpleNamespace(get_disabled=lambda: []),
        get_value=lambda name: {"language": "en", "safesearch": 0, "categories": ["general"]}[name],
    )
    # The form as the landing page sends it with no language chosen.
    form = {"q": "Muqdisho waa caasimadda Soomaaliya", "language": "auto"}
    search_query, _raw, _unknown, _notoken, selected = webadapter.get_search_query_from_webapp(preferences, form)
    return search_query.lang, selected


def test_auto_follows_the_browser_header_not_the_query(monkeypatch):
    # A Somali query from an en-US browser runs as en-US: no detector is wired in.
    assert _search_lang(monkeypatch, "en-US,en;q=0.9") == ("en-US", "auto")
    # A Somali browser gets Somali.
    assert _search_lang(monkeypatch, "so") == ("so", "auto")
    # No header: every language.
    assert _search_lang(monkeypatch, None) == ("all", "auto")


def test_no_language_detector_is_wired_into_the_vendored_tree():
    for path in SEARX.rglob("*.py"):
        text = path.read_text()
        assert "lid.176" not in text and "import fasttext" not in text, path.name


def test_docs_say_what_auto_does():
    comment = WEBAPP[WEBAPP.index("if 'current_language' not in kwargs:") :]
    comment = comment[: comment.index("kwargs['current_language'] = 'auto'")]
    assert "language of the query" not in comment
    assert "Accept-Language" in comment and '"all"' in comment
    agents = " ".join((ROOT / "AGENTS.md").read_text().split())
    assert "the browser's header then no longer pick" not in agents
    assert "maps `auto` to the browser's `Accept-Language` tag" in agents
    assert "a Somali query from an `en-US` browser still runs as `en-US`" in agents
    assert "the settings page shows `auto` selected too" in agents


# --- the result page header (TIN-9053) -------------------------------------------


def test_header_name_has_its_own_column_and_never_meets_the_box():
    search = (TEMPLATES / "search.html").read_text()
    logo = search[search.index('<a id="search_logo"') : search.index("</a>", search.index('<a id="search_logo"'))]
    assert '<span class="xoxd-wordmark">{{ xoxd_brand.DISPLAY_NAME }}</span>' in logo
    assert '<span class="xoxd-credit">{{ xoxd_brand.CREDIT }}</span>' in logo
    # Upstream's 3rem logo column squeezed the name over the search box. The
    # column takes the name's width, on one line, with a gap before the box.
    cols = block(CSS, ":root[data-theme='xoxd'] #search_header {")
    assert "grid-template-columns: auto minmax(0, 1fr);" in cols
    # The deploy centres the page: the name takes the margin before the box.
    centred = block(CSS, "@media screen and (min-width: 94em) {")
    assert "grid-template-areas: 'logo logo search' 'na spacer categories';" in centred
    assert "justify-self: end;" in block(centred, ":root[data-theme='xoxd'].center-alignment-yes #search_logo {")
    narrower = block(CSS, "@media screen and (min-width: 79.75em) and (max-width: 93.99em) {")
    assert "grid-template-columns: auto minmax(0, var(--center-page-width));" in narrower
    assert "white-space: nowrap;" in block(CSS, ":root[data-theme='xoxd'] #search_logo .xoxd-wordmark,")
    logo_rule = block(CSS, ":root[data-theme='xoxd'] #search_logo {")
    assert "margin-inline-end: 12px;" in logo_rule and "min-height: 44px;" in logo_rule
    # Phones: the name has a row of its own beside About and Preferences, and
    # the box has the full width under it.
    phone = block(CSS, "@media screen and (max-width: 50em)")
    assert "grid-template-areas: 'logo' 'search' 'categories';" in phone
    assert "padding-inline: 10px 7.5rem;" in block(phone, ":root[data-theme='xoxd'] #search_logo {")
    assert "top: 0.25rem;" in block(phone, ":root[data-theme='xoxd'] body.results_endpoint #links_on_top {")
    assert "min-height: 44px;" in block(phone, ":root[data-theme='xoxd'] .search_filters select {")
    assert "flex-wrap: wrap;" in block(phone, ":root[data-theme='xoxd'] .search_filters {")
    assert "overflow-x: auto;" in block(phone, ":root[data-theme='xoxd'] #search_header .search_categories {")


def test_cheap_layout_faults_from_the_audit_stay_fixed():
    # The engines notice no longer widens the image page.
    notice = block(CSS, ".xoxd-engines-notice {")
    assert "box-sizing: border-box;" in notice and "max-width: 100%;" in notice
    # The footer row stands apart from the page above it.
    row = block(CSS, ".xoxd-footer-row {")
    assert "margin: 2rem 0 0;" in row and "border-top:" in row
    phone = block(CSS, "@media screen and (max-width: 600px)")
    assert "min-width: 44px;" in block(phone, ".xoxd-footer-row a {")
    assert "flex: 1 1 100%;" in block(phone, ".xoxd-save-link-row input {")
    assert "min-height: 44px;" in block(phone, ".xoxd-save-link-row input,")

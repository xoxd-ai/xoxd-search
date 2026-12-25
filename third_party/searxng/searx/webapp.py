#!/usr/bin/env python
# SPDX-License-Identifier: AGPL-3.0-or-later
"""WebApp"""
# pylint: disable=use-dict-literal

import json
import os
import sys
import base64

from timeit import default_timer
from html import escape
from io import StringIO
import typing

import urllib
import urllib.parse
from urllib.parse import urlencode, urlparse, unquote

import warnings
import httpx

from pygments import highlight
from pygments.lexers import get_lexer_by_name
from pygments.formatters import HtmlFormatter  # pylint: disable=no-name-in-module

from whitenoise import WhiteNoise
from whitenoise.base import Headers

import flask

from flask import (
    Flask,
    render_template,
    url_for,
    make_response,
    redirect,
    send_from_directory,
    stream_with_context,
)
from flask.wrappers import Response
from flask.json import jsonify

from flask_babel import (
    Babel,
    gettext,
)

import searx
from searx.extended_types import sxng_request
from searx import (
    logger,
    get_setting,
    settings,
)

from searx import infopage
from searx import limiter
from searx.botdetection import link_token, ProxyFix

from searx.data import ENGINE_DESCRIPTIONS
from searx.result_types import Answer
from searx.settings_defaults import OUTPUT_FORMATS
from searx.settings_loader import DEFAULT_SETTINGS_FILE
from searx.exceptions import SearxParameterException
from searx.engines import (
    DEFAULT_CATEGORY,
    categories,
    engines,
    engine_shortcuts,
)

from searx import webutils
from searx.webutils import (
    highlight_content,
    get_result_templates,
    get_themes,
    exception_classname_to_text,
    new_hmac,
    is_hmac_of,
    group_engines_in_tab,
)
from searx.webadapter import (
    get_search_query_from_webapp,
    get_selected_categories,
    parse_lang,
)
from searx.utils import gen_useragent, dict_subset
from searx.version import VERSION_STRING, GIT_URL, GIT_BRANCH
from searx.query import RawTextQuery
from searx.plugins.oa_doi_rewrite import get_doi_resolver
from searx.preferences import (
    Preferences,
    ClientPref,
    ValidationException,
)
import searx.answerers
import searx.plugins


from searx.metrics import get_engines_stats, get_engine_errors, get_reliabilities, histogram, counter, openmetrics
from searx.flaskfix import patch_application

from searx.locales import (
    LOCALE_BEST_MATCH,
    LOCALE_NAMES,
    RTL_LOCALES,
    localeselector,
    locales_initialize,
    match_locale,
)

# renaming names from searx imports ...
from searx.autocomplete import search_autocomplete, backends as autocomplete_backends
from xoxd_search import runtime as xoxd_runtime
from xoxd_search.brand import PAGE_STRINGS as XOXD_PAGE_STRINGS, engines_notice as xoxd_engines_notice
from xoxd_search.marks import MARKS as XOXD_MARKS, NOT_AFFILIATED as XOXD_NOT_AFFILIATED
from xoxd_search.stage import context as xoxd_stage_context
from xoxd_search.suggest import opensearch_reply as xoxd_opensearch_reply
from xoxd_search import default_engine as xoxd_default_engine
from xoxd_search import addons as xoxd_addons
from xoxd_search import site_meta as xoxd_site_meta
from xoxd_search import pilot as xoxd_pilot
from xoxd_search import gftb as xoxd_gftb
from xoxd_search import widget as xoxd_widget
from xoxd_search import tool_page as xoxd_tool_page
from searx import favicons

from searx.valkeydb import initialize as valkey_initialize
import searx.valkeydb
from searx.sxng_locales import sxng_locales
import searx.search
from searx.network import stream as http_stream, set_context_network_name


logger = logger.getChild('webapp')

warnings.simplefilter("always")

# about static
logger.debug('static directory is %s', settings['ui']['static_path'])

# about templates
logger.debug('templates directory is %s', settings['ui']['templates_path'])
default_theme = settings['ui']['default_theme']
templates_path = settings['ui']['templates_path']
themes = get_themes(templates_path)
result_templates = get_result_templates(templates_path)

STATS_SORT_PARAMETERS = {
    'name': (False, 'name', ''),
    'score': (True, 'score_per_result', 0),
    'result_count': (True, 'result_count', 0),
    'time': (False, 'total', 0),
    'reliability': (False, 'reliability', 100),
}

# Flask app
app = Flask(__name__, static_folder=None, template_folder=templates_path)

app.jinja_env.trim_blocks = True
app.jinja_env.lstrip_blocks = True
app.jinja_env.add_extension('jinja2.ext.loopcontrols')  # pylint: disable=no-member
app.jinja_env.filters['group_engines_in_tab'] = group_engines_in_tab  # pylint: disable=no-member
app.secret_key = settings['server']['secret_key']


def get_locale():
    locale = localeselector()
    logger.debug("%s uses locale `%s`", urllib.parse.quote(sxng_request.url), locale)
    return locale


babel = Babel(app, locale_selector=get_locale)


def _get_browser_language(req, lang_list):
    client = ClientPref.from_http_request(req)
    locale = match_locale(client.locale_tag, lang_list, fallback='en')
    return locale


def _get_locale_rfc5646(locale):
    """Get locale name for <html lang="...">
    Chrom* browsers don't detect the language when there is a subtag (ie a territory).
    For example "zh-TW" is detected but not "zh-Hant-TW".
    This function returns a locale without the subtag.
    """
    parts = locale.split('-')
    if len(parts) == 1:
        # A bare language is its own tag: "en", not "en-EN".
        return parts[0].lower()
    return parts[0].lower() + '-' + parts[-1].upper()


# code-highlighter
@app.template_filter('code_highlighter')
def code_highlighter(codelines, language=None, hl_lines=None, strip_whitespace=True, strip_new_lines=True):
    if not language:
        language = 'text'

    try:
        lexer = get_lexer_by_name(language, stripall=strip_whitespace, stripnl=strip_new_lines)

    except Exception as e:  # pylint: disable=broad-except
        logger.warning("pygments lexer: %s " % e)
        # if lexer is not found, using default one
        lexer = get_lexer_by_name('text', stripall=strip_whitespace, stripnl=strip_new_lines)

    html_code = ''
    tmp_code = ''
    last_line = None
    line_code_start = None

    def offset_hl_lines(hl_lines, start):
        """
        hl_lines in pygments are expected to be relative to the input
        """
        if hl_lines is None:
            return None

        return [line - start + 1 for line in hl_lines]

    # parse lines
    for line, code in codelines:
        if not last_line:
            line_code_start = line

        # new codeblock is detected
        if last_line is not None and last_line + 1 != line:

            # highlight last codepart
            formatter = HtmlFormatter(
                linenos='inline',
                linenostart=line_code_start,
                cssclass="code-highlight",
                hl_lines=offset_hl_lines(hl_lines, line_code_start),
            )
            html_code = html_code + highlight(tmp_code, lexer, formatter)

            # reset conditions for next codepart
            tmp_code = ''
            line_code_start = line

        # add codepart
        tmp_code += code + '\n'

        # update line
        last_line = line

    # highlight last codepart
    formatter = HtmlFormatter(
        linenos='inline',
        linenostart=line_code_start,
        cssclass="code-highlight",
        hl_lines=offset_hl_lines(hl_lines, line_code_start),
    )
    html_code = html_code + highlight(tmp_code, lexer, formatter)

    return html_code


def get_result_template(theme_name: str, template_name: str):
    themed_path = theme_name + '/result_templates/' + template_name
    if themed_path in result_templates:
        return themed_path
    return 'result_templates/' + template_name


_STATIC_FILES: list[str] = []


def custom_url_for(endpoint: str, **values):
    global _STATIC_FILES  # pylint: disable=global-statement
    if not _STATIC_FILES:
        _STATIC_FILES = webutils.get_static_file_list()

    # handled by WhiteNoise
    if endpoint == "static" and values.get("filename"):

        # We need to verify the "filename" argument: in the jinja templates
        # there could be call like:
        #     url_for('static', filename='img/favicon.png')
        # which should map to:
        #     static/themes/<theme_name>/img/favicon.png

        arg_filename = values["filename"]
        if arg_filename not in _STATIC_FILES:
            # try file in the current theme
            theme_name = sxng_request.preferences.get_value("theme")
            theme_filename = f"themes/{theme_name}/{arg_filename}"
            if theme_filename in _STATIC_FILES:
                values["filename"] = theme_filename

        app_prefix = url_for("index")
        return f"{app_prefix}static/{values['filename']}"

    if endpoint == "info" and "locale" not in values:

        # We need to verify the "locale" argument: in the jinja templates there
        # could be call like:
        #     url_for('info', pagename='about')
        # which should map to:
        #     info/<locale>/about

        locale = sxng_request.preferences.get_value("locale")
        if infopage.INFO_PAGES.get_page(values["pagename"], locale) is None:
            locale = infopage.INFO_PAGES.locale_default
        values["locale"] = locale

    return url_for(endpoint, **values)


def image_proxify(url: str):
    if not url:
        return url

    if url.startswith('//'):
        url = 'https:' + url

    if not sxng_request.preferences.get_value('image_proxy'):
        return url

    if url.startswith('data:image/'):
        # 50 is an arbitrary number to get only the beginning of the image.
        partial_base64 = url[len('data:image/') : 50].split(';')
        if (
            len(partial_base64) == 2
            and partial_base64[0] in ['gif', 'png', 'jpeg', 'pjpeg', 'webp', 'tiff', 'bmp']
            and partial_base64[1].startswith('base64,')
        ):
            return url
        return None

    h = new_hmac(settings['server']['secret_key'], url.encode())

    return '{0}?{1}'.format(url_for('image_proxy'), urlencode(dict(url=url.encode(), h=h)))


def get_translations():
    return {
        # when there is autocompletion
        'no_item_found': gettext('No item found'),
        # /preferences: the source of the engine description (wikipedata, wikidata, website)
        'Source': gettext('Source'),
        # infinite scroll
        'error_loading_next_page': gettext('Error loading the next page'),
    }


def get_enabled_categories(category_names: typing.Iterable[str]):
    """The categories in ``category_names```for which there is no active engine
    are filtered out and a reduced list is returned."""

    enabled_engines = [item[0] for item in sxng_request.preferences.engines.get_enabled()]
    enabled_categories = set()
    for engine_name in enabled_engines:
        enabled_categories.update(engines[engine_name].categories)
    return [x for x in category_names if x in enabled_categories]


def get_pretty_url(parsed_url: urllib.parse.ParseResult):
    url_formatting_pref = sxng_request.preferences.get_value('url_formatting')

    if url_formatting_pref == 'full':
        return [parsed_url.geturl()]

    if url_formatting_pref == 'host':
        return [parsed_url.netloc]

    path = parsed_url.path
    path = path[:-1] if len(path) > 0 and path[-1] == '/' else path
    path = unquote(path.replace("/", " › "))

    # Keep the query argument for URLs like:
    # - 'http://example.org?/foo/bar' --> parsed_url.query is 'foo/bar'
    query_args: list[tuple[str, str]] = list(urllib.parse.parse_qsl(parsed_url.query))
    if not query_args and parsed_url.query:
        path += (" › .." if len(parsed_url.query) > 24 else " › ") + parsed_url.query[-24:]
    return [parsed_url.scheme + "://" + parsed_url.netloc, path]


def get_client_settings():
    req_pref = sxng_request.preferences
    return {
        'plugins': req_pref.plugins.get_enabled(),
        'autocomplete': req_pref.get_value('autocomplete'),
        'autocomplete_min': get_setting('search.autocomplete_min'),
        'method': req_pref.get_value('method'),
        'translations': get_translations(),
        'search_on_category_select': req_pref.get_value('search_on_category_select'),
        'hotkeys': req_pref.get_value('hotkeys'),
        'url_formatting': req_pref.get_value('url_formatting'),
        'theme_static_path': custom_url_for('static', filename='themes/simple'),
        'results_on_new_tab': req_pref.get_value('results_on_new_tab'),
        'favicon_resolver': req_pref.get_value('favicon_resolver'),
        'query_in_title': req_pref.get_value('query_in_title'),
        'safesearch': req_pref.get_value('safesearch'),
        'theme': req_pref.get_value('theme'),
        'doi_resolver': get_doi_resolver(),
    }


def render(template_name: str, **kwargs):
    # values from the preferences
    # pylint: disable=too-many-statements
    client_settings = get_client_settings()
    kwargs['client_settings'] = base64.b64encode(json.dumps(client_settings).encode('utf-8')).decode('utf-8')
    kwargs['preferences'] = sxng_request.preferences
    kwargs.update(client_settings)

    # values from the HTTP requests
    kwargs['endpoint'] = 'results' if 'q' in kwargs else sxng_request.endpoint
    kwargs['cookies'] = sxng_request.cookies
    kwargs['errors'] = sxng_request.errors
    kwargs['link_token'] = link_token.get_token()

    kwargs['categories_as_tabs'] = list(settings['categories_as_tabs'].keys())
    kwargs['categories'] = get_enabled_categories(settings['categories_as_tabs'].keys())
    kwargs['DEFAULT_CATEGORY'] = DEFAULT_CATEGORY

    # i18n
    kwargs['sxng_locales'] = [l for l in sxng_locales if l[0] in settings['search']['languages']]

    locale = sxng_request.preferences.get_value('locale')
    kwargs['locale_rfc5646'] = _get_locale_rfc5646(locale)

    if locale in RTL_LOCALES and 'rtl' not in kwargs:
        kwargs['rtl'] = True

    if 'current_language' not in kwargs:
        kwargs['current_language'] = parse_lang(sxng_request.preferences, {}, RawTextQuery('', []))
        # A form the visitor has not set a language on sends "auto" in place of
        # the deploy default. webadapter maps "auto" to the browser's
        # Accept-Language tag, or to "all" with no header. Nothing here detects
        # the query's language: a Somali query from an en-US browser runs as en-US.
        # The settings page also shows "auto" then, and saving it stores "auto".
        if not getattr(sxng_request, 'xoxd_language_chosen', True) and 'language' not in sxng_request.preferences.cfg.lock:
            kwargs['current_language'] = 'auto'

    # values from settings
    kwargs['search_formats'] = [x for x in settings['search']['formats'] if x != 'html']
    # The tab title and the wordmark show Jess's name (TIN-8889 edc04c4a),
    # whatever the deploy's settings call the instance.
    kwargs['instance_name'] = XOXD_PAGE_STRINGS['DISPLAY_NAME']
    kwargs['searxng_version'] = VERSION_STRING
    kwargs['searxng_git_url'] = GIT_URL
    kwargs['enable_metrics'] = get_setting('general.enable_metrics')
    kwargs['get_setting'] = get_setting
    # The brand lines a template may render (xoxd_search/brand.py PAGE_STRINGS).
    kwargs['xoxd_brand'] = XOXD_PAGE_STRINGS
    # The OpenSearch ShortName: the <link rel="search"> title must match it
    # (xoxd_search/default_engine.py, TIN-9053).
    kwargs['xoxd_engine_name'] = xoxd_default_engine.SHORT_NAME
    kwargs['xoxd_engine_links'] = xoxd_default_engine.links(locale)
    # The chamber and city marks (xoxd_search/marks.py, TIN-9053): the home
    # page shows them, the About page credits them.
    kwargs['xoxd_marks'] = XOXD_MARKS
    kwargs['xoxd_not_affiliated'] = XOXD_NOT_AFFILIATED
    # The home page stage (xoxd_search/stage.py, TIN-9053): its words in the
    # interface locale and the interface locales its translate control offers.
    # Every render of index.html needs them, whatever the endpoint: /search
    # with no query and index_error render it from the search endpoint.
    if template_name == 'index.html':
        kwargs['xoxd_stage'] = xoxd_stage_context(
            locale,
            sxng_request.preferences.key_value_settings['locale'].choices,
            'locale' in sxng_request.preferences.cfg.lock,
        )
    # The pilot banner on the home page and the result page, until the
    # visitor closes it, and the translator and feedback links
    # (xoxd_search/pilot.py, TIN-8889).
    kwargs['xoxd_links'] = xoxd_pilot.links(locale)
    if template_name == 'index.html' or kwargs['endpoint'] == 'results':
        back = sxng_request.full_path if sxng_request.method == 'GET' else '/'
        kwargs['xoxd_pilot'] = xoxd_pilot.banner(locale, sxng_request.cookies, back.rstrip('?'))
    kwargs['get_pretty_url'] = get_pretty_url
    # The description and share tags of every page (xoxd_search/site_meta.py,
    # TIN-9053). base_url has no query string, and a result page shares the
    # home page, so no tag carries the visitor's query.
    index_url = url_for('index', _external=True)
    kwargs['xoxd_share'] = xoxd_site_meta.share(
        kwargs['endpoint'],
        sxng_request.base_url,
        index_url,
        urllib.parse.urljoin(index_url, custom_url_for('static', filename=xoxd_site_meta.SHARE_IMAGE)),
    )

    # values from settings: donation_url
    donation_url = get_setting('general.donation_url')
    if donation_url is True:
        donation_url = custom_url_for('info', pagename='donate')
    kwargs['donation_url'] = donation_url

    # helpers to create links to other pages
    kwargs['url_for'] = custom_url_for  # override url_for function in templates
    kwargs['image_proxify'] = image_proxify
    kwargs['favicon_url'] = favicons.favicon_url
    kwargs['cache_url'] = settings['ui']['cache_url']
    kwargs['get_result_template'] = get_result_template
    kwargs['opensearch_url'] = (
        url_for('opensearch')
        + '?'
        + urlencode(
            {
                'method': sxng_request.preferences.get_value('method'),
                'autocomplete': sxng_request.preferences.get_value('autocomplete'),
            }
        )
    )
    kwargs['urlparse'] = urlparse

    start_time = default_timer()
    result = render_template('{}/{}'.format(kwargs['theme'], template_name), **kwargs)
    sxng_request.render_time += default_timer() - start_time  # pylint: disable=assigning-non-slot

    return result


@app.before_request
def pre_request():
    sxng_request.start_time = default_timer()  # pylint: disable=assigning-non-slot
    sxng_request.render_time = 0  # pylint: disable=assigning-non-slot
    sxng_request.timings = []  # pylint: disable=assigning-non-slot
    sxng_request.errors = []  # pylint: disable=assigning-non-slot

    client_pref = ClientPref.from_http_request(sxng_request)
    # pylint: disable=redefined-outer-name
    preferences = Preferences(themes, list(categories.keys()), engines, searx.plugins.STORAGE, client_pref)

    user_agent = sxng_request.headers.get('User-Agent', '').lower()
    if 'webkit' in user_agent and 'android' in user_agent:
        preferences.key_value_settings['method'].value = 'GET'
    sxng_request.preferences = preferences  # pylint: disable=assigning-non-slot

    # The visitor chose a search language only by a saved setting, a settings
    # link or a language field on this request. render() sends "auto" otherwise.
    sxng_request.xoxd_language_chosen = (  # pylint: disable=assigning-non-slot
        'language' in sxng_request.cookies
        or 'language' in sxng_request.form
        or 'language' in sxng_request.args
        or 'preferences' in sxng_request.form
        or 'preferences' in sxng_request.args
    )

    try:
        preferences.parse_dict(sxng_request.cookies)

    except Exception as e:  # pylint: disable=broad-except
        logger.exception(e, exc_info=True)
        sxng_request.errors.append(gettext('Invalid settings, please edit your preferences'))

    # merge GET, POST vars
    # HINT request.form is of type werkzeug.datastructures.ImmutableMultiDict
    sxng_request.form = dict(sxng_request.form.items())  # type: ignore
    for k, v in sxng_request.args.items():
        if k not in sxng_request.form:
            sxng_request.form[k] = v

    try:
        if sxng_request.form.get('preferences'):
            preferences.parse_encoded_data(sxng_request.form['preferences'])
        else:
            preferences.parse_dict(sxng_request.form)
    except Exception as e:  # pylint: disable=broad-except
        logger.exception(e, exc_info=True)
        sxng_request.errors.append(gettext('Invalid settings'))

    # language is defined neither in settings nor in preferences
    # use browser headers
    if not preferences.get_value("language"):
        language = _get_browser_language(sxng_request, settings['search']['languages'])
        preferences.parse_dict({"language": language})
        logger.debug('set language %s (from browser)', preferences.get_value("language"))

    # UI locale is defined neither in settings nor in preferences
    # use browser headers
    if not preferences.get_value("locale"):
        locale = _get_browser_language(sxng_request, LOCALE_NAMES.keys())
        preferences.parse_dict({"locale": locale})
        logger.debug('set locale %s (from browser)', preferences.get_value("locale"))

    # request.user_plugins
    sxng_request.user_plugins = []  # pylint: disable=assigning-non-slot
    allowed_plugins = preferences.plugins.get_enabled()
    disabled_plugins = preferences.plugins.get_disabled()
    for plugin in searx.plugins.STORAGE:
        if (plugin.id not in disabled_plugins) or plugin.id in allowed_plugins:
            sxng_request.user_plugins.append(plugin.id)


@app.after_request
def add_default_headers(response: flask.Response):
    # set default http headers
    for header, value in settings['server']['default_http_headers'].items():
        if header in response.headers:
            continue
        response.headers[header] = value
    return response


@app.after_request
def post_request(response: flask.Response):
    total_time = default_timer() - sxng_request.start_time
    timings_all = [
        'total;dur=' + str(round(total_time * 1000, 3)),
        'render;dur=' + str(round(sxng_request.render_time * 1000, 3)),
    ]
    if len(sxng_request.timings) > 0:
        timings = sorted(sxng_request.timings, key=lambda t: t.total)
        timings_total = [
            'total_' + str(i) + '_' + t.engine + ';dur=' + str(round(t.total * 1000, 3)) for i, t in enumerate(timings)
        ]
        timings_load = [
            'load_' + str(i) + '_' + t.engine + ';dur=' + str(round(t.load * 1000, 3))
            for i, t in enumerate(timings)
            if t.load
        ]
        timings_all = timings_all + timings_total + timings_load
    response.headers.add('Server-Timing', ', '.join(timings_all))
    return response


def index_error(output_format: str, error_message: str):
    if output_format == 'json':
        return Response(json.dumps({'error': error_message}), mimetype='application/json')
    if output_format == 'csv':
        response = Response('', mimetype='application/csv')
        cont_disp = 'attachment;Filename=searx.csv'
        response.headers.add('Content-Disposition', cont_disp)
        return response

    if output_format == 'rss':
        response_rss = render(
            'opensearch_response_rss.xml',
            results=[],
            q=sxng_request.form['q'] if 'q' in sxng_request.form else '',
            error_message=error_message,
        )
        return Response(response_rss, mimetype='text/xml')

    # html
    sxng_request.errors.append(gettext('search error'))
    return render(
        # fmt: off
        'index.html',
        selected_categories=get_selected_categories(sxng_request.preferences, sxng_request.form),
        # fmt: on
    )


@app.route('/', methods=['GET', 'POST'])
def index():
    """Render index page."""

    # redirect to search if there's a query in the request
    if sxng_request.form.get('q'):
        query = ('?' + sxng_request.query_string.decode()) if sxng_request.query_string else ''
        return redirect(url_for('search') + query, 308)

    return _render_index()


def _render_index():
    """The home page as a visitor gets it; /readyz renders it too."""
    return render(
        # fmt: off
        'index.html',
        selected_categories=get_selected_categories(sxng_request.preferences, sxng_request.form),
        current_locale = sxng_request.preferences.get_value("locale"),
        # fmt: on
    )


@app.route('/healthz', methods=['GET'])
def health():
    """The process is up. The Kubernetes probes read it. It checks nothing else."""
    return Response('OK', mimetype='text/plain')


@app.route('/readyz', methods=['GET'])
def readyz():
    """The pages render (TIN-9053). This request has passed the same
    before-request hooks as a visitor's, except that the limiter lets it
    pass as it does /healthz (searx.limiter.HEALTH_PATHS). It then renders
    the home page through _render_index(), the code of GET /. 200 and body
    OK when that gives a non-empty page, else 503 and body NOT READY with
    the exception class.

    It starts no search and asks no engine, no PostgreSQL and no embed
    gateway. It does ask Valkey for the link token, as every page does, so a
    hung Valkey costs it the client's timeout once per retry pause. With
    Valkey down the pages render, and so this answers 200."""
    headers = {'Cache-Control': 'no-store'}
    try:
        page = _render_index()
        ok = isinstance(page, str) and '</html>' in page
        reason = '' if ok else 'empty page'
    except Exception as exc:  # pylint: disable=broad-except
        logger.exception('readyz: the home page did not render')
        ok, reason = False, exc.__class__.__name__
    if ok:
        return Response('OK', mimetype='text/plain', headers=headers)
    return Response(f'NOT READY {reason}', status=503, mimetype='text/plain', headers=headers)


@app.route('/client<token>.css', methods=['GET', 'POST'])
def client_token(token=None):
    link_token.ping(sxng_request, token)
    return Response('', mimetype='text/css', headers={"Cache-Control": "no-store, max-age=0"})


@app.route('/rss.xsl', methods=['GET', 'POST'])
def rss_xsl():
    return render_template(
        f"{sxng_request.preferences.get_value('theme')}/rss.xsl",
        url_for=custom_url_for,
    )


@app.route('/search', methods=['GET', 'POST'])
def search():
    """Search query in q and return results.

    Supported outputs: html, json, csv, rss.
    """
    # pylint: disable=too-many-locals, too-many-return-statements, too-many-branches
    # pylint: disable=too-many-statements

    # output_format
    output_format = sxng_request.form.get('format', 'html')
    if output_format not in OUTPUT_FORMATS:
        output_format = 'html'

    if output_format not in settings['search']['formats']:
        flask.abort(403)

    # check if there is query (not None and not an empty string)
    if not sxng_request.form.get('q'):
        if output_format == 'html':
            return render(
                # fmt: off
                'index.html',
                selected_categories=get_selected_categories(sxng_request.preferences, sxng_request.form),
                # fmt: on
            )
        return index_error(output_format, 'No query'), 400

    # search
    search_query = None
    raw_text_query = None
    result_container = None
    sse_session_id = None
    try:
        search_query, raw_text_query, _, _, selected_locale = get_search_query_from_webapp(
            sxng_request.preferences, sxng_request.form
        )
        search_obj = searx.search.SearchWithPlugins(search_query, sxng_request, sxng_request.user_plugins)

        # Two-phase search for HTML (fast engines first, slow engines report
        # over SSE) only when XOXD_TWO_PHASE_HTML is on. The standard search
        # runs every engine once and keeps every result.
        if output_format == 'html' and xoxd_runtime.config().two_phase_html:
            _, sse_session_id = search_obj.search_two_phase()
            result_container = search_obj.finish()
        else:
            result_container = search_obj.search()

    except SearxParameterException as e:
        logger.exception('search error: SearxParameterException')
        return index_error(output_format, e.message), 400
    except Exception as e:  # pylint: disable=broad-except
        logger.exception(e, exc_info=True)
        return index_error(output_format, gettext('search error')), 500

    # 1. check if the result is a redirect for an external bang
    if result_container.redirect_url:
        return redirect(result_container.redirect_url)

    # 2. add Server-Timing header for measuring performance characteristics of
    # web applications
    sxng_request.timings = result_container.get_timings()  # pylint: disable=assigning-non-slot

    # 3. formats without a template

    if output_format == 'json':

        response = webutils.get_json_response(search_query, result_container)
        return Response(response, mimetype='application/json')

    if output_format == 'csv':

        csv = webutils.CSVWriter(StringIO())
        webutils.write_csv_response(csv, result_container)
        csv.stream.seek(0)

        response = Response(csv.stream.read(), mimetype='application/csv')
        cont_disp = 'attachment;Filename=searx_-_{0}.csv'.format(search_query.query)
        response.headers.add('Content-Disposition', cont_disp)
        return response

    # 4. formats rendered by a template / RSS & HTML

    current_template = None
    previous_result = None

    results = result_container.get_ordered_results()

    if search_query.redirect_to_first_result and results:
        return redirect(results[0]['url'], 302)

    for result in results:
        if output_format == 'html':
            if 'content' in result and result['content']:
                result['content'] = highlight_content(escape(result['content'][:1024]), search_query.query)
            if 'title' in result and result['title']:
                result['title'] = highlight_content(escape(result['title'] or ''), search_query.query)

        # set result['open_group'] = True when the template changes from the previous result
        # set result['close_group'] = True when the template changes on the next result
        if current_template != result.template:
            result.open_group = True
            if previous_result:
                previous_result.close_group = True  # pylint: disable=unsupported-assignment-operation
        current_template = result.template
        previous_result = result

    if previous_result:
        previous_result.close_group = True

    # 4.a RSS

    if output_format == 'rss':
        response_rss = render(
            'opensearch_response_rss.xml',
            results=results,
            q=sxng_request.form['q'],
        )
        return Response(response_rss, mimetype='text/xml')

    # 4.b HTML

    # suggestions: use RawTextQuery to get the suggestion URLs with the same bang
    suggestion_urls = list(
        map(
            lambda suggestion: {'url': raw_text_query.changeQuery(suggestion).getFullQuery(), 'title': suggestion},
            result_container.suggestions,
        )
    )

    correction_urls = list(
        map(
            lambda correction: {'url': raw_text_query.changeQuery(correction).getFullQuery(), 'title': correction},
            result_container.corrections,
        )
    )

    # engine_timings: get engine response times sorted from slowest to fastest
    engine_timings = sorted(result_container.get_timings(), reverse=True, key=lambda e: e.total)
    max_response_time = engine_timings[0].total if engine_timings else None
    engine_timings_pairs = [(timing.engine, timing.total) for timing in engine_timings]

    # search_query.lang contains the user choice (all, auto, en, ...)
    # when the user choice is "auto", search.search_query.lang contains the detected language
    # otherwise it is equals to search_query.lang
    return render(
        # fmt: off
        'results.html',
        results = results,
        q=sxng_request.form['q'],
        selected_categories = search_query.categories,
        pageno = search_query.pageno,
        time_range = search_query.time_range or '',
        suggestions = suggestion_urls,
        answers = result_container.answers,
        corrections = correction_urls,
        infoboxes = result_container.infoboxes,
        engine_data = result_container.engine_data,
        paging = result_container.paging,
        unresponsive_engines = webutils.get_translated_errors(
            result_container.unresponsive_engines
        ),
        xoxd_engines_notice = xoxd_engines_notice(
            len({e.engine for e in result_container.unresponsive_engines}),
            len({e.name for e in search_query.engineref_list}),
        ) if result_container.unresponsive_engines else '',
        current_locale = sxng_request.preferences.get_value("locale"),
        current_language = selected_locale,
        search_language = match_locale(
            search_obj.search_query.lang,
            settings['search']['languages'],
            fallback=sxng_request.preferences.get_value("language")
        ),
        timeout_limit = sxng_request.form.get('timeout_limit', None),
        timings = engine_timings_pairs,
        max_response_time = max_response_time,
        sse_session_id = sse_session_id,
        # fmt: on
    )


@app.route('/search/stream', methods=['GET'])
def search_stream():
    """SSE endpoint for progressive result delivery.

    Returns Server-Sent Events as slow engines complete their searches.
    Consumed by native EventSource on the client to append results incrementally.
    """
    from searx import stream as sse_stream

    session_id = sxng_request.args.get('session')
    if not session_id:
        return Response("event: error\ndata: missing session parameter\n\n",
                        mimetype='text/event-stream', status=400)

    session = sse_stream.get_session(session_id)
    if session is None:
        return Response("event: error\ndata: session not found\n\n",
                        mimetype='text/event-stream', status=404)

    def generate():
        yield from sse_stream.stream_results(session_id)

    response = Response(
        stream_with_context(generate()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',  # Disable nginx buffering
            'Connection': 'keep-alive',
        }
    )
    return response


@app.route('/suggest', methods=['GET'])
def suggest():
    """Fast typeahead from cached queries and their bge-m3 neighbours.

    No autocomplete backend is called, so the answer comes from Valkey or one
    PostgreSQL round trip (plus one embedding call for four or more
    characters). The client asks after a short debounce and the slower
    ``/autocompleter`` merge replaces the list when it arrives."""
    text = sxng_request.args.get('q', '')[:200]
    items = []
    try:
        valkey = searx.valkeydb.client()
        # A visitor who turned autocomplete off gets nothing, and no work is done.
        if sxng_request.preferences.get_value('autocomplete') and valkey is not None:
            # Each miss in Valkey can cost one bge-m3 call on the shared switch.
            if not xoxd_runtime.suggest_allowed(valkey, sxng_request.remote_addr):
                return Response(
                    xoxd_opensearch_reply(text, []),
                    status=429,
                    mimetype='application/x-suggestions+json',
                    headers={'Retry-After': '60', 'Cache-Control': 'no-store'},
                )
            sxng_locale = sxng_request.preferences.get_value('language')
            safesearch = int(sxng_request.preferences.get_value('safesearch') or 0)
            items = xoxd_runtime.suggester(valkey).suggest(text, sxng_locale, safesearch)
    except Exception as exc:  # pylint: disable=broad-except
        # TIN-9053: the typeahead answers with no words, never a 500.
        logger.warning('suggest failed: %s', exc.__class__.__name__)
        items = []
    response = Response(xoxd_opensearch_reply(text, items), mimetype='application/x-suggestions+json')
    response.headers['Cache-Control'] = 'private, max-age=30'
    return response


@app.route('/about', methods=['GET'])
def about():
    """Redirect to about page"""
    # custom_url_for is going to add the locale
    return redirect(custom_url_for('info', pagename='about'))


@app.route('/info/<locale>/<pagename>', methods=['GET'])
def info(pagename, locale):
    """Render page of online user documentation"""
    page = infopage.INFO_PAGES.get_page(pagename, locale)
    if page is None:
        flask.abort(404)

    user_locale = sxng_request.preferences.get_value('locale')
    return render(
        'info.html',
        all_pages=infopage.INFO_PAGES.iter_pages(user_locale, fallback_to_default=True),
        active_page=page,
        active_pagename=pagename,
    )


@app.route('/default-search', methods=['GET'])
def default_search():
    """Make this your search engine: one guide per browser (TIN-9053). The
    extension buttons show only when XOXD_FIREFOX_ADDON_URL or
    XOXD_CHROME_EXTENSION_URL names its store page."""
    return render(
        'default_search.html',
        xoxd_engine=xoxd_default_engine.context(
            sxng_request.preferences.get_value('locale'), url_for('index', _external=True)
        ),
    )


@app.route('/feedback', methods=['GET'])
def xoxd_feedback():
    """The pilot feedback form (xoxd_search/pilot.py, TIN-8889). The browser
    posts it to the xoxd.ai form handler; this route only renders it."""
    return render(
        'feedback.html',
        xoxd_feedback=xoxd_pilot.feedback(
            sxng_request.preferences.get_value('locale'), sxng_request.args.get('tool', 'search')
        ),
    )


@app.route('/pilot/close', methods=['POST'])
def xoxd_pilot_close():
    """Close the pilot banner with scripts off: set the cookie and go back to
    the page, a path on this site or the home page."""
    response = flask.redirect(xoxd_pilot.safe_next(sxng_request.form.get('next', '/')), code=303)
    response.set_cookie(
        xoxd_pilot.COOKIE,
        xoxd_pilot.COOKIE_VALUE,
        max_age=xoxd_pilot.COOKIE_MAX_AGE,
        path='/',
        samesite='Lax',
        secure=sxng_request.scheme == 'https',
    )
    return response


@app.route('/addons/firefox/<name>', methods=['GET'])
def xoxd_firefox_addon(name):
    """The self-hosted Firefox add-on (TIN-9053): the signed .xpi as
    application/x-xpinstall, so Firefox offers to install it, and
    updates.json, built from the signed files present. With none, 404."""
    found = xoxd_addons.serve(name, xoxd_addons.addon_dir())
    if found is None:
        return Response('Not Found', status=404, mimetype='text/plain')
    body, mimetype, cache = found
    return Response(response=body, status=200, mimetype=mimetype, headers={'Cache-Control': cache})


@app.route('/widget/<name>', methods=['GET'])
def xoxd_widget_asset(name):
    """The site search widget's script and stylesheet (xoxd_search/widget.py,
    TIN-8889). Any other name is 404."""
    found = xoxd_widget.asset(name)
    if found is None:
        return Response('Not Found', status=404, mimetype='text/plain')
    body, mimetype, headers = found
    return Response(response=body, status=200, mimetype=mimetype, headers=headers)


# Reader: the club site (gftb-site) reads this JSON from the browser. Change
# the body by adding keys only, and announce it before merge. A key that must
# change meaning gets a new path. tests/test_widget.py pins it (TIN-8889).
@app.route('/widget/gftb/search', methods=['GET', 'OPTIONS'])
def xoxd_widget_search():
    """The widget's JSON: pages of the gftb index alone, with CORS for
    XOXD_GFTB_WIDGET_ORIGIN only. No cookie, no log line, no stored row."""
    allowed = xoxd_runtime.config().gftb_widget_origin
    origin = sxng_request.headers.get('Origin', '')
    if sxng_request.method == 'OPTIONS':
        status, headers = xoxd_widget.preflight(
            origin, sxng_request.headers.get('Access-Control-Request-Method', ''), allowed
        )
        return Response('', status=status, headers=headers)
    status, body, headers = xoxd_widget.search_reply(
        sxng_request.args.get('q', ''), origin, allowed, xoxd_gftb.INDEX.index
    )
    return Response(response=body, status=status, mimetype='application/json', headers=headers)


@app.route('/gftb-search', methods=['GET'])
def xoxd_gftb_search_page():
    """The public site search page for the Great Falls Tool Bus
    (xoxd_search/tool_page.py, TIN-8889). Its own stylesheet and the element's
    script only, under a Content-Security-Policy that allows no inline code."""
    body, mimetype, headers = xoxd_tool_page.page()
    return Response(response=body, status=200, mimetype=mimetype, headers=headers)


@app.route('/gftb-search.css', methods=['GET'])
def xoxd_gftb_search_style():
    """The stylesheet of the site search page."""
    body, mimetype, headers = xoxd_tool_page.style()
    return Response(response=body, status=200, mimetype=mimetype, headers=headers)


@app.route('/autocompleter', methods=['GET'])
def autocompleter():
    """Return autocompleter results"""

    # run autocompleter
    results = []

    # set blocked engines
    disabled_engines = sxng_request.preferences.engines.get_disabled()

    # parse query
    raw_text_query = RawTextQuery(sxng_request.form.get('q', ''), disabled_engines)
    sug_prefix = raw_text_query.getQuery()

    for obj in searx.answerers.STORAGE.ask(sug_prefix):
        if isinstance(obj, Answer):
            results.append(obj.answer)

    # normal autocompletion results only appear if no inner results returned
    # and there is a query part
    if len(raw_text_query.autocomplete_list) == 0 and len(sug_prefix) > 0:

        # get SearXNG's locale and autocomplete backend from cookie
        sxng_locale = sxng_request.preferences.get_value('language')
        backend_name = sxng_request.preferences.get_value('autocomplete')
        safesearch = int(sxng_request.preferences.get_value('safesearch') or 0)

        # cached queries first, then the autocomplete backend, then bge-m3
        # neighbours (xoxd_search.suggest); Valkey keeps the merged list. The
        # merge shares the /suggest rate limit; over it, or without an
        # autocomplete backend chosen, the xoxd sources are skipped.
        merged = []
        try:
            valkey = searx.valkeydb.client()
            if backend_name and xoxd_runtime.suggest_allowed(valkey, sxng_request.remote_addr):
                merged = xoxd_runtime.suggester(valkey).suggest(
                    sug_prefix,
                    sxng_locale,
                    safesearch,
                    upstream=lambda text, locale: search_autocomplete(backend_name, text, locale),
                )
            elif backend_name:
                merged = search_autocomplete(backend_name, sug_prefix, sxng_locale)
            if not merged and backend_name and not xoxd_runtime.config().suggest_enabled:
                merged = search_autocomplete(backend_name, sug_prefix, sxng_locale)
            merged = [m for m in merged if isinstance(m, str)]
        except Exception as exc:  # pylint: disable=broad-except
            # TIN-9053: any backend or Valkey failure gives no words, never a 500.
            logger.warning('autocompleter failed: %s', exc.__class__.__name__)
            merged = []

        for result in merged:
            # attention: this loop will change raw_text_query object and this is
            # the reason why the sug_prefix was stored before (see above)
            if result != sug_prefix:
                results.append(raw_text_query.changeQuery(result).getFullQuery())

    if len(raw_text_query.autocomplete_list) > 0:
        for autocomplete_text in raw_text_query.autocomplete_list:
            results.append(raw_text_query.get_autocomplete_full_query(autocomplete_text))

    if sxng_request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        # the suggestion request comes from the searx search form
        suggestions = json.dumps(results)
        mimetype = 'application/json'
    else:
        # the suggestion request comes from browser's URL bar
        relevances = {
            'google:suggestrelevance': [600 - i for i in range(len(results))]
        }  # chromium only shows 3 suggestions unless we attach relevances
        suggestions = json.dumps([sug_prefix, results, [], [], relevances])
        mimetype = 'application/x-suggestions+json'

    return Response(suggestions, mimetype=mimetype)


@app.route('/preferences', methods=['GET', 'POST'])
def preferences():
    """Render preferences page && save user preferences"""

    # pylint: disable=too-many-locals, too-many-return-statements, too-many-branches
    # pylint: disable=too-many-statements

    # save preferences using the link the /preferences?preferences=...
    if sxng_request.args.get('preferences') or sxng_request.form.get('preferences'):
        # if preferences_preview_only is 'true', the prefs from the 'preferences' query are
        # shown in the settings page, but they're not applied unless the user presses 'save'
        if sxng_request.args.get('preferences_preview_only') != 'true':
            resp = make_response(redirect(url_for('index', _external=True)))
            return sxng_request.preferences.save(resp)

    # save preferences
    if sxng_request.method == 'POST':
        resp = make_response(redirect(url_for('index', _external=True)))
        try:
            sxng_request.preferences.parse_form(sxng_request.form)
        except ValidationException:
            sxng_request.errors.append(gettext('Invalid settings, please edit your preferences'))
            return resp
        return sxng_request.preferences.save(resp)

    # render preferences
    image_proxy = sxng_request.preferences.get_value('image_proxy')  # pylint: disable=redefined-outer-name
    disabled_engines = sxng_request.preferences.engines.get_disabled()
    allowed_plugins = sxng_request.preferences.plugins.get_enabled()

    # stats for preferences page
    filtered_engines = dict(filter(lambda kv: sxng_request.preferences.validate_token(kv[1]), engines.items()))

    engines_by_category = {}

    for c in categories:  # pylint: disable=consider-using-dict-items
        engines_by_category[c] = [e for e in categories[c] if e.name in filtered_engines]
        # sort the engines alphabetically since the order in settings.yml is meaningless.
        list.sort(engines_by_category[c], key=lambda e: e.name)

    # get first element [0], the engine time,
    # and then the second element [1] : the time (the first one is the label)
    stats = {}  # pylint: disable=redefined-outer-name
    max_rate95 = 0
    for _, e in filtered_engines.items():
        h = histogram('engine', e.name, 'time', 'total')
        median = round(h.percentage(50), 1) if h.count > 0 else None
        rate80 = round(h.percentage(80), 1) if h.count > 0 else None
        rate95 = round(h.percentage(95), 1) if h.count > 0 else None

        max_rate95 = max(max_rate95, rate95 or 0)

        result_count_sum = histogram('engine', e.name, 'result', 'count').sum
        successful_count = counter('engine', e.name, 'search', 'count', 'successful')
        result_count = int(result_count_sum / float(successful_count)) if successful_count else 0

        stats[e.name] = {
            'time': median,
            'rate80': rate80,
            'rate95': rate95,
            'warn_timeout': e.timeout > settings['outgoing']['request_timeout'],
            'result_count': result_count,
        }
    # end of stats

    # reliabilities
    reliabilities = {}
    engine_errors = get_engine_errors(filtered_engines)
    for _, e in filtered_engines.items():
        errors = engine_errors.get(e.name) or []
        if counter('engine', e.name, 'search', 'count', 'sent') == 0:
            # no request
            reliability = None
        else:
            # pylint: disable=consider-using-generator
            reliability = 100 - sum([error['percentage'] for error in errors if not error.get('secondary')])

        reliabilities[e.name] = {
            'reliability': reliability,
            'errors': [],
        }
        reliabilities_errors = []
        for error in errors:
            error_user_text = None
            if error.get('secondary') or 'exception_classname' not in error:
                continue
            error_user_text = exception_classname_to_text.get(error.get('exception_classname'))
            if not error:
                error_user_text = exception_classname_to_text[None]
            if error_user_text not in reliabilities_errors:
                reliabilities_errors.append(error_user_text)
        reliabilities[e.name]['errors'] = reliabilities_errors

    # supports
    supports = {}
    for _, e in filtered_engines.items():
        supports[e.name] = {
            'safesearch': e.safesearch,
            'time_range_support': e.time_range_support,
        }

    return render(
        # fmt: off
        'preferences.html',
        preferences = True,
        selected_categories = get_selected_categories(sxng_request.preferences, sxng_request.form),
        locales = LOCALE_NAMES,
        current_locale = sxng_request.preferences.get_value("locale"),
        image_proxy = image_proxy,
        engines_by_category = engines_by_category,
        stats = stats,
        max_rate95 = max_rate95,
        reliabilities = reliabilities,
        supports = supports,
        answer_storage = searx.answerers.STORAGE.info,
        disabled_engines = disabled_engines,
        autocomplete_backends = autocomplete_backends,
        favicon_resolver_names = favicons.proxy.CFG.resolver_map.keys(),
        shortcuts = {y: x for x, y in engine_shortcuts.items()},
        themes = themes,
        plugins_storage = searx.plugins.STORAGE.info,
        current_doi_resolver = get_doi_resolver(),
        allowed_plugins = allowed_plugins,
        preferences_url_params = sxng_request.preferences.get_as_url_params(),
        locked_preferences = get_setting("preferences").lock,
        doi_resolvers = get_setting("doi_resolvers", {}),
        # fmt: on
    )


app.add_url_rule('/favicon_proxy', methods=['GET'], endpoint="favicon_proxy", view_func=favicons.favicon_proxy)


@app.route('/image_proxy', methods=['GET'])
def image_proxy():
    # pylint: disable=too-many-return-statements, too-many-branches

    url = sxng_request.args.get('url')
    if not url:
        return '', 400

    if not is_hmac_of(settings['server']['secret_key'], url.encode(), sxng_request.args.get('h', '')):
        return '', 400

    maximum_size = 5 * 1024 * 1024
    forward_resp = False
    resp = None
    try:
        request_headers = {
            'User-Agent': gen_useragent(),
            'Accept': 'image/webp,*/*',
            'Sec-GPC': '1',
            'DNT': '1',
        }
        set_context_network_name('image_proxy')
        resp, stream = http_stream(method='GET', url=url, headers=request_headers, allow_redirects=True)
        content_length = resp.headers.get('Content-Length')
        if content_length and content_length.isdigit() and int(content_length) > maximum_size:
            return 'Max size', 400

        if resp.status_code != 200:
            logger.debug('image-proxy: wrong response code: %i', resp.status_code)
            if resp.status_code >= 400:
                return '', resp.status_code
            return '', 400

        if not resp.headers.get('Content-Type', '').startswith('image/') and not resp.headers.get(
            'Content-Type', ''
        ).startswith('binary/octet-stream'):
            logger.debug('image-proxy: wrong content-type: %s', resp.headers.get('Content-Type', ''))
            return '', 400

        forward_resp = True
    except httpx.HTTPError:
        logger.exception('HTTP error')
        return '', 400
    finally:
        if resp and not forward_resp:
            # the code is about to return an HTTP 400 error to the browser
            # we make sure to close the response between searxng and the HTTP server
            try:
                resp.close()
            except httpx.HTTPError:
                logger.exception('HTTP error on closing')

    def close_stream():
        nonlocal resp, stream
        try:
            if resp:
                resp.close()
            del resp
            del stream
        except httpx.HTTPError as e:
            logger.debug('Exception while closing response', e)

    try:
        headers = dict_subset(resp.headers, {'Content-Type', 'Content-Encoding', 'Content-Length', 'Length'})
        response = Response(stream, mimetype=resp.headers['Content-Type'], headers=headers, direct_passthrough=True)
        response.call_on_close(close_stream)
        return response
    except httpx.HTTPError:
        close_stream()
        return '', 400


@app.route('/engine_descriptions.json', methods=['GET'])
def engine_descriptions():
    sxng_ui_lang_tag = get_locale().replace("_", "-")
    sxng_ui_lang_tag = LOCALE_BEST_MATCH.get(sxng_ui_lang_tag, sxng_ui_lang_tag)

    result = ENGINE_DESCRIPTIONS['en'].copy()
    if sxng_ui_lang_tag != 'en':
        for engine, description in ENGINE_DESCRIPTIONS.get(sxng_ui_lang_tag, {}).items():
            result[engine] = description
    for engine, description in result.items():
        if len(description) == 2 and description[1] == 'ref':
            ref_engine, ref_lang = description[0].split(':')
            description = ENGINE_DESCRIPTIONS[ref_lang][ref_engine]
        if isinstance(description, str):
            description = [description, 'wikipedia']
        result[engine] = description

    # overwrite by about:description (from settings)
    for eng_name, eng_obj in engines.items():
        if eng_obj.about.description:
            result[eng_name] = [eng_obj.about.description, "SearXNG config"]

    return jsonify(result)


@app.route('/stats', methods=['GET'])
def stats():
    """Render engine statistics page."""
    sort_order = sxng_request.args.get('sort', default='name', type=str)
    selected_engine_name = sxng_request.args.get('engine', default=None, type=str)

    filtered_engines = dict(filter(lambda kv: sxng_request.preferences.validate_token(kv[1]), engines.items()))
    if selected_engine_name:
        if selected_engine_name not in filtered_engines:
            selected_engine_name = None
        else:
            filtered_engines = [selected_engine_name]

    engine_stats = get_engines_stats(filtered_engines)
    engine_reliabilities = get_reliabilities(filtered_engines)

    if sort_order not in STATS_SORT_PARAMETERS:
        sort_order = 'name'

    reverse, key_name, default_value = STATS_SORT_PARAMETERS[sort_order]

    def get_key(engine_stat):
        reliability = engine_reliabilities.get(engine_stat['name'], {}).get('reliability', 0)
        reliability_order = 0 if reliability else 1
        if key_name == 'reliability':
            key = reliability
            reliability_order = 0
        else:
            key = engine_stat.get(key_name) or default_value
            if reverse:
                reliability_order = 1 - reliability_order
        return (reliability_order, key, engine_stat['name'])

    technical_report = []
    for error in engine_reliabilities.get(selected_engine_name, {}).get('errors', []):
        technical_report.append(
            f"\
            Error: {error['exception_classname'] or error['log_message']} \
            Parameters: {error['log_parameters']} \
            File name: {error['filename'] }:{ error['line_no'] } \
            Error Function: {error['function']} \
            Code: {error['code']} \
            ".replace(
                ' ' * 12, ''
            ).strip()
        )
    technical_report = ' '.join(technical_report)

    engine_stats['time'] = sorted(engine_stats['time'], reverse=reverse, key=get_key)
    return render(
        # fmt: off
        'stats.html',
        sort_order = sort_order,
        engine_stats = engine_stats,
        engine_reliabilities = engine_reliabilities,
        selected_engine_name = selected_engine_name,
        technical_report = technical_report,
        # fmt: on
    )


@app.route('/stats/errors', methods=['GET'])
def stats_errors():
    filtered_engines = dict(filter(lambda kv: sxng_request.preferences.validate_token(kv[1]), engines.items()))
    result = get_engine_errors(filtered_engines)
    return jsonify(result)


@app.route('/metrics')
def stats_open_metrics():
    password = settings['general'].get("open_metrics")

    if not (settings['general'].get("enable_metrics") and password):
        return Response('open metrics is disabled', status=404, mimetype='text/plain')

    if not sxng_request.authorization or sxng_request.authorization.password != password:
        return Response('access forbidden', status=401, mimetype='text/plain')

    filtered_engines = dict(filter(lambda kv: sxng_request.preferences.validate_token(kv[1]), engines.items()))

    engine_stats = get_engines_stats(filtered_engines)
    engine_reliabilities = get_reliabilities(filtered_engines)
    metrics_text = openmetrics(engine_stats, engine_reliabilities)

    return Response(metrics_text, mimetype='text/plain')


@app.route('/robots.txt', methods=['GET'])
def robots():
    return Response(
        """User-agent: *
Allow: /info/en/about
Allow: /default-search
Disallow: /stats
Disallow: /image_proxy
Disallow: /preferences
Disallow: /*?*q=*
""",
        mimetype='text/plain',
    )


@app.route('/opensearch.xml', methods=['GET'])
def opensearch():
    autocomplete = sxng_request.preferences.get_value('autocomplete')

    # A browser's default engine runs a GET address, whatever the visitor's
    # form method (TIN-9053). Upstream sent POST to every browser but WebKit.
    # Every address is absolute, the icons too (xoxd_search/default_engine.py).
    ret = render(
        'opensearch.xml',
        autocomplete=autocomplete,
        xoxd_engine=xoxd_default_engine.opensearch(url_for('index', _external=True)),
    )
    resp = Response(response=ret, status=200, mimetype="application/opensearchdescription+xml")
    return resp


@app.route('/manifest.json', methods=['GET'])
def manifest():
    # The site's name, its grounds and the heron icons (xoxd_search/site_meta.py,
    # TIN-9053), in place of the deploy's brand.pwa_colors and SearXNG's blue.
    colors = xoxd_site_meta.manifest_colors(sxng_request.preferences.get_value('simple_style'))
    ret = render(
        'manifest.json',
        theme_color=colors['theme_color'],
        background_color=colors['background_color'],
        xoxd_manifest_name=xoxd_site_meta.NAME,
        xoxd_manifest_short_name=xoxd_site_meta.SHORT_NAME,
        xoxd_manifest_description=xoxd_site_meta.DESCRIPTION,
    )
    resp = Response(response=ret, status=200, mimetype="application/json")
    return resp


@app.route('/logo/<resolution>')
def manifest_logo(resolution=0):
    theme = sxng_request.preferences.get_value("theme")
    return send_from_directory(
        os.path.join(app.root_path, settings['ui']['static_path'], 'themes', theme, 'img', 'logos'),  # type: ignore
        resolution,
        mimetype='image/vnd.microsoft.icon',
    )


@app.route('/favicon.ico')
def favicon():
    # A real icon file, 16, 32 and 48 pixels of the heron (tools/build_icons.py,
    # TIN-9053). Upstream sent favicon.png under the icon type.
    theme = sxng_request.preferences.get_value("theme")
    return send_from_directory(
        os.path.join(app.root_path, settings['ui']['static_path'], 'themes', theme, 'img'),  # type: ignore
        'favicon.ico',
        mimetype='image/vnd.microsoft.icon',
    )


# iOS asks for these at the site root when a page names no touch icon, and
# old versions ask for the precomposed name first (TIN-9053).
@app.route('/apple-touch-icon.png')
@app.route('/apple-touch-icon-precomposed.png')
def apple_touch_icon():
    theme = sxng_request.preferences.get_value("theme")
    return send_from_directory(
        os.path.join(app.root_path, settings['ui']['static_path'], 'themes', theme, 'img'),  # type: ignore
        'apple-touch-icon.png',
        mimetype='image/png',
    )


@app.route('/clear_cookies')
def clear_cookies():
    resp = make_response(redirect(url_for('index', _external=True)))
    for cookie_name in sxng_request.cookies:
        resp.delete_cookie(cookie_name)
    return resp


@app.route('/config')
def config():
    """Return configuration in JSON format."""
    _engines = []
    for name, engine in engines.items():
        if not sxng_request.preferences.validate_token(engine):
            continue

        _languages = engine.traits.languages.keys()
        _engines.append(
            {
                'name': name,
                'categories': engine.categories,
                'shortcut': engine.shortcut,
                'enabled': not engine.disabled,
                'paging': engine.paging,
                'language_support': engine.language_support,
                'languages': list(_languages),
                'regions': list(engine.traits.regions.keys()),
                'safesearch': engine.safesearch,
                'time_range_support': engine.time_range_support,
                'timeout': engine.timeout,
            }
        )

    _plugins = []
    for _ in searx.plugins.STORAGE:
        _plugins.append({'name': _.id, 'enabled': _.active})

    _limiter_cfg = limiter.get_cfg()

    return jsonify(
        {
            'categories': list(categories.keys()),
            'engines': _engines,
            'plugins': _plugins,
            'instance_name': settings['general']['instance_name'],
            'locales': LOCALE_NAMES,
            'default_locale': settings['ui']['default_locale'],
            'autocomplete': settings['search']['autocomplete'],
            'safe_search': settings['search']['safe_search'],
            'default_theme': settings['ui']['default_theme'],
            'version': VERSION_STRING,
            'brand': {
                'PRIVACYPOLICY_URL': get_setting('general.privacypolicy_url'),
                'CONTACT_URL': get_setting('general.contact_url'),
                'GIT_URL': GIT_URL,
                'GIT_BRANCH': GIT_BRANCH,
                'DOCS_URL': get_setting('brand.docs_url'),
            },
            'limiter': {
                'enabled': limiter.is_installed(),
                'botdetection.ip_limit.link_token': _limiter_cfg.get('botdetection.ip_limit.link_token'),
                'botdetection.ip_lists.pass_searxng_org': _limiter_cfg.get('botdetection.ip_lists.pass_searxng_org'),
            },
            'doi_resolvers': list(settings['doi_resolvers'].keys()),
            'default_doi_resolver': settings['default_doi_resolver'],
            'public_instance': settings['server']['public_instance'],
        }
    )


@app.errorhandler(404)
def page_not_found(_e):
    return render('404.html'), 404


def run():
    """Runs the application on a local development server.

    This run method is only called when SearXNG is started via ``__main__``::

        python -m searx.webapp

    Do not use :ref:`run() <flask.Flask.run>` in a production setting.  It is
    not intended to meet security and performance requirements for a production
    server.

    It is not recommended to use this function for development with automatic
    reloading as this is badly supported.  Instead you should be using the flask
    command line script’s run support::

        flask --app searx.webapp run --debug --reload --host 127.0.0.1 --port 8888

    .. _Flask.run: https://flask.palletsprojects.com/en/stable/api/#flask.Flask.run
    """

    host: str = get_setting("server.bind_address")  # type: ignore
    port: int = get_setting("server.port")  # type: ignore

    if searx.sxng_debug:
        logger.debug("run local development server (DEBUG) on %s:%s", host, port)
        app.run(
            debug=True,
            port=port,
            host=host,
            threaded=True,
            extra_files=[DEFAULT_SETTINGS_FILE],
        )
    else:
        logger.debug("run local development server on %s:%s", host, port)
        app.run(port=port, host=host, threaded=True)


def init():

    # pylint: disable=import-outside-toplevel

    if searx.sxng_debug or app.debug:
        app.debug = True
        searx.sxng_debug = True

    # check secret_key in production

    if not app.debug and get_setting("server.secret_key") == 'ultrasecretkey':
        logger.error("server.secret_key is not changed. Please use something else instead of ultrasecretkey.")
        sys.exit(1)

    # init database schema first / DB schema is created with the first connect
    from searx.data import get_cache
    from searx.enginelib import ENGINES_CACHE

    conn = get_cache().connect()
    conn.close()
    conn = ENGINES_CACHE.connect()
    conn.close()

    favicons.init()

    # init application
    locales_initialize()
    valkey_initialize()
    searx.plugins.initialize(app)

    metrics: bool = get_setting("general.enable_metrics")  # type: ignore
    searx.search.initialize(check_network=True, enable_metrics=metrics)

    limiter.initialize(app, settings)


def static_headers(headers: Headers, _path: str, _url: str) -> None:
    headers['Cache-Control'] = 'public, max-age=30, stale-while-revalidate=60'

    for header, value in settings['server']['default_http_headers'].items():
        # cast value to string, as WhiteNoise requires header values to be strings
        headers[header] = str(value)


app.wsgi_app = ProxyFix(app.wsgi_app)
app.wsgi_app = WhiteNoise(
    app.wsgi_app,
    root=settings['ui']['static_path'],
    prefix="static",
    max_age=None,
    allow_all_origins=False,
    add_headers_function=static_headers,
)

patch_application(app)

# remove when we drop support for uwsgi
application = app

init()

if __name__ == "__main__":
    run()

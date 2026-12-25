/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* <xoxd-gftb-search>: the dedicated site search element for the Great Falls
 * Tool Bus pages (xoxd-search, TIN-8889).
 *
 * A page wraps the plain form in the element and loads this one script. With
 * scripts off, or in a browser without custom elements, the form posts q and
 * engines=gftb to the search page. With scripts on the element draws its own
 * box and list in a shadow root, so no rule of the page reaches it and none of
 * its rules reach the page. It searches as the visitor types, after a pause,
 * and cancels a request that a newer one replaces.
 *
 * It asks only /widget/gftb/search on the origin of the form's own action. It
 * sends no cookie and no referrer, keeps nothing in storage and loads no file.
 */
(function (root) {
  "use strict";

  var PATH = "/widget/gftb/search";
  var TAG = "xoxd-gftb-search";
  // The reply holds at most 10 results (widget.MAX_RESULTS). A page may show
  // fewer with limit="1" to limit="10".
  var MAX_LIMIT = 10;
  var DEFAULT_LIMIT = 5;
  var MAX_QUERY_CHARS = 200;
  var MIN_QUERY_CHARS = 2;
  var DEBOUNCE_MS = 250;
  var SLOW_MS = 2500;
  var TIMEOUT_MS = 10000;

  var WORDS = {
    label: "Search the Tool Bus site",
    button: "Search",
    hint: "Searches the public pages of greatfallstoolbus.org.",
    idle: "",
    short: "Type at least 2 letters to search.",
    loading: "Searching…",
    slow: "Still searching. This is taking longer than usual.",
    notready: "The site index is still loading. Try again in a minute.",
    error: "Search is not available right now.",
    timeout: "The search took too long and was stopped.",
    fallback: "Search on search.xoxd.ai instead",
    results: "Search results",
  };

  function norm(text) {
    return String(text || "").split(/\s+/).filter(Boolean).join(" ").slice(0, MAX_QUERY_CHARS);
  }

  function clampLimit(raw) {
    var n = parseInt(raw, 10);
    if (!(n >= 1)) return DEFAULT_LIMIT;
    return n > MAX_LIMIT ? MAX_LIMIT : n;
  }

  function safeUrl(raw) {
    try {
      var u = new URL(String(raw));
      return u.protocol === "https:" ? u.href : "";
    } catch (e) {
      return "";
    }
  }

  // The words of the status line for one view.
  function describe(view) {
    switch (view.state) {
      case "results":
        return view.results.length === 1 ? "1 page found." : view.results.length + " pages found.";
      case "empty":
        return "No page matches “" + view.query + "”.";
      default:
        return WORDS[view.state] || "";
    }
  }

  // The view for one JSON reply: not ready, empty or results, cut to limit.
  function viewOf(doc, query, limit) {
    if (!doc || doc.ready !== true) return { state: "notready", query: query };
    var raw = Array.isArray(doc.results) ? doc.results : [];
    var results = [];
    for (var i = 0; i < raw.length && results.length < limit; i++) {
      var href = safeUrl(raw[i] && raw[i].url);
      if (!href) continue;
      results.push({
        url: href,
        title: String(raw[i].title || "") || href,
        content: String(raw[i].content || ""),
      });
    }
    return results.length ? { state: "results", query: query, results: results } : { state: "empty", query: query };
  }

  // The search logic, apart from the page. env holds fetch, the timers,
  // AbortController, the origin, the limit and render(view).
  function createSearch(env) {
    var limit = clampLimit(env.limit);
    var timer = null;
    var slowTimer = null;
    var stopTimer = null;
    var ctrl = null;
    var seq = 0;

    function stopTimers() {
      if (timer !== null) env.clearTimeout(timer);
      if (slowTimer !== null) env.clearTimeout(slowTimer);
      if (stopTimer !== null) env.clearTimeout(stopTimer);
      timer = slowTimer = stopTimer = null;
    }

    function cancel() {
      seq += 1;
      stopTimers();
      if (ctrl) ctrl.abort();
      ctrl = null;
    }

    function run(query) {
      var mine = ++seq;
      var timedOut = false;
      var own = new env.AbortController();
      ctrl = own;
      env.render({ state: "loading", query: query });
      slowTimer = env.setTimeout(function () {
        slowTimer = null;
        if (mine === seq) env.render({ state: "slow", query: query });
      }, SLOW_MS);
      stopTimer = env.setTimeout(function () {
        stopTimer = null;
        if (mine === seq) {
          timedOut = true;
          own.abort();
        }
      }, TIMEOUT_MS);
      var url = env.origin + PATH + "?q=" + encodeURIComponent(query);
      return env
        .fetch(url, {
          method: "GET",
          mode: "cors",
          credentials: "omit",
          referrerPolicy: "no-referrer",
          cache: "no-store",
          signal: own.signal,
        })
        .then(function (resp) {
          if (!resp.ok) throw new Error("status " + resp.status);
          return resp.json();
        })
        .then(function (doc) {
          if (mine !== seq) return;
          stopTimers();
          ctrl = null;
          env.render(viewOf(doc, query, limit));
        })
        .catch(function () {
          if (mine !== seq) return;
          stopTimers();
          ctrl = null;
          env.render({ state: timedOut ? "timeout" : "error", query: query });
        });
    }

    function start(text, now) {
      cancel();
      var query = norm(text);
      if (!query) {
        env.render({ state: "idle" });
        return;
      }
      if (query.length < MIN_QUERY_CHARS) {
        env.render({ state: "short", query: query });
        return;
      }
      if (now) {
        run(query);
        return;
      }
      timer = env.setTimeout(function () {
        timer = null;
        run(query);
      }, DEBOUNCE_MS);
    }

    return {
      limit: limit,
      // A keystroke: search after the pause.
      input: function (text) {
        start(text, false);
      },
      // Enter or the button: search now.
      submit: function (text) {
        start(text, true);
      },
      // Escape: stop and forget.
      clear: function () {
        cancel();
        env.render({ state: "idle" });
      },
      destroy: cancel,
    };
  }

  var CSS = [
    ":host{display:block;font:inherit;",
    "--xoxd-gftb-fg:#1b1b1b;--xoxd-gftb-bg:#ffffff;--xoxd-gftb-muted:#4a4a4a;",
    "--xoxd-gftb-accent:#0b5cad;--xoxd-gftb-error:#a4161a;--xoxd-gftb-border:#5c5c5c;",
    "color:var(--xoxd-gftb-fg);background:var(--xoxd-gftb-bg);}",
    ":host([hidden]){display:none;}",
    "*{box-sizing:border-box;}",
    "form{display:flex;flex-wrap:wrap;gap:0.5em;margin:0;}",
    "label{flex-basis:100%;font-weight:600;}",
    "input{flex:1 1 10em;min-width:0;min-height:2.75em;padding:0.45em 0.6em;font:inherit;",
    "color:var(--xoxd-gftb-fg);background:var(--xoxd-gftb-bg);border:1px solid var(--xoxd-gftb-border);border-radius:0.3em;}",
    "button{min-height:2.75em;padding:0.45em 0.9em;font:inherit;cursor:pointer;",
    "color:var(--xoxd-gftb-bg);background:var(--xoxd-gftb-accent);border:1px solid var(--xoxd-gftb-accent);border-radius:0.3em;}",
    "input:focus-visible,button:focus-visible,a:focus-visible{outline:3px solid var(--xoxd-gftb-accent);outline-offset:2px;}",
    ".hint{flex-basis:100%;margin:0;color:var(--xoxd-gftb-muted);font-size:0.9em;}",
    ".status{margin:0.6em 0 0.4em;min-height:1.4em;}",
    ".status[data-state=error],.status[data-state=timeout]{color:var(--xoxd-gftb-error);font-weight:600;}",
    ".fallback{margin:0 0 0.6em;}",
    ".fallback button{color:var(--xoxd-gftb-accent);background:transparent;}",
    "ul{margin:0;padding:0;list-style:none;}",
    "li{margin:0 0 0.75em;}",
    "a{color:var(--xoxd-gftb-accent);font-weight:600;text-decoration:underline;overflow-wrap:anywhere;}",
    "li p{margin:0.2em 0 0;color:var(--xoxd-gftb-muted);overflow-wrap:anywhere;}",
    "@media (forced-colors:active){button{border:1px solid ButtonText;}}",
  ].join("");

  function el(doc, tag, cls, text) {
    var node = doc.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  function define(win) {
    var doc = win.document;
    var sheet = null;
    try {
      sheet = new win.CSSStyleSheet();
      sheet.replaceSync(CSS);
    } catch (e) {
      sheet = null;
    }
    var count = 0;

    class XoxdGftbSearch extends win.HTMLElement {
      connectedCallback() {
        if (this._search) return;
        var form = this.querySelector("form");
        var origin;
        try {
          origin = new URL(form ? form.action : "", doc.baseURI).origin;
        } catch (e) {
          return;
        }
        if (!/^https?:\/\//.test(origin)) return;
        var lightQ = form && form.querySelector('input[name="q"]');
        var lightLabel = form && form.querySelector("label");
        var n = ++count;

        var shadow = this.attachShadow({ mode: "open" });
        if (sheet && "adoptedStyleSheets" in shadow) {
          shadow.adoptedStyleSheets = [sheet];
        } else {
          shadow.appendChild(el(doc, "style", "", CSS));
        }

        var box = el(doc, "form");
        box.setAttribute("role", "search");
        box.setAttribute("aria-label", (form && form.getAttribute("aria-label")) || WORDS.label);
        box.noValidate = true;
        var label = el(doc, "label", "", (lightLabel && lightLabel.textContent.trim()) || WORDS.label);
        label.htmlFor = "q";
        var input = el(doc, "input");
        input.id = "q";
        input.type = "search";
        input.maxLength = MAX_QUERY_CHARS;
        input.autocomplete = "off";
        input.spellcheck = false;
        input.setAttribute("enterkeyhint", "search");
        input.setAttribute("aria-describedby", "hint status");
        input.setAttribute("aria-controls", "list");
        if (lightQ && lightQ.value) input.value = lightQ.value;
        var button = el(doc, "button", "", WORDS.button);
        button.type = "submit";
        var hint = el(doc, "p", "hint", this.getAttribute("hint") || WORDS.hint);
        hint.id = "hint";
        box.appendChild(label);
        box.appendChild(input);
        box.appendChild(button);
        box.appendChild(hint);

        var status = el(doc, "p", "status");
        status.id = "status";
        status.setAttribute("role", "status");
        status.setAttribute("aria-live", "polite");
        status.setAttribute("aria-atomic", "true");
        var fallback = el(doc, "p", "fallback");
        var fallbackButton = el(doc, "button", "", WORDS.fallback);
        fallbackButton.type = "button";
        fallback.appendChild(fallbackButton);
        fallback.hidden = true;
        var list = el(doc, "ul");
        list.id = "list";
        list.setAttribute("aria-label", WORDS.results);
        list.hidden = true;

        shadow.appendChild(box);
        shadow.appendChild(status);
        shadow.appendChild(fallback);
        shadow.appendChild(list);

        function render(view) {
          status.textContent = describe(view);
          status.setAttribute("data-state", view.state);
          box.setAttribute("aria-busy", view.state === "loading" || view.state === "slow" ? "true" : "false");
          fallback.hidden = !(form && (view.state === "error" || view.state === "timeout"));
          list.textContent = "";
          var results = view.state === "results" ? view.results : [];
          for (var i = 0; i < results.length; i++) {
            var item = el(doc, "li");
            var link = el(doc, "a", "", results[i].title);
            link.href = results[i].url;
            item.appendChild(link);
            if (results[i].content) item.appendChild(el(doc, "p", "", results[i].content));
            list.appendChild(item);
          }
          list.hidden = !results.length;
        }

        var search = createSearch({
          fetch: win.fetch.bind(win),
          setTimeout: win.setTimeout.bind(win),
          clearTimeout: win.clearTimeout.bind(win),
          AbortController: win.AbortController,
          origin: origin,
          limit: this.getAttribute("limit"),
          render: render,
        });
        this._search = search;
        this.setAttribute("data-ready", String(n));

        input.addEventListener("input", function () {
          search.input(input.value);
        });
        box.addEventListener("submit", function (event) {
          event.preventDefault();
          search.submit(input.value);
        });
        fallbackButton.addEventListener("click", function () {
          // The plain form: the search page answers instead.
          if (lightQ) lightQ.value = norm(input.value);
          form.submit();
        });

        function links() {
          return list.querySelectorAll("a");
        }
        input.addEventListener("keydown", function (event) {
          if (event.key === "Escape") {
            input.value = "";
            search.clear();
          } else if (event.key === "ArrowDown" && links().length) {
            event.preventDefault();
            links()[0].focus();
          }
        });
        list.addEventListener("keydown", function (event) {
          var all = Array.prototype.slice.call(links());
          var at = all.indexOf(shadow.activeElement);
          if (at < 0) return;
          if (event.key === "ArrowDown" && at < all.length - 1) {
            event.preventDefault();
            all[at + 1].focus();
          } else if (event.key === "ArrowUp") {
            event.preventDefault();
            if (at > 0) all[at - 1].focus();
            else input.focus();
          } else if (event.key === "Escape") {
            event.preventDefault();
            input.focus();
          }
        });

        render({ state: "idle" });
        if (input.value) search.submit(input.value);
      }

      disconnectedCallback() {
        if (this._search) this._search.destroy();
      }
    }

    if (!win.customElements.get(TAG)) win.customElements.define(TAG, XoxdGftbSearch);
  }

  var core = {
    PATH: PATH,
    TAG: TAG,
    WORDS: WORDS,
    MAX_LIMIT: MAX_LIMIT,
    DEFAULT_LIMIT: DEFAULT_LIMIT,
    MAX_QUERY_CHARS: MAX_QUERY_CHARS,
    MIN_QUERY_CHARS: MIN_QUERY_CHARS,
    DEBOUNCE_MS: DEBOUNCE_MS,
    SLOW_MS: SLOW_MS,
    TIMEOUT_MS: TIMEOUT_MS,
    CSS: CSS,
    norm: norm,
    clampLimit: clampLimit,
    describe: describe,
    viewOf: viewOf,
    createSearch: createSearch,
  };

  // Tests load this file with a module object; a page has none.
  if (typeof module === "object" && module && module.exports) module.exports = core;
  if (root && root.customElements && root.HTMLElement && root.document) define(root);
})(typeof window !== "undefined" ? window : null);

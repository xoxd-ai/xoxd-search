/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* Great Falls Tool Bus site search widget (xoxd-search, TIN-8889).
 *
 * It finds each form.xoxd-gftb on the page. On submit it asks
 * /widget/gftb/search on the origin of the form's own action and lists the
 * pages under the form. It sends no cookie and no referrer, keeps nothing
 * in storage and asks no other host. When the request fails, the form posts
 * to the search page as it does with scripts off.
 */
(function () {
  "use strict";

  var PATH = "/widget/gftb/search";

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  function safeUrl(raw) {
    try {
      var u = new URL(raw);
      return u.protocol === "https:" ? u.href : "";
    } catch (e) {
      return "";
    }
  }

  function setup(form, n) {
    if (form.getAttribute("data-xoxd-gftb") === "on") return;
    form.setAttribute("data-xoxd-gftb", "on");
    var input = form.querySelector('input[name="q"]');
    if (!input) return;
    var origin;
    try {
      origin = new URL(form.action, document.baseURI).origin;
    } catch (e) {
      return;
    }

    var box = el("div", "xoxd-gftb-results");
    box.id = "xoxd-gftb-results-" + n;
    var status = el("p", "xoxd-gftb-status");
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    var list = el("ul", "xoxd-gftb-list");
    list.setAttribute("aria-label", "Search results");
    list.hidden = true;
    box.appendChild(status);
    box.appendChild(list);
    form.insertAdjacentElement("afterend", box);
    input.setAttribute("aria-controls", box.id);

    var seq = 0;

    function clear() {
      seq += 1;
      status.textContent = "";
      list.textContent = "";
      list.hidden = true;
    }

    function show(doc, query) {
      list.textContent = "";
      var results = (doc && doc.results) || [];
      if (!doc.ready) {
        status.textContent = "The site index is still loading. Try again in a minute.";
      } else if (!results.length) {
        status.textContent = "No page matches “" + query + "”.";
      } else {
        status.textContent = results.length === 1 ? "1 page found." : results.length + " pages found.";
      }
      for (var i = 0; i < results.length; i++) {
        var href = safeUrl(results[i].url);
        if (!href) continue;
        var item = el("li", "xoxd-gftb-item");
        var link = el("a", "xoxd-gftb-link", results[i].title || href);
        link.href = href;
        item.appendChild(link);
        if (results[i].content) item.appendChild(el("p", "xoxd-gftb-snippet", results[i].content));
        list.appendChild(item);
      }
      list.hidden = !list.childNodes.length;
    }

    form.addEventListener("submit", function (event) {
      var query = input.value.trim();
      if (!query) return;
      event.preventDefault();
      var mine = ++seq;
      status.textContent = "Searching…";
      var url = origin + PATH + "?q=" + encodeURIComponent(query);
      fetch(url, {
        method: "GET",
        mode: "cors",
        credentials: "omit",
        referrerPolicy: "no-referrer",
        cache: "no-store",
      })
        .then(function (resp) {
          if (!resp.ok) throw new Error("status " + resp.status);
          return resp.json();
        })
        .then(function (doc) {
          if (mine === seq) show(doc, query);
        })
        .catch(function () {
          // The plain form: the search page answers instead.
          if (mine === seq) form.submit();
        });
    });

    input.addEventListener("keydown", function (event) {
      if (event.key === "Escape") clear();
    });
  }

  function start() {
    var forms = document.querySelectorAll("form.xoxd-gftb");
    for (var i = 0; i < forms.length; i++) setup(forms[i], i);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();

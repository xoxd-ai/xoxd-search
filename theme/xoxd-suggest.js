// search.xoxd.ai typeahead: a debounced call to /suggest (cached queries and
// their bge-m3 neighbours) that fills SearXNG's own .autocomplete list. The
// upstream autocomplete still asks /autocompleter after 300 milliseconds; that
// answer is the merged list (cached, backend, neighbours) and replaces this
// one when it arrives, so this script only makes the first list appear sooner.
// Once the merged list has drawn for a text, a late /suggest answer for the
// same text is dropped: the list a visitor is about to tap does not change.
(() => {
  "use strict";
  const DEBOUNCE_MS = 120;
  // Upstream's own threshold when the page settings carry none.
  const MIN_CHARS_DEFAULT = 4;
  const input = document.getElementById("q");
  const box = document.querySelector(".autocomplete");
  const list = document.querySelector(".autocomplete ul");
  if (!input || !box || !list || !window.fetch) return;

  // Honour the visitor's preference: autocomplete off means no /suggest call.
  const settingsTag = document.querySelector("script[client_settings]");
  let settings = {};
  try {
    settings = JSON.parse(atob(settingsTag?.getAttribute("client_settings") || "")) || {};
  } catch (_err) {
    return;
  }
  if (!settings.autocomplete) return;

  // One threshold for both lists: /suggest starts where /autocompleter does.
  const minChars =
    Number.isInteger(settings.autocomplete_min) && settings.autocomplete_min > 0
      ? settings.autocomplete_min
      : MIN_CHARS_DEFAULT;

  let timer = 0;
  let controller = null;
  // The text the merged /autocompleter list last drew for.
  let mergedFor = null;
  const memo = new Map();

  // Listbox semantics for both lists, and a count for screen readers.
  list.id = list.id || "xoxd-suggest-list";
  list.setAttribute("role", "listbox");
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", list.id);
  input.setAttribute("aria-expanded", "false");
  const live = document.createElement("div");
  live.className = "xoxd-visually-hidden";
  live.setAttribute("role", "status");
  box.after(live);

  new MutationObserver((records) => {
    let foreign = false;
    for (const record of records) {
      for (const node of record.addedNodes) {
        if (node.nodeType !== Node.ELEMENT_NODE) continue;
        node.setAttribute("role", "option");
        // An item this script did not draw is the merged list.
        if (!("xoxdSuggest" in node.dataset)) foreign = true;
      }
    }
    if (foreign) mergedFor = input.value.trim();
    const count = list.querySelectorAll("li").length;
    live.textContent = count ? `${count} suggestions` : "";
  }).observe(list, { childList: true });

  new MutationObserver(() => {
    input.setAttribute("aria-expanded", box.classList.contains("open") ? "true" : "false");
  }).observe(box, { attributes: true, attributeFilter: ["class"] });

  const render = (text, items) => {
    if (!items.length || mergedFor === text) return;
    const frag = document.createDocumentFragment();
    for (const item of items) {
      const li = document.createElement("li");
      li.dataset.xoxdSuggest = "1";
      li.setAttribute("role", "option");
      li.textContent = item;
      li.addEventListener("mousedown", () => {
        input.value = item;
        document.getElementById("search")?.submit();
      });
      frag.append(li);
    }
    list.replaceChildren(frag);
    box.classList.add("open");
  };

  const ask = async (text) => {
    if (memo.has(text)) return render(text, memo.get(text));
    controller?.abort();
    controller = new AbortController();
    try {
      const resp = await fetch(`./suggest?q=${encodeURIComponent(text)}`, {
        signal: controller.signal,
        credentials: "same-origin",
      });
      if (!resp.ok) return; // 429 over the rate limit: stay quiet
      const body = await resp.json();
      const items = Array.isArray(body?.[1]) ? body[1] : [];
      memo.set(text, items);
      if (input.value.trim() === text) render(text, items);
    } catch (err) {
      if (err?.name !== "AbortError") console.debug("suggest failed", err);
    }
  };

  input.addEventListener("input", () => {
    clearTimeout(timer);
    const text = input.value.trim();
    if (text.length < minChars) return;
    timer = window.setTimeout(() => ask(text), DEBOUNCE_MS);
  });
})();

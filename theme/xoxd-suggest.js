// search.xoxd.ai typeahead: a debounced call to /suggest (cached queries and
// their bge-m3 neighbours) that fills SearXNG's own .autocomplete list. The
// upstream autocomplete still asks /autocompleter after 300 milliseconds; that
// answer is the merged list (cached, backend, neighbours) and replaces this
// one when it arrives, so this script only makes the first list appear sooner.
(() => {
  "use strict";
  const DEBOUNCE_MS = 120;
  const MIN_CHARS = 2;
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

  let timer = 0;
  let controller = null;
  const memo = new Map();

  const render = (items) => {
    if (!items.length) return;
    const frag = document.createDocumentFragment();
    for (const text of items) {
      const li = document.createElement("li");
      li.textContent = text;
      li.addEventListener("mousedown", () => {
        input.value = text;
        document.getElementById("search")?.submit();
      });
      frag.append(li);
    }
    list.replaceChildren(frag);
    box.classList.add("open");
  };

  const ask = async (text) => {
    if (memo.has(text)) return render(memo.get(text));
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
      if (input.value === text) render(items);
    } catch (err) {
      if (err?.name !== "AbortError") console.debug("suggest failed", err);
    }
  };

  input.addEventListener("input", () => {
    clearTimeout(timer);
    const text = input.value.trim();
    if (text.length < MIN_CHARS) return;
    timer = window.setTimeout(() => ask(text), DEBOUNCE_MS);
  });
})();

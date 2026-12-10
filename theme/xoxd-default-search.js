// search.xoxd.ai, Make this your search engine (TIN-9053). Every guide is in
// the markup, so the page works with scripts off. This script reads the user
// agent in the browser, shows that browser's guide and puts the others one
// tap away in the list above it. It shows the Copy buttons. It makes no
// request and stores nothing.
(() => {
  "use strict";
  const root = document.querySelector(".xoxd-engine");
  if (!root) return;

  // The guide for a user agent, or "" when none fits. iPadOS reports a Mac,
  // so a Mac with touch points is an iPhone or iPad. No guide here covers
  // Chrome, Firefox, Edge or Opera on iPhone and iPad, so they get "" and
  // every guide stays in view, with no "Showing the steps for" note.
  const detect = (ua, touch) => {
    if (/iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && touch > 1)) {
      if (/CriOS\/|FxiOS\/|EdgiOS\/|OPiOS\/|OPT\//.test(ua)) return "";
      return "safari-ios";
    }
    if (/Android/.test(ua)) {
      if (/Firefox\//.test(ua)) return "firefox-android";
      if (/Chrome\//.test(ua) && !/EdgA\/|SamsungBrowser\/|OPR\//.test(ua)) return "chrome-android";
      return "";
    }
    if (/Edg\//.test(ua)) return "edge";
    if (/Firefox\//.test(ua)) return "firefox";
    if (/OPR\/|Vivaldi\//.test(ua)) return "";
    if (/Chrome\//.test(ua)) return "chrome";
    if (/Macintosh/.test(ua) && /Safari\//.test(ua)) return "safari-mac";
    return "";
  };

  const links = [...root.querySelectorAll("a[data-guide]")];
  const sections = [...root.querySelectorAll(".xoxd-engine__guide")];
  const byId = (id) => sections.find((s) => s.id === `guide-${id}`);

  const show = (id, focus) => {
    if (!byId(id)) return;
    for (const section of sections) section.hidden = section.id !== `guide-${id}`;
    for (const link of links) {
      if (link.dataset.guide === id) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    }
    if (focus) byId(id).focus();
  };

  const fromHash = () => (location.hash.startsWith("#guide-") ? location.hash.slice(7) : "");
  const found = detect(navigator.userAgent, navigator.maxTouchPoints || 0);

  if (found && byId(found)) {
    const link = links.find((l) => l.dataset.guide === found);
    // The detected browser leads the list.
    link.parentElement.parentElement.prepend(link.parentElement);
    const note = document.getElementById("xoxd-engine-detected");
    if (note) {
      note.textContent = note.dataset.template.replace("{browser}", link.textContent);
      note.hidden = false;
    }
  }
  const first = fromHash() || found;
  if (first && byId(first)) {
    root.classList.add("xoxd-engine--one");
    show(first, false);
  }

  for (const link of links) {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      root.classList.add("xoxd-engine--one");
      show(link.dataset.guide, true);
    });
  }

  // Copy buttons: the address is a read-only field, selectable without them.
  for (const button of root.querySelectorAll("button[data-copy]")) {
    const field = document.getElementById(button.dataset.copy);
    if (!field) continue;
    field.addEventListener("focus", () => field.select());
    if (!navigator.clipboard?.writeText) continue;
    const label = button.textContent;
    button.hidden = false;
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(field.value);
        button.textContent = button.dataset.copiedText || label;
        setTimeout(() => {
          button.textContent = label;
        }, 2000);
      } catch (_err) {
        field.focus();
      }
    });
  }
})();

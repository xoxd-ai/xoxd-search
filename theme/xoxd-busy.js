// search.xoxd.ai busy sign: from submit until the result page arrives, the
// search button shows a spinner and the form carries aria-busy="true". The line
// under the box stays empty until its wording is set (brand.py BUSY_LINE). It
// changes nothing about the search: the form submits as it would without this
// script, one page comes back, and the page still waits for its last engine.
// Without scripts the form is a plain submit with no sign.
(() => {
  "use strict";
  // The result page waits at most 8 seconds for its engines. Past this the
  // sign clears, so a navigation that never happened does not leave it stuck.
  const SAFETY_MS = 10000;
  const form = document.getElementById("search");
  const input = document.getElementById("q");
  if (!form || !input) return;
  const line = document.getElementById("xoxd-busy-line");
  let timer = 0;

  const clear = () => {
    window.clearTimeout(timer);
    form.classList.remove("xoxd-busy");
    form.removeAttribute("aria-busy");
    if (line) line.textContent = "";
  };

  const busy = () => {
    // An empty query returns to the landing page at once: no sign.
    if (!input.value.trim()) return;
    form.classList.add("xoxd-busy");
    // aria-busy tells a screen reader the form is loading, with no new words.
    form.setAttribute("aria-busy", "true");
    // The line shows its data-text, which is empty until the wording is set.
    if (line) line.textContent = line.dataset.text || "";
    window.clearTimeout(timer);
    timer = window.setTimeout(clear, SAFETY_MS);
  };

  form.addEventListener("submit", (event) => {
    busy();
    // Another listener may still cancel the submit; then there is no wait.
    window.setTimeout(() => {
      if (event.defaultPrevented) clear();
    }, 0);
  });

  // form.submit() fires no submit event. The upstream script and the typeahead
  // call it, so the sign starts there too. The native submit runs unchanged.
  const nativeSubmit = form.submit;
  form.submit = function submit() {
    busy();
    return nativeSubmit.call(form);
  };

  // A page restored from the back-forward cache must not come back busy.
  window.addEventListener("pageshow", clear);
})();

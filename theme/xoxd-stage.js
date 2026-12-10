// search.xoxd.ai home page stage (TIN-9053): the rotating photo set, the tool
// plate, the phonetic line, the translate control and the heron of the
// sign-in theme, xoxd-ai/xoxd.ai 05800d19
// keycloak/themes/xoxd/login/resources/js/xoxd.js, ported here. They in turn
// port PhoneticLine.svelte (xoxd.ai#175), TranslateControl.svelte
// (xoxd.ai#182) and HeronFlight.svelte. The photo, the mist, the name and the
// form are in the markup, so the page is a working search form with this
// script off.
//
// The words come from #xoxd-stage-data, which index.html renders from
// xoxd_search/stage.py. The translate control sets SearXNG's own "locale"
// preference cookie and reloads, so the interface language changes on every
// page. It offers only the six languages the deploy's SearXNG has as interface
// locales. The script asks the server nothing.
//
// The photo set is the sign-in's SLIDES, in its order, every file served from
// this image beside the stylesheet (theme/img/NOTICE). The page opens on the
// falls, which the markup paints with scripts off too. Each other picture is
// fetched only when it is next, so a page that never turns loads one picture.
(() => {
  "use strict";

  const SLIDE_SECONDS = 14;
  const PHONETIC_DWELL_MS = 7300;
  const TRANSLATE_CYCLE_MS = 3200;
  // HeronFlight.svelte: once after the page settles, then every five minutes.
  const HERON_SETTLE_MS = 2500;
  const HERON_QUIET_MS = 5 * 60 * 1000;
  // SearXNG's own cookie age for a preference (searx/preferences.py).
  const COOKIE_MAX_AGE = 60 * 60 * 24 * 365 * 5;

  // The great blue heron of HeronFlight.svelte: a side view in flight, two
  // wing poses the browser morphs between (SMIL).
  const NEAR_UP = "M126 55 C130 42 132 28 128 18 C116 6 98 -4 80 -12 L78 -6 L70 -6 L70 0 L62 2 C72 22 84 40 98 57 Z";
  const NEAR_DOWN = "M126 55 C134 68 138 82 134 94 C122 104 104 112 86 120 L84 114 L76 114 L76 108 L68 106 C76 88 86 72 98 57 Z";
  const FAR_UP = "M134 52 C140 40 144 28 144 18 C134 8 120 0 104 -6 L102 -1 L95 -1 L95 4 L88 6 C98 22 110 38 122 53 Z";
  const FAR_DOWN = "M134 52 C140 62 142 72 140 82 C132 90 120 96 106 100 L104 95 L97 95 L97 90 L90 88 C98 76 110 64 122 53 Z";
  const BEAT =
    '<animate attributeName="d" dur="1.15s" repeatCount="indefinite" calcMode="spline" keyTimes="0;0.5;1" keySplines="0.42 0 0.58 1;0.42 0 0.58 1" values="';
  const HERON =
    '<svg class="xoxd-heron__bird" viewBox="0 -20 210 150" focusable="false"><g fill="currentColor">' +
    `<path opacity="0.5" d="${FAR_UP}">${BEAT}${FAR_UP};${FAR_DOWN};${FAR_UP}"/></path>` +
    '<path d="M76 61 L10 65.4 L9.4 67 L76 64.4 Z"/><path d="M74 63 L14 70.4 L13.8 72 L74 66 Z"/>' +
    '<path d="M66 58 C78 51 104 48 124 49 C136 50 144 53 147 58 C148 64 142 68 130 69 C110 71 88 69 72 65 L62 63 Z"/>' +
    '<path d="M136 54 C144 47 154 44 162 44 C168 44 172 46 174 49 L206 53.6 L174 55 C170 62 164 70 154 72 C146 73 140 70 138 64 Z"/>' +
    '<path d="M164 44.6 C158 41.6 151 41.2 146 42.6 C152 42.6 157 44 160 46 Z"/>' +
    `<path d="${NEAR_UP}">${BEAT}${NEAR_UP};${NEAR_DOWN};${NEAR_UP}"/></path>` +
    "</g></svg>";

  // Lucide's "languages" icon (ISC licence, lucide.dev), as the site's
  // translate control draws it.
  const ICON_LANGUAGES =
    '<svg class="xoxd-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="m5 8 6 6"/><path d="m4 14 6-6 2-3"/><path d="M2 5h12"/><path d="M7 2h1"/><path d="m22 22-5-10-5 10"/><path d="M14 18h6"/></svg>';

  // The pictures sit in img/ beside this script, as they sit beside the
  // stylesheet.
  const BASE = document.currentScript ? new URL("img/", document.currentScript.src).href : "";

  const block = document.getElementById("xoxd-stage-data");
  if (!block) return;
  let DATA;
  try {
    DATA = JSON.parse(block.textContent || "{}");
  } catch (_err) {
    return;
  }
  if (!DATA.order) return;

  const html = document.documentElement;
  const media = (query) =>
    window.matchMedia ? window.matchMedia(query) : { matches: false, addEventListener() {} };
  const reduce = media("(prefers-reduced-motion: reduce)");
  const wide = media("(min-width: 64rem)");
  const lang = DATA.lang || "en";

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  // One pause for every moving thing (WCAG 2.2.2): the phonetic line's button.
  let paused = false;
  const still = () => paused || reduce.matches || document.hidden;
  // The heron's wing beat runs on the SVG's own animation clock.
  const beat = (svg) => {
    if (paused) svg.pauseAnimations();
    else svg.unpauseAnimations();
  };

  // ---- The rotating photo set (the sign-in's SLIDES and show()). A slide
  // fades in over 2.4 seconds and drifts while it shows (xoxd-stage.css).
  // The credit under the form changes with it. Nothing turns while paused,
  // under reduced motion or in a hidden tab, and nothing more is fetched.
  function buildSlides() {
    const stage = document.querySelector(".xoxd-stage");
    const photo = stage && stage.querySelector(".xoxd-stage__photo");
    const credit = document.querySelector(".xoxd-photo-credit");
    const list = DATA.slides || [];
    if (!stage || !photo || !credit || !BASE || list.length < 2) return;
    const first = Math.min(Math.max(0, DATA.first || 0), list.length - 1);
    const narrow = media("(max-width: 48rem)").matches;
    const before = stage.querySelector(".xoxd-stage__plate") || photo.nextSibling;
    const nodes = list.map((slide, i) => {
      if (i === first) {
        photo.classList.add("xoxd-slide", "is-active");
        photo.setAttribute("data-ready", "true");
        return photo;
      }
      const node = el("div", "xoxd-slide");
      stage.insertBefore(node, before);
      return node;
    });

    // Fetch a picture and paint it on its slide once it has decoded.
    function prepare(i) {
      const node = nodes[i];
      if (node.hasAttribute("data-ready") || node.hasAttribute("data-loading")) return;
      node.setAttribute("data-loading", "true");
      const url = BASE + encodeURIComponent(narrow ? list[i].narrow : list[i].wide);
      const img = new Image();
      const done = () => {
        node.style.backgroundImage = `url("${url}")`;
        node.removeAttribute("data-loading");
        node.setAttribute("data-ready", "true");
      };
      img.src = url;
      if (img.decode) img.decode().then(done, () => node.removeAttribute("data-loading"));
      else img.onload = done;
    }

    function link(href, text) {
      const a = el("a", "", text);
      a.href = href;
      a.rel = "noopener";
      return a;
    }

    // "Photo by {0} on {1}", each placeholder a link (Unsplash guidelines).
    function show(i) {
      nodes.forEach((node, n) => node.classList.toggle("is-active", n === i));
      const slide = list[i];
      credit.textContent = "";
      if (slide.credit) {
        credit.textContent = slide.credit;
        return;
      }
      (DATA.photo || "{0}, {1}").split(/(\{[01]\})/).forEach((part) => {
        if (part === "{0}") credit.appendChild(link(slide.profile, slide.by));
        else if (part === "{1}") credit.appendChild(link(DATA.unsplash, "Unsplash"));
        else if (part) credit.appendChild(document.createTextNode(part));
      });
    }

    let index = first;
    const next = () => (index + 1) % list.length;
    // The next picture is fetched once the page has loaded and something may
    // turn, one interval ahead of its turn.
    const ahead = () => {
      if (!still()) prepare(next());
    };
    if (document.readyState === "complete") ahead();
    else window.addEventListener("load", ahead);
    window.setInterval(() => {
      if (still()) return;
      const n = next();
      if (!nodes[n].hasAttribute("data-ready")) return prepare(n);
      index = n;
      show(index);
      prepare(next());
    }, SLIDE_SECONDS * 1000);
  }

  // ---- The tool plate is decoration: it loads after the page has.
  function startPlate() {
    const stage = document.querySelector(".xoxd-stage");
    if (!stage) return;
    const set = () => stage.setAttribute("data-plate", "true");
    if (document.readyState === "complete") set();
    else window.addEventListener("load", set);
  }

  // ---- The phonetic line: how a speaker of each language says the name, in
  // IPA. The page's own language leads and stays alone under reduced motion.
  // With motion the six take turns, each inked in one sound at a time.
  function buildPhonetic() {
    const p = document.getElementById("xoxd-phonetic");
    if (!p || !DATA.phonetic) return;
    const start = Math.max(0, DATA.order.indexOf(lang));
    const cycle = DATA.order
      .slice(start)
      .concat(DATA.order.slice(0, start))
      .filter((code) => DATA.phonetic[code]);
    if (!cycle.length) return;
    const line = (code) => `/${DATA.phonetic[code].join(" ")}/`;

    const button = el("button", "xoxd-phonetic__button");
    button.type = "button";
    button.setAttribute("aria-label", DATA.pause || "");
    button.setAttribute("aria-pressed", "false");
    const read = el("span", "xoxd-visually-hidden", line(cycle[0]));
    read.lang = `${cycle[0]}-fonipa`;
    p.appendChild(read);
    const stack = el("span", "xoxd-phonetic__stack");
    stack.dir = "ltr";
    stack.setAttribute("aria-hidden", "true");
    const rows = cycle.map((code, at) => {
      const row = el("span", "xoxd-phonetic__line");
      const ipa = el("span", "xoxd-phonetic__ipa");
      let place = 0;
      const list = DATA.phonetic[code];
      list.forEach((word, n) => {
        if (n > 0) ipa.appendChild(document.createTextNode(" "));
        const w = el("span", "xoxd-phonetic__word");
        // A base character keeps the combining marks that sit on it.
        const glyphs = word.match(/\P{M}\p{M}*/gu) || [];
        if (n === 0) glyphs.unshift("/");
        if (n === list.length - 1) glyphs.push("/");
        glyphs.forEach((glyph) => {
          const g = el("span", "xoxd-phonetic__glyph", glyph);
          g.style.setProperty("--i", String(place++));
          w.appendChild(g);
        });
        ipa.appendChild(w);
      });
      row.appendChild(ipa);
      const tag = el("span", "xoxd-phonetic__tag xoxd-phonetic__glyph", code);
      tag.style.setProperty("--i", String(place));
      row.appendChild(tag);
      if (at === 0) row.setAttribute("data-active", "true");
      stack.appendChild(row);
      return row;
    });
    button.appendChild(stack);
    const hint = el("span", "xoxd-phonetic__hint", "❚❚");
    hint.setAttribute("aria-hidden", "true");
    button.appendChild(hint);
    button.addEventListener("click", () => {
      paused = !paused;
      button.setAttribute("aria-pressed", paused ? "true" : "false");
      hint.textContent = paused ? "▶" : "❚❚";
      if (paused) html.setAttribute("data-xoxd-paused", "true");
      else html.removeAttribute("data-xoxd-paused");
      // The attribute pauses the CSS crossing and bob. The wing beat is SMIL,
      // which CSS does not reach: its own clock stops with the button too.
      document.querySelectorAll(".xoxd-heron__bird").forEach(beat);
    });
    p.appendChild(button);

    let active = 0;
    window.setInterval(() => {
      if (still() || rows.length < 2) return;
      rows[active].removeAttribute("data-active");
      active = (active + 1) % rows.length;
      rows[active].setAttribute("data-inked", "true");
      rows[active].setAttribute("data-active", "true");
      p.setAttribute("data-cycling", "true");
    }, PHONETIC_DWELL_MS);
  }

  // ---- The translate control over SearXNG's interface locale. Choosing a
  // language stores it as SearXNG's own "locale" cookie and reloads.
  function buildTranslate() {
    const codes = (DATA.choices || []).filter((code) => DATA.locales && DATA.locales[code]);
    if (codes.length < 2) return;
    const main = document.getElementById("main_index");
    if (!main) return;
    const items = codes.map((code) => ({
      code,
      endonym: DATA.locales[code].endonym,
      dir: DATA.locales[code].dir,
      label: (DATA.translate && DATA.translate[code]) || null,
    }));
    const currentIndex = codes.indexOf(DATA.current || "");
    const pageIndex = Math.max(0, codes.indexOf(lang));
    let shown = pageIndex;
    let active = pageIndex;
    let open = false;
    let stopped = false;
    let held = false;
    const choose = (DATA.translate && DATA.translate[lang] && DATA.translate[lang].choose) || "";

    const root = el("div", "xoxd-translate");
    const trigger = el("button", "xoxd-translate__trigger");
    trigger.type = "button";
    trigger.innerHTML = ICON_LANGUAGES;
    trigger.setAttribute("aria-haspopup", "listbox");
    trigger.setAttribute("aria-expanded", "false");
    const labels = el("span", "xoxd-translate__labels");
    labels.setAttribute("aria-live", "off");
    const labelNodes = items.map((item) => {
      const node = el("span", "xoxd-translate__label");
      node.lang = item.code;
      node.dir = item.dir;
      if (item.label) {
        node.appendChild(el("span", "xoxd-translate__head", item.label.action));
        node.appendChild(el("span", "xoxd-translate__tail", item.label.speaks));
      } else node.appendChild(el("span", "xoxd-translate__tail", item.endonym));
      labels.appendChild(node);
      return node;
    });
    trigger.appendChild(labels);
    const list = el("ul", "xoxd-translate__list");
    list.id = "xoxd-translate-list";
    list.setAttribute("role", "listbox");
    list.setAttribute("tabindex", "-1");
    list.setAttribute("aria-label", choose);
    list.hidden = true;
    const options = items.map((item, i) => {
      const li = el("li", "xoxd-translate__option");
      li.id = `xoxd-translate-option-${item.code}`;
      li.setAttribute("role", "option");
      li.lang = item.code;
      li.dir = item.dir;
      li.appendChild(el("span", "", item.endonym));
      if (i === currentIndex) {
        li.setAttribute("data-current", "true");
        const tick = el("span", "xoxd-translate__tick", "✓");
        tick.setAttribute("aria-hidden", "true");
        li.appendChild(tick);
      }
      li.addEventListener("pointermove", () => setActive(i));
      li.addEventListener("click", () => pick(i));
      list.appendChild(li);
      return li;
    });

    function render() {
      const visible = reduce.matches && !stopped ? pageIndex : shown;
      labelNodes.forEach((node, i) => {
        node.setAttribute("data-shown", i === visible ? "true" : "false");
        node.setAttribute("aria-hidden", i === visible ? "false" : "true");
      });
      // From 1024 pixels the label shows, so the name starts with it
      // (WCAG 2.5.3). Under that the button is the icon and the name is the
      // action.
      const item = items[visible];
      const text = wide.matches && item.label ? `${item.label.action} · ${item.label.speaks}. ${choose}` : choose;
      trigger.setAttribute("aria-label", text);
    }
    function setActive(i) {
      active = i;
      options.forEach((li, n) => li.setAttribute("aria-selected", n === i ? "true" : "false"));
      list.setAttribute("aria-activedescendant", options[i].id);
    }
    function close(refocus) {
      if (!open) return;
      open = false;
      list.hidden = true;
      trigger.setAttribute("aria-expanded", "false");
      trigger.removeAttribute("aria-controls");
      if (refocus) trigger.focus();
    }
    function openAt(i) {
      stopped = true;
      shown = i;
      open = true;
      list.hidden = false;
      trigger.setAttribute("aria-expanded", "true");
      trigger.setAttribute("aria-controls", list.id);
      setActive(i);
      render();
      list.focus();
    }
    function pick(i) {
      if (i === currentIndex) return close(true);
      const secure = window.location.protocol === "https:" ? "; secure" : "";
      document.cookie = `locale=${encodeURIComponent(items[i].code)}; max-age=${COOKIE_MAX_AGE}; path=/; samesite=lax${secure}`;
      window.location.reload();
    }
    trigger.addEventListener("click", () => {
      if (open) close(true);
      else openAt(reduce.matches && !stopped ? pageIndex : shown);
    });
    trigger.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        openAt(shown);
      }
    });
    list.addEventListener("keydown", (event) => {
      const n = items.length;
      if (event.key === "ArrowDown") setActive((active + 1) % n);
      else if (event.key === "ArrowUp") setActive((active - 1 + n) % n);
      else if (event.key === "Home") setActive(0);
      else if (event.key === "End") setActive(n - 1);
      else if (event.key === "Enter" || event.key === " ") pick(active);
      else if (event.key === "Escape") close(true);
      else if (event.key === "Tab") return close(false);
      else return;
      event.preventDefault();
      event.stopPropagation();
    });
    // The cycle holds while the pointer or focus is on the control.
    root.addEventListener("pointerenter", () => {
      held = true;
    });
    root.addEventListener("pointerleave", () => {
      held = false;
    });
    root.addEventListener("focusin", () => {
      held = true;
    });
    root.addEventListener("focusout", (event) => {
      if (!root.contains(event.relatedTarget)) held = false;
    });
    document.addEventListener("pointerdown", (event) => {
      if (!root.contains(event.target)) close(false);
    });
    window.setInterval(() => {
      if (still() || stopped || held || open) return;
      shown = (shown + 1) % items.length;
      render();
    }, TRANSLATE_CYCLE_MS);
    wide.addEventListener("change", render);
    render();
    root.appendChild(trigger);
    root.appendChild(list);
    main.insertBefore(root, main.firstChild);
  }

  // ---- The heron. It crosses the sky once, a few seconds after the page
  // settles, then not again for five minutes. It never flies under reduced
  // motion or forced colours, or while paused.
  function startHeron() {
    const lane = document.querySelector(".xoxd-heron-lane");
    if (!lane) return;
    const forced = media("(forced-colors: active)");
    let flying = false;
    function fly() {
      if (flying || still() || forced.matches) return;
      const w = lane.clientWidth;
      if (!w) return;
      const bird = Math.min(152, Math.max(88, w * 0.1));
      const heron = el("div", "xoxd-heron");
      heron.innerHTML = HERON;
      heron.style.setProperty("--xoxd-heron-seconds", `${((w + bird * 2) / Math.max(70, w / 12)).toFixed(2)}s`);
      heron.addEventListener("animationend", (event) => {
        if (event.animationName !== "xoxd-heron-cross") return;
        heron.remove();
        flying = false;
      });
      flying = true;
      lane.appendChild(heron);
    }
    window.setTimeout(fly, HERON_SETTLE_MS);
    window.setInterval(fly, HERON_QUIET_MS);
  }

  function start() {
    buildSlides();
    startPlate();
    buildPhonetic();
    buildTranslate();
    startHeron();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();

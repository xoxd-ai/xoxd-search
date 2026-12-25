// SPDX-License-Identifier: AGPL-3.0-or-later
// The states of <xoxd-gftb-search> (TIN-8889), run with `node --test tests/`.
//
// The search logic of xoxd_search/widget/gftb-search.js runs here with a fake
// fetch and a fake clock, so no request leaves the process and no test waits.
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const FILE = path.join(__dirname, "..", "xoxd_search", "widget", "gftb-search.js");

function load() {
  const module = { exports: {} };
  vm.runInNewContext(fs.readFileSync(FILE, "utf8"), { module, URL, String, Array, parseInt });
  return module.exports;
}

const core = load();
const ORIGIN = "https://search.xoxd.ai";

// A clock that moves only when a test says so.
function clock() {
  let now = 0;
  let next = 1;
  const timers = new Map();
  return {
    setTimeout(fn, ms) {
      const id = next++;
      timers.set(id, { at: now + ms, fn });
      return id;
    },
    clearTimeout(id) {
      timers.delete(id);
    },
    tick(ms) {
      const end = now + ms;
      for (;;) {
        let due = null;
        for (const [id, t] of timers) if (t.at <= end && (!due || t.at < due[1].at)) due = [id, t];
        if (!due) break;
        timers.delete(due[0]);
        now = due[1].at;
        due[1].fn();
      }
      now = end;
    },
    pending() {
      return timers.size;
    },
  };
}

// A fetch whose replies the test sends. An aborted call rejects, as a
// browser's does.
function fakeFetch() {
  const calls = [];
  function fetch(url, opts) {
    return new Promise((resolve, reject) => {
      const call = { url, opts, resolve, reject, aborted: false };
      opts.signal.addEventListener("abort", () => {
        call.aborted = true;
        reject(new Error("AbortError"));
      });
      calls.push(call);
    });
  }
  return { fetch, calls };
}

function reply(doc, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: () => Promise.resolve(doc) };
}

function page(n, origin = "https://greatfallstoolbus.org") {
  return Array.from({ length: n }, (_, i) => ({ url: `${origin}/p${i}/`, title: `Page ${i}`, content: `About page ${i}` }));
}

// The script runs in its own realm, so compare plain copies.
const plain = (v) => JSON.parse(JSON.stringify(v));

const settle = () => new Promise((r) => setImmediate(r));

function setup(limit) {
  const c = clock();
  const f = fakeFetch();
  const views = [];
  const search = core.createSearch({
    fetch: f.fetch,
    setTimeout: c.setTimeout,
    clearTimeout: c.clearTimeout,
    AbortController,
    origin: ORIGIN,
    limit,
    render: (v) => views.push(v),
  });
  return { c, f, views, search, last: () => views[views.length - 1] };
}

test("typing fast sends one request, after the pause, for the last text", () => {
  const s = setup();
  s.search.input("dr");
  s.c.tick(100);
  s.search.input("dri");
  s.c.tick(100);
  s.search.input("drill");
  assert.equal(s.f.calls.length, 0);
  s.c.tick(core.DEBOUNCE_MS - 1);
  assert.equal(s.f.calls.length, 0);
  s.c.tick(1);
  assert.equal(s.f.calls.length, 1);
  assert.equal(s.f.calls[0].url, ORIGIN + "/widget/gftb/search?q=drill");
  assert.equal(s.last().state, "loading");
  assert.equal(core.describe(s.last()), "Searching…");
});

test("the request sends no cookie, no referrer and keeps no copy", () => {
  const s = setup();
  s.search.submit("a b  c&d");
  const { url, opts } = s.f.calls[0];
  assert.equal(url, ORIGIN + "/widget/gftb/search?q=a%20b%20c%26d");
  assert.equal(opts.method, "GET");
  assert.equal(opts.credentials, "omit");
  assert.equal(opts.referrerPolicy, "no-referrer");
  assert.equal(opts.cache, "no-store");
});

test("Enter searches at once, without the pause", () => {
  const s = setup();
  s.search.submit("ladder");
  assert.equal(s.f.calls.length, 1);
});

test("a newer search cancels the older request and its late reply is dropped", async () => {
  const s = setup();
  s.search.submit("drill");
  s.search.submit("ladder");
  assert.equal(s.f.calls.length, 2);
  assert.equal(s.f.calls[0].aborted, true);
  assert.equal(s.f.calls[1].aborted, false);
  s.f.calls[1].resolve(reply({ query: "ladder", ready: true, results: page(1) }));
  await settle();
  assert.equal(s.last().state, "results");
  const before = s.views.length;
  s.f.calls[0].resolve(reply({ query: "drill", ready: true, results: page(4) }));
  await settle();
  assert.equal(s.views.length, before);
});

test("a keystroke during a request cancels it too", () => {
  const s = setup();
  s.search.submit("drill");
  s.search.input("drill p");
  assert.equal(s.f.calls[0].aborted, true);
  s.c.tick(core.DEBOUNCE_MS);
  assert.equal(s.f.calls.length, 2);
});

test("results are listed with words and cut to the limit", async () => {
  const s = setup(3);
  s.search.submit("clamp");
  s.f.calls[0].resolve(reply({ query: "clamp", ready: true, results: page(10) }));
  await settle();
  const v = s.last();
  assert.equal(v.state, "results");
  assert.equal(v.results.length, 3);
  assert.equal(core.describe(v), "3 pages found.");
  assert.deepEqual(plain(v.results[0]), { url: "https://greatfallstoolbus.org/p0/", title: "Page 0", content: "About page 0" });
  assert.equal(core.describe({ state: "results", results: page(1) }), "1 page found.");
});

test("the limit is 1 to 10, default 5", () => {
  assert.equal(core.clampLimit(undefined), 5);
  assert.equal(core.clampLimit(null), 5);
  assert.equal(core.clampLimit("0"), 5);
  assert.equal(core.clampLimit("-2"), 5);
  assert.equal(core.clampLimit("x"), 5);
  assert.equal(core.clampLimit("1"), 1);
  assert.equal(core.clampLimit("10"), 10);
  assert.equal(core.clampLimit("50"), 10);
  assert.equal(setup("7").search.limit, 7);
});

test("no result says so with the query", async () => {
  const s = setup();
  s.search.submit("anvil");
  s.f.calls[0].resolve(reply({ query: "anvil", ready: true, results: [] }));
  await settle();
  assert.equal(s.last().state, "empty");
  assert.equal(core.describe(s.last()), "No page matches “anvil”.");
});

test("before the first crawl it says the index is loading", async () => {
  const s = setup();
  s.search.submit("anvil");
  s.f.calls[0].resolve(reply({ query: "anvil", ready: false, results: [] }));
  await settle();
  assert.equal(s.last().state, "notready");
  assert.equal(core.describe(s.last()), "The site index is still loading. Try again in a minute.");
});

test("a link that is not https never reaches the list", async () => {
  const s = setup();
  s.search.submit("x1");
  const results = [
    { url: "javascript:alert(1)", title: "bad", content: "" },
    { url: "http://greatfallstoolbus.org/a/", title: "plain", content: "" },
    { url: "not a url", title: "junk", content: "" },
    { url: "https://greatfallstoolbus.org/ok/", title: "", content: "" },
  ];
  s.f.calls[0].resolve(reply({ query: "x1", ready: true, results }));
  await settle();
  assert.deepEqual(plain(s.last().results), [{ url: "https://greatfallstoolbus.org/ok/", title: "https://greatfallstoolbus.org/ok/", content: "" }]);
});

test("a slow reply says it is still searching, then lists", async () => {
  const s = setup();
  s.search.submit("drill");
  s.c.tick(core.SLOW_MS - 1);
  assert.equal(s.last().state, "loading");
  s.c.tick(1);
  assert.equal(s.last().state, "slow");
  assert.equal(core.describe(s.last()), "Still searching. This is taking longer than usual.");
  s.f.calls[0].resolve(reply({ query: "drill", ready: true, results: page(2) }));
  await settle();
  assert.equal(s.last().state, "results");
  assert.equal(s.c.pending(), 0);
});

test("a reply that never comes is stopped and says so", async () => {
  const s = setup();
  s.search.submit("drill");
  s.c.tick(core.TIMEOUT_MS);
  await settle();
  assert.equal(s.f.calls[0].aborted, true);
  assert.equal(s.last().state, "timeout");
  assert.equal(core.describe(s.last()), "The search took too long and was stopped.");
});

test("an error status or a failed request says search is not available", async () => {
  for (const fail of [(c) => c.resolve(reply({ error: "no query" }, 400)), (c) => c.resolve(reply({}, 503)), (c) => c.reject(new TypeError("Failed to fetch"))]) {
    const s = setup();
    s.search.submit("drill");
    fail(s.f.calls[0]);
    await settle();
    assert.equal(s.last().state, "error");
    assert.equal(core.describe(s.last()), "Search is not available right now.");
    assert.equal(s.c.pending(), 0);
  }
});

test("a reply that is not JSON is an error", async () => {
  const s = setup();
  s.search.submit("drill");
  s.f.calls[0].resolve({ ok: true, status: 200, json: () => Promise.reject(new SyntaxError("bad")) });
  await settle();
  assert.equal(s.last().state, "error");
});

test("one letter asks nothing and says to type more; blank is idle", () => {
  const s = setup();
  s.search.input("d");
  s.c.tick(1000);
  assert.equal(s.f.calls.length, 0);
  assert.equal(s.last().state, "short");
  assert.equal(core.describe(s.last()), "Type at least 2 letters to search.");
  s.search.submit("   ");
  assert.equal(s.last().state, "idle");
  assert.equal(core.describe(s.last()), "");
  assert.equal(s.f.calls.length, 0);
});

test("Escape clears: the request stops and the status empties", () => {
  const s = setup();
  s.search.submit("drill");
  s.search.clear();
  assert.equal(s.f.calls[0].aborted, true);
  assert.equal(s.last().state, "idle");
  assert.equal(s.c.pending(), 0);
});

test("the query is trimmed, its spaces joined and cut to 200 characters", () => {
  assert.equal(core.norm("  drill \n press  "), "drill press");
  assert.equal(core.norm("x".repeat(500)).length, core.MAX_QUERY_CHARS);
  const s = setup();
  s.search.submit("y".repeat(300));
  assert.equal(s.f.calls[0].url, ORIGIN + "/widget/gftb/search?q=" + "y".repeat(200));
});

test("every state has words, and loading states are not empty", () => {
  for (const state of ["short", "loading", "slow", "notready", "error", "timeout"]) {
    assert.ok(core.describe({ state, query: "q" }).length > 5, state);
  }
});

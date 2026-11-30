/*
 * lz-contest-calendar front-end enhancement. Vanilla JS, no network, inlined byte-for-byte.
 * The page is complete without this script; everything here only enhances it.
 *
 * DOM CONTRACT (templates/page.html.j2 must render exactly this):
 *
 *   <script type="application/json" id="i18n">  the `js` subtree of i18n/<lang>.yaml, as JSON
 *   <html lang="bg|en">                         page language (also the value stored as the choice)
 *   .day[data-date="YYYY-MM-DD"]                one day group (Europe/Sofia date); contains
 *       .day-title                              sticky header; text is relabelled by the tick
 *       .card ...                               the contest cards of that day
 *   .card                                       one contest (a <details> element)
 *       data-start, data-end                    UTC epoch seconds (integers)
 *       data-mode                               space-separated normalised modes, e.g. "CW SSB"
 *                                               (CW, SSB, DIGITAL, RTTY; empty/absent if unknown)
 *       data-band                               space-separated bands, e.g. "40m 20m"
 *       .name                                   contest name (text searched by #q)
 *       .badge                                  status badge; text and data-state (live|soon) set here
 *   #filters[hidden]                            filter bar; the `hidden` attribute is removed by JS
 *       button.chip[data-filter="mode|band"][data-value="CW"][aria-pressed]
 *                                               toggle chip (OR within a group, AND across groups)
 *       input#q                                 search box (type="search")
 *       button#clear                            clears all filters
 *   #empty[hidden]                              element shown when no card matches; text set from i18n
 *   #theme-toggle                               button; toggles <html data-theme="light|dark">
 *   #lang-switch a[data-lang][href]             language links; JS appends the current query string
 *
 * i18n keys read from #i18n: live_now, starts_in ("{n} {unit}"), unit_min, unit_h, unit_d,
 * today, tomorrow, ended, no_match, day_label ("{weekday}", "{day}", "{month}"), weekdays
 * (Monday first), months.
 *
 * URL state: ?mode=CW,SSB&band=40m&q=lz (replaceState; comma-separated within a group).
 * localStorage keys (always in try/catch): lzcc-theme, lzcc-lang.
 */
(function () {
  "use strict";

  var T = {};
  try {
    T = JSON.parse(document.getElementById("i18n").textContent);
  } catch (e) {
    return;
  }

  function fmt(s, vars) {
    return s.replace(/\{(\w+)\}/g, function (m, k) {
      return vars[k] === undefined ? m : String(vars[k]);
    });
  }

  function store(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch (e) {}
  }

  function stored(key) {
    try {
      return localStorage.getItem(key);
    } catch (e) {
      return null;
    }
  }

  function all(sel, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(sel));
  }

  var cards = all(".card");
  var days = all(".day");
  var filters = document.getElementById("filters");
  var search = document.getElementById("q");
  var empty = document.getElementById("empty");

  /* ---- filters ---- */
  var state = { mode: [], band: [], q: "" };

  function readUrl() {
    var p = new URLSearchParams(location.search);
    ["mode", "band"].forEach(function (k) {
      state[k] = (p.get(k) || "").split(",").filter(Boolean);
    });
    state.q = p.get("q") || "";
  }

  function writeUrl() {
    var p = new URLSearchParams();
    if (state.mode.length) p.set("mode", state.mode.join(","));
    if (state.band.length) p.set("band", state.band.join(","));
    if (state.q) p.set("q", state.q);
    var qs = p.toString();
    history.replaceState(null, "", location.pathname + (qs ? "?" + qs : "") + location.hash);
    all("#lang-switch a[data-lang]").forEach(function (a) {
      if (!a.dataset.base) a.dataset.base = a.getAttribute("href").split("?")[0];
      a.setAttribute("href", a.dataset.base + (qs ? "?" + qs : ""));
    });
  }

  function words(el, attr) {
    return (el.getAttribute(attr) || "").split(/\s+/).filter(Boolean);
  }

  function matches(card) {
    var ok = function (key, attr) {
      if (!state[key].length) return true;
      var have = words(card, attr);
      return state[key].some(function (v) {
        return have.indexOf(v) !== -1;
      });
    };
    var name = (card.querySelector(".name") || card).textContent.toLowerCase();
    return ok("mode", "data-mode") && ok("band", "data-band") && name.indexOf(state.q.toLowerCase()) !== -1;
  }

  function applyFilters() {
    cards.forEach(function (c) {
      c.dataset.filtered = matches(c) ? "" : "1";
    });
    updateVisibility();
  }

  function syncControls() {
    all("button.chip[data-filter]", filters).forEach(function (b) {
      var on = state[b.dataset.filter].indexOf(b.dataset.value) !== -1;
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
    if (search) search.value = state.q;
  }

  function toggle(kind, value) {
    var list = state[kind];
    var i = list.indexOf(value);
    if (i === -1) list.push(value);
    else list.splice(i, 1);
  }

  function initFilters() {
    if (!filters) return;
    readUrl();
    filters.hidden = false;
    syncControls();
    filters.addEventListener("click", function (ev) {
      var b = ev.target.closest("button");
      if (!b || !filters.contains(b)) return;
      if (b.id === "clear") {
        state = { mode: [], band: [], q: "" };
      } else if (b.dataset.filter) {
        toggle(b.dataset.filter, b.dataset.value);
      } else {
        return;
      }
      syncControls();
      writeUrl();
      applyFilters();
    });
    if (search) {
      search.addEventListener("input", function () {
        state.q = search.value.trim();
        writeUrl();
        applyFilters();
      });
    }
    writeUrl();
    applyFilters();
  }

  /* ---- 60 s tick: badges, ended cards, day headers ---- */
  function updateVisibility() {
    var shown = 0;
    cards.forEach(function (c) {
      c.hidden = c.dataset.ended === "1" || c.dataset.filtered === "1";
      if (!c.hidden) shown += 1;
    });
    days.forEach(function (d) {
      d.hidden = !all(".card", d).some(function (c) {
        return !c.hidden;
      });
    });
    if (empty) {
      empty.textContent = T.no_match;
      empty.hidden = shown !== 0;
    }
  }

  function badgeText(start, now) {
    var mins = Math.max(1, Math.round((start - now) / 60));
    var n = mins;
    var unit = T.unit_min;
    if (mins >= 48 * 60) {
      n = Math.floor(mins / 1440);
      unit = T.unit_d;
    } else if (mins >= 60) {
      n = Math.floor(mins / 60);
      unit = T.unit_h;
    }
    return fmt(T.starts_in, { n: n, unit: unit });
  }

  function sofiaDate(epochMs) {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: "Europe/Sofia",
      year: "numeric",
      month: "2-digit",
      day: "2-digit"
    }).format(new Date(epochMs));
  }

  function dayTitle(iso, nowMs) {
    if (iso === sofiaDate(nowMs)) return T.today;
    if (iso === sofiaDate(nowMs + 86400000)) return T.tomorrow;
    var p = iso.split("-");
    var dt = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2]));
    return fmt(T.day_label, {
      weekday: T.weekdays[(dt.getUTCDay() + 6) % 7],
      day: +p[2],
      month: T.months[+p[1] - 1]
    });
  }

  function tick() {
    var nowMs = Date.now();
    var now = nowMs / 1000;
    cards.forEach(function (c) {
      var start = +c.dataset.start;
      var end = +c.dataset.end;
      var badge = c.querySelector(".badge");
      if (end <= now) {
        c.dataset.ended = "1";
        if (badge) badge.textContent = T.ended;
      } else if (start <= now) {
        if (badge) {
          badge.textContent = T.live_now;
          badge.dataset.state = "live";
        }
      } else if (badge) {
        badge.textContent = badgeText(start, now);
        badge.dataset.state = "soon";
      }
    });
    days.forEach(function (d) {
      var title = d.querySelector(".day-title");
      if (title && d.dataset.date) title.textContent = dayTitle(d.dataset.date, nowMs);
    });
    updateVisibility();
  }

  /* ---- theme and language memory ---- */
  function initTheme() {
    var root = document.documentElement;
    var saved = stored("lzcc-theme");
    if (saved === "light" || saved === "dark") root.dataset.theme = saved;
    var btn = document.getElementById("theme-toggle");
    if (!btn) return;
    btn.addEventListener("click", function () {
      var cur = root.dataset.theme;
      if (!cur) cur = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
      var next = cur === "dark" ? "light" : "dark";
      root.dataset.theme = next;
      store("lzcc-theme", next);
    });
  }

  function initLang() {
    var sw = document.getElementById("lang-switch");
    if (!sw) return;
    sw.addEventListener("click", function (ev) {
      var a = ev.target.closest("a[data-lang]");
      if (a) store("lzcc-lang", a.dataset.lang);
    });
  }

  initTheme();
  initLang();
  initFilters();
  tick();
  setInterval(tick, 60000);
})();

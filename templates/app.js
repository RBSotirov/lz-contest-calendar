/*
 * lz-contest-calendar front-end enhancement. Vanilla JS, no network, inlined byte-for-byte.
 * The page is complete without this script; everything here only enhances it.
 *
 * DOM CONTRACT (templates/page.html.j2 must render exactly this):
 *
 *   <script type="application/json" id="i18n">  the `js` subtree of i18n/<lang>.yaml, as JSON
 *   <html lang="bg|en">                         page language (also the value stored as the choice)
 *   .day[data-date="YYYY-MM-DD"]                one day group (site-zone date, rebuilt in the visitor zone); contains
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
 *   #filter-panel                               wraps #filters-btn and #filter-panel-body (#filters and .legend);
 *                                               JS adds class "js" and toggles class "open"
 *       button#filters-btn[hidden]              narrow-screen toggle; `hidden` removed by JS, aria-expanded kept in sync
 *   header time[datetime]                       last refresh (ISO UTC); its text is rewritten in the active zone
 *   dl .when                                    the Local/UTC rows (dt, dd) of a one-slot card; rebuilt per zone
 *   .times                                      summary time line; rebuilt per zone
 *   .slot                                       data-start, data-end, text line (.slot-local, .slot-utc) and one <a>
 *   #empty[hidden]                             element shown when no card matches; text set from i18n
 *   #theme-toggle                               button; toggles <html data-theme="light|dark">
 *   #lang-switch a[data-lang][href]             language links; JS appends the current query string
 *
 * i18n keys read from #i18n: utc, local, filters, filters_btn ("{n}"), live_now, starts_in ("{n} {unit}"), unit_min, unit_h, unit_d,
 * today, tomorrow, ended, no_match, day_label ("{weekday}", "{day}", "{month}"), weekdays
 * (Monday first), months.
 *
 * URL state: ?mode=CW,SSB&band=40m&q=lz (replaceState; comma-separated within a group).
 * localStorage keys (always in try/catch): lzcc-theme, lzcc-lang, lzcc-tz ("site" | "visitor").
 */
/* ---- pure logic (no DOM), also loaded by tests/js/app_logic.test.js ---- */
var LZ = (function () {
  "use strict";

  function fmt(s, vars) {
    return s.replace(/\{(\w+)\}/g, function (m, k) {
      return vars[k] === undefined ? m : String(vars[k]);
    });
  }

  var formatters = {};

  function formatter(kind, tz) {
    var key = kind + "|" + tz;
    if (!formatters[key]) {
      formatters[key] =
        kind === "date"
          ? new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" })
          : new Intl.DateTimeFormat("en-GB", { timeZone: tz, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
    }
    return formatters[key];
  }

  function localDate(ms, tz) {
    return formatter("date", tz).format(new Date(ms));
  }

  function clock(ms, tz) {
    return formatter("clock", tz).format(new Date(ms));
  }

  /* Sessions of one contest on one visitor-zone day (max(start, now)) form one card; cards sort like the server. */
  function groupSessions(sessions, tz, nowMs) {
    var nowS = nowMs / 1000;
    var cards = {};
    var list = [];
    sessions
      .filter(function (s) {
        return s.end > nowS;
      })
      .sort(function (a, b) {
        return a.start - b.start;
      })
      .forEach(function (s) {
        var key = s.id + "|" + localDate(Math.max(s.start * 1000, nowMs), tz);
        if (!cards[key]) {
          cards[key] = { id: s.id, name: s.name, at: Math.max(s.start, nowS), first: s.start, slots: [] };
          list.push(cards[key]);
        }
        cards[key].slots.push({ start: s.start, end: s.end });
      });
    list.sort(function (a, b) {
      if (a.at !== b.at) return a.at - b.at;
      if (a.first !== b.first) return a.first - b.first;
      if (a.name !== b.name) return a.name < b.name ? -1 : 1;
      return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
    });
    var days = [];
    list.forEach(function (c) {
      var date = localDate(c.at * 1000, tz);
      if (!days.length || days[days.length - 1].date !== date) days.push({ date: date, cards: [] });
      days[days.length - 1].cards.push({ id: c.id, slots: c.slots });
    });
    return days;
  }

  /* Live while any slot runs, otherwise the earliest slot still to start, otherwise ended. */
  function pickSlot(slots, nowS) {
    var soon = null;
    for (var i = 0; i < slots.length; i++) {
      var s = slots[i];
      if (s.start <= nowS && nowS < s.end) return { state: "live", slot: s };
      if (s.start > nowS && (!soon || s.start < soon.start)) soon = s;
    }
    return soon ? { state: "soon", slot: soon } : { state: "ended", slot: slots[slots.length - 1] };
  }

  function dayTitle(iso, nowMs, tz, T) {
    var today = localDate(nowMs, tz);
    if (iso === today) return T.today;
    var t = today.split("-");
    if (iso === new Date(Date.UTC(+t[0], +t[1] - 1, +t[2] + 1)).toISOString().slice(0, 10)) return T.tomorrow;
    var p = iso.split("-");
    var dt = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2]));
    return fmt(T.day_label, {
      weekday: T.weekdays[(dt.getUTCDay() + 6) % 7],
      day: +p[2],
      month: T.months[+p[1] - 1]
    });
  }

  /* Zone names whose clock is UTC, so the UTC time is shown once. Keep in step with render.UTC_ZONES. */
  var UTC_ZONES = ["UTC", "Etc/UTC", "Etc/UCT", "UCT", "Etc/Universal", "Universal", "Etc/Zulu", "Zulu", "Etc/GMT", "GMT"];

  function isUtc(tz) {
    return UTC_ZONES.indexOf(tz) !== -1;
  }

  function dayMonth(iso, months) {
    var p = iso.split("-");
    return +p[2] + " " + months[+p[1] - 1];
  }

  /* "D Mon HH:MM" of one moment. Mirrors render._last_refresh. */
  function stamp(ms, tz, months) {
    return dayMonth(localDate(ms, tz), months) + " " + clock(ms, tz);
  }

  /* "D Mon HH:MM" window: clocks only for a same-day window unless `full`. Mirrors render._fmt_range. */
  function range(startMs, endMs, tz, months, full) {
    var a = localDate(startMs, tz);
    var b = localDate(endMs, tz);
    if (!full && a === b) return clock(startMs, tz) + "\u2013" + clock(endMs, tz);
    return dayMonth(a, months) + " " + clock(startMs, tz) + " \u2013 " + dayMonth(b, months) + " " + clock(endMs, tz);
  }

  /* The pieces of a "local, UTC, utc" line as [{cls, text}] (cls may be null); a UTC zone shows the time once. */
  function zonedParts(localCls, utcCls, local, utc, tz, utcLabel) {
    if (isUtc(tz)) return [{ cls: utcCls, text: utc }, { cls: null, text: " " + utcLabel }];
    return [
      { cls: localCls, text: local },
      { cls: null, text: " \u00b7 " + utcLabel + " " },
      { cls: utcCls, text: utc }
    ];
  }

  /* A card's summary time line: the range of a single slot, the start clocks of several. */
  function timesParts(slots, tz, months, utcLabel) {
    if (slots.length > 1) {
      var starts = function (zone) {
        return slots
          .map(function (s) {
            return clock(s.start * 1000, zone);
          })
          .join(", ");
      };
      return zonedParts("times-local", "times-utc", starts(tz), starts("UTC"), tz, utcLabel);
    }
    var one = function (zone) {
      return range(slots[0].start * 1000, slots[0].end * 1000, zone, months, false);
    };
    return zonedParts(null, null, one(tz), one("UTC"), tz, utcLabel);
  }

  /* One session line: the full range in both zones. */
  function slotParts(slot, tz, months, utcLabel) {
    var full = function (zone) {
      return range(slot.start * 1000, slot.end * 1000, zone, months, true);
    };
    return zonedParts("slot-local", "slot-utc", full(tz), full("UTC"), tz, utcLabel);
  }

  /* The Local/UTC rows of a single-slot card's detail list as [label, text]; a UTC zone has just the UTC row. */
  function whenRows(slot, tz, months, T) {
    var full = function (zone) {
      return range(slot.start * 1000, slot.end * 1000, zone, months, true);
    };
    return isUtc(tz) ? [[T.utc, full("UTC")]] : [[T.local, full(tz)], [T.utc, full("UTC")]];
  }

  /* The zone the page shows: the visitor's, unless it is missing, equals the site's, or the visitor chose "site". */
  function activeZone(siteTz, visitorTz, choice) {
    if (!visitorTz || visitorTz === siteTz || (isUtc(visitorTz) && isUtc(siteTz))) {
      return { zone: siteTz, switchable: false };
    }
    return { zone: choice === "site" ? siteTz : visitorTz, switchable: true };
  }

  return {
    fmt: fmt,
    localDate: localDate,
    clock: clock,
    range: range,
    stamp: stamp,
    isUtc: isUtc,
    UTC_ZONES: UTC_ZONES,
    timesParts: timesParts,
    slotParts: slotParts,
    whenRows: whenRows,
    activeZone: activeZone,
    groupSessions: groupSessions,
    pickSlot: pickSlot,
    dayTitle: dayTitle
  };
})();

(function () {
  "use strict";

  if (typeof document === "undefined") return;

  var T = {};
  try {
    T = JSON.parse(document.getElementById("i18n").textContent);
  } catch (e) {
    return;
  }

  var fmt = LZ.fmt;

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

  var siteTz = document.documentElement.dataset.siteTz || "UTC";
  var activeTz = siteTz;
  var cards = all(".card");
  var days = all(".day");
  var filters = document.getElementById("filters");
  var search = document.getElementById("q");
  var empty = document.getElementById("empty");
  var panel = document.getElementById("filter-panel");
  var filtersBtn = document.getElementById("filters-btn");

  /* ---- filters ---- */
  var state = { mode: [], band: [], q: "" };

  function readUrl() {
    var p = new URLSearchParams(location.search);
    ["mode", "band"].forEach(function (k) {
      state[k] = (p.get(k) || "").split(",").filter(Boolean);
    });
    state.q = p.get("q") || "";
  }

  function updateFiltersLabel() {
    if (!filtersBtn) return;
    var n = state.mode.length + state.band.length + (state.q ? 1 : 0);
    filtersBtn.textContent = n > 0 ? fmt(T.filters_btn, { n: n }) : T.filters;
  }

  function writeUrl() {
    updateFiltersLabel();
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
    if (panel && filtersBtn) {
      panel.classList.add("js");
      filtersBtn.hidden = false;
      filtersBtn.addEventListener("click", function () {
        var open = panel.classList.toggle("open");
        filtersBtn.setAttribute("aria-expanded", open ? "true" : "false");
      });
    }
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

  function tick() {
    var nowMs = Date.now();
    var now = nowMs / 1000;
    cards.forEach(function (c) {
      var slots = all(".slot", c).map(function (li) {
        return { start: +li.dataset.start, end: +li.dataset.end };
      });
      if (!slots.length) return;
      var pick = LZ.pickSlot(slots, now);
      var badge = c.querySelector(".badge");
      if (pick.state === "ended") {
        c.dataset.ended = "1";
        if (badge) badge.textContent = T.ended;
      } else if (badge) {
        badge.textContent = pick.state === "live" ? T.live_now : badgeText(pick.slot.start, now);
        badge.dataset.state = pick.state;
      }
    });
    days.forEach(function (d) {
      var title = d.querySelector(".day-title");
      if (title && d.dataset.date) title.textContent = LZ.dayTitle(d.dataset.date, nowMs, activeTz, T);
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

  /* ---- visitor time zone: rebuild the day groups from the slots, or restore the server markup ---- */

  /* Text pieces as nodes: a span for a piece with a class, a text node otherwise. */
  function fill(node, parts, before) {
    parts.forEach(function (p) {
      var n = p.cls ? document.createElement("span") : document.createTextNode(p.text);
      if (p.cls) {
        n.className = p.cls;
        n.textContent = p.text;
      }
      node.insertBefore(n, before || null);
    });
  }

  /* The Local/UTC rows (dt, dd) opening a one-slot card's detail list, for the zone shown. */
  function setWhenRows(card, slot, tz) {
    all("dl .when", card).forEach(function (n) {
      n.parentNode.removeChild(n);
    });
    var dl = card.querySelector("dl");
    if (!slot) return;
    if (!dl) {
      dl = document.createElement("dl");
      card.insertBefore(dl, card.querySelector(".slots"));
    }
    var rows = LZ.whenRows(slot, tz, T.months, T);
    rows.reverse().forEach(function (row) {
      var dd = document.createElement("dd");
      var dt = document.createElement("dt");
      dd.className = dt.className = "when";
      dt.textContent = row[0];
      dd.textContent = row[1];
      dl.insertBefore(dd, dl.firstChild);
      dl.insertBefore(dt, dd);
    });
  }

  /* The visitor-zone day sections, built from clones so the pristine server markup stays untouched. */
  function buildVisitorDays(pristine, tz, nowMs) {
    var work = [];
    pristine.forEach(function (d) {
      var c = d.cloneNode(true);
      work = work.concat(all(".card", c));
    });
    var sessions = [];
    var slotNodes = {};
    var shells = {};
    work.forEach(function (c) {
      var id = c.dataset.contest;
      if (!shells[id]) {
        shells[id] = c.cloneNode(true);
        all(".slot", shells[id]).forEach(function (li) {
          li.parentNode.removeChild(li);
        });
      }
      var nameEl = c.querySelector(".name");
      all(".slot", c).forEach(function (li) {
        var key = id + "|" + li.dataset.start + "|" + li.dataset.end;
        (slotNodes[key] = slotNodes[key] || []).push(li);
        sessions.push({
          id: id,
          name: nameEl ? nameEl.textContent : "",
          start: +li.dataset.start,
          end: +li.dataset.end
        });
      });
    });

    var dayShell = pristine[0].cloneNode(true);
    all(".card", dayShell).forEach(function (c) {
      c.parentNode.removeChild(c);
    });

    return LZ.groupSessions(sessions, tz, nowMs).map(function (g) {
      var day = dayShell.cloneNode(true);
      day.dataset.date = g.date;
      var holder = day.querySelector(".cards") || day;
      g.cards.forEach(function (gc) {
        var card = shells[gc.id].cloneNode(true);
        var list = card.querySelector("ul.slots");
        var multi = gc.slots.length > 1;
        var first = gc.slots[0];
        var last = gc.slots[gc.slots.length - 1];
        gc.slots.forEach(function (s) {
          var li = slotNodes[gc.id + "|" + s.start + "|" + s.end].shift();
          var link = li.querySelector("a");
          if (link) {
            link.textContent = link.textContent.replace(/ \d\d:\d\d$/, "") + (multi ? " " + LZ.clock(s.start * 1000, tz) : "");
          }
          while (li.firstChild && li.firstChild !== link) li.removeChild(li.firstChild);
          fill(li, LZ.slotParts(s, tz, T.months, T.utc), link);
          li.insertBefore(document.createTextNode(" "), link);
          if (list) list.appendChild(li);
        });
        card.dataset.start = first.start;
        card.dataset.end = last.end;
        var times = card.querySelector(".times");
        if (times) {
          times.textContent = "";
          fill(times, LZ.timesParts(gc.slots, tz, T.months, T.utc));
        }
        setWhenRows(card, multi ? null : first, tz);
        holder.appendChild(card);
      });
      return day;
    });
  }

  /* The header's last refresh, in the zone shown. */
  function updateRefresh() {
    var stamp = document.querySelector("header time[datetime]");
    var ms = stamp ? Date.parse(stamp.getAttribute("datetime")) : NaN;
    if (!isNaN(ms)) stamp.textContent = LZ.stamp(ms, activeTz, T.months);
  }

  function swapDays(newDays) {
    var main = document.querySelector("main");
    all(".day", main).forEach(function (d) {
      main.removeChild(d);
    });
    newDays.forEach(function (d) {
      main.insertBefore(d, empty);
    });
    cards = all(".card");
    days = all(".day");
    updateRefresh();
    applyFilters();
    tick();
  }

  function initTz() {
    var visitorTz = "";
    try {
      visitorTz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    } catch (e) {}
    var main = document.querySelector("main");
    var note = document.getElementById("tz-note");
    var text = document.getElementById("tz-text");
    var btn = document.getElementById("tz-toggle");
    if (!main || !empty || !note || !text || !btn || !all(".day", main).length) return;
    var choice = stored("lzcc-tz") === "site" ? "site" : "visitor";
    if (!LZ.activeZone(siteTz, visitorTz, choice).switchable) return;
    var pristine = all(".day", main).map(function (d) {
      return d.cloneNode(true);
    });

    function show() {
      var visitor = activeTz !== siteTz;
      text.textContent = fmt(visitor ? T.tz_visitor : T.tz_site, { zone: activeTz });
      btn.textContent = visitor ? T.tz_use_site : T.tz_use_visitor;
      note.hidden = false;
    }

    function apply(wanted) {
      try {
        var zone = LZ.activeZone(siteTz, visitorTz, wanted).zone;
        var built =
          zone === siteTz
            ? pristine.map(function (d) {
                return d.cloneNode(true);
              })
            : buildVisitorDays(pristine, zone, Date.now());
        activeTz = zone;
        swapDays(built);
        show();
      } catch (e) {
        activeTz = siteTz;
        swapDays(
          pristine.map(function (d) {
            return d.cloneNode(true);
          })
        );
        note.hidden = true;
      }
    }

    btn.addEventListener("click", function () {
      choice = activeTz === siteTz ? "visitor" : "site";
      store("lzcc-tz", choice);
      apply(choice);
    });
    if (choice === "visitor") apply(choice);
    else show();
  }

  initTheme();
  initLang();
  initTz();
  initFilters();
  tick();
  setInterval(tick, 60000);
})();

if (typeof module === "object" && module.exports) module.exports = LZ;

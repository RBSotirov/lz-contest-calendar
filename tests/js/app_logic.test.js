"use strict";
// Pure-logic tests for templates/app.js (run by tests/test_app_js.py, or directly: node tests/js/app_logic.test.js [parity.json]).
const assert = require("assert");
const fs = require("fs");
const path = require("path");

const LZ = require(path.join(__dirname, "..", "..", "templates", "app.js"));
const SOFIA = "Europe/Sofia";
const LA = "America/Los_Angeles";
const utc = (y, mo, d, h, mi) => Date.UTC(y, mo - 1, d, h || 0, mi || 0);
const T = {
  today: "Today",
  tomorrow: "Tomorrow",
  day_label: "{weekday}, {month} {day}",
  weekdays: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
  utc: "UTC",
  local: "Local time",
  months: ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
};

// localDate / clock: Sofia DST switches (2026-03-29 03:00 -> 04:00 local, 2026-10-25 04:00 -> 03:00 local).
assert.strictEqual(LZ.localDate(utc(2026, 3, 28, 21, 59), SOFIA), "2026-03-28");
assert.strictEqual(LZ.localDate(utc(2026, 3, 28, 22, 0), SOFIA), "2026-03-29");
assert.strictEqual(LZ.localDate(utc(2026, 3, 29, 20, 59), SOFIA), "2026-03-29");
assert.strictEqual(LZ.localDate(utc(2026, 3, 29, 21, 0), SOFIA), "2026-03-30");
assert.strictEqual(LZ.localDate(utc(2026, 10, 24, 21, 0), SOFIA), "2026-10-25");
assert.strictEqual(LZ.localDate(utc(2026, 10, 25, 21, 59), SOFIA), "2026-10-25");
assert.strictEqual(LZ.localDate(utc(2026, 10, 25, 22, 0), SOFIA), "2026-10-26");
assert.strictEqual(LZ.clock(utc(2026, 3, 29, 0, 59), SOFIA), "02:59");
assert.strictEqual(LZ.clock(utc(2026, 3, 29, 1, 0), SOFIA), "04:00");
assert.strictEqual(LZ.clock(utc(2026, 10, 25, 0, 30), SOFIA), "03:30");
assert.strictEqual(LZ.clock(utc(2026, 10, 25, 1, 30), SOFIA), "03:30");

// localDate / clock: Los Angeles around midnight (PST in December, PDT in July); midnight reads 00:00, not 24:00.
assert.strictEqual(LZ.localDate(utc(2026, 12, 1, 7, 59), LA), "2026-11-30");
assert.strictEqual(LZ.localDate(utc(2026, 12, 1, 8, 0), LA), "2026-12-01");
assert.strictEqual(LZ.clock(utc(2026, 12, 1, 8, 0), LA), "00:00");
assert.strictEqual(LZ.clock(utc(2026, 12, 1, 7, 59), LA), "23:59");
assert.strictEqual(LZ.localDate(utc(2026, 7, 1, 6, 59), LA), "2026-06-30");
assert.strictEqual(LZ.localDate(utc(2026, 7, 1, 7, 0), LA), "2026-07-01");

// groupSessions
const sec = (ms) => ms / 1000;
const sess = (id, name, startMs, endMs) => ({ id, name, start: sec(startMs), end: sec(endMs) });
const now = utc(2026, 12, 1, 6, 0);

{
  // Sofia (UTC+2) puts all three sessions on 12-01 or later; Los Angeles (UTC-8) splits them.
  const sessions = [
    sess("7", "Alpha", utc(2026, 12, 1, 22, 0), utc(2026, 12, 2, 0, 0)), // Sofia 12-02 00:00, LA 12-01 14:00
    sess("7", "Alpha", utc(2026, 12, 1, 8, 0), utc(2026, 12, 1, 10, 0)), // Sofia 12-01 10:00, LA 12-01 00:00
    sess("9", "Beta", utc(2026, 12, 1, 12, 0), utc(2026, 12, 1, 14, 0)), // Sofia 12-01 14:00, LA 12-01 04:00
  ];
  const sofia = LZ.groupSessions(sessions, SOFIA, now);
  assert.deepStrictEqual(
    sofia.map((d) => [d.date, d.cards.map((c) => [c.id, c.slots.length])]),
    [
      ["2026-12-01", [["7", 1], ["9", 1]]],
      ["2026-12-02", [["7", 1]]],
    ]
  );
  const la = LZ.groupSessions(sessions, LA, now);
  assert.deepStrictEqual(
    la.map((d) => [d.date, d.cards.map((c) => [c.id, c.slots.map((s) => s.start)])]),
    [
      [
        "2026-12-01",
        [
          ["7", [sec(utc(2026, 12, 1, 8, 0)), sec(utc(2026, 12, 1, 22, 0))]],
          ["9", [sec(utc(2026, 12, 1, 12, 0))]],
        ],
      ],
    ]
  );
  assert.deepStrictEqual(la[0].cards[0].slots[0], { start: sec(utc(2026, 12, 1, 8, 0)), end: sec(utc(2026, 12, 1, 10, 0)) });
}

{
  // Ended sessions are dropped; a running one is bucketed by "now", and a session ending exactly now is ended.
  const sessions = [
    sess("1", "Done", utc(2026, 12, 1, 2, 0), utc(2026, 12, 1, 4, 0)),
    sess("2", "Edge", utc(2026, 12, 1, 4, 0), now),
    sess("3", "Running", utc(2026, 11, 30, 23, 0), utc(2026, 12, 1, 9, 0)),
  ];
  const groups = LZ.groupSessions(sessions, SOFIA, now);
  assert.deepStrictEqual(
    groups.map((d) => [d.date, d.cards.map((c) => c.id)]),
    [["2026-12-01", ["3"]]]
  );
  assert.deepStrictEqual(LZ.groupSessions([sessions[0]], SOFIA, now), []);
}

{
  // Card order: first slot's max(start, now), then name; same-time cards sort by name.
  const sessions = [
    sess("b", "Zulu", utc(2026, 12, 1, 12, 0), utc(2026, 12, 1, 13, 0)),
    sess("a", "Mike", utc(2026, 12, 1, 12, 0), utc(2026, 12, 1, 13, 0)),
    sess("c", "Late", utc(2026, 12, 1, 15, 0), utc(2026, 12, 1, 16, 0)),
    sess("d", "Early", utc(2026, 12, 1, 7, 0), utc(2026, 12, 1, 8, 0)),
  ];
  const ids = LZ.groupSessions(sessions, SOFIA, now)[0].cards.map((c) => c.id);
  assert.deepStrictEqual(ids, ["d", "a", "b", "c"]);
}

// pickSlot
{
  const slots = [
    { start: 100, end: 200 },
    { start: 300, end: 400 },
  ];
  assert.deepStrictEqual(LZ.pickSlot(slots, 150), { state: "live", slot: slots[0] });
  assert.deepStrictEqual(LZ.pickSlot(slots, 350), { state: "live", slot: slots[1] });
  assert.deepStrictEqual(LZ.pickSlot(slots, 100), { state: "live", slot: slots[0] });
  assert.deepStrictEqual(LZ.pickSlot(slots, 50), { state: "soon", slot: slots[0] });
  assert.deepStrictEqual(LZ.pickSlot(slots, 200), { state: "soon", slot: slots[1] });
  assert.strictEqual(LZ.pickSlot(slots, 250).slot, slots[1]);
  assert.strictEqual(LZ.pickSlot(slots, 400).state, "ended");
}

// dayTitle
{
  const at = utc(2026, 12, 1, 22, 30); // Sofia 12-02 00:30, LA 12-01 14:30
  assert.strictEqual(LZ.dayTitle("2026-12-02", at, SOFIA, T), "Today");
  assert.strictEqual(LZ.dayTitle("2026-12-03", at, SOFIA, T), "Tomorrow");
  assert.strictEqual(LZ.dayTitle("2026-12-01", at, LA, T), "Today");
  assert.strictEqual(LZ.dayTitle("2026-12-02", at, LA, T), "Tomorrow");
  assert.strictEqual(LZ.dayTitle("2026-12-05", at, SOFIA, T), "Sat, Dec 5");
  assert.strictEqual(LZ.dayTitle("2026-12-01", at, SOFIA, T), "Tue, Dec 1");
  // "Tomorrow" survives a 23 h / 25 h local day.
  const eve = utc(2026, 3, 28, 21, 30); // Sofia 03-28 23:30, next day has 23 h
  assert.strictEqual(LZ.dayTitle("2026-03-29", eve, SOFIA, T), "Tomorrow");
  assert.strictEqual(LZ.dayTitle("2026-03-30", eve, SOFIA, T), "Mon, Mar 30");
}

// range and activeZone
{
  const ten = utc(2026, 12, 1, 10, 0);
  const twelve = utc(2026, 12, 1, 12, 0);
  const next = utc(2026, 12, 2, 0, 0);
  assert.strictEqual(LZ.range(ten, twelve, "UTC", T.months, false), "10:00\u201312:00");
  assert.strictEqual(LZ.range(ten, twelve, "UTC", T.months, true), "1 Dec 10:00 \u2013 1 Dec 12:00");
  assert.strictEqual(LZ.range(ten, next, "UTC", T.months, false), "1 Dec 10:00 \u2013 2 Dec 00:00");
  // Sofia is UTC+2 in December; 22:00 UTC crosses into the next Sofia day.
  assert.strictEqual(LZ.range(utc(2026, 12, 1, 22, 0), utc(2026, 12, 1, 23, 0), SOFIA, T.months, false), "00:00\u201301:00");
  assert.deepStrictEqual(LZ.activeZone(SOFIA, LA, "visitor"), { zone: LA, switchable: true });
  assert.deepStrictEqual(LZ.activeZone(SOFIA, LA, null), { zone: LA, switchable: true });
  assert.deepStrictEqual(LZ.activeZone(SOFIA, LA, "site"), { zone: SOFIA, switchable: true });
  assert.deepStrictEqual(LZ.activeZone(SOFIA, SOFIA, "visitor"), { zone: SOFIA, switchable: false });
  assert.deepStrictEqual(LZ.activeZone(SOFIA, "", "visitor"), { zone: SOFIA, switchable: false });
  assert.deepStrictEqual(LZ.activeZone(SOFIA, undefined, "visitor"), { zone: SOFIA, switchable: false });
}

// stamp: the header's last refresh, converted like every other time.
{
  const at = utc(2026, 12, 1, 22, 30);
  assert.strictEqual(LZ.stamp(at, "UTC", T.months), "1 Dec 22:30");
  assert.strictEqual(LZ.stamp(at, SOFIA, T.months), "2 Dec 00:30");
  assert.strictEqual(LZ.stamp(at, LA, T.months), "1 Dec 14:30");
}

// UTC zones: the UTC time is shown once, followed by the label.
{
  for (const zone of ["UTC", "Etc/UTC", "GMT"]) assert.ok(LZ.isUtc(zone), zone);
  for (const zone of [SOFIA, LA, "Europe/London", "", undefined]) assert.ok(!LZ.isUtc(zone), String(zone));
  assert.deepStrictEqual(LZ.activeZone("UTC", "Etc/UTC", "visitor"), { zone: "UTC", switchable: false });
  assert.deepStrictEqual(LZ.activeZone(SOFIA, "UTC", "visitor"), { zone: "UTC", switchable: true });
  assert.deepStrictEqual(LZ.activeZone("UTC", SOFIA, "visitor"), { zone: SOFIA, switchable: true });

  const text = (parts) => parts.map((p) => p.text).join("");
  const one = [{ start: sec(utc(2026, 12, 1, 20, 0)), end: sec(utc(2026, 12, 1, 21, 0)) }];
  const two = one.concat([{ start: sec(utc(2026, 12, 1, 22, 0)), end: sec(utc(2026, 12, 1, 23, 0)) }]);
  assert.strictEqual(text(LZ.timesParts(one, "UTC", T.months, "UTC")), "20:00\u201321:00 UTC");
  assert.strictEqual(text(LZ.timesParts(one, SOFIA, T.months, "UTC")), "22:00\u201323:00 \u00b7 UTC 20:00\u201321:00");
  assert.strictEqual(text(LZ.timesParts(two, "UTC", T.months, "UTC")), "20:00, 22:00 UTC");
  assert.strictEqual(text(LZ.timesParts(two, SOFIA, T.months, "UTC")), "22:00, 00:00 \u00b7 UTC 20:00, 22:00");
  assert.deepStrictEqual(
    LZ.timesParts(two, "UTC", T.months, "UTC").map((p) => p.cls),
    ["times-utc", null]
  );
  assert.deepStrictEqual(
    LZ.timesParts(two, SOFIA, T.months, "UTC").map((p) => p.cls),
    ["times-local", null, "times-utc"]
  );
  assert.strictEqual(text(LZ.slotParts(one[0], "UTC", T.months, "UTC")), "1 Dec 20:00 \u2013 1 Dec 21:00 UTC");
  assert.deepStrictEqual(
    LZ.slotParts(one[0], SOFIA, T.months, "UTC").map((p) => p.cls),
    ["slot-local", null, "slot-utc"]
  );
  assert.deepStrictEqual(LZ.whenRows(one[0], "UTC", T.months, T), [["UTC", "1 Dec 20:00 \u2013 1 Dec 21:00"]]);
  assert.deepStrictEqual(LZ.whenRows(one[0], SOFIA, T.months, T), [
    ["Local time", "1 Dec 22:00 \u2013 1 Dec 23:00"],
    ["UTC", "1 Dec 20:00 \u2013 1 Dec 21:00"],
  ]);
}

// Parity with the server-rendered page (JSON written by tests/test_app_js.py).
if (process.argv[2]) {
  const data = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  assert.ok(data.days.length > 0 && data.sessions.length > 0, "parity fixture is empty");
  const got = LZ.groupSessions(data.sessions, data.tz, data.nowMs);
  assert.deepStrictEqual(got, data.days);
  assert.deepStrictEqual([...LZ.UTC_ZONES].sort(), data.utcZones, "UTC_ZONES differ from render.UTC_ZONES");
  assert.strictEqual(LZ.stamp(Date.parse(data.refresh.iso), data.tz, T.months), data.refresh.text);
}

console.log("app_logic: ok");

# Test fixtures

Real pages saved from contestcalendar.com (WA7BNM Contest Calendar), trimmed. Tests run offline and
use the fetch timestamp below as their fixed `now` (`FIXTURE_NOW` in `tests/conftest.py`).

- **Fetch timestamp (UTC, ISO 8601): `2026-11-30T12:01:52Z`** (the 5-week fetch; the other four
  fetches followed within 30 s: 8-day `12:01:54Z`, details 681 `12:02:22Z`, 562 `12:02:19Z`, 194 `12:02:16Z`)
- **Source charset:** UTF-8 (`Content-Type: text/html; charset=UTF-8`); fixtures are saved as UTF-8.
- **Requests made:** 5 GETs, `User-Agent: lz-contest-calendar/1.0.0 (LZ3RBS; +https://lz3rbs.com)`.

| File | URL |
|---|---|
| `fivewkcal.html` | https://www.contestcalendar.com/fivewkcal.php |
| `weeklycont.html` | https://www.contestcalendar.com/weeklycont.php |
| `details_681.html` | https://www.contestcalendar.com/contestdetails.php?ref=681 |
| `details_562.html` | https://www.contestcalendar.com/contestdetails.php?ref=562 |
| `details_194.html` | https://www.contestcalendar.com/contestdetails.php?ref=194 |

## What was trimmed

Markup around the rows (head, banner, nav, table/row structure, footer) is kept byte-for-byte.

- `fivewkcal.html`: kept 8 contests (refs 681, 44, 193, 699, 562, 194, 199, 713); all other rows and
  the later week sections were removed. The "Weekly Contests" section keeps the source's
  unclosed-`<tr>` chain (`<td>time</td><tr ...>`).
- `weeklycont.html`: kept 7 entries (anchors 20453, 20922, 21105, 21059, 21001, 21019, 21033), both
  in the link list and as detail blocks; the two `calgifgen.php?instanceid=0/1` list rows were removed.
- `details_*.html`: "Future Dates" and "Historical Dates" lists cut to at most 3 rows each.

## What the set covers

- multi-window: 699 (`... and<br/>&nbsp; ...`), 562 (four windows with `(CW)`/`(SSB)`/`(FM)`/`(Dig)` suffixes), 681 (two weekly windows)
- `HHMMZ, Mon D to HHMMZ, Mon D`: 194 (also crosses midnight: `2200Z, Dec 4 to 1600Z, Dec 6`), 199 (`... to 2400Z, Dec 13`)
- weekly format `0000Z-0100Z, Monday ( Nov 30)`: 681, 44
- name matching an exclude pattern: 44 "NCCC Sprint", 193 "QRP ARCI Topband Sprint", 713 "NTC QSO Party"
- in both the 5-week and the 8-day page (matched by name + time, see below): 681 (both windows), 44, 562, 194, 193
- only in the 5-week page: 199, 713, 699 (its Dec 3 window is in range but absent from the trimmed 8-day page)
- only in the 8-day page: "ARRL EME Contest" (anchor 20453, already running, ends 2359Z Nov 29 so it has ended at `FIXTURE_NOW`)

## Format findings that differ from SPEC.md

- **The 8-day page has no contest ID.** Its `#<id>` / `<a name="<id>">` anchors are per-occurrence
  instance IDs (e.g. `20922` for K1USN on Nov 30 and `21059` for K1USN on Dec 4; both are
  `ref=681` in the 5-week page), and the page contains no `contestdetails.php?ref=` links. Joining
  8-day entries to the 5-week list by ID is impossible; it has to use name + start time.
- 8-day names can differ from the 5-week names (live page: "OK1WC Memorial (MWC)" vs "OK1WC Memorial",
  "CWops Test (CWT)" vs "CWops Test"), so the name match must be tolerant of a trailing parenthetical.
- 8-day entries: the title row is `<tr><td colspan="3" class="bgray"><strong><a name="ID">NAME</a>: WINDOW</strong></td></tr>`
  followed by `Label:` / value rows (`Mode:`, `Bands:`, `Find rules at:` ...). Values such as
  `CW, Phone, Digital` and `160, 80, 40, 20, 15, 10m` appear; detail pages use `160m Only`, `10m Only`,
  `CW, SSB, FM, Digital`.
- Detail pages carry a `Status:` row and a `Future Dates` / `Historical Dates` list; the title row
  has no window.

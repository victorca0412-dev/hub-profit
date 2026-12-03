# HubProfit — Driver payouts ("you owe this driver")

Date: 2026-12-02 · Target release: v2.2.0 · Database v4 → v5

## Why

Victor has hired a driver. HubProfit already knows what each driver day
*cost* (the pay rate is frozen into the entry, `calculations.driver_cost`),
and charges it against net profit. What it has no idea about is whether
that money has actually been **handed over**. Victor wants one place that
says "you owe Alex $318.00 for 5 days / 212 packages" and a tick that says
**Paid**.

How he pays, in his words: Amazon pays him every Monday, and he will pay
the driver every Monday too. So pay is a weekly event, one lump sum per
driver for the week just finished.

## Goals

- Dashboard card showing, per driver, each **unpaid pay week** with days
  worked, packages delivered and the amount owed.
- A **Paid** tick per driver per week. Ticking records the amount paid and
  the date.
- A running "you owe <driver> $X" total across all unpaid finished weeks,
  so a skipped Monday carries forward instead of disappearing.
- If a day is edited, added or deleted inside a week that was already
  paid, the week shows the **difference** ("you owe $9.00 more" / "overpaid
  $9.00") rather than silently changing or hiding it.

## Non-goals

- Partial payments, advances, typed-in custom amounts (option 3, rejected
  for now — Victor wants a tick). May come later as an "amount" box.
- Ticking individual days (option 2, rejected).
- Paying drivers through the app, payroll, 1099s, tax withholding.
- Any change to net-profit math. Driver cost is already counted on the day
  the work happened (accrual). Marking a week paid changes nothing on the
  hero card, charts, History or CSV.

## Anti-goals (would be a failure even if it "works")

- A paid week whose amount quietly changes after the fact. The amount
  recorded at tick time is history and stays as recorded.
- An owed balance that resets when the dashboard's Week/Month/Year
  switcher changes, or when a new week starts.
- Reading the driver's *current* rate. Owed amounts come only from each
  entry's frozen `snap_driver_pay_*` via `driver_cost(entry)` — a raise
  must not reprice past weeks (same rule as v2.1.0).
- Losing an unpaid balance because a driver was deactivated.

## Approaches considered

1. **Tick a whole week per driver** — chosen by Victor. Matches how he
   actually pays (every Monday, last week). One tick per driver per week,
   clean history of what was paid and when.
2. Tick each day — finer-grained but 5+ ticks a week, and a single Monday
   payment doesn't map to days.
3. Record payments as amounts against a running balance — handles advances
   and odd amounts, but Victor asked for a tick and it's more typing.

## Design

### Pay week

Monday–Sunday, identical to `periods.range_for("week")` (the dashboard's
Week). A week is identified by its Monday date (`week_start`, ISO text).
Victor pays on the Monday after a week ends.

### Data (migration v5)

New table, created in `_migrate_to_v5` (explicit BEGIN/COMMIT per the
existing `migrate()` rules — no `with conn:`, no `executescript`):

```
driver_payouts
  id           INTEGER PRIMARY KEY AUTOINCREMENT
  business_id  INTEGER NOT NULL
  driver_id    INTEGER NOT NULL REFERENCES drivers(id)
  week_start   TEXT NOT NULL          -- Monday, YYYY-MM-DD
  amount       REAL NOT NULL          -- what was owed when ticked = what was paid
  days         INTEGER NOT NULL       -- snapshot at tick time, for the history line
  packages     INTEGER NOT NULL       -- snapshot at tick time
  paid_on      TEXT NOT NULL          -- local date the tick was made
  created_at   TEXT NOT NULL DEFAULT (datetime('now'))
INDEX on (business_id, driver_id, week_start)   -- NOT unique, see below
```

**A week may hold more than one payout row** (builder's call, from the
review). The first tick pays the week; if a later edit means more is owed,
a second tick ("Pay $9.00 difference") adds another row for just the
difference. What's outstanding for a week = recomputed amount − sum of its
payout rows. Nothing already recorded is ever rewritten, which is what the
"amount quietly changes" anti-goal requires.

The migration only creates a table; it touches no existing row, so it is
arithmetically inert.

**No backfill needed.** Checked read-only against the live lab DB on
2026-12-02: one driver (per-package), exactly one driver day, dated
2026-12-02 (the current week), nothing paid outside the app. So "every
driver entry, no start date" is correct on first deploy.

### Computing what's owed

For the active business, for each driver: take every entry with that
`driver_id`, bucket by week (Monday of `entry.date`), and sum
`driver_cost(entry)`, distinct dates (days) and packages per bucket. Then
join against `driver_payouts`:

Let `paid` = sum of that week's payout rows, `diff` = recomputed − paid.

| State | Shown as |
|---|---|
| no payout rows, week finished | **Unpaid** — amount owed, Paid tick |
| no payout rows, current week | "week not over" — still tickable (driver quits mid-week, or paid early) |
| payout rows, diff == 0 | **Paid $X on <date>** (latest `paid_on`) |
| payout rows, diff > 0 | Paid, plus "**you owe $diff more**" and a "Pay difference" tick |
| payout rows, diff < 0 | Paid, plus "overpaid $diff" (informational, does not reduce the owed total of other weeks) |

Money comparisons round to cents. Weeks whose recomputed amount is $0.00
and have no payout rows (e.g. a driver with a $0 frozen rate) are not
shown at all.

"You owe <driver>" total = for **finished** weeks only, the sum of every
positive `diff` (an unpaid week is just diff = full amount). The current,
unfinished week is shown on its own line but never counted in the total —
including an early-paid current week that has since gained days; its
"owe more" joins the total once the week ends.

### Dashboard card

New **Driver pay** card on the dashboard, below the stat cards. It ignores
the Week/Month/Year/All switcher. Shown when the business has
`drivers_enabled`, or when any driver still has an owed balance on a
finished week (so turning multi-driver mode off can't hide money owed).

```
 Driver pay
 ─────────────────────────────────────────────────────────────
 Alex   Week of Nov 24 – 30   5 days · 212 pkgs   $318.00   [ Paid ]
 Alex   Week of Dec 1 – 7     2 days ·  88 pkgs   $132.00   week not over
 You owe Alex $318.00
 ─────────────────────────────────────────────────────────────
 Recently paid: Alex · Nov 17 – 23 · $295.50 · paid Nov 24   [undo]
```

Inactive drivers appear only while they have something owed.

### Actions

- `POST /drivers/{driver_id}/weeks/{week_start}/paid` — records a payout
  for whatever is outstanding (`diff`) *at that moment*, with that
  moment's days/packages and `paid_on` = today. The form carries the
  amount the page showed (`expected`); the server refuses (re-renders, no
  write) unless `expected` equals the current outstanding amount and it is
  > 0. That one rule blocks a double-click double-pay and a tick from a
  stale page. Also validates: driver belongs to the active business;
  `week_start` is a real date and a Monday. Redirects back to the
  dashboard.
- `POST /drivers/{driver_id}/weeks/{week_start}/unpaid` — "undo" for a
  mis-click; deletes that week's **most recent** payout row only. Scoped by
  business.

Plain form POSTs + redirect, like every other action in the app (no JS
required).

### Tests (TDD, as before)

- owed amount uses the frozen rate, not the driver's current rate
- per-package and per-day drivers both bucket correctly; two entries on
  one date count as one day
- week boundaries: Sunday belongs to the week starting the previous
  Monday; a non-Monday `week_start` is rejected
- tick → row stored with that moment's amount; a second tick with the same
  `expected` is refused (double-click)
- edit a package count in a paid finished week → "owe more" shown and
  included in total; "Pay difference" adds a second row for just the
  difference and the week returns to Paid; undo removes only that row
- delete a day in a paid week → "overpaid", total unaffected
- current week paid early, then a day added → "owe more" on the line, not
  in the total; once the week is over it is in the total
- skipped weeks both appear and the total sums them
- deactivated driver with an unpaid week still appears
- business scoping: can't tick another business's driver
- migration v4 → v5 on a copy of a v4 DB leaves every existing value
  identical (same CSV-diff check used for v2.0.0)

## Left to the builder

- Where the payout query lives (a new `payouts_repo.py` is the natural fit,
  pure bucketing in `periods.py` or `calculations.py`).
- How many "recently paid" lines to show (suggest last 4 weeks).
- Visual styling of the card, matching existing `stat-card` / `chart-card`.
- Help/FAQ entry and CHANGELOG under v2.2.0; bump `__version__`.

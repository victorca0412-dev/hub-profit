# Driver Payouts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A dashboard "Driver pay" card listing each driver's unpaid Monday–Sunday weeks with a Paid tick, a running "You owe <driver> $X" total, and visible differences when a paid week changes.

**Architecture:** New `driver_payouts` table (schema v5) holds one row per payment, never rewritten. A pure module (`app/payouts.py`) buckets driver entries into weeks using the existing frozen `calculations.driver_cost`, joins payments, and assigns each week a status. `app/payouts_repo.py` stores payments and assembles the card's data for the active business. Two plain form-POST routes tick and undo.

**Tech Stack:** Python 3.12, FastAPI, Jinja2, SQLite, pytest (`.venv/Scripts/python -m pytest`).

**Spec:** `docs/superpowers/specs/2026-12-02-hubprofit-driver-payouts-design.md`

## Global Constraints

- Pay week is Monday–Sunday, identified by its Monday as ISO text `YYYY-MM-DD` (same as `periods.range_for("week")`).
- Owed amounts come ONLY from `calculations.driver_cost(entry)` (frozen `snap_driver_pay_*`). Never read `drivers.pay_rate` for owed math.
- A recorded payout row is never updated. Undo deletes only the most recent row for that driver-week.
- Money is compared and summed after rounding to cents (`round(x, 2)`).
- Marking paid changes no net-profit figure anywhere (hero, charts, History, CSV).
- Migrations: explicit `BEGIN`/`COMMIT` via the existing `migrate()`, no `with conn:`, no `executescript`, no `DROP COLUMN`.
- Every query is scoped by `business_id`.
- Release: `__version__ = "2.2.0"`, `SCHEMA_VERSION = 5`.
- Example names in code, tests and docs are invented (e.g. "Alex", "Sam"); the repo is public — never a real driver's name.

## Review Focus

1. A day's date edited from a paid week into another week → old week shows "overpaid", new week shows unpaid; total counts only the new week. (Task 2 test)
2. Same driver with two entries on one date → one day, both entries' pay summed; two different drivers on one date are independent. (Task 2 test)
3. `expected` blank, non-numeric, or stale (page loaded before an edit) → 409 re-render with message, no row written. (Task 4 test)
4. `week_start` garbage or not a Monday → 400, no row. Driver from another business → 404. (Task 4 test)
5. Float drift: three per-package days at a rate like $1.10 summing to a value that differs from the paid amount only below a cent must read as Paid, not "owe $0.00 more". (Task 2 test)

---

### Task 1: Schema v5 and payout storage

**Files:**
- Modify: `app/db.py` (add `_migrate_to_v5`, register in `MIGRATIONS`, `SCHEMA_VERSION = 5`)
- Create: `app/payouts_repo.py`
- Modify: `tests/test_driver_pay.py` (`test_version_is_four` → asserts `db.SCHEMA_VERSION`, renamed `test_version_is_current`)
- Test: `tests/test_payouts_repo.py`, `tests/test_migration.py`

**Interfaces:**
- Produces:
  - table `driver_payouts(id, business_id, driver_id, week_start, amount, days, packages, paid_on, created_at)` + non-unique index `idx_payouts_week(business_id, driver_id, week_start)`
  - `add_payout(conn, business_id: int, driver_id: int, week_start: str, amount: float, days: int, packages: int, paid_on: str) -> int`
  - `list_payouts(conn, business_id: int) -> list[dict]` (ordered by `week_start`, `id`)
  - `delete_latest_payout(conn, business_id: int, driver_id: int, week_start: str) -> bool` (highest `id` for that driver-week; False if none)
  - `driver_entries(conn, business_id: int) -> list[dict]` — every entry with `driver_id IS NOT NULL` for the business, via `entries_repo._row_to_entry`

- [ ] **Step 1: Write failing tests** in `tests/test_payouts_repo.py`:
  - `test_fresh_db_is_version_5` — `PRAGMA user_version` == 5 and `driver_payouts` exists.
  - `test_add_and_list_payout` — add (1, driver, "2026-11-23", 318.0, 5, 212, "2026-11-30") → `list_payouts(conn,1)` returns one dict with those values.
  - `test_two_payouts_same_week_allowed` — two adds for the same driver-week both stored.
  - `test_delete_latest_removes_only_newest` — after two adds, delete → one remains, amount is the first one's; delete again → True; third → False.
  - `test_payouts_scoped_by_business` — a payout for business 2 not in `list_payouts(conn, 1)`; `delete_latest_payout(conn, 1, ...)` on business 2's week returns False.
  - `test_driver_entries_excludes_owner_days_and_other_business` — owner day (no driver) and another business's driver day excluded.
  - In `tests/test_migration.py`: `test_v4_to_v5_changes_no_entry_or_net` — build a v4 DB with `init_db` while `SCHEMA_VERSION`/`MIGRATIONS` monkeypatched to stop at 4, add entries incl. a driver day, record `periods.aggregate` totals + `SELECT * FROM daily_entries`, then run real `migrate()`; rows and totals identical, version 5.

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_payouts_repo.py tests/test_migration.py -v` — Expected: new tests FAIL (no table / no module).

- [ ] **Step 3: Implement** `_migrate_to_v5(conn)` (CREATE TABLE IF NOT EXISTS + CREATE INDEX IF NOT EXISTS, docstring: only adds a table, arithmetically inert) and `app/payouts_repo.py` functions above. Each write function calls `conn.commit()` like `drivers_repo`.

- [ ] **Step 4: Run** the full suite `.venv/Scripts/python -m pytest -q` — Expected: all pass (272 + new).

- [ ] **Step 5: Commit** `feat: driver_payouts table (schema v5) and payout storage`

---

### Task 2: Week bucketing and status (pure)

**Files:**
- Create: `app/payouts.py`
- Test: `tests/test_payouts.py`

**Interfaces:**
- Consumes: `calculations.driver_cost(entry)`; payout dicts from `payouts_repo.list_payouts`.
- Produces:
  - `week_start_of(day: str) -> str` — Monday of the ISO date.
  - `driver_weeks(entries: list[dict], payouts: list[dict], driver_id: int, today: date) -> list[dict]` — one dict per week for that driver, newest first:
    `{"driver_id", "week_start", "week_end" (Sunday ISO), "days" (distinct dates), "packages", "amount" (round 2), "paid" (round 2 sum of payouts), "diff" (round(amount - paid, 2)), "finished" (week_end < today), "status", "last_paid_on" (max paid_on or None)}`
    with `status` one of `"unpaid"` (no payouts, finished), `"open"` (no payouts, not finished), `"paid"` (payouts, diff == 0), `"owe_more"` (diff > 0), `"overpaid"` (diff < 0).
    Weeks with `amount == 0` and no payouts are omitted. A week that has payouts but no entries any more (all days deleted) still appears (amount 0 → overpaid).
  - `owed_total(weeks: list[dict]) -> float` — `round(sum(w["diff"] for w in weeks if w["finished"] and w["diff"] > 0), 2)`.

- [ ] **Step 1: Write failing tests** (build entries with a local `_entry(date, packages, driver_id=1, model="per_package", rate=1.0)` helper carrying the fields `driver_cost` reads; payouts as plain dicts). `today = date(2026, 12, 2)` (a Wednesday) unless stated.
  - `test_week_start_of_sunday_is_previous_monday` — `"2026-12-06"` → `"2026-11-30"`; `"2026-11-30"` → itself.
  - `test_uses_frozen_rate` — entry snap rate 1.0, 48 pkgs → amount 48.0 (no driver record consulted).
  - `test_per_day_driver` — two per_day entries at 120.0 → amount 240.0, days 2.
  - `test_two_entries_same_date_one_day` — same driver, same date, 20 + 28 pkgs → days 1, packages 48, amount 48.0. Another driver's entry that date is not in this driver's weeks.
  - `test_current_week_is_open` — entry 2026-12-02 → status "open", finished False; `owed_total` 0.0.
  - `test_finished_unpaid` — entry 2026-11-24 → "unpaid", diff 48.0; `owed_total` 48.0.
  - `test_skipped_weeks_sum` — unpaid weeks of 11-16 and 11-23 → `owed_total` = sum.
  - `test_paid_exact` — payout of the full amount → "paid", diff 0, `last_paid_on` set.
  - `test_owe_more_after_edit` — payout 48.0, entries now total 57.0 → "owe_more", diff 9.0, counted in total; add second payout 9.0 → "paid".
  - `test_overpaid_not_subtracted` — week A overpaid by 9, week B unpaid 30 → total 30.0.
  - `test_date_moved_to_other_week` (Review Focus 1) — payout covers week 11-16 but its only entry now dated 11-24 → week 11-16 "overpaid" amount 0, week 11-23 "unpaid".
  - `test_early_paid_current_week_not_in_total` — current week payout 48, entries now 60 → "owe_more", not counted; same data with `today=date(2026,12,8)` → counted 12.0.
  - `test_zero_amount_week_hidden` — rate 0 entry, no payout → no weeks.
  - `test_cent_rounding` (Review Focus 5) — three entries 1 pkg each at rate 1.1, payout 3.3 → "paid".

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_payouts.py -v` — Expected: FAIL (module missing).

- [ ] **Step 3: Implement** `app/payouts.py` (stdlib only; group entries by `(week_start_of(date))` for the given driver; union with payout weeks for that driver).

- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest tests/test_payouts.py -v` — Expected: PASS.

- [ ] **Step 5: Commit** `feat: bucket driver pay into weeks with paid/owed status`

---

### Task 3: Dashboard card

**Files:**
- Modify: `app/payouts_repo.py` (add `summary`)
- Modify: `app/main.py` (`dashboard` route → `_render_dashboard` helper)
- Modify: `app/templates/dashboard.html`, `app/static/app.css`
- Test: `tests/test_payouts_repo.py`, `tests/test_app_smoke.py`

**Interfaces:**
- Consumes: Task 1 repo functions, Task 2 `driver_weeks`, `owed_total`; `drivers_repo.list_drivers`.
- Produces:
  - `summary(conn, business: dict, today: date) -> dict`:
    `{"show": bool, "drivers": [{"driver": dict, "weeks": [non-"paid" weeks], "owed": float}], "recent_paid": [up to 4 "paid" weeks across drivers, newest week first, each with "driver_name"]}`.
    A driver is listed if active and has any non-paid week, or inactive and `owed > 0`. `show` = `business["drivers_enabled"]` or any driver's `owed > 0`.
  - `_render_dashboard(request, conn, business, period: str, payout_error: str | None = None, status: int = 200)` in `main.py`; passes `driver_pay=summary(...)`, `today=date.today()`, `payout_error`.

- [ ] **Step 1: Write failing tests:**
  - repo: `test_summary_hidden_without_drivers_mode_and_nothing_owed`; `test_summary_shows_when_mode_off_but_money_owed`; `test_inactive_driver_only_while_owed`; `test_summary_scoped_to_business` (other business's driver absent).
  - smoke: `test_dashboard_shows_driver_pay_card` — enable drivers, add driver "Alex" per_package 1.00, log a driver day 2026-11-24 with 48 pkgs → `GET /` contains "Driver pay", "Alex", "$48.00", "You owe Alex $48.00", and a form posting to `/drivers/{id}/weeks/2026-11-23/paid` with `name="expected" value="48.00"`.
  - smoke: `test_card_ignores_period_switcher` — same data, `GET /?period=year` and `/?period=week` both contain "You owe Alex $48.00".
  - smoke: `test_marking_paid_does_not_change_net` — capture hero amount, insert payout via repo, hero unchanged.

- [ ] **Step 2: Run** those tests — Expected: FAIL.

- [ ] **Step 3: Implement** `summary`, `_render_dashboard`, and the card per the spec sketch: one line per week — driver name, "Week of Mon D – Sun D", "N days · N pkgs", amount, then by status: unpaid/open → Paid button (open lines also read "week not over"); owe_more → "Paid $X on <date> · you owe $diff more" + "Pay $diff difference" button; overpaid → "overpaid $diff". Each tick form carries hidden `expected` (outstanding, `"%.2f"`) and `period`. "You owe <name> $X" per driver. "Recently paid" lines each with an Undo form (`/drivers/{id}/weeks/{week_start}/unpaid`, hidden `period`). If `payout_error`, show it in the card in the existing `field-error` style. Card sits below the stat cards; reuse `stat-card`/`chart-card` look.

- [ ] **Step 4: Run** full suite — Expected: all pass.

- [ ] **Step 5: Commit** `feat: driver pay card on the dashboard`

---

### Task 4: Paid and undo routes

**Files:**
- Modify: `app/main.py`
- Test: `tests/test_app_smoke.py` (new `class TestDriverPayouts`)

**Interfaces:**
- Consumes: `payouts_repo.add_payout`, `delete_latest_payout`, `list_payouts`, `driver_entries`; `payouts.driver_weeks`, `week_start_of`; `drivers_repo.get_driver`; `validation.parse_date`, `parse_number`; `_render_dashboard`.
- Produces:
  - `POST /drivers/{driver_id}/weeks/{week_start}/paid` (form: `expected`, `period`)
  - `POST /drivers/{driver_id}/weeks/{week_start}/unpaid` (form: `period`)
  Both redirect 303 to `/?period=<period>` (period whitelisted to week/month/year/all, default week).

Order of checks for `paid`: `week_start` must parse and `week_start_of(week_start) == week_start` else 400; driver must exist in active business else 404; find that week in `driver_weeks(...)`; outstanding = that week's `diff` (0 if week absent); `expected` parsed with `parse_number` — if invalid, or outstanding ≤ 0, or `round(expected,2) != outstanding` → `_render_dashboard(..., payout_error=..., status=409)` with copy exactly: **"That week changed since the page loaded, so nothing was recorded. Check the amount and tick Paid again."** Otherwise `add_payout(amount=outstanding, days, packages, paid_on=date.today().isoformat())`.

`unpaid`: same 400/404 checks; `delete_latest_payout` False → 404.

- [ ] **Step 1: Write failing tests** (finished week = 2026-11-23, 48 pkgs at $1.00):
  - `test_tick_records_payment_and_clears_owed` — POST paid expected=48.00 → 303; one row amount 48.0, days 1, packages 48, paid_on today; dashboard no longer shows "You owe Alex"; "Recently paid" shows it.
  - `test_double_click_does_not_double_pay` — second identical POST → 409 with the exact copy; still one row.
  - `test_stale_page_refused` — edit the day to 57 pkgs, POST expected=48.00 → 409, no row; POST expected=9.00 after paying 48 → second row of 9.0, status paid.
  - `test_bad_expected_refused` (Review Focus 3) — `expected` "", "abc" → 409, no row.
  - `test_bad_week_start` (Review Focus 4) — "2026-11-24" (Tuesday) and "notadate" → 400, no row.
  - `test_other_business_driver_404` — driver of business 2 while business 1 active → 404, no row.
  - `test_undo_removes_latest_only` — pay 48, edit to 57, pay 9, undo → one row (48.0) left, card shows "you owe $9.00 more"; undo twice more → second returns 404.
  - `test_redirect_keeps_period` — POST with period=month → Location `/?period=month`; period=evil → `/?period=week`.

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_app_smoke.py -k DriverPayouts -v` — Expected: FAIL (404 routes).

- [ ] **Step 3: Implement** both routes as specified.

- [ ] **Step 4: Run** full suite — Expected: all pass.

- [ ] **Step 5: Commit** `feat: mark driver weeks paid, pay differences, undo`

---

### Task 5: Release 2.2.0

**Files:**
- Modify: `app/__init__.py` (`__version__ = "2.2.0"`), `CHANGELOG.md`, `app/templates/help.html`, `README.md` (only if it lists features/DB version)

- [ ] **Step 1:** CHANGELOG `## [2.2.0] — <release date>`: "Database upgrades v4 → v5 automatically (adds one table, changes no existing data). Safe to Pull and redeploy." `### Added` — the Driver pay card, Paid tick, pay difference, undo; one line that marking paid does not change net profit.
- [ ] **Step 2:** Help/FAQ entry "How do I track paying my driver?" — weekly Mon–Sun, tick Paid on the Monday after, what "owe more"/"overpaid" mean, Undo.
- [ ] **Step 3: Run** `.venv/Scripts/python -m pytest -q` — Expected: all pass; and boot check `.venv/Scripts/python -c "import app.main"` with `HUBPROFIT_DB` pointed at a scratch copy — no error.
- [ ] **Step 4: Commit** `release: 2.2.0 driver payouts`

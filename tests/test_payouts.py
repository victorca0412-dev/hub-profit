from datetime import date

from app.payouts import driver_weeks, owed_total, week_start_of

TODAY = date(2026, 12, 2)


def _entry(day, packages, driver_id=1, model="per_package", rate=1.0):
    return {"date": day, "packages": packages, "driver_id": driver_id,
            "snap_driver_pay_model": model, "snap_driver_pay_rate": rate}


def _pay(week_start, amount, driver_id=1, paid_on="2026-12-01"):
    return {"driver_id": driver_id, "week_start": week_start,
            "amount": amount, "paid_on": paid_on}


def _weeks(entries, payouts=(), today=TODAY):
    return driver_weeks(entries, list(payouts), 1, today)


def test_week_start_of_sunday_is_previous_monday():
    assert week_start_of("2026-12-06") == "2026-11-30"
    assert week_start_of("2026-11-30") == "2026-11-30"


def test_uses_frozen_rate():
    w = _weeks([_entry("2026-11-24", 48, rate=1.0)])
    assert w[0]["amount"] == 48.0


def test_per_day_driver():
    w = _weeks([_entry("2026-11-23", 10, model="per_day", rate=120.0),
                _entry("2026-11-24", 10, model="per_day", rate=120.0)])
    assert w[0]["amount"] == 240.0 and w[0]["days"] == 2


def test_two_entries_same_date_one_day():
    w = _weeks([_entry("2026-11-24", 20), _entry("2026-11-24", 28),
                _entry("2026-11-24", 99, driver_id=2)])
    assert len(w) == 1
    assert w[0]["days"] == 1 and w[0]["packages"] == 48 and w[0]["amount"] == 48.0


def test_current_week_is_open():
    w = _weeks([_entry("2026-12-02", 48)])
    assert w[0]["status"] == "open" and w[0]["finished"] is False
    assert owed_total(w) == 0.0


def test_finished_unpaid():
    w = _weeks([_entry("2026-11-24", 48)])
    assert w[0]["status"] == "unpaid" and w[0]["diff"] == 48.0
    assert owed_total(w) == 48.0


def test_skipped_weeks_sum():
    w = _weeks([_entry("2026-11-17", 40), _entry("2026-11-24", 48)])
    assert [x["week_start"] for x in w] == ["2026-11-23", "2026-11-16"]
    assert owed_total(w) == 88.0


def test_paid_exact():
    w = _weeks([_entry("2026-11-24", 48)], [_pay("2026-11-23", 48.0)])
    assert w[0]["status"] == "paid" and w[0]["diff"] == 0
    assert w[0]["last_paid_on"] == "2026-12-01"


def test_owe_more_after_edit():
    e = [_entry("2026-11-24", 57)]
    w = _weeks(e, [_pay("2026-11-23", 48.0)])
    assert w[0]["status"] == "owe_more" and w[0]["diff"] == 9.0
    assert owed_total(w) == 9.0
    w = _weeks(e, [_pay("2026-11-23", 48.0), _pay("2026-11-23", 9.0)])
    assert w[0]["status"] == "paid"


def test_overpaid_not_subtracted():
    e = [_entry("2026-11-17", 21), _entry("2026-11-24", 30)]
    w = _weeks(e, [_pay("2026-11-16", 30.0)])
    by = {x["week_start"]: x for x in w}
    assert by["2026-11-16"]["status"] == "overpaid"
    assert owed_total(w) == 30.0


def test_date_moved_to_other_week():
    w = _weeks([_entry("2026-11-24", 48)], [_pay("2026-11-16", 48.0)])
    by = {x["week_start"]: x for x in w}
    assert by["2026-11-16"]["status"] == "overpaid" and by["2026-11-16"]["amount"] == 0
    assert by["2026-11-23"]["status"] == "unpaid"


def test_early_paid_current_week_not_in_total():
    e = [_entry("2026-12-02", 60)]
    p = [_pay("2026-11-30", 48.0)]
    w = _weeks(e, p)
    assert w[0]["status"] == "owe_more" and owed_total(w) == 0.0
    w = _weeks(e, p, today=date(2026, 12, 8))
    assert owed_total(w) == 12.0


def test_zero_amount_week_hidden():
    assert _weeks([_entry("2026-11-24", 48, rate=0)]) == []


def test_cent_rounding():
    e = [_entry("2026-11-24", 1, rate=1.1) for _ in range(3)]
    w = _weeks(e, [_pay("2026-11-23", 3.3)])
    assert w[0]["status"] == "paid"

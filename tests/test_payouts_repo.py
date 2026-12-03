from app import businesses_repo, drivers_repo, entries_repo, payouts_repo


def test_fresh_db_is_version_5(conn):
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 5
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "driver_payouts" in tables


def test_add_and_list_payout(conn):
    did = drivers_repo.add_driver(conn, "Alex", 1)
    pid = payouts_repo.add_payout(conn, 1, did, "2026-11-23", 318.0, 5, 212,
                                  "2026-11-30")
    rows = payouts_repo.list_payouts(conn, 1)
    assert len(rows) == 1
    r = rows[0]
    assert r["id"] == pid
    assert (r["business_id"], r["driver_id"], r["week_start"], r["amount"],
            r["days"], r["packages"], r["paid_on"]) == (
        1, did, "2026-11-23", 318.0, 5, 212, "2026-11-30")


def test_two_payouts_same_week_allowed(conn):
    did = drivers_repo.add_driver(conn, "Alex", 1)
    payouts_repo.add_payout(conn, 1, did, "2026-11-23", 100.0, 3, 60, "2026-11-28")
    payouts_repo.add_payout(conn, 1, did, "2026-11-23", 50.0, 2, 30, "2026-11-30")
    assert len(payouts_repo.list_payouts(conn, 1)) == 2


def test_delete_latest_removes_only_newest(conn):
    did = drivers_repo.add_driver(conn, "Alex", 1)
    payouts_repo.add_payout(conn, 1, did, "2026-11-23", 100.0, 3, 60, "2026-11-28")
    payouts_repo.add_payout(conn, 1, did, "2026-11-23", 50.0, 2, 30, "2026-11-30")
    assert payouts_repo.delete_latest_payout(conn, 1, did, "2026-11-23") is True
    rows = payouts_repo.list_payouts(conn, 1)
    assert len(rows) == 1 and rows[0]["amount"] == 100.0
    assert payouts_repo.delete_latest_payout(conn, 1, did, "2026-11-23") is True
    assert payouts_repo.delete_latest_payout(conn, 1, did, "2026-11-23") is False


def test_payouts_scoped_by_business(conn):
    b2 = businesses_repo.create_business(conn, "Other")
    did = drivers_repo.add_driver(conn, "Sam", b2)
    payouts_repo.add_payout(conn, b2, did, "2026-11-23", 10.0, 1, 5, "2026-11-30")
    assert payouts_repo.list_payouts(conn, 1) == []
    assert payouts_repo.delete_latest_payout(conn, 1, did, "2026-11-23") is False
    assert len(payouts_repo.list_payouts(conn, b2)) == 1


def test_driver_entries_excludes_owner_days_and_other_business(conn):
    did = drivers_repo.add_driver(conn, "Alex", 1)
    b2 = businesses_repo.create_business(conn, "Other")
    did2 = drivers_repo.add_driver(conn, "Sam", b2)
    entries_repo.create_entry(conn, {"date": "2026-11-24", "packages": 40,
                                     "driver_id": did}, 1)
    entries_repo.create_entry(conn, {"date": "2026-11-25", "packages": 30}, 1)
    entries_repo.create_entry(conn, {"date": "2026-11-24", "packages": 20,
                                     "driver_id": did2}, b2)
    rows = payouts_repo.driver_entries(conn, 1)
    assert len(rows) == 1
    assert rows[0]["driver_id"] == did and rows[0]["packages"] == 40
    assert isinstance(rows[0]["snap_expense_config"], dict)


def _sum_setup(conn):
    did = drivers_repo.add_driver(conn, "Alex", 1, "per_package", 1.0)
    entries_repo.create_entry(conn, {
        "date": "2026-11-24", "driver_id": did, "packages": 48, "miles": 10,
        "hours": None}, 1)
    return did


TODAY = __import__("datetime").date(2026, 12, 2)


def test_summary_hidden_without_drivers_mode_and_nothing_owed(conn):
    b = businesses_repo.get_business(conn, 1)
    s = payouts_repo.summary(conn, b, TODAY)
    assert s["show"] is False and s["drivers"] == []


def test_summary_shows_when_mode_off_but_money_owed(conn):
    did = _sum_setup(conn)
    b = businesses_repo.get_business(conn, 1)
    assert not b["drivers_enabled"]
    s = payouts_repo.summary(conn, b, TODAY)
    assert s["show"] is True
    assert s["drivers"][0]["owed"] == 48.0
    assert s["drivers"][0]["weeks"][0]["driver_id"] == did


def test_inactive_driver_only_while_owed(conn):
    did = _sum_setup(conn)
    drivers_repo.set_driver_active(conn, did, False, 1)
    b = businesses_repo.get_business(conn, 1)
    assert len(payouts_repo.summary(conn, b, TODAY)["drivers"]) == 1
    payouts_repo.add_payout(conn, 1, did, "2026-11-23", 48.0, 1, 48,
                            "2026-12-01")
    s = payouts_repo.summary(conn, b, TODAY)
    assert s["drivers"] == []
    assert [w["driver_name"] for w in s["recent_paid"]] == ["Alex"]


def test_summary_scoped_to_business(conn):
    _sum_setup(conn)
    other = businesses_repo.create_business(conn, "Other")
    b = businesses_repo.get_business(conn, other)
    s = payouts_repo.summary(conn, b, TODAY)
    assert s["drivers"] == [] and s["recent_paid"] == []


def test_inactive_driver_listed_for_unfinished_current_week(conn):
    did = _sum_setup(conn)
    payouts_repo.add_payout(conn, 1, did, "2026-11-23", 48.0, 1, 48,
                            "2026-12-01")
    entries_repo.create_entry(conn, {
        "date": "2026-12-01", "driver_id": did, "packages": 10, "miles": 5,
        "hours": None}, 1)
    drivers_repo.set_driver_active(conn, did, False, 1)
    b = businesses_repo.get_business(conn, 1)
    s = payouts_repo.summary(conn, b, TODAY)
    assert len(s["drivers"]) == 1
    assert [w["status"] for w in s["drivers"][0]["weeks"]] == ["open"]
    assert s["drivers"][0]["owed"] == 0.0

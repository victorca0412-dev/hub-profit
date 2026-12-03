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

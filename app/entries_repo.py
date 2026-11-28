import json

from app.settings_repo import get_settings, get_expense_config


def _row_to_entry(row):
    if row is None:
        return None
    e = dict(row)
    e["snap_expense_config"] = json.loads(e["snap_expense_config"])
    if e.get("snap_rate_tiers"):
        e["snap_rate_tiers"] = json.loads(e["snap_rate_tiers"])
    return e


def _driver_pay_snapshot(conn, driver_id, business_id):
    """(pay_model, pay_rate) to freeze for this driver, or (None, None)."""
    if driver_id is None:
        return None, None
    row = conn.execute(
        "SELECT pay_model, pay_rate FROM drivers WHERE id=? AND business_id=?",
        (driver_id, business_id)).fetchone()
    if row is None:
        return None, None
    return row["pay_model"], row["pay_rate"]


def create_entry(conn, data, business_id):
    s = get_settings(conn)
    cfg = get_expense_config(conn, business_id)
    b = conn.execute(
        "SELECT pay_per_package, rate_model FROM businesses WHERE id=?",
        (business_id,)).fetchone()
    tiers = None
    if b["rate_model"] == "tiered":
        rows = conn.execute(
            "SELECT min_packages, max_packages, rate FROM rate_tiers "
            "WHERE business_id=? ORDER BY min_packages",
            (business_id,)).fetchall()
        # Freeze the whole table, not the resolved rate. Storing the rate
        # would pin a 45-package price onto a day later corrected to 38.
        tiers = json.dumps([dict(r) for r in rows]) if rows else None
    # Freeze the driver's pay too. A raise next month must not reprice
    # this day, exactly as with the package rate above.
    driver_id = data.get("driver_id")
    pay_model, pay_rate = _driver_pay_snapshot(conn, driver_id, business_id)
    cur = conn.execute(
        """INSERT INTO daily_entries
           (business_id, date, driver_id, packages, miles, hours,
            extra_expense, note, snap_pay_per_package, snap_gas_price,
            snap_mpg, snap_expense_config, snap_rate_model, snap_rate_tiers,
            snap_driver_pay_model, snap_driver_pay_rate)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (business_id, data["date"], driver_id, data["packages"],
         data.get("miles", 0.0), data.get("hours"), data.get("extra_expense"),
         data.get("note"), b["pay_per_package"], s["gas_price_per_gal"],
         s["vehicle_mpg"], json.dumps(cfg),
         b["rate_model"] if tiers else "flat", tiers,
         pay_model, pay_rate),
    )
    conn.commit()
    return cur.lastrowid


def get_entry(conn, entry_id, business_id):
    row = conn.execute(
        "SELECT * FROM daily_entries WHERE id=? AND business_id=?",
        (entry_id, business_id)).fetchone()
    return _row_to_entry(row)


def list_entries(conn, start_date, end_date, business_id):
    rows = conn.execute(
        "SELECT * FROM daily_entries WHERE business_id=? "
        "AND date >= ? AND date <= ? ORDER BY date DESC, id DESC",
        (business_id, start_date, end_date)).fetchall()
    return [_row_to_entry(r) for r in rows]


def update_entry(conn, entry_id, data, business_id):
    """Update the user-entered fields of an entry.

    The package rate, gas, MPG and expense snapshots are never touched: the
    frozen rates are what keep past days correct when settings change
    later, so correcting a typo must never reprice the day.

    The driver snapshot is the one exception. It describes WHO did the
    day, not a setting, so when the edit changes the driver it is re-frozen
    from the new driver (or cleared when the driver is removed). Keeping the
    old one charged a new driver $0, or the previous driver's pay. Keeping
    the same driver leaves their frozen rate alone, so a raise since then
    still cannot reprice the day. Returns True if a row matched.
    """
    current = conn.execute(
        "SELECT driver_id, snap_driver_pay_model, snap_driver_pay_rate "
        "FROM daily_entries WHERE id=? AND business_id=?",
        (entry_id, business_id)).fetchone()
    if current is None:
        return False
    driver_id = data.get("driver_id")
    if driver_id == current["driver_id"]:
        pay_model = current["snap_driver_pay_model"]
        pay_rate = current["snap_driver_pay_rate"]
    else:
        pay_model, pay_rate = _driver_pay_snapshot(conn, driver_id,
                                                   business_id)
    cur = conn.execute(
        """UPDATE daily_entries
           SET date=?, driver_id=?, packages=?, miles=?, hours=?,
               extra_expense=?, note=?,
               snap_driver_pay_model=?, snap_driver_pay_rate=?
           WHERE id=? AND business_id=?""",
        (data["date"], driver_id, data["packages"],
         data.get("miles", 0.0), data.get("hours"), data.get("extra_expense"),
         data.get("note"), pay_model, pay_rate, entry_id, business_id),
    )
    conn.commit()
    return cur.rowcount > 0


def delete_entry(conn, entry_id, business_id):
    conn.execute("DELETE FROM daily_entries WHERE id=? AND business_id=?",
                 (entry_id, business_id))
    conn.commit()


def distinct_workdays_in_month(conn, year_month, business_id):
    """Count distinct dates worked in a calendar month, e.g. '2026-06'.

    Scoped per business: a day worked under Hub A is a workday for Hub A's
    book, and a day worked under both is a workday in each.
    """
    row = conn.execute(
        "SELECT COUNT(DISTINCT date) FROM daily_entries "
        "WHERE business_id=? AND substr(date, 1, 7) = ?",
        (business_id, year_month)).fetchone()
    return row[0]

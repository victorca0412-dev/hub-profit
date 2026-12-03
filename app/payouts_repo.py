from app.entries_repo import _row_to_entry


def add_payout(conn, business_id, driver_id, week_start, amount, days,
               packages, paid_on):
    cur = conn.execute(
        "INSERT INTO driver_payouts (business_id, driver_id, week_start, "
        "amount, days, packages, paid_on) VALUES (?,?,?,?,?,?,?)",
        (business_id, driver_id, week_start, amount, days, packages,
         paid_on))
    conn.commit()
    return cur.lastrowid


def list_payouts(conn, business_id):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM driver_payouts WHERE business_id=? "
        "ORDER BY week_start, id", (business_id,))]


def delete_latest_payout(conn, business_id, driver_id, week_start):
    """Undo the newest payout for a driver-week; False if there is none."""
    row = conn.execute(
        "SELECT id FROM driver_payouts WHERE business_id=? AND driver_id=? "
        "AND week_start=? ORDER BY id DESC LIMIT 1",
        (business_id, driver_id, week_start)).fetchone()
    if row is None:
        return False
    conn.execute("DELETE FROM driver_payouts WHERE id=? AND business_id=?",
                 (row["id"], business_id))
    conn.commit()
    return True


def driver_entries(conn, business_id):
    return [_row_to_entry(r) for r in conn.execute(
        "SELECT * FROM daily_entries WHERE business_id=? "
        "AND driver_id IS NOT NULL ORDER BY date, id", (business_id,))]

from datetime import date

from app import drivers_repo
from app.entries_repo import _row_to_entry
from app.payouts import driver_weeks, owed_total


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


def _short(day):
    d = date.fromisoformat(day)
    return "%s %d" % (d.strftime("%b"), d.day)


def _week_label(start, end):
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    if s.month == e.month:
        return "Week of %s \u2013 %d" % (_short(start), e.day)
    return "Week of %s \u2013 %s" % (_short(start), _short(end))


def summary(conn, business, today):
    """Everything the dashboard's Driver pay card shows."""
    bid = business["id"]
    entries = driver_entries(conn, bid)
    payouts = list_payouts(conn, bid)
    listed, recent = [], []
    any_owed = False
    for d in drivers_repo.list_drivers(conn, bid):
        weeks = driver_weeks(entries, payouts, d["id"], today)
        owed = owed_total(weeks)
        any_owed = any_owed or owed > 0
        for w in weeks:
            w["label"] = _week_label(w["week_start"], w["week_end"])
            w["paid_label"] = (_short(w["last_paid_on"])
                               if w["last_paid_on"] else "")
            w["driver_name"] = d["name"]
        recent += [w for w in weeks if w["status"] == "paid"]
        open_weeks = [w for w in weeks if w["status"] != "paid"]
        if (d["active"] and open_weeks) or (not d["active"]
                and any(w["diff"] > 0 for w in weeks)):
            listed.append({"driver": d, "weeks": open_weeks, "owed": owed})
    recent.sort(key=lambda w: w["week_start"], reverse=True)
    return {"show": bool(business.get("drivers_enabled")) or any_owed,
            "drivers": listed, "recent_paid": recent[:4]}

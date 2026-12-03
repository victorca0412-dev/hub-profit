"""Group a driver's days into Monday-Sunday pay weeks and label each one.

Pure logic: no DB access. Amounts come only from the pay rate frozen into
each entry (calculations.driver_cost), never the driver's current rate.
"""
from datetime import date, timedelta

from app.calculations import driver_cost


def week_start_of(day):
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


def driver_weeks(entries, payouts, driver_id, today):
    buckets = {}
    for e in entries:
        if e.get("driver_id") != driver_id:
            continue
        b = buckets.setdefault(week_start_of(e["date"]),
                               {"dates": set(), "packages": 0, "amount": 0.0, "pays": []})
        b["dates"].add(e["date"])
        b["packages"] += e["packages"]
        b["amount"] += driver_cost(e)
    for p in payouts:
        if p.get("driver_id") != driver_id:
            continue
        b = buckets.setdefault(p["week_start"],
                               {"dates": set(), "packages": 0, "amount": 0.0, "pays": []})
        b["pays"].append(p)

    weeks = []
    for ws, b in buckets.items():
        amount = round(b["amount"], 2)
        if amount == 0 and not b["pays"]:
            continue
        paid = round(sum(p["amount"] for p in b["pays"]), 2)
        diff = round(amount - paid, 2)
        week_end = (date.fromisoformat(ws) + timedelta(days=6)).isoformat()
        finished = date.fromisoformat(week_end) < today
        if not b["pays"]:
            status = "unpaid" if finished else "open"
        elif diff > 0:
            status = "owe_more"
        elif diff < 0:
            status = "overpaid"
        else:
            status = "paid"
        weeks.append({
            "driver_id": driver_id, "week_start": ws, "week_end": week_end,
            "days": len(b["dates"]), "packages": b["packages"],
            "amount": amount, "paid": paid, "diff": diff,
            "finished": finished, "status": status,
            "last_paid_on": max((p["paid_on"] for p in b["pays"]), default=None),
        })
    weeks.sort(key=lambda w: w["week_start"], reverse=True)
    return weeks


def owed_total(weeks):
    return round(sum(w["diff"] for w in weeks if w["finished"] and w["diff"] > 0), 2)

"""Regression tests for bugs found by probing v2.1.1 (2026-11-28).

Every value here is distinct on purpose: the old driver, the new driver
and "no driver" must each produce a different cost, so a test cannot
pass because two code paths happen to land on the same number.
"""
import importlib

import pytest
from fastapi.testclient import TestClient

from app import drivers_repo, entries_repo
from app.calculations import driver_cost
from app.db import get_conn


# ── Repo layer: the edit path must re-freeze a changed driver ─────────

def _day(conn, driver_id=None, packages=45):
    return entries_repo.create_entry(
        conn, {"date": "2026-11-20", "packages": packages, "miles": 0,
               "driver_id": driver_id}, business_id=1)


def _edit(conn, eid, driver_id, packages=45):
    entries_repo.update_entry(
        conn, eid, {"date": "2026-11-20", "packages": packages, "miles": 0,
                    "driver_id": driver_id}, business_id=1)
    return entries_repo.get_entry(conn, eid, business_id=1)


class TestEditFreezesTheNewDriver:
    def test_adding_a_driver_on_edit_charges_their_pay(self, conn):
        alex = drivers_repo.add_driver(conn, "Alex", 1, "per_package", 1.37)
        eid = _day(conn, driver_id=None)
        e = _edit(conn, eid, alex)
        assert e["snap_driver_pay_model"] == "per_package"
        assert e["snap_driver_pay_rate"] == 1.37
        assert driver_cost(e) == pytest.approx(45 * 1.37)

    def test_switching_drivers_charges_the_new_one(self, conn):
        alex = drivers_repo.add_driver(conn, "Alex", 1, "per_package", 1.37)
        sam = drivers_repo.add_driver(conn, "Sam", 1, "per_day", 211.0)
        eid = _day(conn, driver_id=alex)
        e = _edit(conn, eid, sam)
        assert e["snap_driver_pay_model"] == "per_day"
        assert driver_cost(e) == pytest.approx(211.0)

    def test_keeping_the_same_driver_keeps_the_frozen_rate(self, conn):
        alex = drivers_repo.add_driver(conn, "Alex", 1, "per_package", 1.37)
        eid = _day(conn, driver_id=alex)
        drivers_repo.update_driver_pay(conn, alex, 1, "per_package", 1.91)
        e = _edit(conn, eid, alex, packages=30)
        assert e["snap_driver_pay_rate"] == 1.37
        assert driver_cost(e) == pytest.approx(30 * 1.37)

    def test_removing_the_driver_clears_the_snapshot(self, conn):
        alex = drivers_repo.add_driver(conn, "Alex", 1, "per_package", 1.37)
        eid = _day(conn, driver_id=alex)
        e = _edit(conn, eid, None)
        assert e["snap_driver_pay_model"] is None
        assert e["snap_driver_pay_rate"] is None
        assert driver_cost(e) == 0.0


# ── HTTP layer: validation that must refuse rather than guess ─────────

@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "fix.db"
    monkeypatch.setenv("HUBPROFIT_DB", str(db_path))
    import app.main as main
    importlib.reload(main)
    c = TestClient(main.app, raise_server_exceptions=False,
                   follow_redirects=False)
    c.db_path = str(db_path)
    return c


def _rows(client, sql, params=()):
    conn = get_conn(client.db_path)
    try:
        return [dict(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()


SETTINGS = {"pay_per_package": "1.65", "gas_price_per_gal": "3.50",
            "vehicle_mpg": "25", "drivers_enabled": "1",
            "rate_model": "flat"}


def _driver(client, name="Alex", model="per_package", rate="1.37"):
    client.post("/settings/drivers",
                data={"name": name, "pay_model": model, "pay_rate": rate})
    return _rows(client, "SELECT id FROM drivers WHERE name=?",
                 (name,))[0]["id"]


class TestDriverIdMustBelongToThisBusiness:
    def test_unknown_driver_is_a_400_not_a_crash(self, client):
        client.post("/settings", data=SETTINGS)
        r = client.post("/log", data={"date": "2026-11-23", "packages": "45",
                                      "miles": "30", "driver_id": "999"})
        assert r.status_code == 400
        assert not _rows(client, "SELECT id FROM daily_entries")

    def test_another_businesss_driver_is_refused(self, client):
        client.post("/settings", data=SETTINGS)
        client.post("/businesses", data={"name": "Other Hub"})
        other = _rows(client, "SELECT id FROM businesses WHERE name=?",
                      ("Other Hub",))[0]["id"]
        conn = get_conn(client.db_path)
        foreign = drivers_repo.add_driver(conn, "X", other, "per_day", 300)
        conn.close()
        r = client.post("/log", data={"date": "2026-11-24", "packages": "45",
                                      "miles": "30",
                                      "driver_id": str(foreign)})
        assert r.status_code == 400
        assert not _rows(client, "SELECT id FROM daily_entries")

    def test_editing_to_an_unknown_driver_changes_nothing(self, client):
        client.post("/settings", data=SETTINGS)
        client.post("/log", data={"date": "2026-11-25", "packages": "45",
                                  "miles": "30"})
        eid = _rows(client, "SELECT id FROM daily_entries")[0]["id"]
        r = client.post(f"/log/{eid}", data={"date": "2026-11-25",
                                             "packages": "45", "miles": "30",
                                             "driver_id": "999"})
        assert r.status_code == 400
        row = _rows(client, "SELECT * FROM daily_entries")[0]
        assert row["driver_id"] is None and row["miles"] == 30

    def test_a_deactivated_driver_still_saves(self, client):
        # Logging a late day for someone who has since left is legitimate.
        client.post("/settings", data=SETTINGS)
        alex = _driver(client)
        client.post(f"/settings/drivers/{alex}/active", data={"active": "0"})
        r = client.post("/log", data={"date": "2026-11-26", "packages": "45",
                                      "driver_id": str(alex)})
        assert r.status_code == 303

    def test_http_edit_adds_driver_and_charges_pay(self, client):
        client.post("/settings", data=SETTINGS)
        alex = _driver(client)
        client.post("/log", data={"date": "2026-11-20", "packages": "45",
                                  "miles": "30"})
        eid = _rows(client, "SELECT id FROM daily_entries")[0]["id"]
        client.post(f"/log/{eid}", data={"date": "2026-11-20",
                                         "packages": "45",
                                         "driver_id": str(alex)})
        row = _rows(client, "SELECT * FROM daily_entries")[0]
        assert row["snap_driver_pay_rate"] == 1.37


class TestDriverPayIsNeverGuessed:
    def test_adding_a_driver_with_blank_pay_is_refused(self, client):
        r = client.post("/settings/drivers", data={
            "name": "Blank", "pay_model": "per_package", "pay_rate": ""})
        assert r.status_code == 400
        assert not _rows(client, "SELECT id FROM drivers WHERE name='Blank'")

    def test_clearing_a_drivers_pay_is_refused(self, client):
        sam = _driver(client, "Sam", "per_day", "211")
        r = client.post(f"/settings/drivers/{sam}/pay",
                        data={"pay_model": "per_day", "pay_rate": ""})
        assert r.status_code == 400
        assert _rows(client, "SELECT pay_rate FROM drivers WHERE id=?",
                     (sam,))[0]["pay_rate"] == 211

    def test_an_explicit_zero_is_allowed(self, client):
        # A family member helping for free is real; it just has to be typed.
        r = client.post("/settings/drivers", data={
            "name": "Kid", "pay_model": "per_day", "pay_rate": "0"})
        assert r.status_code == 303

    def test_add_form_does_not_prefill_zero(self, client):
        client.post("/settings", data=SETTINGS)
        html = client.get("/settings").text
        start = html.index('placeholder="New driver name"')
        add_form = html[start:start + 600]
        assert 'value="0.00"' not in add_form


class TestMpgMustBePositive:
    def test_zero_mpg_is_refused(self, client):
        r = client.post("/settings", data={**SETTINGS, "vehicle_mpg": "0"})
        assert r.status_code == 400
        assert _rows(client, "SELECT vehicle_mpg FROM settings")[0][
            "vehicle_mpg"] != 0

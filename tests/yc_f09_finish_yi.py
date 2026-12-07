"""yarncone-09 · 乙口径：缺戳只进影子成品匣，齐套后原子升正。

The single intake path fails the *official* entry when a stamp is missing
(甲), but the qualification is still recorded in the shadow box (乙).  The
shadow box must stay invisible to the official finished column, the outbound
desk, the shift board's finished count, the lifecycle stage, the timeline, and
the outbound sign.  Once both stamps exist on the same flow card the shadow
basket is promoted atomically.  Writing through one path must not produce both
an official and a shadow row.
"""
from __future__ import annotations

import pytest

from tests.f09_util import (
    logged_in_client,
    lot_row,
    make_lot,
    scalar,
    table_count,
)


def _stamp(client, lot, kind, card, **extra):
    body = {
        "lot_id": lot["id"],
        "stamp_kind": kind,
        "card_no": card,
        "stamped_lot_code": lot["lot_code"],
    }
    body.update(extra)
    return client.post("/api/finish-basket/stamp", json=body)


def _intake(client, lot):
    return client.post("/api/finish-basket/intake", json={"lot_id": lot["id"]})


def _shadow_basket_no(lot_id: int) -> str | None:
    return scalar(
        "SELECT basket_no FROM finish_baskets WHERE lot_id=? AND status='shadow'",
        (lot_id,),
    )


def _shadow_put(client, lot):
    """Single dye stamp -> official intake fails, qualification held in shadow."""
    assert _stamp(client, lot, "dye", "CARD-Y", color_name=lot["color_name"]).status_code == 200
    r = _intake(client, lot)
    assert r.status_code == 400, r.text  # 甲: 缺戳入篮失败
    basket_no = _shadow_basket_no(lot["id"])
    assert basket_no, "乙: 缺戳资格须落入影子成品匣"
    assert table_count("finish_baskets", "lot_id=? AND status='shadow'", (lot["id"],)) == 1
    return basket_no


def _official_basket(client, lot):
    assert _stamp(client, lot, "dye", "CARD-Z", color_name=lot["color_name"]).status_code == 200
    assert _stamp(client, lot, "cone", "CARD-Z", meters_settled=True).status_code == 200
    r = _intake(client, lot)
    assert r.status_code == 200, r.text
    assert r.json()["official"] is True
    return r.json()["basket_no"]


# ---------------------------------------------------------------------------
# 成品栏升正前保持零改。
# ---------------------------------------------------------------------------


def test_shadow_basket_leaves_official_column_untouched():
    client = logged_in_client()
    lot = make_lot(status="wound")
    before = scalar("SELECT COUNT(*) FROM yarn_lots WHERE status='finished'")
    _shadow_put(client, lot)
    assert scalar("SELECT COUNT(*) FROM yarn_lots WHERE status='finished'") == before
    assert lot_row(lot["id"])["status"] != "finished"
    assert table_count("dye_timeline", "lot_id=? AND event_kind='finish'", (lot["id"],)) == 0


def test_shadow_basket_does_not_count_in_shift_board():
    client = logged_in_client()
    lot = make_lot(status="wound")
    before = client.get("/api/shift-board").json()["digest"]["by_status"].get("finished", 0)
    _shadow_put(client, lot)
    after = client.get("/api/shift-board").json()["digest"]["by_status"].get("finished", 0)
    assert after == before, "班次看板服务成品数 must not count shadow baskets"


def test_shadow_basket_is_not_handoffable_on_outbound_desk():
    client = logged_in_client()
    lot = make_lot(status="wound")
    basket_no = _shadow_put(client, lot)
    desk = client.get("/api/outbound/desk").json()
    rows = [r for r in desk["lots"] if r["lot_id"] == lot["id"]]
    assert rows, "desk should still surface the lot for operators"
    row = rows[0]
    assert row["handoffable"] is False, "出库页 must not show a single-stamp basket as handoffable"
    assert row["basket_no"] == basket_no
    assert row["stamp_state"] != "dual"
    assert row.get("handoff_ref") is None, "出库交接单不得引用单戳篮的篮号"


def test_shadow_basket_cannot_be_signed_out():
    client = logged_in_client()
    lot = make_lot(status="wound")
    _shadow_put(client, lot)
    r = client.post("/api/outbound/sign", json={"lot_id": lot["id"]})
    assert r.status_code == 400, r.text
    assert table_count("outbound_slips", "lot_id=?", (lot["id"],)) == 0


def test_lifecycle_does_not_advance_shadow_lot_to_finished():
    client = logged_in_client()
    lot = make_lot(status="wound")
    _shadow_put(client, lot)
    health = client.get(f"/api/lots/{lot['id']}/health").json()
    assert health["stage"] != "finished"
    assert health["lot"]["status"] != "finished"


def test_workbench_timeline_does_not_write_finish_entry_for_shadow():
    client = logged_in_client()
    lot = make_lot(status="wound")
    _shadow_put(client, lot)
    tl = client.get(f"/api/cones/{lot['id']}/timeline").json()["events"]
    assert not any(e["event_kind"] == "finish" or "成品入库" in e["title"] for e in tl)


# ---------------------------------------------------------------------------
# 原子升正，且只有一种写路径。
# ---------------------------------------------------------------------------


def test_official_basket_promotes_atomically_and_only_once():
    client = logged_in_client()
    lot = make_lot(status="wound")
    before_finished = scalar("SELECT COUNT(*) FROM yarn_lots WHERE status='finished'")
    before_official = table_count("finish_baskets", "status='official'")
    basket_no = _official_basket(client, lot)

    assert scalar("SELECT COUNT(*) FROM yarn_lots WHERE status='finished'") == before_finished + 1
    assert table_count("finish_baskets", "status='official'") == before_official + 1
    assert table_count("finish_baskets", "lot_id=?", (lot["id"],)) == 1
    assert table_count("finish_baskets", "lot_id=? AND status='shadow'", (lot["id"],)) == 0
    assert lot_row(lot["id"])["status"] == "finished"
    assert table_count("dye_timeline", "lot_id=? AND event_kind='finish'", (lot["id"],)) == 1


def test_shadow_promotes_when_second_stamp_arrives():
    client = logged_in_client()
    lot = make_lot(status="wound")
    before_finished = scalar("SELECT COUNT(*) FROM yarn_lots WHERE status='finished'")
    basket_no = _shadow_put(client, lot)
    assert scalar("SELECT COUNT(*) FROM yarn_lots WHERE status='finished'") == before_finished

    r = _stamp(client, lot, "cone", "CARD-Y", meters_settled=True)
    assert r.status_code == 200, r.text
    promotion = r.json()
    assert promotion["basket_no"] == basket_no
    assert promotion["official"] is True

    assert scalar("SELECT COUNT(*) FROM yarn_lots WHERE status='finished'") == before_finished + 1
    assert lot_row(lot["id"])["status"] == "finished"
    assert table_count("finish_baskets", "lot_id=? AND status='shadow'", (lot["id"],)) == 0
    assert table_count("finish_baskets", "lot_id=?", (lot["id"],)) == 1


def test_second_intake_after_official_is_idempotent():
    client = logged_in_client()
    lot = make_lot(status="wound")
    _official_basket(client, lot)
    before = scalar("SELECT COUNT(*) FROM yarn_lots WHERE status='finished'")
    r = _intake(client, lot)
    assert r.status_code in (200, 400)
    assert scalar("SELECT COUNT(*) FROM yarn_lots WHERE status='finished'") == before
    assert table_count("finish_baskets", "lot_id=?", (lot["id"],)) == 1


def test_dye_stamp_on_shadow_basket_does_not_duplicate_stats():
    client = logged_in_client()
    lot = make_lot(status="wound")
    _shadow_put(client, lot)
    # Re-stamping dye for the same card must not create a second basket, whether
    # it is rejected as a duplicate or treated idempotently.
    r = _stamp(client, lot, "dye", "CARD-Y", color_name=lot["color_name"])
    assert r.status_code in (200, 400)
    assert table_count("finish_baskets", "lot_id=?", (lot["id"],)) == 1
    assert table_count("finish_baskets", "status='shadow' AND lot_id=?", (lot["id"],)) == 1


# ---------------------------------------------------------------------------
# 单戳篮推进库位 -> 原路退出，成品行不留。
# ---------------------------------------------------------------------------


def test_single_stamp_basket_cannot_be_pushed_to_location():
    client = logged_in_client()
    lot = make_lot(status="wound")
    basket_no = _shadow_put(client, lot)
    r = client.post(
        "/api/finish-basket/locate", json={"basket_no": basket_no, "location": "L-01"}
    )
    assert r.status_code == 400, r.text
    assert scalar(
        "SELECT storage_location FROM finish_baskets WHERE basket_no=?", (basket_no,)
    ) in (None, "")
    assert table_count("finish_baskets", "lot_id=? AND status='official'", (lot["id"],)) == 0
    assert lot_row(lot["id"])["status"] != "finished"


def test_pushed_single_stamp_basket_rolls_back_and_leaves_no_finished_row():
    """Simulate a single-stamp basket already pushed into a location.

    Reconciliation must demote it on the original path, clear the location and
    leave no official finished row or timeline finish entry.
    """
    client = logged_in_client()
    lot = make_lot(status="wound")
    basket_no = _shadow_put(client, lot)
    # Corrupt state: a single-stamp basket wrongly marked official + located,
    # and the lot wrongly promoted (the exact bug we defend against).
    from backend.db import session

    with session() as conn:
        conn.execute(
            "UPDATE finish_baskets SET status='official', storage_location='L-02' "
            "WHERE basket_no=?",
            (basket_no,),
        )
        conn.execute("UPDATE yarn_lots SET status='finished' WHERE id=?", (lot["id"],))

    r = client.post("/api/finish-basket/reconcile", json={"basket_no": basket_no})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "shadow"
    assert body["storage_location"] in (None, "")
    assert scalar(
        "SELECT storage_location FROM finish_baskets WHERE basket_no=?", (basket_no,)
    ) in (None, "")
    assert lot_row(lot["id"])["status"] != "finished"
    assert table_count("finish_baskets", "lot_id=? AND status='official'", (lot["id"],)) == 0
    assert table_count("dye_timeline", "lot_id=? AND event_kind='finish'", (lot["id"],)) == 0


# ---------------------------------------------------------------------------
# 入篮后的其它页面不得再拉回去。
# ---------------------------------------------------------------------------


def test_vat_cannot_restart_dye_cycle_on_finished_lot():
    client = logged_in_client()
    lot = make_lot(status="wound", vat_code="VAT-B2", dye_case_closed=1)
    _official_basket(client, lot)
    r = client.post("/api/vats/VAT-B2/start", json={"lot_id": lot["id"]})
    assert r.status_code == 400, r.text
    assert lot_row(lot["id"])["status"] == "finished"
    assert table_count("dye_timeline", "lot_id=? AND event_kind='dye_start'", (lot["id"],)) == 0


def test_official_basket_references_its_own_basket_no_on_slip():
    client = logged_in_client()
    lot = make_lot(status="wound")
    basket_no = _official_basket(client, lot)
    r = client.post("/api/outbound/sign", json={"lot_id": lot["id"]})
    assert r.status_code == 200, r.text
    slip = r.json()
    assert slip["basket_no"] == basket_no

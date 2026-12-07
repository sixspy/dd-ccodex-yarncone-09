"""yarncone-09 · 甲口径：入成品与染色/络筒双戳齐套绑进同一事务。

A dye-only lot (fixture: only the dye stamp is applied) must never acquire an
official finished row.  The legacy boolean ``dual-stamp`` endpoint is a blind
trust path: sending ``cone_stamp_ok=true`` without any real cone evidence
currently promotes the lot to ``finished``.  That is the defect this file
reproduces and pins down.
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


def _stamp(client, lot, kind: str, card: str, **extra):
    body = {
        "lot_id": lot["id"],
        "stamp_kind": kind,
        "card_no": card,
        "stamped_lot_code": extra.pop("stamped_lot_code", lot["lot_code"]),
    }
    body.update(extra)
    return client.post("/api/finish-basket/stamp", json=body)


def _intake(client, lot):
    return client.post("/api/finish-basket/intake", json={"lot_id": lot["id"]})


def _finished_count() -> int:
    return table_count("yarn_lots", "status = ?", ("finished",))


def _finish_events(lot_id: int) -> int:
    return table_count("dye_timeline", "lot_id = ? AND event_kind = ?", (lot_id, "finish"))


# ---------------------------------------------------------------------------
# Fixture reproduction: dye stamp only; the missing cone stamp must not enter.
# ---------------------------------------------------------------------------


def test_reproduce_dye_only_basket_entry_is_blocked():
    """Fixture: apply only the dye stamp, then try to enter the finished basket.

    Before the fix the boolean ``dual-stamp`` endpoint lets a dye-only lot in.
    A cone stamp cannot be replaced by the dye stamp, and no server-side
    evidence (meters/card) exists here at all.
    """
    client = logged_in_client()
    lot = make_lot(status="wound")
    baseline = _finished_count()

    # Client claims both stamps; only dye evidence exists (none, actually).
    r = client.post(
        f"/api/cones/{lot['id']}/dual-stamp",
        json={"dye_stamp_ok": True, "cone_stamp_ok": True},
    )

    assert r.status_code == 400, r.text
    assert lot_row(lot["id"])["status"] != "finished"
    assert _finished_count() == baseline
    assert _finish_events(lot["id"]) == 0


def test_dye_only_intake_fails_and_official_rows_stay_zero():
    client = logged_in_client()
    lot = make_lot(status="wound")
    baseline = _finished_count()
    assert _stamp(client, lot, "dye", "CARD-A", color_name=lot["color_name"]).status_code == 200

    r = _intake(client, lot)

    assert r.status_code == 400, r.text
    assert _finished_count() == baseline
    assert lot_row(lot["id"])["status"] != "finished"
    assert _finish_events(lot["id"]) == 0
    # The qualification is held only in the shadow box.
    shadow = table_count(
        "finish_baskets", "lot_id = ? AND status = ?", (lot["id"], "shadow")
    )
    official = table_count(
        "finish_baskets", "lot_id = ? AND status = ?", (lot["id"], "official")
    )
    assert shadow == 1
    assert official == 0


def test_dual_entry_adds_exactly_one_finished_row_and_one_basket():
    client = logged_in_client()
    lot = make_lot(status="wound")
    baseline_finished = _finished_count()
    baseline_baskets = table_count("finish_baskets", "status = ?", ("official",))

    assert _stamp(client, lot, "dye", "CARD-1", color_name=lot["color_name"]).status_code == 200
    assert (
        _stamp(
            client,
            lot,
            "cone",
            "CARD-1",
            meters_settled=True,
        ).status_code
        == 200
    )

    r = _intake(client, lot)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["basket_no"]

    # 成品行和成品匣各算一次：each exactly +1, inventory gains one basket only.
    assert _finished_count() == baseline_finished + 1
    assert table_count("finish_baskets", "status = ?", ("official",)) == baseline_baskets + 1
    assert table_count("finish_baskets", "lot_id = ?", (lot["id"],)) == 1
    assert lot_row(lot["id"])["status"] == "finished"
    assert _finish_events(lot["id"]) == 1


# ---------------------------------------------------------------------------
# Stamp evidence rules.
# ---------------------------------------------------------------------------


def test_cone_stamp_without_settled_meters_is_not_a_stamp():
    client = logged_in_client()
    lot = make_lot(status="wound", meters_set=False)
    baseline = _finished_count()

    assert _stamp(client, lot, "dye", "CARD-M", color_name=lot["color_name"]).status_code == 200
    # Claiming the meters are settled does not make them settled in the lot.
    r = _stamp(client, lot, "cone", "CARD-M", meters_settled=True)
    assert r.status_code == 400, r.text
    assert table_count(
        "flow_card_stamps", "lot_id = ? AND stamp_kind = ?", (lot["id"], "cone")
    ) == 0

    intake = _intake(client, lot)
    assert intake.status_code == 400
    assert _finished_count() == baseline
    assert lot_row(lot["id"])["status"] != "finished"


def test_cone_stamp_claiming_unsettled_meters_is_rejected():
    client = logged_in_client()
    lot = make_lot(status="wound", meters_set=True)
    assert _stamp(client, lot, "dye", "CARD-N", color_name=lot["color_name"]).status_code == 200
    r = _stamp(client, lot, "cone", "CARD-N", meters_settled=False)
    assert r.status_code == 400
    assert _intake(client, lot).status_code == 400


def test_dye_stamp_color_name_must_match_lot():
    client = logged_in_client()
    lot = make_lot(status="wound", color_name="青瓷色")
    r = _stamp(client, lot, "dye", "CARD-COLOR", color_name="深海苔")
    assert r.status_code == 400, r.text
    assert table_count(
        "flow_card_stamps", "lot_id = ? AND stamp_kind = ?", (lot["id"], "dye")
    ) == 0


def test_stamps_on_different_flow_cards_cannot_be_spliced():
    client = logged_in_client()
    lot = make_lot(status="wound")
    assert _stamp(client, lot, "dye", "CARD-A", color_name=lot["color_name"]).status_code == 200
    assert _stamp(client, lot, "cone", "CARD-B", meters_settled=True).status_code == 200

    r = _intake(client, lot)
    assert r.status_code == 400, r.text
    assert table_count("finish_baskets", "lot_id = ? AND status = ?", (lot["id"], "official")) == 0
    assert lot_row(lot["id"])["status"] != "finished"


def test_stamp_lot_code_must_match_same_lot():
    client = logged_in_client()
    lot = make_lot(status="wound")
    other = make_lot(status="wound")
    assert _stamp(client, lot, "dye", "CARD-X", color_name=lot["color_name"]).status_code == 200
    r = _stamp(
        client,
        lot,
        "cone",
        "CARD-X",
        meters_settled=True,
        stamped_lot_code=other["lot_code"],
    )
    assert r.status_code == 400, r.text
    assert _intake(client, lot).status_code == 400


# ---------------------------------------------------------------------------
# Other seals / events are not a second stamp.
# ---------------------------------------------------------------------------


def test_tension_completion_event_is_not_a_cone_stamp():
    client = logged_in_client()
    lot = make_lot(status="wound")
    baseline = _finished_count()
    assert _stamp(client, lot, "dye", "CARD-T", color_name=lot["color_name"]).status_code == 200

    # Tension bench records a completed reading; that is not a cone stamp.
    tr = client.post(
        "/api/tension/readings",
        json={"lot_id": lot["id"], "creel_side": "left", "reading_cn": 4.2},
    )
    assert tr.status_code == 200

    assert _intake(client, lot).status_code == 400
    assert table_count(
        "flow_card_stamps", "lot_id = ? AND stamp_kind = ?", (lot["id"], "cone")
    ) == 0
    assert _finished_count() == baseline


def test_colorfast_return_seal_is_not_basket_eligibility():
    client = logged_in_client()
    lot = make_lot(status="wound", colorfast_pending=0)
    assert _stamp(client, lot, "dye", "CARD-C", color_name=lot["color_name"]).status_code == 200
    # Colorfast returned (pending=0) still leaves the cone stamp missing.
    assert _intake(client, lot).status_code == 400
    assert lot_row(lot["id"])["status"] != "finished"


# ---------------------------------------------------------------------------
# Accounts and sale grade.
# ---------------------------------------------------------------------------


def test_readonly_account_cannot_add_cone_stamp():
    ro = logged_in_client("yarn-ro", "yarn-ro")
    operator = logged_in_client()
    lot = make_lot(status="wound")
    assert _stamp(operator, lot, "dye", "CARD-R", color_name=lot["color_name"]).status_code == 200

    r = _stamp(ro, lot, "cone", "CARD-R", meters_settled=True)
    assert r.status_code == 403, r.text
    assert table_count(
        "flow_card_stamps", "lot_id = ? AND stamp_kind = ?", (lot["id"], "cone")
    ) == 0
    assert _intake(operator, lot).status_code == 400


def test_boolean_dual_stamp_flags_are_not_stamp_evidence():
    """Both flags true is still only a declaration — no flow-card evidence."""
    client = logged_in_client()
    lot = make_lot(status="wound")
    baseline = _finished_count()
    r = client.post(
        f"/api/cones/{lot['id']}/dual-stamp",
        json={"dye_stamp_ok": True, "cone_stamp_ok": True},
    )
    assert r.status_code == 400, r.text
    assert _finished_count() == baseline
    assert lot_row(lot["id"])["status"] != "finished"
    assert table_count("finish_baskets", "lot_id=?", (lot["id"],)) == 0


def test_sample_lot_cannot_be_promoted_to_saleable_even_with_both_stamps():
    client = logged_in_client()
    lot = make_lot(status="wound", sale_grade="sample")
    baseline = _finished_count()
    assert _stamp(client, lot, "dye", "CARD-S", color_name=lot["color_name"]).status_code == 200
    assert _stamp(client, lot, "cone", "CARD-S", meters_settled=True).status_code == 200

    r = _intake(client, lot)
    assert r.status_code == 400, r.text
    assert _finished_count() == baseline
    row = lot_row(lot["id"])
    assert row["status"] != "finished"
    assert row["sale_grade"] == "sample"

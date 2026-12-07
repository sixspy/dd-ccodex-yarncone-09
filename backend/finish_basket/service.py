"""成品篮入篮单写路径：双戳齐套事务、影子匣、原子升正。

正确性口径：入成品只有一种写路径。染色戳与络筒戳齐套且对得上同一纱批号、
同一流程卡后，成品篮才准收；缺戳时正式入篮失败，资格仅落影子成品匣，
升正前成品栏保持零改。
"""
from __future__ import annotations

import secrets
import sqlite3
import uuid
from typing import Any

from backend.cones.service import append_timeline_event, get_lot
from backend.db import row_to_dict, session, utc_now
from backend.pending_cuts import finished_missing_dual_stamp

STAMP_DYE = "dye"
STAMP_CONE = "cone"
VALID_KINDS = (STAMP_DYE, STAMP_CONE)

BASKET_SHADOW = "shadow"
BASKET_OFFICIAL = "official"


class BasketRejected(ValueError):
    """入篮资格被拒（HTTP 400）。"""


class StampForbidden(ValueError):
    """只读账号不得盖戳（HTTP 403）。"""


def _stamp_txn(kind: str) -> str:
    return f"STP-{kind.upper()}-{uuid.uuid4().hex[:10]}"


def _basket_no(lot_code: str) -> str:
    return f"FB-{lot_code}-{secrets.token_hex(3).upper()}"


def _receipt() -> str:
    return f"RCP-{uuid.uuid4().hex}"


# ---------------------------------------------------------------------------
# 盖戳
# ---------------------------------------------------------------------------


def _cone_stamp_evidence(lot: dict[str, Any]) -> tuple[bool, str]:
    """络筒戳须带“米数已落稳”标记：米数未齐视为未盖。"""
    if not lot.get("meters_txn_id"):
        return False, "络筒米数未落账，视为未盖络筒戳"
    if lot.get("upper_meters") is None or lot.get("lower_meters") is None:
        return False, "上/下筒米数未齐，视为未盖络筒戳"
    return True, ""


def _dye_stamp_evidence(lot: dict[str, Any], color_name: str | None) -> tuple[bool, str]:
    """染色戳的颜色名要和纱批色名一致，盖错色不能凑数。"""
    if not color_name:
        return False, "染色戳缺色名"
    if color_name != lot["color_name"]:
        return False, "染色戳色名与纱批色名不一致，不能凑数"
    return True, ""


def place_stamp(
    *,
    lot_id: int,
    stamp_kind: str,
    card_no: str,
    stamped_lot_code: str,
    actor: str,
    can_stamp: bool = True,
    color_name: str | None = None,
    meters_settled: bool = False,
) -> dict[str, Any]:
    if not can_stamp:
        raise StampForbidden("只读账号不能补盖络筒戳")
    if stamp_kind not in VALID_KINDS:
        raise BasketRejected("未知戳别")
    if not card_no:
        raise BasketRejected("必须指定流程卡号")

    lot = get_lot(lot_id)
    if not lot:
        raise BasketRejected("纱批不存在")
    # 双戳要能对上同一纱批号，错批的戳不能拼成一套。
    if stamped_lot_code != lot["lot_code"]:
        raise BasketRejected("戳上的纱批号与目标纱批不一致，不能拼成一套")

    if stamp_kind == STAMP_DYE:
        ok, reason = _dye_stamp_evidence(lot, color_name)
    else:
        if not meters_settled:
            raise BasketRejected("络筒戳须标记米数已落稳，米数未齐视为未盖")
        ok, reason = _cone_stamp_evidence(lot)
    if not ok:
        raise BasketRejected(reason)

    with session() as conn:
        existing = conn.execute(
            "SELECT 1 FROM flow_card_stamps WHERE lot_id=? AND card_no=? AND stamp_kind=?",
            (lot_id, card_no, stamp_kind),
        ).fetchone()
        if existing:
            raise BasketRejected("同一流程卡该戳已盖，禁止重复盖章")
        conn.execute(
            "INSERT INTO flow_card_stamps(lot_id,card_no,stamp_kind,stamped_lot_code,"
            "color_name,meters_settled,stamp_txn,actor,stamped_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (
                lot_id,
                card_no,
                stamp_kind,
                stamped_lot_code,
                color_name or lot["color_name"],
                1 if meters_settled else 0,
                _stamp_txn(stamp_kind),
                actor,
                utc_now(),
            ),
        )

    # 影子篮若已存在，第二戳齐套即在同一事务内原子升正。
    promo = _promote_if_ready(lot_id, card_no, actor, holder=actor)
    if promo is not None:
        return promo
    return {"ok": True, "stamp_kind": stamp_kind, "card_no": card_no, "dual_ready": False}


# ---------------------------------------------------------------------------
# 齐套判定：同一流程卡、同一纱批号、两戳俱在
# ---------------------------------------------------------------------------


def _dual_stamps(lot_id: int, card_no: str) -> list[dict[str, Any]]:
    with session() as conn:
        rows = conn.execute(
            "SELECT * FROM flow_card_stamps WHERE lot_id=? AND card_no=? "
            "AND stamp_kind IN ('dye','cone')",
            (lot_id, card_no),
        ).fetchall()
    return [dict(r) for r in rows]


def _is_complete(stamps: list[dict[str, Any]], lot_code: str) -> bool:
    kinds = {s["stamp_kind"] for s in stamps}
    if kinds != {STAMP_DYE, STAMP_CONE}:
        return False
    # 错批的戳不能拼成一套。
    return all(s["stamped_lot_code"] == lot_code for s in stamps)


def _card_numbers(lot_id: int) -> list[str]:
    with session() as conn:
        rows = conn.execute(
            "SELECT DISTINCT card_no FROM flow_card_stamps WHERE lot_id=?",
            (lot_id,),
        ).fetchall()
    return [r["card_no"] for r in rows]


def _find_complete_card(lot_id: int, lot_code: str) -> str | None:
    for card in _card_numbers(lot_id):
        stamps = _dual_stamps(lot_id, card)
        if _is_complete(stamps, lot_code):
            return card
    return None


def _entered_card(lot_id: int) -> str:
    """别的路已入过篮时，沿用它据以入篮的那张流程卡。"""
    with session() as conn:
        card = conn.execute(
            "SELECT card_no FROM finish_baskets WHERE lot_id=? ORDER BY id DESC LIMIT 1",
            (lot_id,),
        ).fetchone()
    if card is not None and card["card_no"]:
        return card["card_no"]
    for card_no in _card_numbers(lot_id):
        return card_no
    return "CARD-PENDING"


def _basket_row(lot_id: int) -> dict[str, Any] | None:
    with session() as conn:
        row = conn.execute(
            "SELECT * FROM finish_baskets WHERE lot_id=? ORDER BY id DESC LIMIT 1",
            (lot_id,),
        ).fetchone()
    return row_to_dict(row)


def _stamp_txn_for(lot_id: int, card_no: str) -> str:
    with session() as conn:
        rows = conn.execute(
            "SELECT stamp_txn FROM flow_card_stamps WHERE lot_id=? AND card_no=?",
            (lot_id, card_no),
        ).fetchall()
    return "|".join(sorted(r["stamp_txn"] for r in rows))


# ---------------------------------------------------------------------------
# 入篮
# ---------------------------------------------------------------------------


def enter_finished_basket(lot_id: int, *, actor: str, holder: str) -> dict[str, Any]:
    lot = get_lot(lot_id)
    if not lot:
        raise BasketRejected("纱批不存在")
    # 试样批即使两戳齐全也不得借这条口子改成可售。
    if lot.get("sale_grade") == "sample":
        raise BasketRejected("试样批不得入成品篮改作可售")
    if lot.get("status") == "shipped":
        raise BasketRejected("已出库纱批不得再入成品篮")

    stamps = _dual_stamps_for_lot(lot_id)
    card = _find_complete_card(lot_id, lot["lot_code"])
    existing = _basket_row(lot_id)

    if existing and existing["status"] == BASKET_OFFICIAL:
        return _success(existing, holder=holder, official=True, idempotent=True)

    if card is not None:
        # 双戳齐套：入成品与双戳齐套绑进同一事务。
        return _commit_official(lot, card, actor, holder)

    # 缺戳：正式入篮失败，资格只进影子成品匣。硬闸在此拦下正式写路径。
    shadow_card = _entered_card(lot_id)
    _write_shadow(lot, shadow_card, existing_shadow=existing)
    raise BasketRejected(finished_missing_dual_stamp.RULE_LABEL)


def _dual_stamps_for_lot(lot_id: int) -> list[dict[str, Any]]:
    with session() as conn:
        rows = conn.execute(
            "SELECT * FROM flow_card_stamps WHERE lot_id=? AND stamp_kind IN ('dye','cone')",
            (lot_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def _commit_official(
    lot: dict[str, Any],
    card: str,
    actor: str,
    holder: str,
) -> dict[str, Any]:
    lot_id = int(lot["id"])
    stamp_txn = _stamp_txn_for(lot_id, card)
    created = False
    basket_no = ""
    with session() as conn:
        # 只有一种入篮写路径：升正、成品行、时间线、回执同处一笔事务。
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM finish_baskets WHERE lot_id=? ORDER BY id DESC LIMIT 1",
            (lot_id,),
        ).fetchone()
        if row is None:
            basket_no = _basket_no(lot["lot_code"])
            try:
                conn.execute(
                    "INSERT INTO finish_baskets(basket_no,lot_id,status,card_no,stamp_txn,"
                    "created_at,promoted_at) VALUES(?,?,?,?,?,?,?)",
                    (basket_no, lot_id, BASKET_OFFICIAL, card, stamp_txn, utc_now(), utc_now()),
                )
            except sqlite3.IntegrityError:
                # 并发下另一路已建篮：沿用同一篮号，不另起一篮。
                row = conn.execute(
                    "SELECT * FROM finish_baskets WHERE lot_id=?", (lot_id,)
                ).fetchone()
                basket_no = row["basket_no"]
            else:
                created = True
        elif row["status"] == BASKET_OFFICIAL:
            basket_no = row["basket_no"]
        else:
            basket_no = row["basket_no"]
            conn.execute(
                "UPDATE finish_baskets SET status=?, card_no=?, stamp_txn=?, promoted_at=? "
                "WHERE basket_no=?",
                (BASKET_OFFICIAL, card, stamp_txn, utc_now(), basket_no),
            )
            created = True

        already_finished = conn.execute(
            "SELECT status FROM yarn_lots WHERE id=?", (lot_id,)
        ).fetchone()["status"] == "finished"
        conn.execute(
            "UPDATE yarn_lots SET status=? WHERE id=?", ("finished", lot_id)
        )
        if not already_finished:
            append_timeline_event(
                conn,
                lot_id,
                "finish",
                "成品双戳齐套入篮",
                f"染色戳与络筒戳同卡 {card} 齐套，篮号 {basket_no}",
                actor,
            )
        receipt = _issue_receipt(conn, basket_no, lot_id, holder)
    return {
        "ok": True,
        "official": True,
        "basket_no": basket_no,
        "card_no": card,
        "receipt": receipt,
        "created": created,
    }


def _write_shadow(
    lot: dict[str, Any],
    card: str,
    *,
    existing_shadow: dict[str, Any] | None,
) -> None:
    lot_id = int(lot["id"])
    with session() as conn:
        if existing_shadow is not None:
            return
        try:
            basket_no = _basket_no(lot["lot_code"])
            conn.execute(
                "INSERT INTO finish_baskets(basket_no,lot_id,status,card_no,stamp_txn,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (basket_no, lot_id, BASKET_SHADOW, card, "PENDING", utc_now()),
            )
        except sqlite3.IntegrityError:
            # 并发重复入篮：影子匣已有一篮，保持单篮。
            return


def _issue_receipt(conn, basket_no: str, lot_id: int, holder: str) -> str:
    # 后到的一路不得继承先到的成功回执：每次请求签发独立回执。
    receipt = _receipt()
    conn.execute(
        "INSERT INTO finish_basket_receipts(receipt,basket_no,lot_id,holder,issued_at) "
        "VALUES(?,?,?,?,?)",
        (receipt, basket_no, lot_id, holder, utc_now()),
    )
    return receipt


def _promote_if_ready(
    lot_id: int, card_no: str, actor: str, *, holder: str
) -> dict[str, Any] | None:
    lot = get_lot(lot_id)
    if not lot:
        return None
    # 试样批即使两戳齐全也不得借这条口子改成可售。
    if lot.get("sale_grade") == "sample":
        return None
    stamps = _dual_stamps(lot_id, card_no)
    if not _is_complete(stamps, lot["lot_code"]):
        return None
    existing = _basket_row(lot_id)
    if existing and existing["status"] == BASKET_OFFICIAL:
        return {"ok": True, "official": True, "basket_no": existing["basket_no"],
                "card_no": existing["card_no"], "receipt": None, "created": False}
    return _commit_official(lot, card_no, actor, holder)


def _success(
    basket: dict[str, Any], *, holder: str, official: bool, idempotent: bool
) -> dict[str, Any]:
    with session() as conn:
        receipt = _issue_receipt(conn, basket["basket_no"], int(basket["lot_id"]), holder)
    return {
        "ok": True,
        "official": official,
        "basket_no": basket["basket_no"],
        "card_no": basket["card_no"],
        "receipt": receipt,
        "created": False,
        "idempotent": idempotent,
    }


# ---------------------------------------------------------------------------
# 库位 / 对账
# ---------------------------------------------------------------------------


def locate_basket(basket_no: str, location: str) -> dict[str, Any]:
    with session() as conn:
        row = conn.execute(
            "SELECT * FROM finish_baskets WHERE basket_no=?", (basket_no,)
        ).fetchone()
        if not row:
            raise BasketRejected("成品篮不存在")
        if row["status"] != BASKET_OFFICIAL:
            raise BasketRejected("单戳篮不得推进库位")
        conn.execute(
            "UPDATE finish_baskets SET storage_location=? WHERE basket_no=?",
            (location, basket_no),
        )
    return {"ok": True, "basket_no": basket_no, "storage_location": location}


def reconcile_basket(basket_no: str) -> dict[str, Any]:
    """单戳篮若已推进库位，要原路退出且成品行不留。"""
    with session() as conn:
        row = conn.execute(
            "SELECT * FROM finish_baskets WHERE basket_no=?", (basket_no,)
        ).fetchone()
        if not row:
            raise BasketRejected("成品篮不存在")
        lot = conn.execute(
            "SELECT * FROM yarn_lots WHERE id=?", (row["lot_id"],)
        ).fetchone()
        lot_code = lot["lot_code"]
        stamps = conn.execute(
            "SELECT * FROM flow_card_stamps WHERE lot_id=? AND card_no=? "
            "AND stamp_kind IN ('dye','cone')",
            (row["lot_id"], row["card_no"]),
        ).fetchall()
        complete = _is_complete([dict(s) for s in stamps], lot_code)
        if complete:
            return {"ok": True, "basket_no": basket_no, "status": row["status"],
                    "storage_location": row["storage_location"]}
        conn.execute(
            "UPDATE finish_baskets SET status=?, storage_location=NULL WHERE basket_no=?",
            (BASKET_SHADOW, basket_no),
        )
        conn.execute("UPDATE yarn_lots SET status=? WHERE id=?", ("wound", row["lot_id"]))
        conn.execute(
            "DELETE FROM dye_timeline WHERE lot_id=? AND event_kind='finish'",
            (row["lot_id"],),
        )
    return {"ok": True, "basket_no": basket_no, "status": BASKET_SHADOW,
            "storage_location": None}


def basket_snapshot(lot_id: int) -> dict[str, Any] | None:
    row = _basket_row(lot_id)
    if not row:
        return None
    lot = get_lot(lot_id)
    card = _find_complete_card(lot_id, lot["lot_code"]) if lot else None
    return {
        "basket_no": row["basket_no"],
        "status": row["status"],
        "card_no": row["card_no"],
        "stamp_state": "dual" if card is not None else "single",
        "storage_location": row.get("storage_location"),
    }


def stamp_snapshot(lot_id: int) -> list[dict[str, Any]]:
    stamps = _dual_stamps_for_lot(lot_id)
    return [
        {"stamp_kind": s["stamp_kind"], "card_no": s["card_no"],
         "color_name": s["color_name"], "meters_settled": bool(s["meters_settled"]),
         "stamp_txn": s["stamp_txn"]}
        for s in stamps
    ]

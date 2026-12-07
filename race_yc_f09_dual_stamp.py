"""yarncone-09 · 并发双请求抢入篮（同一双戳纱批）。

Two operators press "enter finished basket" at the same instant for one lot
that already carries both stamps on one flow card.  Both requests must succeed
(no spurious lock failure), exactly one official basket and one finished row
may exist, and the later request must not inherit the earlier request's success
receipt — each success carries its own receipt token.

Run directly::

    python race_yc_f09_dual_stamp.py

It is also exercised from ``tests/yc_f09_dual_race.py``.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _setup_dual_stamped_lot() -> dict[str, Any]:
    """Prepare a lot that already has both stamps but no basket yet.

    Stamps are written straight to the card (as a bulk import / prior shift
    would leave them), so the concurrent intake requests themselves race the
    *creation* of the official basket rather than re-reading one that a stamp
    handler already promoted.
    """
    from tests.f09_util import make_lot, utc_now
    from backend.db import session

    lot = make_lot(status="wound")
    with session() as conn:
        for kind, color, settled in (("dye", lot["color_name"], 0), ("cone", lot["color_name"], 1)):
            conn.execute(
                "INSERT INTO flow_card_stamps(lot_id,card_no,stamp_kind,stamped_lot_code,"
                "color_name,meters_settled,stamp_txn,actor,stamped_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    lot["id"],
                    "CARD-RACE",
                    kind,
                    lot["lot_code"],
                    color,
                    settled,
                    f"STP-{kind.upper()}-RACE",
                    "import",
                    utc_now(),
                ),
            )
    return lot


def run_race() -> dict[str, Any]:
    from tests.f09_util import logged_in_client

    lot = _setup_dual_stamped_lot()
    barrier = threading.Barrier(2)
    results: list[dict[str, Any]] = []
    errors: list[str] = []
    lock = threading.Lock()

    def _worker() -> None:
        client = logged_in_client()
        try:
            barrier.wait(timeout=10)
            resp = client.post("/api/finish-basket/intake", json={"lot_id": lot["id"]})
            with lock:
                results.append({"status_code": resp.status_code, "body": resp.json()})
        except Exception as exc:  # pragma: no cover - surfaced as a failure below
            with lock:
                errors.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=_worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    from backend.db import session

    with session() as conn:
        baskets = conn.execute(
            "SELECT basket_no, status FROM finish_baskets WHERE lot_id=?", (lot["id"],)
        ).fetchall()
        finished = conn.execute(
            "SELECT COUNT(*) AS c FROM yarn_lots WHERE id=? AND status='finished'",
            (lot["id"],),
        ).fetchone()[0]

    return {
        "lot_id": lot["id"],
        "responses": results,
        "errors": errors,
        "baskets": [dict(r) for r in baskets],
        "finished_rows": int(finished),
    }


def assert_race(result: dict[str, Any]) -> None:
    assert not result["errors"], result["errors"]
    assert len(result["responses"]) == 2, result
    for resp in result["responses"]:
        assert resp["status_code"] == 200, resp
        assert resp["body"]["official"] is True, resp
    receipts = {resp["body"]["receipt"] for resp in result["responses"]}
    assert len(receipts) == 2, (
        "后到的一路不得继承先到的成功回执: receipts must be distinct, got "
        f"{receipts}"
    )
    assert len(result["baskets"]) == 1, result["baskets"]
    assert result["baskets"][0]["status"] == "official"
    assert result["finished_rows"] == 1


def main() -> int:
    # Direct runs get their own throwaway database so repeated runs never
    # collide on seeded lot codes.  Under pytest, conftest already set one.
    if "YARNCONE_DB" not in os.environ:
        import tempfile

        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        os.environ["YARNCONE_DB"] = tmp.name
        tmp.close()
        from backend.db import init_db
        from backend.seed_loader import load_seed

        init_db()
        load_seed()
    result = run_race()
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    try:
        assert_race(result)
    except AssertionError as exc:
        print(f"RACE FAILED: {exc}", file=sys.stderr)
        return 1
    print("RACE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

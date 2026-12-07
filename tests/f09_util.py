"""Shared helpers for the yarncone-09 dual-stamp finish-basket suite.

These helpers are intentionally thin: tests drive the HTTP surface (the five
pages' backing endpoints) and read the database only to assert invariants that
cannot be inferred from a response body.
"""
from __future__ import annotations

import itertools
import sqlite3
from typing import Any

from fastapi.testclient import TestClient

from backend.db import session, utc_now
from backend.main import app

_SEQ = itertools.count(1)


def new_client() -> TestClient:
    return TestClient(app)


def login(client: TestClient, username: str = "yarn01", password: str = "yarn01"):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def logged_in_client(username: str = "yarn01", password: str = "yarn01") -> TestClient:
    c = new_client()
    r = login(c, username, password)
    assert r.status_code == 200, r.text
    return c


def make_lot(
    *,
    status: str = "wound",
    sale_grade: str = "mass",
    color_name: str = "青瓷色",
    colorfast_pending: int = 0,
    archived: int = 0,
    dye_case_closed: int = 1,
    vat_code: str | None = "VAT-B2",
    upper: float | None = 12400.0,
    lower: float | None = 12380.0,
    meters_set: bool = True,
    moisture_pct: float = 6.2,
) -> dict[str, Any]:
    """Insert a fresh wound lot for a finish-basket scenario.

    The lot code keeps the catalog pattern ``YC-YYYY-NN`` while the suffix
    counter keeps each fixture unique inside a single test session.
    """
    seq = next(_SEQ)
    lot_code = f"YC-2612-{seq:02d}"
    txn = f"MET-{lot_code}" if meters_set else None
    with session() as conn:
        conn.execute(
            "INSERT INTO yarn_lots(lot_code,color_name,fiber_blend,target_twist_cpm,"
            "moisture_pct,colorfast_pending,archived,sale_grade,upper_meters,lower_meters,"
            "meters_txn_id,vat_code,dye_case_closed,status,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                lot_code,
                color_name,
                "精梳棉60/粘胶40",
                820.5,
                moisture_pct,
                1 if colorfast_pending else 0,
                1 if archived else 0,
                sale_grade,
                upper if meters_set else None,
                lower if meters_set else None,
                txn,
                vat_code,
                1 if dye_case_closed else 0,
                status,
                utc_now(),
            ),
        )
        row = conn.execute(
            "SELECT * FROM yarn_lots WHERE lot_code=?", (lot_code,)
        ).fetchone()
    return dict(row)


def scalar(sql: str, params: tuple = ()) -> Any:
    with session() as conn:
        row = conn.execute(sql, params).fetchone()
    return None if row is None else row[0]


def table_count(table: str, where: str = "", params: tuple = ()) -> int:
    """Count rows, tolerating a table that the red phase has not created yet."""
    sql = f"SELECT COUNT(*) FROM {table}" + (f" WHERE {where}" if where else "")
    try:
        with session() as conn:
            return int(conn.execute(sql, params).fetchone()[0])
    except sqlite3.OperationalError:
        return 0


def lot_row(lot_id: int) -> dict[str, Any]:
    with session() as conn:
        row = conn.execute("SELECT * FROM yarn_lots WHERE id=?", (lot_id,)).fetchone()
    return dict(row)


def in_transaction(conn, sql: str, params: tuple = ()) -> list:
    return conn.execute(sql, params).fetchall()

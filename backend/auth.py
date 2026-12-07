from __future__ import annotations

import secrets
from typing import Any

from fastapi import HTTPException, Request, Response

from backend.config import LOGIN_PASS, LOGIN_USER, SESSION_COOKIE
from backend.db import row_to_dict, session

_sessions: dict[str, dict[str, Any]] = {}

READONLY_USER = "yarn-ro"
READONLY_PASS = "yarn-ro"


def ensure_seed_user() -> None:
    with session() as conn:
        row = conn.execute("SELECT id FROM users WHERE username=?", (LOGIN_USER,)).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO users(username,password,display_name,role) VALUES(?,?,?,?)",
                (LOGIN_USER, LOGIN_PASS, "络筒一线", "operator"),
            )
        ro = conn.execute(
            "SELECT id FROM users WHERE username=?", (READONLY_USER,)
        ).fetchone()
        if not ro:
            conn.execute(
                "INSERT INTO users(username,password,display_name,role) VALUES(?,?,?,?)",
                (READONLY_USER, READONLY_PASS, "只读巡检", "readonly"),
            )


def _account(username: str) -> dict[str, Any] | None:
    with session() as conn:
        row = conn.execute(
            "SELECT username,password,display_name,role FROM users WHERE username=?",
            (username,),
        ).fetchone()
    return row_to_dict(row)


def login(username: str, password: str, response: Response) -> dict[str, Any]:
    acct = _account(username)
    if not acct or acct["password"] != password:
        raise HTTPException(status_code=401, detail="账号或口令不符")
    token = secrets.token_urlsafe(24)
    user = {
        "username": username,
        "display_name": acct["display_name"],
        "role": acct["role"],
    }
    _sessions[token] = user
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax")
    return {"ok": True, "display_name": acct["display_name"], "role": acct["role"]}


def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


def current_user(request: Request) -> dict[str, Any]:
    token = request.cookies.get(SESSION_COOKIE)
    if not token or token not in _sessions:
        raise HTTPException(status_code=401, detail="请先登录")
    return _sessions[token]


def require_user(request: Request) -> dict[str, Any]:
    return current_user(request)

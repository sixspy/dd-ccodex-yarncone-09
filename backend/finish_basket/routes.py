"""成品篮入篮 / 盖戳 / 升正 / 库位 / 对账 API。"""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import require_user
from backend.finish_basket import service as basket_svc

router = APIRouter(prefix="/api/finish-basket", tags=["finish-basket"])


class StampBody(BaseModel):
    lot_id: int = Field(gt=0)
    stamp_kind: str = Field(pattern="^(dye|cone)$")
    card_no: str = Field(min_length=1, max_length=64)
    stamped_lot_code: str
    color_name: str | None = None
    meters_settled: bool = False


class IntakeBody(BaseModel):
    lot_id: int = Field(gt=0)


class LocateBody(BaseModel):
    basket_no: str
    location: str = Field(min_length=1, max_length=64)


class ReconcileBody(BaseModel):
    basket_no: str


@router.post("/stamp")
def post_stamp(body: StampBody, request: Request):
    user = require_user(request)
    try:
        return basket_svc.place_stamp(
            lot_id=body.lot_id,
            stamp_kind=body.stamp_kind,
            card_no=body.card_no,
            stamped_lot_code=body.stamped_lot_code,
            actor=user["display_name"],
            can_stamp=user.get("role", "operator") != "readonly",
            color_name=body.color_name,
            meters_settled=body.meters_settled,
        )
    except basket_svc.StampForbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except basket_svc.BasketRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/intake")
def post_intake(body: IntakeBody, request: Request):
    user = require_user(request)
    try:
        return basket_svc.enter_finished_basket(
            body.lot_id, actor=user["display_name"], holder=user["username"]
        )
    except basket_svc.BasketRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/locate")
def post_locate(body: LocateBody, request: Request):
    require_user(request)
    try:
        return basket_svc.locate_basket(body.basket_no, body.location)
    except basket_svc.BasketRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/reconcile")
def post_reconcile(body: ReconcileBody, request: Request):
    require_user(request)
    try:
        return basket_svc.reconcile_basket(body.basket_no)
    except basket_svc.BasketRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{lot_id}")
def get_basket(lot_id: int, request: Request):
    require_user(request)
    snap = basket_svc.basket_snapshot(lot_id)
    if not snap:
        raise HTTPException(status_code=404, detail="成品篮不存在")
    return snap

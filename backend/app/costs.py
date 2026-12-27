"""CNY estimates and separately reconciled charges. Never infer a payment."""

from datetime import timedelta, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .auth import Current
from .db import DB
from .runs import owned

router = APIRouter()
# https://api-docs.deepseek.com/zh-cn/quick_start/pricing/
OFF_PEAK = {"deepseek-v4-pro": (4.5, 0.15, 13.5), "deepseek-flash": (1, 0.02, 4)}


def quote(item, when):
    rates = OFF_PEAK.get(item["model"])
    if item.get("cost") is not None:
        return {**item, "basis": "角色单价"}
    if not rates or item.get("vendor") != "deepseek":
        return {**item, "cost": None, "basis": "缺少单价"}
    stamp = when.astimezone(timezone(timedelta(hours=8)))
    peak = stamp.weekday() < 5 and (9 <= stamp.hour < 12 or 14 <= stamp.hour < 18)
    cached = min(item["inputTokens"], item["cachedInputTokens"])
    fee = (
        (
            (item["inputTokens"] - cached) * rates[0]
            + cached * rates[1]
            + item["outputTokens"] * rates[2]
        )
        * (2 if peak else 1)
        / 1e6
    )
    return {**item, "basis": "高峰参考价" if peak else "空闲参考价", "cost": fee}


class Charge(BaseModel):
    amount: float | None = Field(ge=0, le=1000000, allow_inf_nan=False)
    actor: str = Field(max_length=36)
    model: str = Field(max_length=140)


@router.put("/runs/{rid}/cost/{index}")
def reconcile(rid: int, index: int, form: Charge, user: Current, db: DB):
    r = owned(db, user.id, rid, lock=True)
    usage = (r.session or {}).get("usage", [])
    if not r.finished_at or not r.room_id or not 0 <= index < len(usage):
        raise HTTPException(409, "请选择已结束的任务和有效的用量记录")
    row = usage[index]
    if row["actor"] != form.actor or row["model"] != form.model:
        raise HTTPException(409, "用量已更新，请刷新")
    updated = {**row, "actual": form.amount}
    r.session = {**r.session, "usage": [*usage[:index], updated, *usage[index + 1 :]]}
    db.commit()
    return quote(updated, r.created_at)

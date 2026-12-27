"""Explainable task routing, restricted to a user's unscoped model choices."""

import re

from .snapshots import RunError

RULES = [
    (
        "安全与数据一致性",
        4,
        r"授权|鉴权|权限|登录|并发|竞态|事务|幂等|迁移|隔离|auth|security|migration|concurren|transaction",
    ),
    (
        "跨模块设计",
        3,
        r"架构|重构|调度|跨模块|协议|兼容|性能|architecture|refactor|scheduler|latency",
    ),
    (
        "复杂实现",
        2,
        r"算法|依赖图|解析器|索引|状态机|回滚|parser|algorithm|graph|rollback",
    ),
]


def route(task, pool, smart, pinned):
    original = task.slot
    if not 1 <= original <= len(pool):
        raise RunError("模型编号超出授权范围")
    current = pool[original - 1]
    if not smart or pinned or current.get("name"):
        return "手动指定" if pinned else "沿用角色或计划"
    slots = {
        a["model"]: i
        for i, a in enumerate(pool, 1)
        if a["vendor"] == "deepseek" and not a.get("name") and not a.get("readonly")
    }
    if (
        current["vendor"] != "deepseek"
        or current["model"] not in {"deepseek-flash", "deepseek-v4-pro"}
        or not {"deepseek-flash", "deepseek-v4-pro"} <= slots.keys()
    ):
        return "保留已授权模型"
    text = task.title + " " + task.task
    score = 0
    why = []
    for label, value, pattern in RULES:
        if re.search(pattern, text, re.IGNORECASE):
            score += value
            why.append(label)
    for condition, value, label in (
        (len(task.depends_on) > 1, 1, "多任务依赖"),
        (len(task.paths) >= 3, 2, "多路径"),
        (len(text) > 400, 2, "长需求"),
    ):
        if condition:
            score += value
            why.append(label)
    task.slot = slots["deepseek-v4-pro" if score >= 3 else "deepseek-flash"]
    return (
        ("复杂任务" if score >= 3 else "常规任务")
        + " · "
        + ("、".join(why) or "独立实现或验收")
    )

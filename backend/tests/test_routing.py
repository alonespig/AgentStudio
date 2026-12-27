import pytest

from app.routing import route
from app.team import Task


@pytest.mark.parametrize(
    "text,pinned,slot",
    [
        ("修改按钮颜色", False, 1),
        ("跨模块重构", False, 2),
        ("并发事务", True, 1),
        ("algorithm", False, 1),
    ],
)
def test_routing(text, pinned, slot):
    pool = [
        {"vendor": "deepseek", "model": model}
        for model in ("deepseek-flash", "deepseek-v4-pro")
    ]
    t = Task(title="task", task=text, slot=1)
    route(t, pool, True, pinned)
    assert t.slot == slot
    t.slot = 1
    pool[0]["name"] = "restricted"
    route(t, pool, True, False)
    assert t.slot == 1
    route(t, pool[:1], True, False)
    assert t.slot == 1

from types import SimpleNamespace

from app.memory import recall


def test_retrieval():
    rows = [
        SimpleNamespace(id=i, active=i != 4, data={"text": s, "pin": i == 1})
        for i, s in enumerate(
            ["无关", "项目统一约定", "订单路径 api/order", "授权流程", "订单"], 1
        )
    ]
    assert [x["id"] for x in recall(rows, "订单 api/order")] == [1, 3, 5]
    assert [x["id"] for x in recall(rows, "授权")] == [1]

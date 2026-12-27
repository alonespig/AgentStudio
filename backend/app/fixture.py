"""Deterministic Responses fixture. Only ever used for the built-in offline check."""

import json

from .snapshots import RunError

DEMO_TASK = "修复订单分页，同时补充覆盖已付款订单前两页的自动化测试，最后在合并后的代码上运行测试。"
DEMO_PLAN = {
    "tasks": [
        {
            "title": "修复订单分页",
            "task": "仅修改 orders.mjs，将 filter 移到 slice 之前。",
            "depends_on": [],
            "slot": 1,
        },
        {
            "title": "编写回归测试",
            "task": "新增 orders.test.mjs，覆盖已付款订单分页。",
            "depends_on": [],
            "slot": 2,
        },
        {
            "title": "联合验收",
            "task": "在合并版本上运行 node --test orders.test.mjs。",
            "depends_on": [1, 2],
            "slot": 1,
            "review": True,
        },
    ]
}
TEST_FILE = """import test from 'node:test'
import assert from 'node:assert/strict'
import {page} from './orders.mjs'

test('paid orders are filtered before pagination', () => {
  assert.deepEqual(page('paid', 1), [3, 4])
  assert.deepEqual(page('paid', 2), [5])
})
"""


def response_events(number: int, request: dict, mode=""):
    if number > 3:
        raise RunError("自检工具调用轮数异常")
    rid = f"resp_studio_{number}"
    last = {
        "planner": 1,
        "tests": 2,
        "review": 2,
        "repair": 2,
        "audit": 2,
        "reaudit": 2,
    }.get(mode, 3)
    if number < last:
        if not any(t.get("name") == "exec_command" for t in request["tools"]):
            raise RunError("Codex 未提供命令执行工具")
        cmd = (
            """python3 - <<'PY'
from pathlib import Path
p = Path('orders.mjs')
lines = p.read_text().splitlines(True)
lines[4], lines[5] = lines[5], lines[4]
p.write_text(''.join(lines))
print('Updated orders.mjs')
PY"""
            if number == 1
            else """node --input-type=module -e "import {page} from './orders.mjs'; console.log(page('paid',1))" """
        )
        if mode in ("audit", "reaudit"):
            cmd = "cat orders.mjs orders.test.mjs"
        elif mode in ("tests", "repair"):
            tests = (
                TEST_FILE
                if mode == "repair"
                else TEST_FILE.replace("  assert.deepEqual(page('paid', 2), [5])\n", "")
            )
            cmd = "cat > orders.test.mjs <<'JS'\n" + tests + "JS"
        elif mode == "review":
            cmd = "node --test orders.test.mjs"
        item = {
            "id": f"fc_{number}",
            "type": "function_call",
            "call_id": f"call_{number}",
            "name": "exec_command",
            "status": "completed",
            "arguments": json.dumps({"cmd": cmd}),
        }
    else:
        text = "已将状态过滤移到分页之前。请核对独立测试和 Git Diff。"
        if mode == "planner":
            text = json.dumps(DEMO_PLAN, ensure_ascii=False)
        elif mode == "tests":
            text = "已添加第一页的测试用例。"
        elif mode == "repair":
            text = "已增加第二页断言。"
        elif mode == "audit":
            text = json.dumps(
                {
                    "approved": False,
                    "summary": "回归测试只覆盖了第一页。",
                    "findings": [
                        {
                            "agent": "A2",
                            "feedback": "在 orders.test.mjs 补充已付款订单第 2 页断言，预期只返回订单 5。",
                        }
                    ],
                },
                ensure_ascii=False,
            )
        elif mode == "reaudit":
            text = json.dumps(
                {
                    "approved": True,
                    "summary": "筛选顺序正确，两页订单均已覆盖，联合验收通过。",
                    "findings": [],
                },
                ensure_ascii=False,
            )
        elif mode == "review":
            text = "PASS"
        item = {
            "type": "message",
            "id": "msg_final",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        }

    def event(kind, **data):
        return (
            "event: " + kind + "\ndata: " + json.dumps({"type": kind, **data}) + "\n\n"
        ).encode()

    yield event("response.created", response={"id": rid, "status": "in_progress"})
    start = {**item, "status": "in_progress"}
    for field in ("input", "arguments", "content"):
        if field in start:
            start[field] = [] if field == "content" else ""
    yield event("response.output_item.added", output_index=0, item=start)
    if number == last:
        for delta in (text[:15], text[15:]):
            if not delta:
                continue
            yield event(
                "response.output_text.delta",
                output_index=0,
                item_id=item["id"],
                content_index=0,
                delta=delta,
            )
    yield event("response.output_item.done", output_index=0, item=item)
    yield event(
        "response.completed",
        response={"id": rid, "status": "completed", "output": [item]},
    )

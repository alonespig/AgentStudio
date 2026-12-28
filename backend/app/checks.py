"""Select fixed offline checks. Repository scripts only execute inside fresh sandboxes."""

import base64
import json
import re
from pathlib import PurePosixPath

from .snapshots import RunError


def clean(text, limit=2200):
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]|[\x00-\x08\x0b-\x1f\x7f]", "", str(text))
    text = re.sub(
        r"(?i)(?:github_pat_|gh[pousr]_|sk-)[A-Za-z0-9_-]{10,}|(?:bearer|password|secret|token|api[_-]?key)[\s=:]+[^\s,]+",
        "[已隐藏]",
        text,
    )
    return text if len(text) <= limit else "…" + text[-limit:]


def detect(before, after):
    files = before.keys() | after.keys()
    steps = []

    def add(tool, label, folder="."):
        steps.append({"tool": tool, "label": label, "folder": folder})

    py = sorted(p for p in files if p.endswith(".py"))
    js = sorted(p for p in files if p.endswith((".js", ".mjs", ".cjs")))
    if py:
        add("compile", "Python 语法检查")
        add("ruff", "Ruff 静态检查")
    if js:
        add("syntax", "JavaScript 语法检查")
    packages = sorted(
        p
        for p in files
        if PurePosixPath(p).name == "package.json" and p.count("/") <= 1
    )
    has_test = False
    for name in packages:
        scripts = set()
        for snapshot in (before, after):
            if name in snapshot:
                try:
                    scripts.update(
                        json.loads(base64.b64decode(snapshot[name])).get("scripts", {})
                    )
                except (ValueError, AttributeError, TypeError):
                    add(
                        "manifest", "package.json 格式", str(PurePosixPath(name).parent)
                    )
                    break
        for script in ("lint", "typecheck", "test", "build"):
            if script in scripts:
                add(script, "npm run " + script, str(PurePosixPath(name).parent))
                has_test |= script == "test"
    if not has_test and any(re.search(r"(^|/|\.)(tests?|spec)(\.|/)", p) for p in js):
        add("node", "Node 测试")
    tests = sorted(
        {
            str(PurePosixPath(p).parent)
            for p in py
            if re.search(r"(^|/)(test[^/]*|[^/]+_test)\.py$", p)
        }
    )
    if tests:

        def uses_pytest(p):
            code = base64.b64decode(after.get(p) or before.get(p) or "")
            return b"pytest" in code or (
                b"def test_" in code and b"unittest" not in code
            )

        pytest = any(
            p.endswith(("pytest.ini", "conftest.py", "_test.py")) for p in files
        ) or any(uses_pytest(p) for p in py if "test" in p)
        if pytest:
            add("pytest", "pytest")
        else:
            for folder in tests:
                if not any(folder.startswith(parent + "/") for parent in tests):
                    add("unittest", "Python unittest", folder)
    return steps


async def check_project(box, before, after, report, emit):
    steps = detect(before, after)
    await box.prepare(after)
    report.update(state="running", steps=[])
    if len(steps) > 12:
        raise RunError("自动检查超过 12 项，请拆分项目")
    for spec in steps:
        label = spec["label"] + (
            " · " + spec["folder"] if spec["folder"] != "." else ""
        )
        row = {"name": label, "state": "running"}
        report["steps"].append(row)
        emit("test", "运行 " + label)
        try:
            from .limits import phase

            async with phase("检查 " + label, 190 if spec["tool"] == "build" else 130):
                result = await box.run(
                    {
                        "kind": "project-check",
                        "files": after,
                        "tool": spec["tool"],
                        "folder": spec["folder"],
                    }
                )
            row.update(
                state="passed" if result["code"] == 0 else "failed",
                code=result["code"],
                output=clean(result["output"]),
                ms=result["ms"],
            )
        except (TimeoutError, RunError) as exc:
            row.update(state="failed", output=clean(exc) or "检查超时")
        emit(
            "test",
            label
            + (" 通过" if row["state"] == "passed" else " 失败\n" + row["output"]),
        )
    if not steps:
        report["state"] = "skipped"
        emit("test", "未识别可运行的离线检查，请人工验证")
        return None
    ok = all(s["state"] == "passed" for s in report["steps"])
    report["state"] = "passed" if ok else "failed"
    return ok

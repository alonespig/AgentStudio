"""Local, credential-free Codex protocol probe. No model turn or shell tool."""

import json
import os
import shutil
import subprocess
from tempfile import TemporaryDirectory

from .config import settings


def probe_codex() -> dict:
    exe = shutil.which(settings.codex_bin)
    if not exe:
        return {"ready": False, "reason": "找不到 Codex CLI"}
    init = {
        "id": 1,
        "method": "initialize",
        "params": {
            "clientInfo": {
                "name": "agentstudio",
                "title": "AgentStudio",
                "version": "0.1.0",
            }
        },
    }
    env = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATHEXT", "COMSPEC")
        if key in os.environ
    }
    with TemporaryDirectory(prefix="studio-probe-") as home:
        env.update(CODEX_HOME=home, HOME=home, USERPROFILE=home)
        try:
            result = subprocess.run(
                [exe, "app-server"],
                check=False,
                cwd=home,
                env=env,
                input=json.dumps(init) + '\n{"method":"initialized","params":{}}\n',
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=12,
            )
            for line in result.stdout.splitlines():
                msg = json.loads(line)
                if msg.get("id") == 1 and msg.get("result"):
                    return {
                        "ready": True,
                        "agent": msg["result"]["userAgent"].split(" ")[0],
                    }
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError):
            pass
    return {"ready": False, "reason": "Codex App Server 未完成握手"}

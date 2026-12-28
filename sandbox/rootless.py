"""Trusted SSH entrypoint for an unprivileged Ubuntu gVisor host.

Install under ~/agentstudio alongside root-team1, the exported Docker rootfs.
Only the trusted worker can select a read-only layer by its content key.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HOME = Path(__file__).resolve().parent
STATE = HOME / "runtime"
ROOT = HOME / "root-team1"
RUNSC = [
    "runsc",
    f"--root={STATE}",
    "--rootless",
    "--network=none",
    "--ignore-cgroups",
    "--platform=systrap",
]
PATH = "/opt/package/vendor/x86_64-unknown-linux-musl/bin:/opt/package/vendor/x86_64-unknown-linux-musl/codex-path:/usr/local/bin:/usr/bin:/bin"


def config(build=False, key=None):
    spec = {
        "ociVersion": "1.0.2",
        "root": {"path": str(ROOT), "readonly": True},
        "process": {
            "terminal": False,
            "user": {"uid": 1000, "gid": 1000},
            "cwd": "/",
            "args": ["/usr/bin/python3", "-I", "/opt/studio/build.py"]
            if build
            else ["/usr/local/bin/node", "/opt/studio/entry.mjs"],
            "env": ["PATH=" + PATH, "LANG=C.UTF-8", "HOME=/tmp/user", "SHELL=/bin/sh"],
            "noNewPrivileges": True,
            "capabilities": {
                k: []
                for k in (
                    "bounding",
                    "effective",
                    "inheritable",
                    "permitted",
                    "ambient",
                )
            },
            "rlimits": [{"type": "RLIMIT_NOFILE", "soft": 2048, "hard": 2048}],
        },
        "hostname": "studio",
        "mounts": [
            {
                "destination": "/proc",
                "type": "proc",
                "source": "proc",
                "options": ["nosuid", "nodev", "noexec"],
            },
            {
                "destination": "/dev",
                "type": "tmpfs",
                "source": "tmpfs",
                "options": ["nosuid", "mode=755", "size=16m"],
            },
            {
                "destination": "/dev/pts",
                "type": "devpts",
                "source": "devpts",
                "options": [
                    "nosuid",
                    "noexec",
                    "newinstance",
                    "ptmxmode=0666",
                    "mode=0620",
                ],
            },
            *[
                {
                    "destination": "/" + dir_name,
                    "type": "tmpfs",
                    "source": "tmpfs",
                    "options": ["nosuid", "nodev", "mode=1777", "size=" + size],
                }
                for dir_name, size in (
                    ("tmp", "256m" if build else "128m"),
                    ("work", "450m" if build or key else "192m"),
                )
            ],
        ],
        "linux": {
            "namespaces": [
                {"type": n} for n in ["pid", "network", "ipc", "uts", "mount"]
            ]
        },
    }

    if key:
        if not re.fullmatch("[a-f0-9]{64}", key) or build:
            raise ValueError("invalid layer")
        folder = HOME / "env-cache" / key
        if folder.is_symlink() or not (folder / "layer.tgz").is_file():
            raise ValueError("missing layer")
        spec["mounts"].append(
            {
                "type": "bind",
                "destination": "/opt/environment",
                "source": str(folder),
                "options": ["rbind", "ro", "nosuid", "nodev", "noexec"],
            }
        )
    return spec


def main(action, name, key=None):
    if action not in ("build", "run", "harness", "stop") or not re.fullmatch(
        "agentstudio-[0-9a-f]{32}", name
    ):
        raise SystemExit("invalid sandbox")
    os.umask(0o077)
    STATE.mkdir(exist_ok=True)
    if action == "stop":
        return subprocess.call([*RUNSC, "delete", "--force", name])
    with tempfile.TemporaryDirectory(dir=HOME) as bundle:
        (Path(bundle) / "config.json").write_text(
            json.dumps(config(action == "build", key))
        )
        return subprocess.call(
            [
                "systemd-run",
                "--user",
                "--scope",
                "--quiet",
                "-p",
                "MemoryMax=1G",
                "-p",
                "MemorySwapMax=0",
                "-p",
                "CPUQuota=200%",
                "-p",
                "TasksMax=192",
                "-p",
                "RuntimeMaxSec=2760" if action == "harness" else "RuntimeMaxSec=660",
                *RUNSC,
                "run",
                "--bundle",
                bundle,
                name,
            ]
        )


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))

"""Portable bare repositories. No untrusted paths are checked out on the host."""

import base64
import os
import re
import subprocess
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

from .snapshots import RunError, b64, validate_files


def tree(files):
    validate_files(files)
    for path in files:
        parts = path.split("/")
        if any("/".join(parts[:i]) in files for i in range(1, len(parts))):
            raise RunError("文件与目录同名")
    return files


def revision(value):
    if not re.fullmatch("[a-f0-9]{40}", value):
        raise RunError("无效的 Git 版本")
    return value


@contextmanager
def repository(room, save=False):
    with TemporaryDirectory(prefix="studio-") as root:
        git = Store(Path(root))
        git.call("init", "--bare", "-q", "--initial-branch=studio")
        if room.bundle:
            (git.path / "input.bundle").write_bytes(room.bundle)
            git.call(
                "fetch", "-q", "--no-tags", "input.bundle", "+refs/heads/*:refs/heads/*"
            )
        yield git
        if save:
            git.call("bundle", "create", "next.bundle", "--branches")
            target = git.path / "next.bundle"
            if target.stat().st_size > 64 * 1024 * 1024:
                raise RunError("会话历史已超过 64 MiB，请新建会话")
            room.bundle = target.read_bytes()


class Store:
    def __init__(self, path):
        self.path = path

    def call(self, *args, data=b"", conflict=False):
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR"}
        }
        env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0",
            HOME=str(self.path),
        )
        try:
            p = subprocess.run(
                [
                    "git",
                    "-c",
                    "core.hooksPath=" + os.devnull,
                    "-c",
                    "pack.threads=1",
                    *args,
                ],
                check=False,
                input=data,
                capture_output=True,
                timeout=25,
                cwd=self.path,
                env=env,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RunError("本地 Git 不可用或超时") from exc
        if conflict and 0 <= p.returncode <= 127:
            return p.returncode, p.stdout
        if p.returncode:
            raise RunError("Git 操作失败，请检查文件名和分支状态")
        return p.stdout

    def commit(self, branch, files, title, *parents):
        tree(files)
        if not re.fullmatch(r"task/[0-9]+/[a-zA-Z0-9_-]+", branch):
            raise RunError("无效的分支名")
        ref = "refs/heads/" + branch
        body = title.replace("\0", "").replace("\n", " ")[:120].encode()
        buf = bytearray(
            f"commit {ref}\ncommitter AgentStudio <studio@localhost> {int(time())} +0000\ndata {len(body)}\n".encode()
            + body
            + b"\n"
        )
        for i, parent in enumerate(parents):
            buf.extend(
                (("merge " if i else "from ") + revision(parent) + "\n").encode()
            )
        buf.extend(b"deleteall\n")
        for name, content in sorted(files.items()):
            raw = base64.b64decode(content)
            escaped = name.replace('"', r"\"")
            buf.extend(
                f'M 100644 inline "{escaped}"\ndata {len(raw)}\n'.encode() + raw + b"\n"
            )
        self.call("fast-import", "--quiet", data=bytes(buf) + b"\ndone\n")
        return revision(self.call("rev-parse", ref).decode().strip())

    def files(self, sha):
        rows = self.call("ls-tree", "-rz", revision(sha)).split(b"\0")[:-1]
        entries = [row.split(b"\t", 1) for row in rows]
        stream = self.call(
            "cat-file",
            "--batch",
            data=b"".join(meta.split()[-1] + b"\n" for meta, _ in entries),
        )
        result = {}
        pos = 0
        for _, path in entries:
            start = stream.index(b"\n", pos) + 1
            end = start + int(stream[pos:start].split()[-1])
            result[path.decode()] = b64(stream[start:end])
            pos = end + 1
        return tree(result)

    def history(self, head):
        return [
            dict(zip(("sha", "time", "title"), row.split("\t", 2), strict=True))
            for row in self.call(
                "log",
                "--first-parent",
                "-80",
                "--format=%H%x09%at%x09%s",
                revision(head),
            )
            .decode()
            .splitlines()
        ]

    def diff(self, base, head):
        patch = self.call(
            "-c",
            "core.quotePath=false",
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            revision(base),
            revision(head),
            "--",
        )
        if len(patch) > 2 * 1024 * 1024:
            raise RunError("差异超过 2 MiB")
        return patch.decode(errors="replace")

    def merge(self, base, target, other, resolutions):
        root = self.files(base)
        files = target.copy() if isinstance(target, dict) else self.files(target)
        theirs = self.files(other)
        conflicts = {}
        for path in sorted(root.keys() | theirs.keys()):
            orig, ours, new = root.get(path), files.get(path), theirs.get(path)
            if new == orig or new == ours:
                continue
            if ours != orig:
                markers = None
                if None not in (orig, ours, new):
                    raw = [base64.b64decode(v) for v in (ours, orig, new)]
                    if all(b"\0" not in v for v in raw):
                        for n, v in enumerate(raw):
                            (self.path / str(n)).write_bytes(v)
                        status, merged = self.call(
                            "merge-file",
                            "-p",
                            "-L",
                            "集成分支",
                            "-L",
                            "共同基线",
                            "-L",
                            "子任务",
                            "0",
                            "1",
                            "2",
                            conflict=True,
                        )
                        if status == 0:
                            files[path] = b64(merged)
                            continue
                        markers = merged.decode(errors="replace")
                if path not in resolutions:
                    conflicts[path] = {
                        "ours": ours,
                        "theirs": new,
                        "base": orig,
                        "markers": markers,
                    }
                    continue
                new = resolutions[path]
            if new is None:
                files.pop(path, None)
            else:
                files[path] = new
        return tree(files), conflicts

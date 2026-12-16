#!/usr/bin/env python3
"""Native local Claude peer delivery, with process and transcript checks."""

import json
import os
import re
import socket
import stat
import struct
import sys
import time
from pathlib import Path

HOME = Path.home()
UID = os.getuid()
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{UID}")
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def info(pid):
    path = Path("/proc") / str(int(pid))
    if path.stat().st_uid != UID:
        raise ValueError("not our process")
    statline = (path / "stat").read_text()
    fields = statline.rsplit(") ", 1)[1].split()
    return {
        "start": int(fields[19]),
        "tty": int(fields[4]),
        "pgrp": int(fields[2]),
        "foreground": int(fields[5]),
        "name": (path / "comm").read_text().strip(),
    }


def owned(path, kind):
    s = path.lstat()
    return s.st_uid == UID and kind(s.st_mode) and not s.st_mode & 0o077


def claude_inbox(pid, start):
    """Resolve the default-profile local inbox for this exact Claude process."""
    try:
        base = HOME / ".claude"
        sessions = base / "sessions"
        registry = sessions / (str(pid) + ".json")
        base_st = base.lstat()
        if (
            not stat.S_ISDIR(base_st.st_mode)
            or base_st.st_uid != UID
            or base_st.st_mode & 0o022
            or not owned(sessions, stat.S_ISDIR)
        ):
            return None
        with os.fdopen(os.open(registry, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            s = os.fstat(f.fileno())
            if (
                not stat.S_ISREG(s.st_mode)
                or s.st_uid != UID
                or s.st_mode & 0o022
                or not 0 < s.st_size <= 8192
            ):
                return None
            x = json.loads(f.read(8193))
        sid, version = x["sessionId"], x.get("version")
        if (
            x["pid"] != pid
            or str(x["procStart"]) != str(start)
            or not UUID.fullmatch(sid)
            or not isinstance(version, str)
            or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2}", version)
            or tuple(map(int, version.split("."))) < (2, 1, 333)
        ):
            return None
        p = Path(x["messagingSocketPath"])
        if (
            p.parent not in (RUNTIME / "cc-socks", Path("/tmp") / f"cc-socks-{UID}")
            or p.name != f"{pid}.sock"
            or not owned(p.parent, stat.S_ISDIR)
            or not owned(p, stat.S_ISSOCK)
        ):
            return None
        return sid, p, p.lstat().st_ino
    except (OSError, ValueError, TypeError, KeyError):
        return None


def claude_logfile(sid):
    projects = HOME / ".claude" / "projects"
    try:
        if projects.is_symlink() or projects.stat().st_uid != UID:
            return None
        targets = []
        for i, sub in enumerate(projects.iterdir()):
            if i >= 1024:
                return None
            if sub.is_symlink() or not sub.is_dir() or sub.stat().st_uid != UID:
                continue
            p = sub / (sid + ".jsonl")
            try:
                s = p.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(s.st_mode) or s.st_uid != UID or s.st_mode & 0o022:
                return None
            targets.append((p, s.st_ino, s.st_size))
            if len(targets) > 1:
                return None
        return targets[0] if targets else None
    except OSError:
        return None


def claude_received(target, offset, sid, reply, sender_pid, sender_start):
    if target is None:
        return False
    p, ino, _ = target
    try:
        with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            s = os.fstat(f.fileno())
            if (
                not stat.S_ISREG(s.st_mode)
                or s.st_uid != UID
                or s.st_mode & 0o022
                or s.st_ino != ino
                or not offset <= s.st_size <= offset + 524288
            ):
                return False
            f.seek(offset)
            for line in f.read(524289).splitlines():
                try:
                    x = json.loads(line)
                    # A busy session logs the message as queued first, not as a user turn.
                    if (
                        x.get("type") == "queue-operation"
                        and x.get("operation") == "enqueue"
                        and x.get("sessionId") == sid
                        and x.get("content") == reply
                    ):
                        return True
                    if x.get("type") != "user" or x.get("sessionId") != sid:
                        continue
                    origin = x.get("origin") or {}
                    msg = x.get("message") or {}
                    if (
                        origin.get("kind") == "peer"
                        and origin.get("verifiedPeerPid") == sender_pid
                        and str(origin.get("verifiedPeerProcStart")) == str(sender_start)
                        and msg.get("role") == "user"
                        and isinstance(msg.get("content"), str)
                        and f"\n{reply}\n" in f"\n{msg['content']}\n"
                    ):
                        return True
                except (ValueError, AttributeError, TypeError):
                    continue
    except OSError:
        pass
    return False


def claude_send(d, inbox, reply, *, target_check):
    """Do not retry uncertain writes. Claude's own peer controls stay in force."""
    sid, path, inode = inbox
    old = claude_logfile(sid)
    sender_pid = os.getpid()
    sender_start = info(sender_pid)["start"]
    posted = False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            s.connect(str(path))
            peer, uid, _ = struct.unpack(
                "3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            )
            if (
                peer != d["pid"]
                or uid != UID
                or inode != path.lstat().st_ino
                or claude_inbox(d["pid"], d["start"]) != inbox
                or not target_check(d)
            ):
                return "not sent"
            payload = {"type": "user", "message": {"role": "user", "content": reply}}
            posted = True
            s.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode())
    except (OSError, ValueError):
        return "unconfirmed" if posted else "not sent"
    until = time.monotonic() + 1.8
    while time.monotonic() < until:
        if claude_received(
            old or claude_logfile(sid), old[2] if old else 0, sid, reply, sender_pid, sender_start
        ):
            return "delivered"
        time.sleep(0.09)
    return "unconfirmed"


def peer_process_is_claude(d):
    try:
        current = info(d["pid"])
        exe = Path(os.readlink(f"/proc/{d['pid']}/exe"))
        return (
            current["start"] == d["start"]
            and current["name"] in ("claude", ".claude-real")
            and exe.parent == HOME / ".local/share/claude/versions"
            and re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2}", exe.name) is not None
        )
    except (OSError, ValueError, TypeError, IndexError, KeyError):
        return False


def exact_peer_target(sid):
    sessions = HOME / ".claude" / "sessions"
    matches = []
    try:
        for i, p in enumerate(sessions.iterdir()):
            if i >= 256:
                return None
            if not p.name.endswith(".json") or not p.stem.isascii() or not p.stem.isdecimal():
                continue
            pid = int(p.stem)
            try:
                d = {"pid": pid, "start": info(pid)["start"]}
            except (OSError, ValueError, TypeError, IndexError):
                continue
            inbox = claude_inbox(pid, d["start"])
            if inbox is not None and inbox[0] == sid and peer_process_is_claude(d):
                matches.append((d, inbox))
    except OSError:
        return None
    return matches[0] if len(matches) == 1 else None


def claude_peer_cli(args):
    usage = (
        "Usage: claude_peer.py claude-peer --session <Claude session UUID>\n"
        "Pass one explicitly authorized message on stdin, not an approval.\n"
        "Delivers as an agent peer; never retry 'unconfirmed' automatically."
    )
    if args in (["--help"], ["-h"]):
        print(usage)
        return 0
    if len(args) == 3 and args[0] == "--bound":
        if not all(re.fullmatch(r"[1-9][0-9]{0,18}", x) for x in args[1:]):
            return 2
        pid, start = map(int, args[1:])
        inbox = claude_inbox(pid, start)
        if not inbox:
            return 3
        bound = {"pid": pid, "start": start}
        args = ["--session", inbox[0]]
    else:
        bound = None
    if len(args) != 2 or args[0] != "--session" or not UUID.fullmatch(args[1]):
        print(usage, file=sys.stderr)
        return 2
    try:
        data = sys.stdin.buffer.read(14002)
        reply = data.removesuffix(b"\n").decode("utf-8")
    except (OSError, UnicodeError):
        return 2
    # 3,000 characters of message plus the bridge's sender line.
    if (
        len(reply) > 3400
        or not reply.strip()
        or not all(c.isprintable() or c == "\n" for c in reply)
    ):
        print("Not sent: use plain text, up to 3,000 characters.", file=sys.stderr)
        return 2
    exact = exact_peer_target(args[1])
    if exact is None or (bound is not None and exact[0] != bound):
        print("Not sent: no unique live Claude inbox for that session.", file=sys.stderr)
        return 3
    d, inbox = exact
    result = claude_send(d, inbox, reply, target_check=peer_process_is_claude)
    print(result)
    return {"delivered": 0, "not sent": 3, "unconfirmed": 4}[result]


if __name__ == "__main__":
    if sys.argv[1:2] != ["claude-peer"]:
        sys.exit(2)
    sys.exit(claude_peer_cli(sys.argv[2:]))

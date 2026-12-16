"""Two independent databases, a real duplex stream and no network access."""

import json
import os
import select
import sqlite3
import subprocess as sp
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path

root = Path(__file__).resolve().parent
peer = str(root / "peer.py")


def read(p):
    assert select.select([p.stdout], [], [], 6)[0], "missing packet"
    return json.loads(p.stdout.readline())


def invoke(env, *args, ok=True, **kw):
    p = sp.run(
        [peer, *args], input=json.dumps(kw), text=True, env=env, capture_output=True, timeout=10
    )
    assert (p.returncode == 0) == ok, (p.stderr, p.stdout)
    return json.loads(p.stdout) if p.stdout else None


with tempfile.TemporaryDirectory() as d, ExitStack() as stack:
    folder = Path(d)
    other = folder / "other"
    other.mkdir(mode=0o700)
    (other / "server.node").touch()
    fake = folder / "ssh"
    fake.write_text('#!/bin/sh\nexport PARLEY_HOME="$REMOTE"\nexec "$PYTHON" "$BRIDGE" server\n')
    fake.chmod(0o700)
    local = dict(
        os.environ,
        PARLEY_HOME=d,
        PARLEY_TEST="1",
        PATH=d + ":" + os.environ["PATH"],
        REMOTE=str(other),
        PYTHON=sys.executable,
        BRIDGE=str(root / "bridge.py"),
    )
    remote = dict(local, PARLEY_HOME=str(other))

    def session(env, h):
        proc = stack.enter_context(
            sp.Popen([peer, "--attach", h], env=env, stdin=sp.PIPE, stdout=sp.PIPE, text=True)
        )
        stack.callback(proc.stdin.close)
        return proc, read(proc)["box"]

    a, src = session(local, "x-origin")
    b, dst = session(remote, "x-target")
    invoke(local, "name", name="review", box=src)
    assert invoke(local, "who")["names"]["review"] == src
    c, third = session(local, "x-third")
    invoke(local, "name", name="review", box=third, ok=False)
    request = dict(from_box=src, to_box="server." + dst, body="private test message")
    invoke(local, "chat", **request, ok=False)
    job = invoke(local, "chat", **request, offline_ttl=90, task_id="roundtrip")
    assert job["state"] == "waiting"
    assert invoke(local, "chat", **request, offline_ttl=90, task_id="roundtrip")["duplicate"]
    invoke(local, "chat", **request, offline_ttl=10, task_id="expire")
    with sqlite3.connect(folder / "mail.sqlite3") as db:
        db.execute("update outbox set expires=0 where task_id='expire'")
    assert invoke(local, "task_status", task_id="expire")["state"] == "expired"
    bridge = stack.enter_context(sp.Popen([sys.executable, str(root / "bridge.py")], env=local))
    stack.callback(bridge.terminate)
    packet = read(b)
    assert packet["from"] == "laptop." + src and packet["id"] == "roundtrip"
    b.stdin.write('{"id":"roundtrip","accepted":true}\n')
    b.stdin.flush()
    event = invoke(local, "events", "--wait", "4", "--task", "roundtrip", "--state", "accepted")
    assert event["to"] == "server." + dst and "private" not in json.dumps(event)
    invoke(local, "events", "--wait", "0", "--after", str(event["seq"]), ok=False)
    invoke(local, "flush")
    assert not select.select([b.stdout], [], [], 0.2)[0]
    assert invoke(remote, "who", host="laptop")["sessions"].count("laptop." + src) == 1

    def deliver(env, receiver, **args):
        with sp.Popen([peer, "chat"], env=env, text=True, stdin=sp.PIPE, stdout=sp.PIPE) as p:
            p.stdin.write(json.dumps(args))
            p.stdin.close()
            got = read(receiver)
            receiver.stdin.write(json.dumps(dict(id=got["id"], accepted=True)) + "\n")
            receiver.stdin.flush()
            assert read(p)["state"] == "accepted"
            return got

    assert (
        deliver(remote, a, from_box=dst, reply="roundtrip", body="pong")["from"] == "server." + dst
    )
    assert deliver(local, a, from_box=third, to_box="review", body="hello")["body"] == "hello"
    db.close()
    print("Reconnect, expiry, event filters, named sessions and return routing passed")

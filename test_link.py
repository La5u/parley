"""Two synthetic sessions. No API keys, model calls or network access."""

import json
import os
import secrets
import select
import subprocess as sp
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

sandbox = tempfile.TemporaryDirectory()
os.environ.update(PARLEY_TEST="1", PARLEY_HOME=sandbox.name)

base = Path(__file__).resolve().parent
peer = str(base / "peer.py")
prefix = [peer]


def run(cmd, action, **kw):
    p = sp.run(cmd + [action], input=json.dumps(kw), text=True, capture_output=True, timeout=40)
    assert not p.returncode, (p.stderr, p.stdout)
    return json.loads(p.stdout)


def packet(p):
    assert select.select([p.stdout], [], [], 8)[0], "no wake"
    return json.loads(p.stdout.readline())


with ExitStack() as stack:

    def session(cmd, harness):
        p = stack.enter_context(
            sp.Popen(cmd + ["--attach", harness], stdin=sp.PIPE, stdout=sp.PIPE, text=True)
        )
        stack.callback(p.stdin.close)
        return p, packet(p)["box"]

    a, source = session([peer], "x-test")
    b, target = session(prefix, "pi")
    pre, back = ("", "")
    assert pre + target in run([peer], "who")["sessions"]
    assert back + source in run(prefix, "who")["sessions"]

    def send(cmd, receiver, sender, origin, **kw):
        key = secrets.token_hex(8)
        req = dict(from_box=sender, body="Parley test\n✓", task_id=key, **kw)
        start = time.monotonic()
        with sp.Popen(
            cmd + ["chat"], stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE, text=True
        ) as p:
            p.stdin.write(json.dumps(req))
            p.stdin.close()
            assert packet(receiver) == dict(id=key, body=req["body"], **{"from": origin})
            receiver.stdin.write(json.dumps(dict(id=key, accepted=True)) + "\n")
            receiver.stdin.flush()
            assert p.wait(timeout=10) == 0, p.stderr.read()
            result = json.loads(p.stdout.read())
            assert result["state"] == "accepted", result
        print(
            origin,
            "→",
            target if receiver is b else source,
            "accepted in",
            round(time.monotonic() - start, 3),
            "s",
        )
        assert run(cmd, "chat", **req)["duplicate"]
        assert not select.select([receiver.stdout], [], [], 0.1)[0]
        return key

    key = send([peer], b, source, back + source, to_box=pre + target)
    reply = send(prefix, a, target, pre + target, reply=key)
    send([peer], b, source, back + source, reply=reply)
    print("Exact two-way wake, reply-to-reply and duplicate suppression passed")

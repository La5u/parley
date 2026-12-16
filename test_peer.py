"""Offline integration tests. Only isolated copies are used."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sandbox = tempfile.TemporaryDirectory()
os.environ.update(PARLEY_TEST="1", PARLEY_HOME=sandbox.name)

with tempfile.TemporaryDirectory(prefix="peer-test-") as tmp:
    root = Path(tmp)
    folder = root / "parley"
    folder.mkdir(mode=0o700)
    peer = folder / "peer.py"
    shutil.copyfile(Path(__file__).with_name("peer.py"), peer)

    def cli(name, ok=True, **args):
        p = subprocess.run(
            [sys.executable, "-B", str(peer), name],
            input=json.dumps(args),
            text=True,
            capture_output=True,
            timeout=10,
        )
        assert (p.returncode == 0) == ok, (name, p.stderr, p.stdout)
        if ok:
            return json.loads(p.stdout)
        assert "Traceback" not in p.stderr, p.stderr

    who = dict(harness="claude", project="example", label="review")
    box = cli("register_session", **who)["box"]
    send = dict(from_box="codex.example", to_box=box, body="Review", task_id="job1")
    with ThreadPoolExecutor(4) as pool:
        replies = list(pool.map(lambda _: cli("send", **send), range(8)))
    assert sum(not r.get("duplicate") for r in replies) == 1
    assert len({r["queued"] for r in replies}) == 1
    cli("send", False, **dict(send, body="different"))
    cli("send", False, **dict(send, to_box="other"))
    (msg,) = cli("inbox", box=box)["messages"]
    assert msg["task_id"] == "job1" and msg["untrusted_body"] == "Review"

    def change(state, ok=True, target=box):
        return cli("update_task", ok, task_id="job1", state=state, box=target)

    change("running", False)
    assert not cli("ack", box="other", id=msg["id"])["removed"]
    assert cli("ack", box=box, id=msg["id"])["removed"]
    change("running", False, "other")
    for step in ("running", "blocked", "running", "completed"):
        change(step)
    change("running", False)
    assert cli("send", **send)["state"] == "completed"
    assert not cli("inbox", box=box)["messages"]
    assert len(cli("task_status", task_id="job1")["history"]) == 6
    assert cli("list_tasks", box=box)["tasks"][0]["state"] == "completed"
    cli("register_session", **who)
    cli("send", False, **dict(send, to_box="claude.example", task_id="new"))
    cli("send_to_session", False, **who, from_box="codex.example", body="test")
    sender = cli("register_session", harness="codex", project="example", label="sender")["box"]
    cli(
        "send_to_session",
        harness="codex",
        project="example",
        label="sender",
        from_box=box,
        body="Reply here",
    )
    assert cli("inbox", box=sender)["messages"][0]["reply_to"] == box
    with sqlite3.connect(Path(os.environ["PARLEY_HOME"]) / "mail.sqlite3") as db:
        db.execute(
            "insert into m(to_box,from_box,body,sent) values('legacy','sender','test',unixepoch())"
        )
    (old,) = cli("inbox", box="legacy")["messages"]
    assert old["task_id"] is None and cli("ack", box="legacy", id=old["id"])["removed"]
    requests = [
        dict(jsonrpc="2.0", id=i, method=m, params=params)
        for i, (m, params) in enumerate(
            [
                ("tools/list", {}),
                ("tools/call", dict(name="task_status", arguments={"task_id": "job1"})),
            ]
        )
    ]
    lines = subprocess.check_output(
        [sys.executable, str(peer)],
        text=True,
        timeout=5,
        input="".join(json.dumps(r) + "\n" for r in requests),
    ).splitlines()
    tools, response = [json.loads(line)["result"] for line in lines]
    assert len(tools["tools"]) == 10
    assert json.loads(response["content"][0]["text"])["state"] == "completed"
    print("Offline mailbox, concurrency, lifecycle, legacy and MCP checks passed")

    # Exercise normal Claude routing with a synthetic exact process binding.
    import io
    import runpy
    from unittest.mock import patch

    with patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO())):
        module = runpy.run_path(str(peer))
    call = module["call"]
    wake = module["wake_codex_project"]
    with patch.dict(wake.__globals__, queue_codex=lambda home, tid, text: text):
        assert (
            wake(
                "example",
                "codex.example",
                "codex.example.a",
                "one\ntwo",
                "job",
                99,
                (folder, "tid", None),
            )
            == "From: codex.example [reply=job]\none\ntwo"
        )
    conn = module["db"]
    with conn:
        conn.execute("insert into binding values(?,?,?)", (box, 123, 456))
    direct = dict(send, task_id="live-claude")
    with (
        patch.dict(
            call.__globals__,
            prune_presence=lambda now: None,
            lookup_process=lambda *a: dict(box=box, harness="claude"),
        ),
        patch.object(
            subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "delivered")
        ) as native,
    ):
        assert call("send", direct)["state"] == "delivered"
        assert call("send", direct)["duplicate"]
        assert module["mcp_result"]("send", direct) == {
            "from": "codex.example",
            "state": "delivered",
            "duplicate": True,
        }
        assert native.call_count == 1
        assert native.call_args.args[0][1:] == ["claude-peer", "--bound", "123", "456"]
        head, _, text = native.call_args.kwargs["input"].partition("\n")
        assert text == direct["body"]
        assert head == "From: codex.example [reply=live-claude]"
        assert call("send", dict(direct, task_id="lines", body="one\ntwo"))["state"] == "delivered"
        assert not call("inbox", dict(box=box))["messages"]
    # One harness, two names.
    twin = call("register_session", dict(harness="antigravity", project="alias", label="x"))["box"]
    assert twin.startswith("gemini.alias.")
    assert (
        call("find_sessions", dict(harness="antigravity", project="alias"))["sessions"][0]["box"]
        == twin
    )
    # A live bound session outlives its 12 hours. Unbound labels do not.
    import time

    api = call.__globals__
    with conn:
        conn.execute(
            "insert into presence values('codex.live.a','codex','live','a',1),('codex.gone.a','codex','gone','a',1)"
        )
        conn.execute("insert into binding values('codex.live.a',777,888)")
    with patch.dict(api, proc_identity=lambda pid: (1, 888, "codex") if pid == 777 else None):
        with conn:
            module["prune_presence"](int(time.time()))
        assert conn.execute(
            "select expires>unixepoch()+40000 from presence where address='codex.live.a'"
        ).fetchone() == (1,)
        assert not conn.execute("select 1 from presence where address='codex.gone.a'").fetchone()
        # Shared server bindings point at the Python MCP process.
        api["proc_identity"] = lambda pid: (1, 888, None) if pid == 777 else None
        # Two loaded threads share a project: only the one holding this mailbox is woken.
        calls = []

        def rpc(sock, fn):
            import asyncio

            async def fake(i, method, params):
                calls.append((method, params["threadId"]))
                if method == "mcpServer/tool/call":
                    mine = {"t1": "codex.live.b", "t2": "codex.live.a"}[params["threadId"]]
                    return {
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(dict(box=mine))}]
                        }
                    }
                return {"result": {}}

            return asyncio.run(fn(fake))

        with patch.dict(
            api,
            _codex_ws_rpc=rpc,
            loaded_codex=lambda p: [("s", "t1", "idle"), ("s", "t2", "idle")],
        ):
            out = call(
                "send", dict(from_box="claude.x.a", to_box="codex.live.a", body="hi", task_id="cx1")
            )
            proof = module["mcp_result"](
                "send",
                dict(from_box="claude.x.a", to_box="codex.live.a", body="hello", task_id="cxproof"),
            )
            assert proof == {"from": "claude.x.a", "state": "queued", "woken": True}
        assert out["codex_wake"]["woken"] and calls[-1] == ("turn/start", "t2"), calls
        assert call("task_status", dict(task_id="cx1"))["codex_wake"]["thread_id"] == "t2"
        with patch.dict(api, _codex_ws_rpc=rpc, loaded_codex=lambda p: [("s", "t1", "idle")]):
            out = call(
                "send", dict(from_box="claude.x.a", to_box="codex.live.a", body="hi", task_id="cx2")
            )
        assert not out["codex_wake"]["woken"] and out["state"] == "queued"
    # Stray arguments must never start the stdio server.
    for extra in (["listen", "now"], ["listen", "."]):
        p = subprocess.run(
            [sys.executable, "-B", str(peer), *extra],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
        )
        assert p.returncode, extra
    conn.close()
    print("Bound Claude direct dispatch and deduplication passed")

"""Bound MCP session, short receipts, exact replies and cross-host refusal cases."""

import io
import os
import runpy
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sandbox = tempfile.TemporaryDirectory()
os.environ.update(PARLEY_TEST="1", PARLEY_HOME=sandbox.name)


with tempfile.TemporaryDirectory() as d:
    p = Path(d) / "peer.py"
    shutil.copyfile(Path(__file__).with_name("peer.py"), p)
    with patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO())):
        api = runpy.run_path(str(p))
    fn = api["mcp_result"]
    g = fn.__globals__
    db = api["db"]
    me = "claude.test.a"
    other = "claude.test.b"
    assert [t["name"] for t in api["SMALL"]] == ["who", "send", "read", "status"]
    with patch.dict(
        g,
        auto_box=me,
        live=lambda a: a in (me, other),
        claude_bound=lambda s, t, b, k: g["queue"](s, t, b, int(g["time"].time()), key=k),
        prune_presence=lambda now: None,
    ):
        with db:
            for i, x in enumerate((me, other)):
                db.execute("insert into binding values(?,?,?)", (x, i, 1))
                db.execute(
                    "insert into presence values(?,?,?,?,unixepoch()+5000)",
                    (x, "claude", "test", "test"),
                )
        out = fn("send", dict(to_box=other, body="hi"))
        assert out["woken"] is False and len(out["id"]) == 16
        assert fn("status", dict(task_id=out["id"])) == out
        assert fn("read", {}) == []
        for bad in [
            dict(reply=out["id"], body="x"),
            dict(to_box=me, body="x"),
            dict(from_box=other, to_box=other, body="x"),
        ]:
            try:
                fn("send", bad)
            except ValueError:
                pass
            else:
                raise AssertionError(bad)
        g["auto_box"] = other
        assert fn("read", {})[0]["body"] == "hi"
        fn("send", dict(reply=out["id"], body="pong"))
        assert not fn("read", {})
        g["auto_box"] = me
        (mail,) = fn("read", {})
        assert mail["from"] == other and mail["body"] == "pong"
        assert fn("read", dict(ack=mail["ack"]))["removed"]
        for target in [
            "unknown",
            "claude.test",
            "laptop." + me,
            "server." + other,
            "claude.test.gone",
        ]:
            try:
                g["incoming"]("server", dict(from_box=me, to_box=target, body="x", task_id="bad"))
            except ValueError:
                pass
            else:
                raise AssertionError(target)
        print("Compact MCP, auto-ack, peer identity and single-hop checks passed")
    db.close()

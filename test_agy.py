import io
import os
import runpy
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

sandbox = tempfile.TemporaryDirectory()
os.environ.update(PARLEY_TEST="1", PARLEY_HOME=sandbox.name)

with tempfile.TemporaryDirectory() as work:
    root = Path(work) / "bridge"
    root.mkdir(mode=0o700)
    p = root / "peer.py"
    shutil.copyfile(Path(__file__).with_name("peer.py"), p)
    with (
        patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO())),
        patch.object(sys, "argv", [str(p)]),
    ):
        api = runpy.run_path(str(p))
    call = api["call"]
    addr = call("register_session", dict(harness="gemini", project="example", label="receiver"))[
        "box"
    ]
    args = dict(from_box="codex.test", to_box=addr, body="private payload", task_id="one")
    try:
        call("send", args)
    except ValueError as exc:
        assert "offline" in str(exc)
    else:
        raise AssertionError
    assert not call("inbox", dict(box=addr))["messages"]

    def legacy(key):
        return api["queue"](args["from_box"], addr, args["body"], int(api["time"].time()), key=key)

    task = legacy("one")
    assert task["agy_wake"]["receiver"] == "not_listening"
    target = (root, "test-cid")
    send = api["dispatch_agy"]
    result = Mock(returncode=0, stdout=b'{"response":{"sendMessage":{"recipientId":"test-cid"}}}')
    with (
        patch.dict(send.__globals__, agy_target=lambda addr: target),
        patch("subprocess.run", return_value=result) as invoke,
    ):
        send(addr, target, "one")
        assert api["snapshot"]("one")["agy_wake"]["native"] == "accepted"
        assert api["snapshot"]("one")["state"] == "queued"
        assert call("send", args)["duplicate"]
        send(addr, target, "one")
        assert invoke.call_count == 1
        argv = invoke.call_args.args[0]
        assert "--as-user" not in argv and argv[-1].endswith(args["body"])
        assert (
            argv[-1] == "From: codex.test [reply=one]\nprivate payload" and argv[-2] == "test-cid"
        )
        call("ack", dict(box=addr, id=task["queued"]))
        assert api["snapshot"]("one")["state"] == "acknowledged"
        legacy("two")
        invoke.side_effect = OSError()
        send(addr, target, "two")
        send(addr, target, "two")
        assert (
            invoke.call_count == 2 and api["snapshot"]("two")["agy_wake"]["native"] == "unconfirmed"
        )
        legacy("three")
        send(addr, (root, "wrong"), "three")
        assert invoke.call_count == 2
    # Live but not listening yet: hold the message for its receiver instead of refusing it.
    with patch.dict(call.__globals__, agy_waiting=lambda addr: True):
        held = call("send", dict(args, task_id="early"))
    assert held["state"] == "queued" and held["agy_wake"]["receiver"] == "not_listening"
    import os

    startup = api["agy_startup"]
    with (
        patch.dict(os.environ, ANTIGRAVITY_CONVERSATION_ID="test-cid"),
        patch.dict(
            call.__globals__,
            detect_caller=lambda: (123, 10, "antigravity", "/example"),
            lookup_process=lambda *a: {"box": addr},
            agy_target=lambda addr: target,
        ),
        patch.object(Path, "read_bytes", return_value=b"agy\x00"),
    ):
        with patch.dict(call.__globals__, receiver_ready=lambda addr: True):
            assert startup() == {}
        with patch.object(Path, "read_bytes", return_value=b"agy\x00-p\x00"):
            assert startup() == {}
        with patch.dict(os.environ, ANTIGRAVITY_CONVERSATION_ID="wrong"):
            assert startup() == {}
        (step,) = startup()["injectSteps"]
        assert (
            list(step) == ["systemMessage"]
            and "parley listen" in step["systemMessage"]["systemMessage"]
        )
        assert startup() == {}
    import socket
    import subprocess

    server = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    server.bind(api["agy_socket"](addr))
    server.listen(1)
    server.settimeout(4)
    testcode = """import peer
peer.receiver_ready=lambda addr:True
print(peer.agy_send("codex.test","gemini.example.a","hello","direct"))
"""
    with subprocess.Popen(
        [sys.executable, "-B", "-c", testcode],
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
    ) as client:
        conn, _ = server.accept()
        with (
            conn,
            patch.dict(send.__globals__, agy_target=lambda addr: target),
            patch("subprocess.run", return_value=result) as invoke,
        ):
            api["receive_call"](conn, addr, target)
            argv = invoke.call_args.args[0]
            assert argv[-1].endswith("hello") and "--as-user" not in argv
        assert client.wait(timeout=5) == 0
    server.close()
    assert api["snapshot"]("direct")["state"] == "accepted"
    assert call("send", dict(args, task_id="direct", body="hello"))["duplicate"]
    assert all(m["task_id"] != "direct" for m in call("inbox", dict(box=addr))["messages"])
    assert (
        call("update_task", dict(task_id="direct", box=addr, state="acknowledged"))["state"]
        == "acknowledged"
    )
    api["db"].close()
    print("Agy routing, acknowledgment, privacy, deduplication and failure checks passed")

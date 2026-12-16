#!/usr/bin/python3
"""One full-duplex, fixed-command SSH link. Each end exposes only Parley RPC."""

import concurrent.futures
import fcntl
import json
import os
import queue
import secrets
import socket
import subprocess
import sys
import threading
from pathlib import Path

os.umask(0o077)
root = Path(__file__).resolve().parent
state = (
    Path(os.environ.get("PARLEY_HOME", Path.home() / ".local/state/parley")).expanduser().absolute()
)
state.mkdir(parents=True, mode=0o700, exist_ok=True)
if state.is_symlink() or state.stat().st_uid != os.getuid() or state.stat().st_mode & 0o077:
    sys.exit("Unsafe state directory")
path = state / "link.sock"
server = sys.argv[1:] == ["server"]
lock = (state / "link.lock").open("a")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
listener = socket.socket(socket.AF_UNIX)
path.unlink(missing_ok=True)
if server != (state / "server.node").exists():
    sys.exit("Server mode requires server.node on the remote side only")
if server:
    reader, writer = sys.stdin.buffer, sys.stdout.buffer
else:
    ssh = subprocess.Popen(
        [
            "ssh",
            "-T",
            "-oBatchMode=yes",
            "-oControlMaster=no",
            "-oControlPath=none",
            "-oConnectTimeout=8",
            "-oServerAliveInterval=10",
            "-oServerAliveCountMax=2",
            "-oClearAllForwardings=yes",
            "-oForwardAgent=no",
            "--",
            os.environ.get("PARLEY_SSH", "server"),
            "exec python3 -B ~/.local/share/parley/bridge.py server",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    reader, writer = ssh.stdout, ssh.stdin

write_lock = threading.Lock()
pending = {}


def emit(kind, key, payload):
    data = json.dumps([kind, key, payload], ensure_ascii=False).encode() + b"\n"
    with write_lock:
        writer.write(data)
        writer.flush()


def forward(conn):
    with conn:
        conn.settimeout(35)
        key = secrets.token_hex(12)
        try:
            request = json.loads(conn.makefile("rb").readline(65537))
            pending[key] = response = queue.Queue()
            emit("request", key, request)
            conn.sendall(json.dumps(response.get(timeout=30)).encode() + b"\n")
        except (ValueError, OSError, queue.Empty):
            pass
        finally:
            pending.pop(key, None)


def accept():
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        while True:
            pool.submit(forward, listener.accept()[0])


def answer(key, request):
    try:
        # Never pass caller-supplied commands, filenames or arguments to the shell.
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(root / "peer.py"),
                "--incoming",
                "laptop" if server else "server",
            ],
            input=json.dumps(request, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=28,
            check=True,
        )
        reply = json.loads(result.stdout)
    except (ValueError, subprocess.SubprocessError, OSError):
        reply = {"error": "Unconfirmed. Check destination before retrying."}
    emit("response", key, reply)


# Do not expose a usable socket until both sides speak this protocol.
writer.write(b"parley-1\n")
writer.flush()
if reader.readline(32) != b"parley-1\n":
    sys.exit("Incompatible or unavailable SSH peer")
listener.bind(str(path))
listener.listen(16)
threading.Thread(target=accept, daemon=True).start()


def drain():
    subprocess.run(
        [sys.executable, "-B", str(root / "peer.py"), "flush"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
    )


threading.Thread(target=drain, daemon=True).start()
pool = concurrent.futures.ThreadPoolExecutor(8)
try:
    while line := reader.readline(65537):
        kind, key, data = json.loads(line)
        if kind == "request":
            pool.submit(answer, key, data)
        elif kind == "response":
            waiter = pending.get(key)
            if waiter is not None:
                waiter.put(data)
finally:
    path.unlink(missing_ok=True)
    os._exit(1)

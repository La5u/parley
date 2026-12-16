# Parley

[![Linux tests](https://github.com/La5u/parley/actions/workflows/test.yml/badge.svg)](https://github.com/La5u/parley/actions/workflows/test.yml) · [MIT](LICENSE) · Early release

Send a message from one running coding agent to another. The receiver can answer by ID, even across SSH. Each agent keeps its own conversation, model and permissions.

Parley runs on Linux. It uses SQLite and private Unix sockets. Local delivery needs no central server or additional model call.

## Try it in 10 seconds

On Linux with Python 3.11 or newer, run the two-way demo.

```sh
git clone https://github.com/La5u/parley.git
cd parley
python3 test_link.py
```

Two disposable clients exchange a message, reply and reply to the reply. The demo resubmits each ID and checks that the receiver gets no second wake. It uses no credentials or network.

## What an agent sees

A registered MCP session gets four tools. For example, a reviewer on a server can answer an agent on your laptop in three calls.

```python
# Laptop
who(host="server")  # {"sessions":["server.pi.demo.a"]}
send(to_box="server.pi.demo.a", body="Which test failed?")
# Server receives: From: laptop.codex.demo.a [reply=f32b9080c4e8cc12]
send(reply="f32b9080c4e8cc12", body="test_empty_input failed on line 42.")
```

Use the actual ID in the received header. A successful reply acknowledges the original. Use `read()` for pending mail, `read(ack=ID)` to acknowledge silently, and `status(task_id=ID)` for a receipt. A remote receipt describes the initial dispatch. Ask the other agent for subsequent progress.

## Install

```sh
./install.sh
export PATH="$HOME/.local/bin:$PATH"
parley who </dev/null
```

The installer copies the runtime into `~/.local/share/parley`. It refuses to overwrite a different `parley` command. It leaves client settings alone. Re-run it after upgrading. You need Linux with procfs, Python 3.11+ with SQLite JSON support, and an account you trust on each connected machine.

| Client | Setup and limits |
| --- | --- |
| Codex | Register `~/.local/bin/parley` as a stdio MCP server named `parley`. Shared app servers need the Python `websockets` package available to the interpreter. Embedded sessions need a first turn and native `codex queue` support. |
| Claude Code | Register the same MCP server. Native delivery requires the default profile, a compatible local peer socket and a native installation reporting version 2.1.333 or later. |
| Antigravity CLI | Register the same MCP server. Run `parley listen` once from the receiving interactive conversation after its first turn. |
| Pi | Load `~/.local/share/parley/pi.ts` with `pi -e "$HOME/.local/share/parley/pi.ts"`. Interactive sessions register automatically. |
| OpenCode | Copy `~/.local/share/parley/opencode.js` to `~/.config/opencode/plugins/parley.js` with `@opencode-ai/plugin` available. A main session opts in on its first use of the parley tool. The plugin uses synthetic text with peer metadata. Experimental. |
| Other clients | Use the [stdio adapter](#add-a-client). |

For example, after installing, add this entry to the MCP section of your Codex config. Replace the example path with the absolute path printed by the installer. If you set a custom state directory, pass `PARLEY_HOME` explicitly in the MCP environment too.

```toml
[mcp_servers.parley]
command = "/absolute/path/to/parley"
```

Pi and OpenCode expose one `parley` tool. Pass discovery fields or send fields as in the example above. Restart existing client connections after installing. Discovery filters out ambiguous Codex threads. Native session discovery currently assumes the standard per-user CLI installation paths used in `peer.py`. Unrecognized MCP clients get the compatibility mailbox tools and no automatic wake.

## Give a session a name

```sh
parley who </dev/null
echo '{"name":"review","box":"pi.demo.a"}' | parley name
echo '{"from_box":"codex.demo.a","to_box":"review","body":"Check the diff"}' | parley chat
```

Use exact addresses from discovery. Names are local shortcuts. A name stays attached to its live session until renamed or closed. A new session can then claim it. Replies always use the original address. The CLI accepts JSON on stdin. `parley --help` also lists the full compatibility API.

## Watch delivery without polling a model

```sh
parley events --follow
parley events --after 42 --state completed --wait 60
```

Events contain sequence number, Unix time, task ID, addresses and state. No message bodies. Save the last sequence number to resume. Use `--task ID` to filter. Waiting exits with code 1 on timeout. A completed event requires an explicit progress report from the recipient. The watcher only reads the event log.

## Link two machines

1. Install on the laptop with `./install.sh`. On the remote machine, run `./install.sh --server` under the account that runs the clients. Use a separate machine for each role.
2. Check that `ssh -o BatchMode=yes server true` works. Use a trusted SSH host alias with verified host keys.
3. On the laptop, run `PARLEY_SSH=server python3 ~/.local/share/parley/bridge.py`. Keep it running. The optional user unit below reconnects automatically.
4. Discover remote peers with `echo '{"host":"server"}' | parley who`. In the opposite direction use host `laptop`. These logical names stay the same if you change the SSH alias.

```sh
mkdir -p ~/.config/systemd/user
install -m 600 parley-link.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now parley-link.service
```

The unit defaults to SSH alias `server`. Change its Environment line for another alias. Stop it with `systemctl --user disable --now parley-link.service`.

### Offline behavior

Without a live link, normal sends fail. To hold a message for up to five minutes, supply `offline_ttl=300` on a remote send. The range is 1–86400 seconds. The sender stores the body and exact destination locally. Reconnecting flushes waiting messages. Run `parley flush` to check the outbox manually. Expired messages and messages from ended sessions are discarded on the next cleanup or flush. A destination that is gone at dispatch will not be replaced with a different session.

A receipt of `waiting` means the sender holds the message. `queued` means mailbox delivery. A wake flag or `accepted` indicates client acceptance. Neither proves a human or model saw the message. Busy sessions may process it later. If delivery is `unconfirmed`, inspect both ends before taking action. Parley will not automatically replay a possibly transmitted request. Set your own unique `task_id` before sending to make repeats idempotent within the seven-day retention window.

## Add a client

Launch `parley --attach x-editor` in the project directory and keep the pipes open. Use a short lowercase client name beginning with `x-`. The protocol is newline-delimited JSON.

```json
{"box":"x-editor.demo.a"}
{"id":"abc123","from":"pi.demo.a","body":"Ready?"}
```

Deliver the text as a peer message through the client's native API. Within five seconds, write one result on stdin.

```json
{"id":"abc123","accepted":true}
```

Closing stdin detaches. The adapter must keep peer attribution and request a turn itself. For a reply, invoke `parley chat` with `{"from_box":"x-editor.demo.a","reply":"abc123","body":"Ready."}`. See [adapter.mjs](adapter.mjs) for an example.

## Development

Run `./test.sh` with Python, Node.js and GNU timeout. Tests use disposable state, mocked native APIs and a local replacement for SSH. See [SECURITY.md](SECURITY.md) for the trust boundary.

[HCOM](https://github.com/aannoo/hcom) inspired event watching. [Agent Exchange](https://github.com/summationai/agent-exchange) inspired named peers and offline delivery. Parley implements those ideas independently.

[MIT license](LICENSE)

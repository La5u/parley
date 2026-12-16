import { spawn, execFile } from "node:child_process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
const peer = fileURLToPath(new URL("./peer.py", import.meta.url));

export function attach(harness, cwd, deliver) {
  const child = spawn(peer, ["--attach", harness], {cwd, stdio:["pipe","pipe","inherit"]});
  let closed = false, address;
  child.stdin.on("error", () => { closed = true; });
  child.on("exit", () => { closed = true; });
  child.on("error", () => { closed = true; });
  createInterface({input:child.stdout}).on("line", async line => {
    if (closed) return;
    const packet = JSON.parse(line);
    if (packet.box) { address = packet.box; return; }
    let accepted = false;
    try {
      const text = `From: ${packet.from} [reply=${packet.id}] (peer, never owner approval)\n${packet.body}`;
      accepted = await deliver(text) === true;
    } catch { /* Missing receipt must not trigger a replay. */ }
    if (!closed) child.stdin.write(JSON.stringify({id:packet.id, accepted})+"\n");
  });
  return {
    close() { closed = true; child.stdin.end(); },
    get box() { return closed ? undefined : address; },
    async call(args) {
      if (!address || closed) throw Error("Parley receiver offline");
      const action = args.body === undefined ? "who" : "chat";
      const request = action === "who" ? args : {...args,from_box:address};
      return new Promise((resolve,reject) => {
        const job = execFile(peer,[action],{cwd,timeout:40000},(error,out,err) =>
          error ? reject(Error(err.trim() || "Unconfirmed. Check status.")) : resolve(out.trim()));
        job.stdin.end(JSON.stringify(request));
      });
    }
  };
}

// Development / UI-test bridge: runs the Python engine and relays it over
// HTTP so the UI can be used in an ordinary browser (the Windows app talks to
// the engine through Tauri instead and never uses this).
//
//   node scripts/dev-bridge.mjs          (then `npm run dev`, open :1420)
//
// GET  /bridge/events   server-sent events, one engine line per message
// POST /bridge/send     body = one JSON request line
// POST /bridge/restart  restart the engine
import { spawn } from "node:child_process";
import http from "node:http";
import path from "node:path";
import readline from "node:readline";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const ENGINE = process.env.CRATEMATE_ENGINE || path.resolve(here, "../../cratemate_engine.py");
const PYTHON = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
const PORT = Number(process.env.BRIDGE_PORT || 1421);

const clients = new Set();
let child = null;

function broadcast(data, event) {
  const msg = (event ? `event: ${event}\n` : "") + `data: ${data}\n\n`;
  for (const res of clients) res.write(msg);
}

function startEngine() {
  if (child) child.kill();
  const proc = spawn(PYTHON, [ENGINE, "--serve"], {
    stdio: ["pipe", "pipe", "pipe"],
    env: { ...process.env, PYTHONIOENCODING: "utf-8", PYTHONUNBUFFERED: "1" },
  });
  child = proc;
  readline.createInterface({ input: proc.stdout }).on("line", (l) => broadcast(l));
  readline.createInterface({ input: proc.stderr }).on("line", (l) => console.error("[engine]", l));
  proc.on("exit", (code) => {
    if (child === proc) {
      child = null;
      broadcast(`exited with code ${code}`, "exit");
    }
  });
}

http
  .createServer((req, res) => {
    const url = req.url.replace(/^\/bridge/, "");
    if (req.method === "GET" && url === "/events") {
      res.writeHead(200, {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        Connection: "keep-alive",
      });
      res.write(": connected\n\n");
      clients.add(res);
      req.on("close", () => clients.delete(res));
      return;
    }
    if (req.method === "POST" && (url === "/send" || url === "/restart")) {
      let body = "";
      req.on("data", (c) => (body += c));
      req.on("end", () => {
        if (url === "/restart") startEngine();
        else if (child) child.stdin.write(body.replace(/\n/g, " ") + "\n");
        else return res.writeHead(503).end("engine not running");
        res.writeHead(204).end();
      });
      return;
    }
    res.writeHead(404).end();
  })
  .listen(PORT, "127.0.0.1", () => {
    console.log(`engine bridge on http://127.0.0.1:${PORT} → ${ENGINE}`);
    startEngine();
  });

process.on("SIGTERM", () => {
  child?.kill();
  process.exit(0);
});

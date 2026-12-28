// Connection to the CrateMate engine (cratemate_engine.py --serve).
//
// In the Windows app the Rust shell spawns the engine and relays its JSON
// lines through Tauri events. In a plain browser (development, UI tests) the
// same lines travel through scripts/dev-bridge.mjs over HTTP.

export const isTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

type Listener = (msg: EngineMessage) => void;

export interface EngineMessage {
  id?: number;
  result?: unknown;
  error?: string;
  event?: string;
  [key: string]: unknown;
}

interface Transport {
  send(line: string): Promise<void>;
  start(onLine: (line: string) => void, onExit: (why: string) => void): Promise<void>;
  restart(): Promise<void>;
}

class TauriTransport implements Transport {
  async send(line: string) {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("engine_send", { line });
  }
  async start(onLine: (line: string) => void, onExit: (why: string) => void) {
    const { listen } = await import("@tauri-apps/api/event");
    const { invoke } = await import("@tauri-apps/api/core");
    await listen<string>("engine", (e) => onLine(e.payload));
    await listen<string>("engine-exit", (e) => onExit(String(e.payload ?? "")));
    await listen<string>("engine-stderr", (e) => console.warn("[engine]", e.payload));
    // Events emitted before our listeners existed (e.g. "ready") are lost, so
    // ask the shell to (re)start the engine now that we are listening.
    await invoke("engine_start");
  }
  async restart() {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("engine_start");
  }
}

class BridgeTransport implements Transport {
  async send(line: string) {
    const r = await fetch("/bridge/send", { method: "POST", body: line });
    if (!r.ok) throw new Error(`bridge: ${r.status}`);
  }
  async start(onLine: (line: string) => void, onExit: (why: string) => void) {
    const es = new EventSource("/bridge/events");
    es.onmessage = (e) => onLine(e.data);
    es.addEventListener("exit", (e) => onExit((e as MessageEvent).data));
    // Replies sent before the stream is open would be lost.
    await new Promise<void>((resolve) => {
      if (es.readyState === EventSource.OPEN) resolve();
      else es.addEventListener("open", () => resolve(), { once: true });
    });
  }
  async restart() {
    await fetch("/bridge/restart", { method: "POST" });
  }
}

export class Engine {
  private transport: Transport = isTauri ? new TauriTransport() : new BridgeTransport();
  private nextId = 1;
  private pending = new Map<number, { resolve: (v: any) => void; reject: (e: Error) => void }>();
  private listeners = new Set<Listener>();
  private started = false;

  async start() {
    if (this.started) return;
    this.started = true;
    await this.transport.start(
      (line) => this.onLine(line),
      (why) => {
        for (const p of this.pending.values()) p.reject(new Error("The engine stopped."));
        this.pending.clear();
        this.emit({ event: "engine_exit", text: why });
      },
    );
  }

  restart() {
    return this.transport.restart();
  }

  on(fn: Listener) {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  call<T = any>(method: string, params: Record<string, unknown> = {}): Promise<T> {
    const id = this.nextId++;
    return new Promise<T>((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.transport.send(JSON.stringify({ id, method, params })).catch((e) => {
        this.pending.delete(id);
        reject(e instanceof Error ? e : new Error(String(e)));
      });
    });
  }

  private onLine(line: string) {
    let msg: EngineMessage;
    try {
      msg = JSON.parse(line);
    } catch {
      return;
    }
    if (typeof msg.id === "number" && !msg.event) {
      const p = this.pending.get(msg.id);
      if (p) {
        this.pending.delete(msg.id);
        if (msg.error !== undefined) p.reject(new Error(msg.error));
        else p.resolve(msg.result);
      }
      return;
    }
    this.emit(msg);
  }

  private emit(msg: EngineMessage) {
    for (const fn of this.listeners) fn(msg);
  }
}

export const engine = new Engine();

/** Native folder picker in the app; null in a browser (type the path instead). */
export async function pickFolder(title: string, defaultPath?: string): Promise<string | null> {
  if (!isTauri) return null;
  const { open } = await import("@tauri-apps/plugin-dialog");
  const res = await open({ directory: true, multiple: false, title, defaultPath });
  return typeof res === "string" ? res : null;
}

// The same list as MUSIC_EXTENSIONS in cratemate/media.py.
const MUSIC = "mp3 m4a flac wav aiff aif aac wma ogg oga opus wv ape mp2 mpc dsf mka weba ac3 tta mp4 m4v mov 3gp 3g2 wmv asf mkv webm avi divx mpg mpeg m2v vob ts m2ts mts flv ogv".split(" ");
/** Kinds that can't hold tags: CrateMate keeps them (KEPT_ASIDE there). */
export const KEPT_ASIDE = /\.(mpe?g|m2v|vob|m?ts|m2ts|flv|ogv|aac|ac3|tta)$/i;

export async function pickFile(title: string, name: string, extensions: string[]): Promise<string | null> {
  if (!isTauri) return null;
  const { open } = await import("@tauri-apps/plugin-dialog");
  const res = await open({ directory: false, multiple: false, title, filters: [{ name, extensions }] });
  return typeof res === "string" ? res : null;
}

export async function pickFiles(title: string): Promise<string[] | null> {
  if (!isTauri) return null;
  const { open } = await import("@tauri-apps/plugin-dialog");
  const res = await open({
    directory: false,
    multiple: true,
    title,
    filters: [{ name: "Music and music videos", extensions: MUSIC }, { name: "All files", extensions: ["*"] }],
  });
  if (!res) return null;
  return Array.isArray(res) ? res : [res];
}

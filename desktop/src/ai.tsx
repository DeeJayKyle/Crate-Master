import { useEffect, useRef, useState } from "react";
import { ArrowRight, AudioLines, Bot, Disc3, Library, ListFilter, Loader2, Play, Send, Smile, Sparkles } from "lucide-react";
import { NeedScan } from "./library";
import { Nav, PageHead } from "./pages";
import { browse, runTask, toast, useStore } from "./store";
import { ask, Field, Filters, Track, TrackTable, useEngine } from "./tracks";
import { Bars, Callout, Empty, Option } from "./ui";

function NeedKey({ nav }: { nav: Nav }) {
  const set = useStore((s) => s.app?.keys.GEMINI_API_KEY.set);
  if (set !== false) return null;
  return (
    <Callout
      action={
        <button className="btn sm" onClick={() => nav("settings/tags")}>
          Open settings
        </button>
      }
    >
      This needs a Gemini API key.
    </Callout>
  );
}

export function SimilarPage() {
  const from = useStore((s) => s.browse);
  const task = useStore((s) => s.task);
  const facets = useEngine<any>("library_facets", {});
  const crates = useEngine<{ crates: { name: string; file: string }[] }>("serato_crates", {});
  const [path, setPath] = useState(from?.similar ?? "");
  const [crate, setCrate] = useState(from?.similarCrate ?? "");
  const [q, setQ] = useState("");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const hits = useEngine<{ tracks: Track[] }>("library", q.trim() ? { filters: { q }, limit: 8 } : null);
  const res = useEngine<{ tracks: (Track & { score: number; why: string[] })[]; listened: number }>("similar", path || crate ? { path, crate } : null);
  useEffect(() => setSel(new Set()), [path, crate]);
  const what = path ? path.split(/[\\/]/).pop() : crates.data?.crates.find((c) => c.file === crate)?.name;
  const score = Object.fromEntries((res.data?.tracks ?? []).map((t) => [t.path, t]));
  return (
    <div className="page wide">
      <PageHead icon={<AudioLines size={22} />} title="Sound-alikes" sub="Pick a track to find others that sound like it, or a crate to see what else fits in. CrateMate listens on this PC; nothing is sent anywhere." />
      <NeedScan facets={facets.data} />
      {facets.data?.scanned && (
        <div className="card">
          <div className="row wrap" style={{ alignItems: "flex-end" }}>
            <div className="picker">
              <Field label="A track">
                <input className="input" placeholder="Type a name…" value={q} onChange={(e) => setQ(e.target.value)} data-testid="similar-search" />
              </Field>
              {q.trim() && hits.data && (
                <div className="picker-list">
                  {hits.data.tracks.map((t) => (
                    <button
                      key={t.path}
                      onClick={() => {
                        setPath(t.path);
                        setCrate("");
                        setQ("");
                      }}
                    >
                      <strong>{t.title}</strong> <span className="muted">{t.artist}</span>
                    </button>
                  ))}
                  {!hits.data.tracks.length && <div className="small muted">Nothing found</div>}
                </div>
              )}
            </div>
            {(crates.data?.crates.length ?? 0) > 0 && (
              <Field label="or a Serato crate" width={260}>
                <select
                  className="input"
                  value={crate}
                  onChange={(e) => {
                    setCrate(e.target.value);
                    setPath("");
                  }}
                >
                  <option value="">Choose…</option>
                  {crates.data!.crates.map((c) => (
                    <option key={c.file} value={c.file}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </Field>
            )}
            <span className="spacer" />
            <button className="btn" disabled={!!task} onClick={() => runTask("sound")} title="About a second per track, only once" data-testid="listen">
              {task?.name === "sound" ? <Loader2 size={15} className="spin" /> : <AudioLines size={15} />} Listen to my library
            </button>
          </div>
          {what && (
            <div style={{ marginTop: 18 }}>
              <div className="row" style={{ marginBottom: 10 }}>
                <div className="card-title" style={{ margin: 0 }}>
                  {crate ? "Fits in with" : "Sounds like"} {what}
                </div>
                <span className="spacer" />
                {sel.size > 0 && crate && (
                  <button className="btn primary sm" disabled={!!task} onClick={() => runTask("crate", { action: "add", crate, paths: [...sel] })}>
                    Add {sel.size} to this crate
                  </button>
                )}
              </div>
              {res.error ? (
                <Callout tone="info">{res.error}</Callout>
              ) : (
                res.data && (
                  <TrackTable
                    tracks={res.data.tracks}
                    hide={["year"]}
                    selected={crate ? sel : undefined}
                    onSelect={crate ? setSel : undefined}
                    extra={{
                      head: "Match",
                      cell: (t) => (
                        <span title={score[t.path]?.why.join(", ")}>
                          <strong>{score[t.path]?.score}%</strong>
                          <div className="small muted">{score[t.path]?.why.join(", ")}</div>
                        </span>
                      ),
                    }}
                  />
                )
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function MoodPage({ nav }: { nav: Nav }) {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const run = useStore((s) => s.runs["moods"]);
  const facets = useEngine<any>("library_facets", {});
  const [again, setAgain] = useState(false);
  const moods = (facets.data?.mood ?? []) as [string, number][];
  const known = moods.reduce((a, m) => a + m[1], 0);
  const total = facets.data?.total ?? 0;
  const rows = run?.reports.filter((r) => r.kind === "mood").map((r) => r.data) ?? [];
  const left = again ? total : total - known;
  const blocked = !!task || !app?.keys.GEMINI_API_KEY.set || !app?.ffmpeg || left < 1;
  return (
    <div className="page">
      <PageHead icon={<Smile size={22} />} title="Mood" sub="Gemini listens to 25 seconds from the main part of each track and names its mood. Use it to filter, for smart crates and for crate templates." />
      <NeedKey nav={nav} />
      <NeedScan facets={facets.data} />
      {facets.data?.scanned && (
        <div className="cols">
          <div className="card">
            <p style={{ marginTop: 0 }}>
              {known} of {total} tracks have a mood.
            </p>
            <Option title="Listen again to tracks that have one" help="Replaces their mood." on={again} onChange={setAgain} />
            <div className="row wrap" style={{ marginTop: 14 }}>
              <button className="btn lg" disabled={blocked} onClick={() => runTask("moods", { again, limit: 10 })}>
                Try 10 tracks
              </button>
              <button className="btn primary lg" disabled={blocked} onClick={() => runTask("moods", { again })} data-testid="mood-run">
                <Play size={16} /> Find moods ({left})
              </button>
            </div>
            <div className="field-help">The clip goes to Google without the track's name or tags, and counts towards your Gemini quota: one request per track. Your files aren't changed; moods are kept in CrateMate.</div>
            {run?.status === "error" && <Callout tone="error">{run.error}</Callout>}
            {rows.length > 0 && (
              <div className="table-wrap" style={{ marginTop: 14 }}>
                <table>
                  <tbody>
                    {rows
                      .slice()
                      .reverse()
                      .slice(0, 300)
                      .map((r, i) => (
                        <tr key={i}>
                          <td>{r.file}</td>
                          <td>{r.mood ? <span className="badge accent">{r.mood}</span> : <span className="small muted">{r.error}</span>}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
          <div className="card">
            <div className="card-title">Moods in your library</div>
            {moods.length ? <Bars data={moods} /> : <Empty icon={<Smile size={28} />} title="None yet" />}
          </div>
        </div>
      )}
    </div>
  );
}

type Action =
  | { type: "show"; label: string; filters: Filters; count: number }
  | { type: "crate"; label: string; name: string; paths: string[]; tracks: string[] }
  | { type: "smart"; label: string; crate: { name: string }; count: number }
  | { type: "open"; label: string; page: string };
interface Msg {
  role: "user" | "assistant";
  text: string;
  actions?: Action[];
}
const IDEAS = ["What should I tidy up first?", "Build a 10-track warm-up around 120 BPM that mixes in key", "Make a smart crate of my best high-energy tracks", "Which genres do I have most of?"];

let saved: Msg[] = []; // kept while the app is open

export function AssistantPage({ nav }: { nav: Nav }) {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const facets = useEngine<any>("library_facets", {});
  const [msgs, setMsgs] = useState<Msg[]>(saved);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    saved = msgs;
    end.current?.scrollIntoView({ block: "end" });
  }, [msgs, busy]);
  const send = async (t: string) => {
    if (!t.trim() || busy) return;
    const next: Msg[] = [...msgs, { role: "user", text: t.trim() }];
    setMsgs(next);
    setText("");
    setBusy(true);
    const r = await ask<{ reply: string; actions: Action[] }>("chat", { messages: next.map(({ role, text }) => ({ role, text })) });
    setBusy(false);
    if (r) setMsgs([...next, { role: "assistant", text: r.reply, actions: r.actions }]);
    else {
      setMsgs(msgs);
      setText(t);
    }
  };
  const act = async (a: Action) => {
    if (a.type === "open") nav(a.page);
    else if (a.type === "show") {
      browse({ filters: a.filters });
      nav("library");
    } else if (a.type === "crate") runTask("crate", { action: "create", name: a.name, paths: a.paths });
    else if (await ask("save_smart_crate", { crate: a.crate })) toast({ tone: "success", title: `Saved “${a.crate.name}”`, body: "Update it in Serato from Smart crates." });
  };
  const ICON = { show: Library, crate: Disc3, smart: ListFilter, open: ArrowRight };
  const ready = app?.keys.GEMINI_API_KEY.set && facets.data?.scanned;
  return (
    <div className="page">
      <PageHead icon={<Bot size={22} />} title="Assistant" sub="Ask about your music or say what you need. It searches your library and suggests; nothing changes until you press a button." />
      <NeedKey nav={nav} />
      <NeedScan facets={facets.data} />
      {ready && (
        <div className="card chat">
          <div className="chat-log" data-testid="chat-log">
            {!msgs.length && (
              <div className="chat-ideas">
                {IDEAS.map((i) => (
                  <button key={i} className="btn" onClick={() => send(i)}>
                    <Sparkles size={14} /> {i}
                  </button>
                ))}
              </div>
            )}
            {msgs.map((m, i) => (
              <div key={i} className={`msg ${m.role}`}>
                <div className="selectable">{m.text}</div>
                {m.actions?.map((a, k) => {
                  const I = ICON[a.type];
                  return (
                    <div key={k} className="msg-action">
                      {a.type === "crate" && (
                        <ol className="small muted">
                          {a.tracks.map((t) => (
                            <li key={t}>{t}</li>
                          ))}
                        </ol>
                      )}
                      <button className="btn sm" disabled={a.type === "crate" && !!task} onClick={() => act(a)}>
                        <I size={13} /> {a.label}
                        {"count" in a && <span className="muted"> · {a.count} tracks</span>}
                      </button>
                    </div>
                  );
                })}
              </div>
            ))}
            {busy && (
              <div className="msg assistant">
                <Loader2 size={15} className="spin" />
              </div>
            )}
            <div ref={end} />
          </div>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              send(text);
            }}
          >
            <input className="input" placeholder="Ask about your library…" aria-label="Message" value={text} onChange={(e) => setText(e.target.value)} data-testid="chat-input" />
            <button className="btn primary" disabled={busy || !text.trim()} data-testid="chat-send">
              <Send size={15} /> Send
            </button>
          </form>
          <div className="field-help">Your question, library totals, crate names and the names and tags of tracks it looks up are sent to Google Gemini. No audio or file locations.</div>
        </div>
      )}
    </div>
  );
}

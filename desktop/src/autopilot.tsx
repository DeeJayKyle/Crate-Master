// Autopilot: drop music, get it named, tagged, checked, cued and in crates.
// The window shows the five stages as they happen and can take it all back.
import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Check, Eye, FileMusic, FolderOpen, Loader2, Minus, Pause, Play, RefreshCw, RotateCcw, Square, Undo2, WandSparkles, X } from "lucide-react";
import { isTauri, pickFiles, pickFolder } from "./engine";
import { Nav, PageHead } from "./pages";
import { browse, cancelTask, formatSeconds, pauseTask, Report, Run, runTask, setAutopilot, showAutopilot, startAutopilot, useStore } from "./store";
import { useEngine } from "./tracks";
import { Callout, Option } from "./ui";

interface Stage {
  n: number;
  title: string;
  status: "waiting" | "running" | "done" | "skipped";
  tracks?: number;
  detail?: string;
  seconds?: number;
  rate?: number | null;
  at?: number;
}
interface Failed {
  path: string;
  file: string;
  missing: string[];
  /** It has them, but Google couldn't be asked about them yet. */
  guess: boolean;
  reason: string;
  tries: number;
}

export const STAGES: [string, string][] = [
  ["Clean names", "Tidy “Artist - Title (Mix)” names; new music is copied into your library"],
  ["Check sound quality", "Finds fake bitrates and measures loudness"],
  ["Remove duplicates", "By name and by sound; the best real quality stays"],
  ["Tags and cue points", "Looks up genre, mood and year while this PC listens to the song; each file is written once"],
  ["Fill Serato crates", "By energy, intro, vocals and genre, in mixing order"],
];

const n = (x: number, one: string) => `${x.toLocaleString()} ${x === 1 ? one : one + "s"}`;
const pace = (r: number) => (r >= 10 ? Math.round(r) : r >= 1 ? r.toFixed(1) : r.toFixed(2)) + " tracks/s";

function lastRun(runs: Record<string, Run>): Run | undefined {
  return [runs["autopilot"], runs["autopilot:preview"], runs["watch_import"]].filter((r) => r?.reports.length).sort((a, b) => b.startedAt - a.startedAt)[0];
}
const find = (reports: Report[], kind: string) => reports.findLast((r) => r.kind === kind)?.data;

function stagesOf(run: Run): Stage[] {
  const out: Stage[] = STAGES.map(([title], i) => ({ n: i + 1, title, status: "waiting" }));
  for (const r of run.reports) if (r.kind === "autopilot_stage") out[r.data.n - 1] = { ...r.data, at: r.at };
  return out;
}

/** Ticks once a second while something runs. */
function useNow(on: boolean) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!on) return;
    const t = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(t);
  }, [on]);
  return on ? Math.max(now, Date.now()) : now;
}

export function PauseButton({ paused, big }: { paused: boolean; big?: boolean }) {
  return (
    <button className={`btn ${big ? "" : "sm"}`} onClick={() => pauseTask(!paused)} title={paused ? "Go on where it stopped" : "Finish the song in hand, then wait"} data-testid="pause">
      {paused ? <Play size={12} /> : <Pause size={12} />} {paused ? "Resume" : "Pause"}
    </button>
  );
}

export function AutopilotWindow({ nav }: { nav: Nav }) {
  const open = useStore((s) => s.autopilot);
  const run = useStore((s) => lastRun(s.runs));
  if (!open || !run) return null;
  return <Live key={run.tid} run={run} nav={nav} />;
}

function Live({ run, nav }: { run: Run; nav: Nav }) {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const progress = useStore((s) => s.progress);
  const paused = !!task?.paused;
  const waiting = useStore((s) => s.app?.waiting_tasks)?.filter((t) => t.queued).flatMap((t) => (t.options.targets as string[]) ?? [t.title]);
  const undo = useStore((s) => s.runs["undo"]);
  const running = run.status === "running";
  const now = useNow(running);
  const box = useRef<HTMLDivElement>(null);
  const start = find(run.reports, "autopilot_start");
  const summary = find(run.reports, "autopilot_summary");
  const retry = find(run.reports, "autopilot_retry");
  const stages = stagesOf(run);
  const current = stages.find((s) => s.status === "running");
  const preview = !!run.options.dry_run;
  const targets = (run.options.targets as string[]) ?? [];
  const label = start?.label ?? targets[0]?.split(/[\\/]/).pop() ?? "";

  // How fast the running stage goes. A stage can count from zero more than once.
  const from = useRef({ key: "", at: 0, base: 0, seen: 0 });
  const key = `${current?.n}:${progress?.total}`;
  if (progress && (from.current.key !== key || progress.current < from.current.seen)) from.current = { key, at: Date.now(), base: progress.current, seen: 0 };
  if (progress) from.current.seen = progress.current;
  const elapsed = (now - from.current.at) / 1000;
  const live = progress && elapsed > 1 && progress.current > from.current.base ? (progress.current - from.current.base) / elapsed : 0;

  const latest = app?.history[0];
  const mine = !!latest && latest.operation === `Autopilot: ${label}`;
  const undoing = task?.name === "undo";
  const undone = !!undo && undo.tid > run.tid && undo.status === "done";
  const partly = undone && !!undo.options.keep_stages;
  const steps = mine ? (latest.stages ?? []) : [];
  const close = () => showAutopilot(false);

  useEffect(() => {
    box.current?.focus();
    const on = (e: KeyboardEvent) => e.key === "Escape" && !document.querySelector("[data-testid=confirm]") && close();
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);

  const head = undone && !partly
    ? "Undone. Everything is as it was."
    : running
      ? paused
        ? "Paused"
        : preview
        ? "Looking at what would change"
        : "Autopilot is working"
      : run.status === "done"
        ? preview
          ? "Preview ready. Nothing was changed."
          : "Done. Ready to play."
        : run.status === "cancelled"
          ? "Stopped"
          : "Autopilot couldn't run";
  const doneStages = stages.filter((s) => s.status === "done" || s.status === "skipped").length;
  const whole = running ? ((doneStages + (progress ? Math.min(1, progress.current / Math.max(1, progress.total)) : 0)) / stages.length) * 100 : 100;

  return (
    <div className="overlay" role="dialog" aria-modal aria-labelledby="ap-title" data-testid="autopilot">
      <div className="modal ap" tabIndex={-1} ref={box}>
        <div className="ap-head">
          <div className={`ap-mark ${running ? "on" : ""}`}>{undone && !partly ? <Undo2 size={22} /> : !running && run.status === "done" ? <Check size={22} /> : <WandSparkles size={22} />}</div>
          <div style={{ minWidth: 0, flex: 1 }}>
            <div className="ap-title" id="ap-title" data-testid="autopilot-title">
              {head}
            </div>
            <div className="small muted ellipsis">
              {label}
              {start && ` · ${n(start.tracks, "track")}`}
              {start?.copy > 0 && ` · ${start.copy} new`}
              {start?.stay > 0 && ` · ${start.stay} already in place`}
            </div>
          </div>
          {preview && <span className="badge accent">Preview</span>}
          <div className="ap-clock" title="Time so far">
            {formatSeconds(running ? (now - run.startedAt) / 1000 : (run.seconds ?? summary?.seconds ?? 0))}
          </div>
          <button className="btn ghost sm icon" onClick={close} aria-label={running ? "Hide; it keeps working" : "Close"} title={running ? "Hide. It keeps working." : "Close"} data-testid="autopilot-close">
            {running ? <Minus size={16} /> : <X size={16} />}
          </button>
        </div>
        <div className="progress ap-whole">
          <div className="progress-fill" style={{ width: `${whole}%` }} />
        </div>

        <div className="modal-body ap-body">
          {run.status === "error" && <Callout tone="error">{run.error}</Callout>}
          {start?.missing?.length > 0 && <Callout>{n(start.missing.length, "file")} on that list couldn't be found on this computer.</Callout>}
          <ol className="ap-stages">
            {stages.map((s) => (
              <li key={s.n} className={`ap-stage ${s.status}`} data-testid={`stage-${s.n}`} data-status={s.status} aria-current={s.status === "running" ? "step" : undefined}>
                <span className="ap-dot">
                  {s.status === "running" ? running && !paused ? <Loader2 size={15} className="spin" /> : paused && running ? <Pause size={12} /> : <Square size={11} /> : s.status === "done" ? <Check size={15} /> : s.status === "skipped" ? <AlertTriangle size={13} /> : s.n}
                </span>
                <div className="ap-what">
                  <div className="ap-name">{s.title}</div>
                  <div className="small muted">
                    {s.status === "done" || s.status === "skipped" ? s.detail : s.status === "running" && running ? <span className="ellipsis ap-msg">{progress?.message || STAGES[s.n - 1][1]}</span> : STAGES[s.n - 1][1]}
                  </div>
                  {s.status === "running" && running && progress && (
                    <div className="progress" style={{ marginTop: 7 }}>
                      <div className="progress-fill" style={{ width: `${Math.min(100, (progress.current / Math.max(1, progress.total)) * 100)}%` }} />
                    </div>
                  )}
                </div>
                <div className="ap-pace small">
                  {s.status === "running" && running ? (
                    <>
                      <b>{live ? pace(live) : "…"}</b>
                      <span className="muted">
                        {progress ? `${progress.current}/${progress.total}` : ""} {progress?.eta}
                      </span>
                    </>
                  ) : s.seconds !== undefined ? (
                    <>
                      <span>{formatSeconds(s.seconds)}</span>
                      {s.rate && s.status === "done" ? <span className="muted">{pace(s.rate)}</span> : null}
                    </>
                  ) : null}
                  {s.n === 2 && retry && (
                    <span className="badge accent" data-testid="retry-count" title={`${retry.healed} completed, ${retry.left} still missing something`}>
                      <RefreshCw size={11} /> {n(retry.tries, "extra search").replace(/searchs$/, "searches")}
                    </span>
                  )}
                </div>
              </li>
            ))}
          </ol>
          {summary && !(undone && !partly) && (
            <div className="ap-sums" data-testid="autopilot-summary">
              <Sum v={summary.tracks} t="tracks" />
              <Sum v={summary.healed} t="found by searching" />
              <Sum v={summary.removed} t="duplicates" />
              <Sum v={summary.failed} t="still missing tags" tone={summary.failed ? "amber" : ""} />
              <Sum v={summary.changes} t={preview ? "changes made" : "changes, all undoable"} />
            </div>
          )}
          {!!waiting?.length && <div className="small muted">Next: {waiting.map((w) => w.split(/[\\/]/).pop()).join(", ")}</div>}
        </div>

        <div className="modal-foot ap-foot">
          {running ? (
            <>
              <span className="small muted" style={{ marginRight: "auto" }}>
                {preview ? "Your files stay as they are." : "Everything can be undone in one click."}
              </span>
              <button className="btn" onClick={close}>
                Hide
              </button>
              {task && <PauseButton big paused={paused} />}
              <button className="btn danger" onClick={cancelTask} data-testid="autopilot-cancel">
                <Square size={12} /> Cancel
              </button>
            </>
          ) : (
            <>
              {mine && !preview && (
                <span className="row" style={{ marginRight: "auto", gap: 8 }}>
                  <button className="btn" disabled={!!task} onClick={() => runTask("undo", { yes: true })} data-testid="autopilot-undo">
                    {undoing ? <Loader2 size={15} className="spin" /> : <RotateCcw size={15} />} Undo this run
                  </button>
                  {steps.length > 1 && (
                    <select className="input" value="" disabled={!!task} aria-label="Undo only the later stages" onChange={(e) => runTask("undo", { yes: true, keep_stages: Number(e.target.value) })} data-testid="autopilot-back">
                      <option value="">Or go back to…</option>
                      {steps.slice(0, -1).map((c, i) => (
                        <option key={i} value={i + 1}>
                          after “{c.stage}”
                        </option>
                      ))}
                    </select>
                  )}
                </span>
              )}
              {summary?.files?.length > 0 && !preview && !undone && (
                <button
                  className="btn"
                  onClick={() => {
                    browse({ filters: { paths: summary.files } });
                    close();
                    nav("library");
                  }}
                  data-testid="autopilot-show"
                >
                  <FileMusic size={15} /> Show the tracks
                </button>
              )}
              {preview && run.status === "done" && (
                <button className="btn primary" disabled={!!task} onClick={() => startAutopilot(targets, false)} data-testid="autopilot-apply">
                  <Play size={15} /> Do it
                </button>
              )}
              <button className={`btn ${preview && run.status === "done" ? "" : "primary"}`} onClick={close}>
                Close
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function Sum({ v, t, tone }: { v: number; t: string; tone?: string }) {
  return (
    <div className={tone}>
      <b>{(v ?? 0).toLocaleString()}</b>
      <span>{t}</span>
    </div>
  );
}

/** The big target. In the app, anything dropped anywhere on the window works too. */
export function DropHere() {
  const task = useStore((s) => s.task);
  const run = useStore((s) => lastRun(s.runs));
  const preview = useStore((s) => !!s.app?.autopilot?.preview);
  const [path, setPath] = useState("");
  const working = task?.name === "autopilot" || task?.name === "watch_import";
  return (
    <div className="ap-drop" data-testid="drop-here">
      <div className="ap-mark">
        <WandSparkles size={24} />
      </div>
      <div className="ap-title">Drop music anywhere</div>
      <p>
        A folder, songs, a playlist or a Serato crate. CrateMate {preview ? "shows what it would do" : "names, tags, checks, cues and sorts it by itself"}, and one click takes it all back.
      </p>
      <div className="row" style={{ justifyContent: "center" }}>
        {isTauri ? (
          <>
            <button className="btn primary lg" data-pick onClick={async () => startAutopilot([await pickFolder("Music for Autopilot")].filter((x): x is string => !!x))}>
              <FolderOpen size={16} /> Choose a folder
            </button>
            <button className="btn lg" onClick={async () => startAutopilot((await pickFiles("Music for Autopilot")) ?? [])}>
              Choose files
            </button>
          </>
        ) : (
          <form
            className="path-field"
            style={{ width: 460 }}
            onSubmit={(e) => {
              e.preventDefault();
              if (path.trim()) startAutopilot([path.trim()]);
            }}
          >
            <input className="input mono" aria-label="Folder, file, playlist or crate" data-pick placeholder="Folder, file, playlist or crate" value={path} onChange={(e) => setPath(e.target.value)} data-testid="autopilot-path" />
            <button className="btn primary" disabled={!path.trim()} data-testid="autopilot-start">
              <Play size={15} /> Start
            </button>
          </form>
        )}
        {run && (
          <button className="btn ghost" onClick={() => showAutopilot(true)} data-testid="autopilot-reopen">
            {working ? <Loader2 size={15} className="spin" /> : <Eye size={15} />} {working ? "Show progress" : "Last run"}
          </button>
        )}
      </div>
    </div>
  );
}

export function AutopilotPage({ nav }: { nav: Nav }) {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const failed = useEngine<Failed[]>("failed_tags", {}, [task?.tid]);
  const a = app?.autopilot;
  const last = app?.history[0];
  const mine = last?.operation.startsWith("Autopilot: ");
  return (
    <div className="page">
      <PageHead icon={<WandSparkles size={22} />} title="Autopilot" sub="Drop music and it comes out ready to play: five stages, no questions, one undo." />
      <div className="cols">
        <div className="card">
          <div className="card-title">What it does</div>
          <ol className="steps">
            {STAGES.map(([title, help]) => (
              <li key={title}>
                <span>
                  <strong>{title}.</strong> <span className="muted">{help}.</span>
                </span>
              </li>
            ))}
          </ol>
        </div>
        <div className="card">
          <div className="card-title">Options</div>
          <Option title="Preview only" help="Shows what would change and leaves your files alone. You can then press “Do it”." on={!!a?.preview} onChange={(preview) => setAutopilot({ preview })} />
          <Option title="Also make a rekordbox file" help="An XML to import in rekordbox, with cues and beatgrids." on={!!a?.rekordbox} onChange={(rekordbox) => setAutopilot({ rekordbox })} />
          <Option title="Also make a Traktor file" help="An NML collection with the same cues and crates." on={!!a?.traktor} onChange={(traktor) => setAutopilot({ traktor })} />
          <div className="row" style={{ marginTop: 16 }}>
            <button className="btn" disabled={!mine || !!task} onClick={() => runTask("undo", { yes: true })} data-testid="undo-last-autopilot">
              <RotateCcw size={15} /> Undo last Autopilot run
            </button>
          </div>
          <div className="field-help">{mine ? `${last!.operation.slice(11)} · ${n(last!.count, "change")} · ${last!.timestamp}` : last ? "Something else was done since. Undo that first, in History." : "Nothing to undo yet."}</div>
        </div>
      </div>
      {!!failed.data?.length && (
        <div className="card" data-testid="failed-tags">
          <div className="row" style={{ marginBottom: 10 }}>
            <div>
              <div className="card-title" style={{ margin: 0 }}>
                Tags to look up again
              </div>
              <div className="small muted">No source knew these, or Google's limit was reached. They are tried again by themselves when nothing else runs.</div>
            </div>
            <span className="spacer" />
            <button className="btn primary" disabled={!!task} onClick={() => runTask("retry_failed")} data-testid="retry-failed">
              {task?.name === "retry_failed" ? <Loader2 size={15} className="spin" /> : <RefreshCw size={15} />} Try all again
            </button>
          </div>
          <div className="table-wrap" style={{ maxHeight: 360 }}>
            <table>
              <thead>
                <tr>
                  <th>File</th>
                  <th>Missing</th>
                  <th>Searches</th>
                </tr>
              </thead>
              <tbody>
                {failed.data.slice(0, 300).map((f) => (
                  <tr key={f.path} title={f.reason}>
                    <td>
                      <button
                        className="link"
                        onClick={() => {
                          browse({ filters: { paths: [f.path] } });
                          nav("library");
                        }}
                      >
                        {f.file}
                      </button>
                    </td>
                    <td className="muted">{f.missing.join(", ")}
                      {f.guess && " (not sure yet)"}
                    </td>
                    <td className="muted">{f.tries}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

export function DropOverlay() {
  const dragging = useStore((s) => s.dragging);
  const field = useStore((s) => s.dragField);
  const preview = useStore((s) => !!s.app?.autopilot?.preview);
  const task = useStore((s) => s.task);
  if (!dragging) return null;
  return (
    <div className={`drop-overlay ${field ? "field" : ""}`} data-testid="drop-overlay">
      <div className="drop-card">
        {field ? <FolderOpen size={34} /> : <WandSparkles size={34} />}
        <div style={{ fontWeight: 700, fontSize: 17 }}>{field ? `Drop to use with ${field}` : preview ? "Drop for an Autopilot preview" : "Drop to start Autopilot"}</div>
        <div className="small muted">{field ? "Only fills in this field" : task ? `Starts after “${task.title}”` : "Folders, songs, playlists and Serato crates"}</div>
      </div>
    </div>
  );
}


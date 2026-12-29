import { ReactNode, useEffect, useState } from "react";
import { ArrowRight, Disc3, ListChecks } from "lucide-react";
import { formatBytes, Report, Run, runTask, useStore, many } from "./store";
import { Callout, Empty, Stat } from "./ui";


const LIMIT = 500; // rows rendered per table; the log has everything

function of(run: Run, kind: string) {
  return run.reports.filter((r) => r.kind === kind).map((r) => r.data);
}
function last(run: Run, kind: string) {
  const all = of(run, kind);
  return all[all.length - 1];
}

function Table({ head, children, count }: { head: ReactNode[]; children: ReactNode; count?: number }) {
  return (
    <>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              {head.map((h, i) => (
                <th key={i}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>{children}</tbody>
        </table>
      </div>
      {count !== undefined && count > LIMIT && (
        <div className="small muted" style={{ marginTop: 8 }}>
          Showing the first {LIMIT} of {count}. The full list is in the activity log.
        </div>
      )}
    </>
  );
}

const STATUS: Record<string, [string, string]> = {
  imported: ["Imported", "green"],
  preview: ["Would import", "accent"],
  exists: ["Already in library", ""],
  unparsed: ["Couldn't read name", "amber"],
  error: ["Error", "red"],
  not_found: ["Not found", "amber"],
  converted: ["Converted", "green"],
  failed: ["Failed", "red"],
};

function StatusBadge({ s }: { s: string }) {
  const [label, tone] = STATUS[s] ?? [s, ""];
  return <span className={`badge ${tone}`}>{label}</span>;
}

/** Who answered, in words a DJ knows. */
const who = (source: string) => (source === "Gemini" ? "Google" : source);

function topSource(rows: any[]) {
  const counts: Record<string, number> = {};
  for (const r of rows) for (const c of r.changes) if (c.source) counts[c.source] = (counts[c.source] ?? 0) + 1;
  const top = Object.entries(counts).sort((a, b) => b[1] - a[1])[0];
  return top ? who(top[0]) : "–";
}

const changeKey = (path: string, field: string) => `${path}|${field}`;

function TagResults({ run }: { run: Run }) {
  const rows = of(run, "tag_change");
  const task = useStore((s) => s.task);
  const applied = useStore((s) => s.runs["edit_tags"]);
  const [off, setOff] = useState<Set<string>>(new Set());
  useEffect(() => setOff(new Set()), [run.tid]);
  if (!rows.length) return null;
  const review = !!run.options.dry_run && run.status !== "running" && !!rows[0].path;
  const done = review && applied && applied.startedAt > run.startedAt && applied.options.operation === run.title && applied.status === "done";
  const toggle = (keys: string[]) => {
    const next = new Set(off);
    const on = keys.some((k) => !next.has(k));
    keys.forEach((k) => (on ? next.add(k) : next.delete(k)));
    setOff(next);
  };
  const total = rows.reduce((a, r) => a + r.changes.length, 0);
  const apply = () => {
    const changes: Record<string, Record<string, string>> = {};
    for (const r of rows)
      for (const c of r.changes)
        if (!off.has(changeKey(r.path, c.field))) (changes[r.path] ??= {})[c.field] = c.new;
    runTask("edit_tags", { changes, rename: true, operation: run.title });
  };
  return (
    <>
      <div className="grid grid-3" style={{ marginBottom: 16 }}>
        <Stat label={rows[0].dry_run ? "Songs to update" : "Songs updated"} value={rows.length} tone="green" />
        <Stat label="Fields changed" value={total} />
        <Stat label="Tagged by" value={topSource(rows)} foot="Source that answered first most often" />
      </div>
      {done ? (
        <Callout tone="info">The changes you ticked were written. Undo them from History.</Callout>
      ) : (
        review && (
          <div className="row" style={{ marginBottom: 12 }}>
            <span className="small muted">Untick anything you don't want.</span>
            <span className="spacer" />
            <button className="btn sm" onClick={() => setOff(off.size ? new Set() : new Set(rows.flatMap((r) => r.changes.map((c: any) => changeKey(r.path, c.field)))))}>
              {off.size ? "Tick all" : "Untick all"}
            </button>
            <button className="btn primary sm" disabled={!!task || off.size === total} onClick={apply} data-testid="apply-ticked">
              Write {many(total - off.size, "change")}
            </button>
          </div>
        )
      )}
      <Table head={[...(review ? [""] : []), "Song", "Changes"]} count={rows.length}>
        {rows.slice(0, review ? rows.length : LIMIT).map((d, i) => {
          const keys = d.changes.map((c: any) => changeKey(d.path, c.field));
          return (
            <tr key={i} className={review && keys.every((k: string) => off.has(k)) ? "rejected" : ""}>
              {review && (
                <td style={{ width: 30 }}>
                  <input type="checkbox" aria-label={`All changes to ${d.file}`} checked={!keys.every((k: string) => off.has(k))} onChange={() => toggle(keys)} />
                </td>
              )}
              <td style={{ width: "36%" }}>{d.file}</td>
              <td>
                {d.changes.map((c: any, j: number) => (
                  <label key={j} className="small" style={{ display: "block", opacity: off.has(keys[j]) ? 0.45 : 1 }}>
                    {review && <input type="checkbox" style={{ marginRight: 8 }} aria-label={`${c.field} of ${d.file}`} checked={!off.has(keys[j])} onChange={() => toggle([keys[j]])} />}
                    <span className="badge" style={{ marginRight: 8 }}>
                      {c.field}
                    </span>
                    <span className="muted">{c.old || "(empty)"}</span>
                    <ArrowRight size={12} className="arrow" />
                    {c.new}
                    {c.source && <span className="muted"> · {who(c.source)}</span>}
                  </label>
                ))}
              </td>
            </tr>
          );
        })}
      </Table>
    </>
  );
}

/** Rows of a preview that can be left out: what is unticked, and the bar with the button that does the rest. */
function useReview(run: Run | undefined, all: string[]) {
  const task = useStore((s) => s.task);
  const [off, setOff] = useState<Set<string>>(new Set());
  useEffect(() => setOff(new Set()), [run?.tid]);
  const on = !!run?.options.dry_run && run.status === "done" && all.length > 0 && all.every(Boolean);
  const toggle = (k: string) => {
    const next = new Set(off);
    next.has(k) ? next.delete(k) : next.add(k);
    setOff(next);
  };
  const bar = (label: (n: number) => string, go: () => void) =>
    on && (
      <div className="row wrap" style={{ marginBottom: 12 }}>
        <span className="small muted">Untick anything you don't want.</span>
        <span className="spacer" />
        <button className="btn sm" onClick={() => setOff(off.size ? new Set() : new Set(all))}>
          {off.size ? "Tick all" : "Untick all"}
        </button>
        <button className="btn primary sm" disabled={!!task || off.size >= all.length} onClick={go} data-testid="apply-ticked">
          {label(all.length - off.size)}
        </button>
      </div>
    );
  const box = (k: string, label: string) => on && <input type="checkbox" aria-label={label} checked={!off.has(k)} onChange={() => toggle(k)} />;
  return { on, off, bar, box };
}

const count = (n: number, one: string) => `${n.toLocaleString()} ${n === 1 ? one : `${one}s`}`;

export function DedupPlan({ plan, compact, run }: { plan: any; compact?: boolean; run?: Run }) {
  const groups = plan.groups as any[];
  const removeCount = groups.reduce((a, g) => a + g.remove.length, 0);
  const shown = compact ? groups.slice(0, 6) : groups.slice(0, 200);
  const review = useReview(run, groups.map((g) => g.keep_path));
  /** Another copy to keep than the one CrateMate thinks best: group → file. */
  const [mine, setMine] = useState<Record<string, string>>({});
  useEffect(() => setMine({}), [run?.tid]);
  const go = () =>
    runTask("dedup", {
      ...run!.options,
      dry_run: false,
      keep: Object.entries(mine).filter(([g]) => !review.off.has(g)).map(([, f]) => f),
      stay: groups.filter((g) => review.off.has(g.keep_path)).flatMap((g) => [g.keep_path, ...g.remove.map((r: any) => r.full)]),
    });
  return (
    <>
      {!compact && (
        <div className="grid grid-3" style={{ marginBottom: 16 }}>
          <Stat label="Duplicate groups" value={groups.length} />
          <Stat label={plan.dry_run ? "Copies to remove" : "Extra copies"} value={removeCount} tone="amber" />
          <Stat label={plan.dry_run ? "Space to free" : "Space"} value={formatBytes(plan.bytes)} tone="green" />
        </div>
      )}
      {!compact && review.bar((n) => `Remove the copies of ${count(n, "group")}`, go)}
      {shown.map((g) => {
        const files = [{ path: g.keep, full: g.keep_path, size: g.keep_size, quality: g.keep_quality }, ...g.remove];
        const keep = mine[g.keep_path] ?? g.keep_path;
        const out = review.off.has(g.keep_path);
        return (
          <div className={`group ${out ? "rejected" : ""}`} key={g.keep_path ?? g.keep} data-testid="dedup-group">
            <div className="group-title row" style={{ gap: 8 }}>
              {review.box(g.keep_path, `Remove the copies of ${g.label}`)}
              {g.label}
              {out && <span className="badge">All stay</span>}
            </div>
            {files.map((r: any, j: number) => {
              const stays = out || (review.on ? r.full === keep : j === 0);
              return (
                <div className="file-line" key={j}>
                  <span className={`badge ${stays ? "green" : "red"}`}>{stays ? "Keep" : "Remove"}</span>
                  <span className="mono ellipsis" title={r.path}>{r.path}</span>
                  <span className="spacer" />
                  <span className="muted small" style={{ whiteSpace: "nowrap" }}>{[r.quality, r.size && formatBytes(r.size)].filter(Boolean).join(" · ")}</span>
                  {review.on && !stays && (
                    <button className="btn ghost sm" onClick={() => setMine({ ...mine, [g.keep_path]: r.full })} data-testid="dedup-keep">
                      Keep this one
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        );
      })}
      {groups.length > shown.length && <div className="small muted" style={{ marginTop: 8 }}>…and {groups.length - shown.length} more groups.</div>}
    </>
  );
}

export function CleanPlan({ plan, compact, run }: { plan: any; compact?: boolean; run?: Run }) {
  const rows = plan.matches as any[];
  const review = useReview(run, rows.map((r) => r.full));
  return (
    <>
      {!compact && (
        <div className="grid grid-2" style={{ marginBottom: 16 }}>
          <Stat label="Files already in library" value={rows.length} tone="amber" />
          <Stat label="Space to free" value={formatBytes(plan.bytes)} tone="green" />
        </div>
      )}
      {!compact && review.bar((n) => `Clean up ${count(n, "file")}`, () => runTask("clean_source", { ...run!.options, dry_run: false, skip: [...review.off] }))}
      <Table head={[...(review.on ? [""] : []), "Source file", "Matches", "Size"]} count={compact ? undefined : rows.length}>
        {rows.slice(0, compact ? 8 : LIMIT).map((d, i) => (
          <tr key={i} className={review.off.has(d.full) ? "rejected" : ""}>
            {review.on && <td style={{ width: 30 }}>{review.box(d.full, `Clean up ${d.path}`)}</td>}
            <td className="mono ellipsis" style={{ maxWidth: 280 }} title={d.path}>
              {d.path}
            </td>
            <td>{d.match}</td>
            <td className="num muted">{formatBytes(d.size)}</td>
          </tr>
        ))}
      </Table>
      {compact && rows.length > 8 && <div className="small muted" style={{ marginTop: 8 }}>…and {rows.length - 8} more.</div>}
    </>
  );
}

export function RenamePlan({ plan, compact, run }: { plan: any; compact?: boolean; run?: Run }) {
  const rows = plan.renames as any[];
  const review = useReview(run?.name === "clean_names" ? run : undefined, rows.map((r) => r.path));
  return (
    <>
      {!compact && (
        <div className="grid grid-3" style={{ marginBottom: 16 }}>
          <Stat label={plan.dry_run ? "Files to rename" : "Files renamed"} value={rows.length} tone="accent" />
          <Stat label="Already clean" value={plan.unchanged} />
          <Stat label="Skipped (name taken)" value={plan.conflicts} tone={plan.conflicts ? "amber" : undefined} />
        </div>
      )}
      {!compact && review.bar((n) => `Rename ${count(n, "file")}`, () => runTask("clean_names", { skip: [...review.off] }))}
      <Table head={[...(review.on ? [""] : []), plan.dry_run ? "Name now" : "Name before", "New name"]} count={compact ? undefined : rows.length}>
        {rows.slice(0, compact ? 8 : LIMIT).map((d, i) => (
          <tr key={i} className={review.off.has(d.path) ? "rejected" : ""}>
            {review.on && <td style={{ width: 30 }}>{review.box(d.path, `Rename ${d.old}`)}</td>}
            <td className="muted ellipsis" style={{ maxWidth: 320 }} title={d.old}>
              {d.old}
            </td>
            <td>{d.new}</td>
          </tr>
        ))}
      </Table>
      {compact && rows.length > 8 && <div className="small muted" style={{ marginTop: 8 }}>…and {rows.length - 8} more.</div>}
    </>
  );
}

function ConvertResults({ run }: { run: Run }) {
  const rows = of(run, "convert");
  if (!rows.length) return null;
  const done = rows.filter((r) => r.status === "converted" || r.status === "preview");
  const saved = done.reduce((a, r) => a + (r.before - (r.after ?? r.before)), 0);
  return (
    <>
      <div className="grid grid-3" style={{ marginBottom: 16 }}>
        <Stat label={run.options.dry_run ? "Would convert" : "Converted"} value={done.length} tone="green" />
        {run.name === "convert_videos" ? <Stat label="Have an MP4 already" value={of(run, "convert").filter((r) => r.status === "exists").length} />
          : <Stat label={run.options.dry_run ? "Estimated saving" : "Space saved"} value={formatBytes(saved)} tone="accent" />}
        <Stat label="Skipped / failed" value={rows.length - done.length} />
      </div>
      <Table head={["Status", "File", "Before", "After"]} count={rows.length}>
        {rows.slice(0, LIMIT).map((d, i) => (
          <tr key={i}>
            <td>
              <StatusBadge s={d.status === "exists" ? (run.name === "convert_videos" ? "mp4_exists" : "mp3_exists") : d.status === "preview" ? "preview_convert" : d.status} />
            </td>
            <td>{d.file}</td>
            <td className="num muted">{formatBytes(d.before)}</td>
            <td className="num">{d.after ? (d.status === "preview" ? "~" : "") + formatBytes(d.after) : "–"}</td>
          </tr>
        ))}
      </Table>
    </>
  );
}
STATUS.cued = ["Has cues, kept", "amber"];
STATUS.mp4_exists = ["MP4 exists", ""];
STATUS.mp3_exists = ["MP3 exists", ""];
STATUS.preview_convert = ["Would convert", "accent"];

/** A run without results says what that means, not that all is well. */
const EMPTY: Record<string, [string, string]> = {
  clean_names: ["Every name is clean already", "All files are called “Artist - Title (Mix)”, or CrateMate couldn't tell a better name."],
  fix_tags: ["No tags were found", "Either every song has its tags, or no source knew the rest. The rest is listed on the Autopilot page."],
  dedup: ["No copies found", "No two files are the same version of the same song."],
  clean_source: ["Nothing to clean up", "None of the files in that folder is in your library in the same version."],
  convert_flac: ["No FLAC files to convert", "Your library has none, or each one has its MP3 already."],
  convert_videos: ["No MKV or WebM videos", "Your library has none that need converting."],
  djay_link: ["No songs with saved cues", "In djay, right-click a playlist and choose “Save Magic Cue Points”, then try again."],
  look_after: ["Nothing to fix now", "Songs no source knows wait for their next try and aren't counted here."],
  library_restore: ["Nothing to put back", "Every song in the backup has these tags and cues already."],
};

function Repaired({ run }: { run: Run }) {
  const rows = of(run, "repaired");
  return (
    <div style={{ marginTop: 14 }}>
      <Table head={["File", "Repair"]} count={rows.length}>
        {rows.slice(0, LIMIT).map((r, i) => (
          <tr key={i}>
            <td>{r.file}</td>
            <td className="muted">{r.how}</td>
          </tr>
        ))}
      </Table>
    </div>
  );
}

function Restored({ run }: { run: Run }) {
  const rows = of(run, "backup_song");
  const sum = last(run, "library_restore");
  return (
    <>
      {sum && (
        <div className="grid grid-3" style={{ marginBottom: 16 }}>
          <Stat label={sum.dry_run ? "Would be put back" : "Put back"} value={sum.restored} tone="green" />
          <Stat label="The same already" value={sum.same} />
          <Stat label="Not found, or failed" value={sum.missing + sum.failed} tone={sum.missing + sum.failed ? "amber" : undefined} />
        </div>
      )}
      <Table head={["Status", "Song", "What"]} count={rows.length}>
        {rows.slice(0, LIMIT).map((r, i) => (
          <tr key={i}>
            <td><span className={`badge ${r.status === "restored" ? "green" : "amber"}`} title={r.error || undefined}>{r.status === "restored" ? (run.options.dry_run ? "Would put back" : "Put back") : r.status === "missing" ? "File not found" : "Not changed"}</span></td>
            <td>{r.file}</td>
            <td className="muted">{(r.fields ?? []).join(", ")}</td>
          </tr>
        ))}
      </Table>
    </>
  );
}

export function RunResults({ run }: { run: Run }) {
  const has = (k: string) => run.reports.some((r: Report) => r.kind === k);
  let body: ReactNode = null;
  if (has("tag_change")) body = <TagResults run={run} />;
  else if (has("dedup_plan")) body = <DedupPlan plan={last(run, "dedup_plan")} run={run} />;
  else if (has("clean_plan")) body = <CleanPlan plan={last(run, "clean_plan")} run={run} />;
  else if (last(run, "rename_plan")?.renames.length) body = <RenamePlan plan={last(run, "rename_plan")} run={run} />;
  else if (has("loudness")) body = <LoudnessResults run={run} />;
  else if (has("djay_song")) body = <DjayResults run={run} />;
  else if (has("dj_exports")) body = <Exports files={last(run, "dj_exports").files} />;
  else if (has("convert")) body = <ConvertResults run={run} />;

  if (has("repaired")) body = <>{body}<Repaired run={run} /></>;
  if (has("backup_song")) body = <Restored run={run} />;

  if (!body) {
    if (run.status === "running") return null;
    return (
      <Empty icon={<ListChecks size={30} />} title={run.status === "error" ? "Stopped with an error" : run.status === "cancelled" ? "Stopped before anything was found" : EMPTY[run.name]?.[0] ?? "Nothing was changed"}>
        {run.status === "error" ? run.error : run.status === "cancelled" ? "Nothing was changed. Start it again when you like." : EMPTY[run.name]?.[1] ?? "CrateMate found nothing to do here. The activity log says what it looked at."}
      </Empty>
    );
  }
  const stats = last(run, "source_stats");
  return (
    <>
      {body}
      {stats?.sources?.length > 0 && <SourceStats rows={stats.sources} songs={stats.songs} open={stats.open} openPercent={stats.open_percent} />}
    </>
  );
}

function LoudnessResults({ run }: { run: Run }) {
  const rows = of(run, "loudness");
  const fake = rows.filter((r) => r.fake).length;
  const task = useStore((s) => s.task);
  const [by, setBy] = useState<"look" | "loud" | "quiet" | "name">("look");
  const lufs = (r: any, none: number) => (r.lufs == null ? none : Number(r.lufs));
  const list = [...rows].sort((a, b) =>
    by === "name" ? a.file.localeCompare(b.file)
      : by === "loud" ? lufs(b, -999) - lufs(a, -999)
      : by === "quiet" ? lufs(a, 999) - lufs(b, 999)
      : Number(!!b.error) + Number(b.fake) - Number(!!a.error) - Number(a.fake));
  const crate = async () => {
    await runTask("crate_create", { name: `CrateMate checks / Fake quality ${new Date().toLocaleDateString("sv")}`, paths: rows.filter((r) => r.fake).map((r) => r.path) });
  };
  return (
    <>
      <div className="grid grid-3" style={{ marginBottom: 16 }}>
        <Stat label="Measured" value={rows.filter((r) => !r.error).length} />
        <Stat label="Likely fake quality" value={fake} tone={fake ? "amber" : "green"} />
        <Stat label="Couldn't be read" value={rows.filter((r) => r.error).length} />
      </div>
      <div className="row wrap" style={{ marginBottom: 10 }}>
        <select className="input sm" aria-label="Order" value={by} onChange={(e) => setBy(e.target.value as typeof by)} data-testid="loudness-order">
          <option value="look">Worth a look first</option>
          <option value="loud">Loudest first</option>
          <option value="quiet">Quietest first</option>
          <option value="name">By name</option>
        </select>
        <span className="spacer" />
        {fake > 0 && (
          <button className="btn sm" disabled={!!task || run.status === "running"} onClick={crate} title="So you can listen to them in Serato and replace them" data-testid="fake-crate">
            <Disc3 size={13} /> Crate of the {count(fake, "likely fake")}
          </button>
        )}
      </div>
      <Table head={["File", "Loudness", "Real quality"]} count={rows.length}>
        {list.slice(0, LIMIT).map((r, i) => (
          <tr key={i}>
            <td>{r.file}</td>
            <td className="num">{r.lufs == null ? "–" : `${Number(r.lufs).toFixed(1)} LUFS`}</td>
            <td>{r.error ? <span className="badge red" title={r.error}>Not changed</span> : r.fake ? <span className="badge amber">{r.quality || "Likely fake"}</span> : <span className="muted">{r.quality || "–"}</span>}</td>
          </tr>
        ))}
      </Table>
    </>
  );
}

const DJAY: Record<string, [string, string]> = {
  written: ["Copied", "green"], same: ["Already there", ""], kept: ["Your cues kept", "amber"], tags: ["BPM or key only", ""],
  missing: ["File not found", "red"], no_place: ["Can't hold cues", "amber"], failed: ["Not changed", "red"],
};

function DjayResults({ run }: { run: Run }) {
  const rows = of(run, "djay_song");
  const sum = last(run, "djay_done");
  const n = (...s: string[]) => rows.filter((r) => s.includes(r.status)).length;
  const order = ["failed", "missing", "no_place", "written", "kept", "tags", "same"];
  const list = [...rows].sort((a, b) => order.indexOf(a.status) - order.indexOf(b.status));
  return (
    <>
      <div className="grid grid-3" style={{ marginBottom: 16 }}>
        <Stat label={run.options.dry_run ? "Would get cues" : "Got cues"} value={n("written")} tone="green" />
        <Stat label="Had them, or kept their own" value={n("same", "kept")} />
        <Stat label="Couldn't be done" value={n("failed", "missing", "no_place")} tone={n("failed", "missing", "no_place") ? "amber" : undefined} />
      </div>
      {sum?.left_out > 0 && <div className="small muted" style={{ marginBottom: 10 }}>{many(sum.left_out, "cue")} or loops after the 8th left out.</div>}
      {sum?.video > 0 && <Callout>{sum.video} of these are MKV or WebM videos, which Serato can't open. Tools → Videos to MP4 makes files it can, with the cues.</Callout>}
      {sum?.crate_error && <Callout>No crates yet: {sum.crate_error}</Callout>}
      {sum?.crates?.length > 0 && (
        <div className="small" style={{ marginBottom: 10 }} data-testid="djay-crates">
          {run.options.dry_run ? "Would fill" : "Filled"} {many(sum.crates.length, "crate")}: {sum.crates.slice(0, 12).map((c: { name: string; added: number }) => `${c.name} (${c.added})`).join(", ")}
          {sum.crates.length > 12 && " …"}
        </div>
      )}
      {sum?.empty?.length > 0 && <div className="small muted" style={{ marginBottom: 10 }}>No songs found in: {sum.empty.join(", ")}. Smart playlists can't be copied.</div>}
      <Table head={["Status", "Song", "Cues"]} count={rows.length}>
        {list.slice(0, LIMIT).map((r, i) => {
          const [text, tone] = DJAY[r.status] ?? [r.status, ""];
          return (
            <tr key={i} data-testid="djay-row">
              <td><span className={`badge ${tone}`} title={r.error || undefined}>{run.options.dry_run && r.status === "written" ? "Would copy" : text}</span></td>
              <td>{r.file}</td>
              <td className="small">
                {[...r.cues, ...(r.loops ?? [])].map((c: { slot: number; name: string; color: string; sec: number; end?: number }) => (
                  <span key={`${c.end ? "loop" : "cue"}${c.slot}`} style={{ marginRight: 10, whiteSpace: "nowrap", display: "inline-block" }}>
                    <span style={{ display: "inline-block", width: 8, height: 8, borderRadius: 4, background: c.color, marginRight: 4 }} />
                    {c.name || `${c.end ? "Loop" : "Cue"} ${c.slot}`} <span className="muted">{Math.floor(c.sec / 60)}:{String(Math.floor(c.sec % 60)).padStart(2, "0")}</span>
                  </span>
                ))}
              </td>
            </tr>
          );
        })}
      </Table>
    </>
  );
}

function Exports({ files }: { files: { kind: string; path: string; tracks: number }[] }) {
  return (
    <Table head={["For", "Songs", "File"]}>
      {files.map((f) => (
        <tr key={f.kind}>
          <td style={{ fontWeight: 600 }}>{f.kind === "rekordbox" ? "rekordbox" : "Traktor"}</td>
          <td className="num">{f.tracks.toLocaleString()}</td>
          <td className="mono">{f.path}</td>
        </tr>
      ))}
    </Table>
  );
}

/** Which tier settled which share of the songs. */
function SourceStats({ rows, songs, open, openPercent }: { rows: any[]; songs: number; open: number; openPercent: number }) {
  const share = (p: number) => `${p.toFixed(p === 100 || p === 0 ? 0 : 1)}%`;
  return (
    <div className="card boxed" style={{ marginTop: 16 }} data-testid="source-stats">
      <div className="card-title">Tag sources</div>
      <div className="card-sub">Where {songs === 1 ? "the song was" : `the ${songs.toLocaleString()} songs were`} found.</div>
      <Table head={["Source", "Settled", "", "Asked about", "Requests", "Average answer"]}>
        {rows.map((r) => (
          <tr key={r.source} data-testid="tier">
            <td style={{ fontWeight: 600 }}>
              {r.tier ? `${r.tier}. ` : ""}
              {who(r.source)}
              {r.rescued ? (
                <div className="muted" style={{ fontWeight: 400, fontSize: 12 }}>
                  found tags for {r.rescued} that nobody else knew
                </div>
              ) : null}
            </td>
            <td className="num" title={`${many(r.won, "song")}`}>
              {share(r.percent)}
            </td>
            <td style={{ width: "30%" }}>
              <div className="meter">
                <div style={{ width: `${r.percent}%` }} />
              </div>
            </td>
            <td className="muted">{r.asked || "–"}</td>
            <td className="muted">{r.requests || "–"}</td>
            <td className="muted">{r.avg_seconds == null ? "–" : `${r.avg_seconds.toFixed(1)} s`}</td>
          </tr>
        ))}
        {open > 0 && (
          <tr>
            <td className="muted">Not found</td>
            <td className="muted num">{share(openPercent)}</td>
            <td colSpan={4} />
          </tr>
        )}
      </Table>
    </div>
  );
}

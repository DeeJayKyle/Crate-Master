import { ReactNode, useEffect, useMemo, useState } from "react";
import { ArrowRight, CheckCircle2, ImageOff, ListChecks } from "lucide-react";
import { formatBytes, Report, Run, runTask, useStore } from "./store";
import { Bars, Callout, Empty, Stat } from "./ui";

const COVER_SOURCES: [string, string][] = [
  ["youtube", "YouTube"],
];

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
  embedded: ["Cover added", "green"],
  not_found: ["Not found", "amber"],
  converted: ["Converted", "green"],
  failed: ["Failed", "red"],
};

function StatusBadge({ s }: { s: string }) {
  const [label, tone] = STATUS[s] ?? [s, ""];
  return <span className={`badge ${tone}`}>{label}</span>;
}

function trackName(d: any) {
  if (!d.title) return <span className="muted">—</span>;
  return (
    <>
      {d.artist ? <span>{d.artist} — </span> : null}
      <strong style={{ fontWeight: 600 }}>{d.title}</strong>
      {d.mix ? <span className="muted"> ({d.mix})</span> : null}
    </>
  );
}

function ImportResults({ run }: { run: Run }) {
  const files = of(run, "import_file");
  const sum = last(run, "import_summary");
  const genres = useMemo(
    () => (sum ? (Object.entries(sum.genres) as [string, number][]).sort((a, b) => b[1] - a[1]).slice(0, 12) : []),
    [sum],
  );
  return (
    <>
      {sum && (
        <div className="grid grid-4" style={{ marginBottom: 16 }}>
          <Stat label={sum.dry_run ? "Would import" : "Imported"} value={sum.imported} tone="green" testId="stat-imported" />
          <Stat label="Already in library" value={sum.existing} />
          <Stat label="Couldn't read" value={sum.unparsed + sum.errors} tone={sum.unparsed + sum.errors ? "amber" : undefined} />
          <Stat
            label="Cover art found"
            value={COVER_SOURCES.reduce((n, [k]) => n + (sum.covers[k] ?? 0), 0)}
            foot={COVER_SOURCES.filter(([k]) => sum.covers[k]).map(([k, label]) => `${label} ${sum.covers[k]}`).join(" · ") || "None found"}
          />
        </div>
      )}
      {genres.length > 0 && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card-title">Genres</div>
          <div className="card-sub">How the imported tracks were classified.</div>
          <Bars data={genres} />
        </div>
      )}
      {files.length > 0 && (
        <Table head={["Status", "File", "Result", "Genre", "Year", "Tagged by", "Art"]} count={files.length}>
          {files.slice(0, LIMIT).map((d, i) => (
            <tr key={i}>
              <td>
                <StatusBadge s={d.status} />
              </td>
              <td className="ellipsis" style={{ maxWidth: 260 }} title={d.file}>
                {d.file}
              </td>
              <td>{d.status === "error" ? <span className="muted">{d.error}</span> : trackName(d)}</td>
              <td className="muted">{d.genre ?? ""}</td>
              <td className="muted">{d.year ?? ""}</td>
              <td>{d.sources?.names ? <span className="badge accent" title={sourceTitle(d.sources)}>{d.sources.names}</span> : ""}</td>
              <td>{d.art === undefined ? "" : d.art ? <CheckCircle2 size={15} color="var(--green)" /> : <ImageOff size={15} color="var(--muted)" />}</td>
            </tr>
          ))}
        </Table>
      )}
    </>
  );
}

function CoverResults({ run }: { run: Run }) {
  const rows = of(run, "cover");
  if (!rows.length) return null;
  const found = rows.filter((r) => r.source).length;
  return (
    <>
      <div className="grid grid-3" style={{ marginBottom: 16 }}>
        <Stat label="Tracks without art" value={rows.length} />
        <Stat label="Covers found" value={found} tone="green" />
        <Stat label="Still missing" value={rows.length - found} tone={rows.length - found ? "amber" : undefined} />
      </div>
      <Table head={["Status", "Track", "Source"]} count={rows.length}>
        {rows.slice(0, LIMIT).map((d, i) => (
          <tr key={i}>
            <td>
              <StatusBadge s={d.status === "preview" ? "preview_cover" : d.status} />
            </td>
            <td>{d.file}</td>
            <td className="muted">{d.source ?? "—"}</td>
          </tr>
        ))}
      </Table>
    </>
  );
}
STATUS.preview_cover = ["Cover found", "accent"];

function sourceTitle(src: Record<string, string>) {
  const parts = [src.genre && `genre: ${src.genre}`, src.year && `year: ${src.year}`, src.art_url && `art: ${src.art_url}`];
  return parts.filter(Boolean).join(" · ");
}

function topSource(rows: any[]) {
  const counts: Record<string, number> = {};
  for (const r of rows) for (const c of r.changes) if (c.source) counts[c.source] = (counts[c.source] ?? 0) + 1;
  const top = Object.entries(counts).sort((a, b) => b[1] - a[1])[0];
  return top ? top[0] : "—";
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
        if (!off.has(changeKey(r.path, c.field))) (changes[r.path] ??= {})[c.field] = c.field === "art" ? r.art : c.new;
    runTask("edit_tags", { changes, rename: true, operation: run.title });
  };
  return (
    <>
      <div className="grid grid-3" style={{ marginBottom: 16 }}>
        <Stat label={rows[0].dry_run ? "Tracks to update" : "Tracks updated"} value={rows.length} tone="green" />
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
              Write {total - off.size} change(s)
            </button>
          </div>
        )
      )}
      <Table head={[...(review ? [""] : []), "Track", "Changes"]} count={rows.length}>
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
                      {c.field === "art" ? "cover" : c.field}
                    </span>
                    <span className="muted">{c.old || "(empty)"}</span>
                    <ArrowRight size={12} className="arrow" />
                    {c.field === "art" ? "new cover" : c.new}
                    {c.source && <span className="muted"> · {c.source}</span>}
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

export function DedupPlan({ plan, compact }: { plan: any; compact?: boolean }) {
  const groups = plan.groups as any[];
  const removeCount = groups.reduce((a, g) => a + g.remove.length, 0);
  const shown = compact ? groups.slice(0, 6) : groups.slice(0, 200);
  return (
    <>
      {!compact && (
        <div className="grid grid-3" style={{ marginBottom: 16 }}>
          <Stat label="Duplicate groups" value={groups.length} />
          <Stat label={plan.dry_run ? "Copies to remove" : "Extra copies"} value={removeCount} tone="amber" />
          <Stat label={plan.dry_run ? "Space to free" : "Space"} value={formatBytes(plan.bytes)} tone="green" />
        </div>
      )}
      {shown.map((g, i) => (
        <div className="group" key={i}>
          <div className="group-title">{g.label}</div>
          <div className="file-line">
            <span className="badge green">Keep</span>
            <span className="mono ellipsis">{g.keep}</span>
          </div>
          {g.remove.map((r: any, j: number) => (
            <div className="file-line" key={j}>
              <span className="badge red">Remove</span>
              <span className="mono ellipsis">{r.path}</span>
              <span className="spacer" />
              <span className="muted small">{formatBytes(r.size)}</span>
            </div>
          ))}
        </div>
      ))}
      {groups.length > shown.length && <div className="small muted" style={{ marginTop: 8 }}>…and {groups.length - shown.length} more groups.</div>}
    </>
  );
}

export function CleanPlan({ plan, compact }: { plan: any; compact?: boolean }) {
  const rows = plan.matches as any[];
  return (
    <>
      {!compact && (
        <div className="grid grid-2" style={{ marginBottom: 16 }}>
          <Stat label="Files already in library" value={rows.length} tone="amber" />
          <Stat label="Space to free" value={formatBytes(plan.bytes)} tone="green" />
        </div>
      )}
      <Table head={["Source file", "Matches", "Size"]} count={compact ? undefined : rows.length}>
        {rows.slice(0, compact ? 8 : LIMIT).map((d, i) => (
          <tr key={i}>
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

export function RenamePlan({ plan, compact }: { plan: any; compact?: boolean }) {
  const rows = plan.renames as any[];
  return (
    <>
      {!compact && (
        <div className="grid grid-3" style={{ marginBottom: 16 }}>
          <Stat label="Files to rename" value={rows.length} tone="accent" />
          <Stat label="Already clean" value={plan.unchanged} />
          <Stat label="Skipped (name taken)" value={plan.conflicts} tone={plan.conflicts ? "amber" : undefined} />
        </div>
      )}
      <Table head={["Current name", "New name"]} count={compact ? undefined : rows.length}>
        {rows.slice(0, compact ? 8 : LIMIT).map((d, i) => (
          <tr key={i}>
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
        <Stat label={run.options.dry_run ? "Estimated saving" : "Space saved"} value={formatBytes(saved)} tone="accent" />
        <Stat label="Skipped / failed" value={rows.length - done.length} />
      </div>
      <Table head={["Status", "File", "FLAC", "MP3"]} count={rows.length}>
        {rows.slice(0, LIMIT).map((d, i) => (
          <tr key={i}>
            <td>
              <StatusBadge s={d.status === "exists" ? "mp3_exists" : d.status === "preview" ? "preview_convert" : d.status} />
            </td>
            <td>{d.file}</td>
            <td className="num muted">{formatBytes(d.before)}</td>
            <td className="num">{d.after ? (d.status === "preview" ? "~" : "") + formatBytes(d.after) : "—"}</td>
          </tr>
        ))}
      </Table>
    </>
  );
}
STATUS.cued = ["Has cues, kept", "amber"];
STATUS.mp3_exists = ["MP3 exists", ""];
STATUS.preview_convert = ["Would convert", "accent"];

function GenreResults({ run }: { run: Run }) {
  const g = last(run, "genres");
  if (!g) return null;
  const counts = (Object.entries(g.counts) as [string, number][]).sort((a, b) => b[1] - a[1]);
  const unclassified = (g.tracks as any[]).filter((t) => !t.genre).length;
  return (
    <>
      <div className="grid grid-3" style={{ marginBottom: 16 }}>
        <Stat label="Tracks classified" value={g.tracks.length - unclassified} tone="green" />
        <Stat label="Genres" value={counts.length} />
        <Stat label="Left unchanged" value={unclassified} tone={unclassified ? "amber" : undefined} />
      </div>
      <div className="cols">
        <div className="card">
          <div className="card-title">Genre breakdown</div>
          <div className="card-sub">{g.dry_run ? "Preview — no tags written." : "Tags written to your files."}</div>
          <Bars data={counts} />
        </div>
        <Table head={["Track", "Genre"]} count={g.tracks.length}>
          {(g.tracks as any[]).slice(0, LIMIT).map((t, i) => (
            <tr key={i}>
              <td className="ellipsis" style={{ maxWidth: 240 }} title={t.file}>
                {t.file}
              </td>
              <td>{t.genre ? <span className="badge accent">{t.genre}</span> : <span className="muted">—</span>}</td>
            </tr>
          ))}
        </Table>
      </div>
    </>
  );
}

const VERDICT: Record<string, [string, string]> = {
  OK: ["OK", "green"],
  SUSPECT: ["Suspect", "amber"],
  "LIKELY FAKE": ["Likely fake", "red"],
  SKIPPED: ["Skipped", ""],
};

function BitrateResults({ run }: { run: Run }) {
  const rows = of(run, "bitrate");
  const sum = last(run, "bitrate_summary");
  if (!rows.length) return null;
  const order: Record<string, number> = { "LIKELY FAKE": 0, SUSPECT: 1, OK: 2, SKIPPED: 3 };
  const sorted = [...rows].sort((a, b) => (order[a.verdict] ?? 9) - (order[b.verdict] ?? 9));
  const count = (v: string) => rows.filter((r) => r.verdict === v).length;
  return (
    <>
      <div className="grid grid-4" style={{ marginBottom: 16 }}>
        <Stat label="OK" value={sum?.ok ?? count("OK")} tone="green" />
        <Stat label="Suspect" value={sum?.suspect ?? count("SUSPECT")} tone="amber" foot="Review in a spectrogram" />
        <Stat label="Likely fake" value={sum?.fake ?? count("LIKELY FAKE")} tone="red" foot="Upscaled from lower quality" />
        <Stat label="Skipped" value={sum?.skipped ?? count("SKIPPED")} foot="Too short or unreadable" />
      </div>
      <Table head={["Verdict", "Track", "Claimed", "Cutoff", "Real quality", "Confidence"]} count={rows.length}>
        {sorted.slice(0, LIMIT).map((d, i) => {
          const [label, tone] = VERDICT[d.verdict] ?? [d.verdict, ""];
          return (
            <tr key={i}>
              <td>
                <span className={`badge ${tone}`}>{label}</span>
              </td>
              <td className="ellipsis" style={{ maxWidth: 300 }} title={d.path}>
                {d.file}
              </td>
              <td className="muted">{d.claimed}</td>
              <td className="num">{d.cutoff_khz ? `${d.cutoff_khz.toFixed(1)} kHz` : "—"}</td>
              <td>{d.verdict === "OK" || !d.true_bitrate ? <span className="muted">—</span> : `~${d.true_bitrate}`}</td>
              <td className="num muted">{d.confidence ?? "—"}</td>
            </tr>
          );
        })}
      </Table>
    </>
  );
}

export function RunResults({ run }: { run: Run }) {
  const has = (k: string) => run.reports.some((r: Report) => r.kind === k);
  let body: ReactNode = null;
  if (has("import_file") || has("import_summary")) body = <ImportResults run={run} />;
  else if (has("cover")) body = <CoverResults run={run} />;
  else if (has("tag_change")) body = <TagResults run={run} />;
  else if (has("dedup_plan")) body = <DedupPlan plan={last(run, "dedup_plan")} />;
  else if (has("clean_plan")) body = <CleanPlan plan={last(run, "clean_plan")} />;
  else if (has("rename_plan")) body = <RenamePlan plan={last(run, "rename_plan")} />;
  else if (has("convert")) body = <ConvertResults run={run} />;
  else if (has("genres")) body = <GenreResults run={run} />;
  else if (has("bitrate")) body = <BitrateResults run={run} />;

  if (!body) {
    if (run.status === "running") return null;
    return (
      <Empty icon={<ListChecks size={30} />} title={run.status === "error" ? "Stopped with an error" : "Nothing to do"}>
        {run.status === "error" ? run.error : "Everything already looks good — see the activity log for details."}
      </Empty>
    );
  }
  const stats = last(run, "source_stats");
  return (
    <>
      {body}
      {stats?.sources?.length > 0 && <SourceStats rows={stats.sources} />}
    </>
  );
}

function SourceStats({ rows }: { rows: any[] }) {
  const sorted = [...rows].sort((a, b) => b.won - a.won);
  const max = Math.max(1, ...rows.map((r) => r.won));
  return (
    <div className="card" style={{ marginTop: 16 }} data-testid="source-stats">
      <div className="card-title">Tag sources</div>
      <div className="card-sub">Which source tagged each file first, and how fast each one answered.</div>
      <Table head={["Source", "Tagged first", "", "Found the track", "Average answer"]}>
        {sorted.map((r) => (
          <tr key={r.source}>
            <td style={{ fontWeight: 600 }}>
              {r.source}
              {r.rescued ? (
                <div className="muted" style={{ fontWeight: 400, fontSize: 12 }} title="Tracks still missing genre or year after the race, filled by a second, deeper Google search">
                  + filled missing tags for {r.rescued}
                </div>
              ) : null}
            </td>
            <td>{r.won}</td>
            <td style={{ width: "30%" }}>
              <div className="meter">
                <div style={{ width: `${(r.won / max) * 100}%` }} />
              </div>
            </td>
            <td className="muted">
              {r.matched} of {r.answered}
            </td>
            <td className="muted">{r.avg_seconds == null ? "—" : `${r.avg_seconds.toFixed(1)} s`}</td>
          </tr>
        ))}
      </Table>
    </div>
  );
}

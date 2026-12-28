import { useState } from "react";
import { Archive, DatabaseBackup, Disc3, FolderOpen, Package, RotateCcw } from "lucide-react";
import { isTauri, pickFile } from "./engine";
import { PageHead } from "./pages";
import { RunResults } from "./results";
import { formatBytes, openPath, refresh, runTask, useStore } from "./store";
import { ask, Field, Modal, useEngine } from "./tracks";
import { Callout, Empty, Option, PathField } from "./ui";

export function WaitingForSerato() {
  const waiting = useStore((s) => s.app?.serato.waiting ?? 0);
  if (!waiting) return null;
  return (
    <Callout tone="info">
      {waiting} change(s) are waiting for Serato. Close Serato DJ and they're written within a few seconds.
    </Callout>
  );
}

export function NoSerato() {
  return (
    <div className="card">
      <Empty icon={<Disc3 size={30} />} title="No Serato library found">
        CrateMate looks for the _Serato_ folder in your Music folder and on your music drives. Open Serato DJ once and it appears.
      </Empty>
    </div>
  );
}

export function CrateName({ start, title, onClose, onSave }: { start: string; title: string; onClose: () => void; onSave: (n: string) => void }) {
  const [name, setName] = useState(start);
  const go = () => {
    onSave(name);
    onClose();
  };
  return (
    <Modal
      title={title}
      onClose={onClose}
      foot={
        <>
          <button className="btn" onClick={onClose}>
            Cancel
          </button>
          <button className="btn primary" disabled={!/[^\s›/]\s*$/.test(name) || name === start} onClick={go} data-testid="crate-name-save">
            Save
          </button>
        </>
      }
    >
      <Field label="Name">
        <input className="input" autoFocus value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && /[^\s›/]\s*$/.test(name) && go()} data-testid="crate-name" />
      </Field>
      <div className="field-help">Use “/” to put a crate inside another: House / Deep.</div>
    </Modal>
  );
}

// ── backups ────────────────────────────────────────────────────────────────

interface Backup {
  file: string;
  at: string;
  reason: string;
  source: string;
  size: number;
  crates: number;
  database: boolean;
  gig?: boolean;
  path?: string;
}

/** Tags and cues of every song in one file: for another PC, or after a mishap. */
function LibraryBackup() {
  const task = useStore((s) => s.task);
  const made = useStore((s) => s.runs["library_backup"]);
  const back = useStore((s) => [s.runs["library_restore"], s.runs["library_restore:preview"]].filter(Boolean).sort((a, b) => b.startedAt - a.startedAt)[0]);
  const [file, setFile] = useState("");
  const [over, setOver] = useState(false);
  const last = made?.reports.findLast((r) => r.kind === "library_backup")?.data;
  const restore = (dry_run: boolean) => runTask("library_restore", { file: file.trim(), overwrite: over, dry_run });
  return (
    <div className="card" style={{ marginBottom: 16 }} data-testid="library-backup">
      <div className="card-title">
        <Archive size={16} /> Library backup
      </div>
      <div className="card-sub">The tags, cues and loops of all your songs in one small file. The music itself isn't in it. Keep a copy on another drive.</div>
      <div className="row wrap">
        <button className="btn primary" disabled={!!task} onClick={() => runTask("library_backup")} data-testid="library-backup-now">
          <Archive size={15} /> Back up tags and cues
        </button>
        {last && (
          <span className="small muted ellipsis" data-testid="library-backup-made">
            {last.songs.toLocaleString()} songs in <button className="link" style={{ margin: 0 }} onClick={() => openPath(last.file.replace(/[\\/][^\\/]*$/, ""))}>{last.file}</button>
          </span>
        )}
      </div>
      <div style={{ marginTop: 16 }}>
        <label className="field-label" htmlFor="restore-file">Put one back</label>
        <div className="path-field">
          <input id="restore-file" className="input mono" value={file} placeholder="…\_CrateMate\Library backup.cratemate" onChange={(e) => setFile(e.target.value)} data-testid="restore-file" />
          {isTauri && (
            <button className="btn" onClick={async () => { const f = await pickFile("A library backup", "Library backup", ["cratemate"]); if (f) setFile(f); }}>
              <FolderOpen size={15} /> Browse…
            </button>
          )}
          {!file && last && <button className="btn" onClick={() => setFile(last.file)} data-testid="restore-last">Use the last one</button>}
        </div>
        <Option title="Replace what is there now" help="Off: only empty tags and songs without cues are filled. On: everything goes back to how it was in the backup." on={over} onChange={setOver} />
        <div className="row">
          <button className="btn" disabled={!!task || !file.trim()} onClick={() => restore(true)} data-testid="restore-preview">Preview</button>
          <button className="btn" disabled={!!task || !file.trim()} onClick={() => restore(false)} data-testid="restore-run">Put back</button>
        </div>
      </div>
      {back && back.status !== "running" && <div style={{ marginTop: 14 }} data-testid="restore-results"><RunResults run={back} /></div>}
    </div>
  );
}

export function BackupsPage() {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const { data } = useEngine<{ backups: Backup[]; running: boolean }>("serato_backups", {});
  const [stick, setStick] = useState("");
  const when = (s: string) => s.replace(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d).*/, "$1-$2-$3 $4:$5");
  return (
    <div className="page">
      <PageHead icon={<DatabaseBackup size={22} />} title="Backups" sub="CrateMate saves your crates and Serato's library before every change it makes there. The newest 20 are kept, and every Gig Snapshot." />
      <LibraryBackup />
      <WaitingForSerato />
      {data?.running && <Callout>Serato DJ is open. Close it to restore a backup.</Callout>}
      {app && !app.serato.found ? (
        <NoSerato />
      ) : (
        <>
          <div className="card">
            <Option
              title="Keep Serato in step with your files"
              help="When CrateMate renames, moves, converts or retags a file, your crates and Serato's library are updated too, so nothing shows up as missing. While Serato DJ is open, changes wait until you close it."
              on={app?.serato.follow ?? true}
              onChange={async (on) => {
                await ask("serato_follow", { on });
                refresh();
              }}
            />
          </div>
          <div className="card" data-testid="gig-card">
            <div className="card-title">
              <Package size={16} /> Gig Snapshot
            </div>
            <div className="card-sub">Everything a gig depends on in one ZIP: all crates and Serato's library from every drive, and CrateMate's own database. It is kept until you delete it.</div>
            <div className="row">
              <div style={{ flex: 1 }}>
                <PathField value={stick} onChange={setStick} placeholder="Leave empty to keep it on this PC, or choose a USB stick" dialogTitle="Where to put the snapshot" testId="gig-folder" />
              </div>
              <button className="btn primary" disabled={!!task} onClick={() => runTask("gig_backup", stick.trim() ? { folder: stick.trim() } : {})} data-testid="gig-now">
                <Package size={15} /> Take a snapshot
              </button>
            </div>
          </div>
          <div className="card">
            <div className="row" style={{ marginBottom: 12 }}>
              <div className="card-title" style={{ margin: 0 }}>
                Backups
              </div>
              <span className="spacer" />
              <button className="btn primary" disabled={!!task} onClick={() => runTask("serato_backup")} data-testid="backup-now">
                <DatabaseBackup size={15} /> Back up now
              </button>
            </div>
            {data && !data.backups.length ? (
              <Empty icon={<DatabaseBackup size={30} />} title="No backups yet">
                The first one is made before CrateMate changes anything in Serato.
              </Empty>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>When</th>
                      <th>Made for</th>
                      <th>Holds</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody data-testid="backups">
                    {data?.backups.map((b) => (
                      <tr key={b.file} title={b.source}>
                        <td>{when(b.at)}</td>
                        <td>{b.gig ? <span className="badge accent">Gig Snapshot</span> : b.reason || "Backup"}</td>
                        <td className="muted">
                          {b.crates} crate(s){b.database ? " and Serato's library" : ""} · {formatBytes(b.size)}
                        </td>
                        <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                          {b.gig && b.path && (
                            <button className="btn ghost sm icon" aria-label="Show in folder" title="Show in folder" onClick={() => openPath(b.path!.replace(/[\\/][^\\/]*$/, ""))}>
                              <FolderOpen size={14} />
                            </button>
                          )}
                          <button className="btn sm" disabled={!!task || data.running} onClick={() => runTask("serato_restore", { file: b.file })}>
                            <RotateCcw size={13} /> Restore
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="field-help">Restoring puts those crates and Serato's library back. The present state is backed up first, and crates made since are left alone.</div>
          </div>
        </>
      )}
    </div>
  );
}

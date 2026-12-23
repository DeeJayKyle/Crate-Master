import { useState } from "react";
import { DatabaseBackup, Disc3, FolderOpen, Package, RotateCcw } from "lucide-react";
import { PageHead } from "./pages";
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

export function BackupsPage() {
  const app = useStore((s) => s.app);
  const task = useStore((s) => s.task);
  const { data } = useEngine<{ backups: Backup[]; running: boolean }>("serato_backups", {});
  const [stick, setStick] = useState("");
  const when = (s: string) => s.replace(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d).*/, "$1-$2-$3 $4:$5");
  return (
    <div className="page">
      <PageHead icon={<DatabaseBackup size={22} />} title="Serato backups" sub="CrateMate saves your crates and Serato's library before every change it makes there. The newest 20 are kept, and every Gig Snapshot." />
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

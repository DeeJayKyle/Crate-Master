// When something doesn't work: a test that shows whether Serato reads CrateMate's cues, and a
// report the user reads and changes before anything is sent.
import { useState } from "react";
import { ArrowRight, Copy, FlaskConical, FolderOpen, LifeBuoy, Loader2, Save } from "lucide-react";
import { isTauri, pickFiles } from "./engine";
import { getState, openPath, openUrl, toast } from "./store";
import { ask, Modal } from "./tracks";
import { Callout } from "./ui";

const folderOf = (path: string) => path.replace(/[\\/][^\\/]*$/, "");
async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    toast({ tone: "success", title: "Copied" });
  } catch {
    toast({ tone: "error", title: "That couldn't be copied", body: "Select the text and press Ctrl+C." });
  }
}
const clock = (sec: number) => `${Math.floor(sec / 60)}:${String(Math.floor(sec % 60)).padStart(2, "0")}`;

const SEEN: [string, string][] = [
  ["all", "All three, in the right place"],
  ["moved", "The cues, but in the wrong place"],
  ["some", "Only some of them"],
  ["none", "No cues"],
];

/** One copied song with three cues: does Serato show them? */
export function SeratoTest() {
  const [path, setPath] = useState("");
  const [made, setMade] = useState<{ file: string; folder: string; cues: { slot: number; name: string; color: string; sec: number }[] } | null>(null);
  const [seen, setSeen] = useState("");
  const [version, setVersion] = useState("");
  const [said, setSaid] = useState<{ text: string; path: string; advice: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const make = async (file: string) => {
    if (!file.trim()) return;
    setBusy(true);
    setSaid(null);
    setSeen("");
    setMade(await ask("serato_test", { path: file.trim() }));
    setBusy(false);
  };
  return (
    <div className="card" style={{ marginTop: 16 }} data-testid="serato-test">
      <div className="card-title">
        <FlaskConical size={16} /> Test with Serato
      </div>
      <div className="card-sub">Makes a copy of one song with three cues, to see whether Serato shows them. Your song isn't changed.</div>
      <div className="path-field">
        <input className="input mono" aria-label="Song for the test" placeholder="C:\Users\you\Music\Song.mp3" value={path} onChange={(e) => setPath(e.target.value)} onKeyDown={(e) => e.key === "Enter" && make(path)} data-testid="serato-test-path" />
        {isTauri && (
          <button className="btn" onClick={async () => { const f = (await pickFiles("Song for the test"))?.[0]; if (f) { setPath(f); make(f); } }}>
            <FolderOpen size={15} /> Browse…
          </button>
        )}
        <button className="btn" disabled={!path.trim() || busy} onClick={() => make(path)} data-testid="serato-test-make">
          {busy ? <Loader2 size={15} className="spin" /> : <FlaskConical size={15} />} Make the test song
        </button>
      </div>
      {made && (
        <div style={{ marginTop: 14 }} data-testid="serato-test-steps">
          <ol className="steps">
            <li>
              <div>
              <button className="btn sm" onClick={() => openPath(made.folder)}>
                <FolderOpen size={13} /> Open the folder
              </button>{" "}
              and drag <strong>{made.file.replace(/^.*[\\/]/, "")}</strong> onto a deck in Serato.
              </div>
            </li>
            <li>
              <div>
              Look at the hot cues. You should see{" "}
              {made.cues.map((c, i) => (
                <span key={c.slot}>
                  {i ? (i === made.cues.length - 1 ? " and " : ", ") : ""}
                  <i className="dot" style={{ background: c.color }} /> {c.name} at {clock(c.sec)}
                </span>
              ))}
              .
              </div>
            </li>
            <li>
              <div>
              <div style={{ marginBottom: 8 }}>What did Serato show?</div>
              <div className="segmented wrap" role="radiogroup" aria-label="What did Serato show?">
                {SEEN.map(([id, label]) => (
                  <button key={id} role="radio" aria-checked={seen === id} className={seen === id ? "on" : ""} onClick={() => setSeen(id)} data-testid={`seen-${id}`}>
                    {label}
                  </button>
                ))}
              </div>
              </div>
            </li>
          </ol>
          <div className="row wrap">
            <input className="input" style={{ width: 220 }} aria-label="Your Serato version" placeholder="Serato version, like 3.2.1" value={version} onChange={(e) => setVersion(e.target.value)} />
            <button className="btn primary" disabled={!seen} onClick={async () => setSaid(await ask("serato_test_report", { file: made.file, seen, version }))} data-testid="serato-test-done">
              Show the result
            </button>
          </div>
          {said && (
            <div style={{ marginTop: 12 }} data-testid="serato-test-result">
              <Callout tone={seen === "all" ? "info" : "warning"}>{said.advice}</Callout>
              <div className="row wrap" style={{ marginTop: 10 }}>
                <button className="btn sm" onClick={() => copy(said.text)}>
                  <Copy size={13} /> Copy the report
                </button>
                <button className="btn sm" onClick={() => openPath(folderOf(said.path))}>
                  <FolderOpen size={13} /> Show the file
                </button>
                <span className="small muted">It doesn't name your song.</span>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** A button, and the report behind it. It also works while the engine is down. */
export function ReportButton({ small }: { small?: boolean }) {
  const [text, setText] = useState<string | null>(null);
  const open = async () => {
    const s = getState();
    if (s.connected) {
      const r = await ask<{ text: string }>("problem_report");
      if (r) setText(r.text);
    } else setText(`CrateMate problem report\n\nWhat happened:\n(write it here)\n\nCrateMate: ${s.app?.version ?? "?"}\nThe engine stopped: ${s.engineError ?? "?"}`);
  };
  return (
    <>
      <button className={`btn ${small ? "sm" : ""}`} onClick={open} data-testid="report-problem">
        <LifeBuoy size={small ? 13 : 15} /> Report a problem
      </button>
      {text !== null && (
        <Modal
          wide
          title="Report a problem"
          sub="Nothing is sent by itself. Read it, say what happened, and take out anything you don't want to share."
          onClose={() => setText(null)}
          foot={
            <>
              <button className="btn" onClick={() => setText(null)}>
                Close
              </button>
              <button
                className="btn"
                onClick={async () => {
                  const r = await ask<{ path: string }>("save_report", { text });
                  if (r) openPath(folderOf(r.path));
                }}
                data-testid="report-save"
              >
                <Save size={15} /> Save as a file
              </button>
              <button className="btn primary" onClick={() => copy(text)} data-testid="report-copy">
                <Copy size={15} /> Copy
              </button>
            </>
          }
        >
          <textarea className="input mono report-text" aria-label="The report" value={text} onChange={(e) => setText(e.target.value)} data-testid="report-text" />
          <p className="small muted" style={{ marginBottom: 0 }}>
            Error messages can hold song names. To send it, paste it on the project page, where everyone can read it.{" "}
            <button className="link" onClick={() => openUrl("https://github.com/DeeJayKyle/Crate-Master/issues/new")}>
              Open the project page <ArrowRight size={12} />
            </button>
          </p>
        </Modal>
      )}
    </>
  );
}

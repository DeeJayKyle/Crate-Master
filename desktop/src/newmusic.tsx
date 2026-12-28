import { useState } from "react";
import { Copy, Download, Eye, Link, ListChecks, Loader2, Play, RefreshCw, Search } from "lucide-react";
import { NeedScan } from "./library";
import { PageHead, usePersisted } from "./pages";
import { openUrl, refresh, Run, runTask, toast, useStore } from "./store";
import { ask, Field, useEngine } from "./tracks";
import { Callout, Option, PathField, Stat } from "./ui";

interface Song {
  artist: string;
  title: string;
  status: "have" | "unclear" | "missing";
  match: string;
  by?: string;
  links?: Record<string, string>;
}

/** Songs of a list with what the library has, and stores for the rest. */
export function SongMatches({ run }: { run: Run }) {
  const reports = run.reports.filter((r) => r.kind === "song_matches").map((r) => r.data);
  const [show, setShow] = useState<"all" | "missing" | "unclear">("all");
  if (!reports.length) return null;
  const d = reports[reports.length - 1];
  const songs = (d.songs as Song[]).filter((s) => show === "all" || s.status === show);
  const missing = d.songs.length - d.have - d.unclear;
  const copy = async () => {
    const text = (d.songs as Song[]).filter((s) => s.status === "missing").map((s) => `${s.artist} - ${s.title}`).join("\n");
    try {
      await navigator.clipboard.writeText(text);
      toast({ tone: "success", title: "Copied", body: `${missing} missing song(s), one on each line.` });
    } catch {
      toast({ tone: "error", title: "Couldn't copy", body: "Use Save as CSV instead." });
    }
  };
  const csv = async () => {
    const stores = [...new Set(songs.flatMap((s) => Object.keys(s.links ?? {})))];
    const r = await ask<{ path: string }>("save_csv", {
      name: "Song list",
      head: ["Artist", "Title", "Status", "Your file", ...stores],
      rows: songs.map((s) => [s.artist, s.title, s.status === "have" ? "Have it" : s.status === "unclear" ? "Unclear" : "Missing", s.match ?? "", ...stores.map((x) => s.links?.[x] ?? "")]),
    });
    if (r) toast({ tone: "success", title: "Saved as CSV", body: r.path });
  };
  return (
    <div data-testid="song-matches">
      <div className="grid grid-3" style={{ marginBottom: 14 }}>
        <Stat label="In your library" value={`${d.have} of ${d.songs.length}`} tone="green" />
        <Stat label="Unclear" value={d.unclear} tone={d.unclear ? "amber" : undefined} foot="Close, but not surely the same" />
        <Stat label="Missing" value={missing} />
      </div>
      {d.note && <Callout tone="info">{d.note}</Callout>}
      <div className="row wrap" style={{ marginBottom: 10 }}>
        <div className="segmented" role="radiogroup" aria-label="Which songs">
          {(["all", "missing", "unclear"] as const).map((k) => (
            <button key={k} role="radio" aria-checked={show === k} className={show === k ? "on" : ""} onClick={() => setShow(k)}>
              {k === "all" ? "All" : k === "missing" ? "Missing" : "Unclear"}
            </button>
          ))}
        </div>
        <span className="spacer" />
        {missing > 0 && (
          <button className="btn sm" onClick={copy} data-testid="copy-missing">
            <Copy size={13} /> Copy the missing ones
          </button>
        )}
        <button className="btn sm" onClick={csv} title="The songs shown here, with links for the missing ones" data-testid="songs-csv">
          <Download size={13} /> Save as CSV
        </button>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Song</th>
              <th>Status</th>
              <th>Your file, or where to get it</th>
            </tr>
          </thead>
          <tbody>
            {songs.slice(0, 1000).map((s, i) => (
              <tr key={i}>
                <td>
                  <strong style={{ fontWeight: 600 }}>{s.title}</strong>
                  <span className="muted"> · {s.artist}</span>
                </td>
                <td>
                  <span className={`badge ${s.status === "have" ? "green" : s.status === "unclear" ? "amber" : ""}`} title={s.by ? `Decided by ${s.by}` : undefined}>
                    {s.status === "have" ? "Have it" : s.status === "unclear" ? "Unclear" : "Missing"}
                  </span>
                </td>
                <td className="small">
                  {s.match && <div className="muted">{s.status === "unclear" ? `Maybe ${s.match}` : s.match}</div>}
                  {s.links &&
                    Object.entries(s.links).map(([name, url]) => (
                      <button key={name} className="link" onClick={() => openUrl(url)}>
                        {name}
                      </button>
                    ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function GeminiOption({ on, set }: { on: boolean; set: (v: boolean) => void }) {
  const key = useStore((s) => s.app?.keys.GEMINI_API_KEY.set);
  return <Option title="Let Gemini decide unclear matches" help={key ? "Sends the song names and the closest file names." : "Needs a Gemini API key in Settings."} on={on && !!key} disabled={!key} onChange={set} />;
}

function Working({ names }: { names: string[] }) {
  const task = useStore((s) => s.task);
  return names.includes(task?.name ?? "") ? <Loader2 size={15} className="spin" /> : null;
}

export function SongsPage() {
  const task = useStore((s) => s.task);
  const run = useStore((s) => s.runs["compare_songs"]);
  const facets = useEngine<any>("library_facets", {});
  const [text, setText] = usePersisted("cm.songs.text", "");
  const [gemini, setGemini] = usePersisted("cm.songs.gemini", true);
  const pickFile = async (f?: File) => {
    if (f) setText(await f.text());
  };
  return (
    <div className="page">
      <PageHead icon={<ListChecks size={22} />} title="Compare a song list" sub="Paste a chart, a wish list or a set's tracklist, or open a CSV from Exportify, Rekordbox or Excel. You see which songs you have and where to get the rest." />
      <NeedScan facets={facets.data} />
      <div className="card">
        <textarea className="input mono" rows={9} placeholder={"Artist - Title\nArtist - Title (Remix)"} value={text} onChange={(e) => setText(e.target.value)} aria-label="Song list" data-testid="songs-text" />
        <GeminiOption on={gemini} set={setGemini} />
        <div className="row" style={{ marginTop: 14 }}>
          <button className="btn primary lg" disabled={!!task || !text.trim()} onClick={() => runTask("compare_songs", { text, gemini })} data-testid="songs-run">
            <Working names={["compare_songs"]} /> <Search size={16} /> Compare
          </button>
          <label className="btn">
            Open a text or CSV file
            <input type="file" accept=".txt,.csv,.tsv" hidden onChange={(e) => pickFile(e.target.files?.[0])} />
          </label>
        </div>
      </div>
      {run && (
        <div className="card">
          {run.status === "error" && <Callout tone="error">{run.error}</Callout>}
          <SongMatches run={run} />
        </div>
      )}
    </div>
  );
}

interface Playlists {
  playlists: { id: string; link: string; name: string; crate: string; have: number; total: number }[];
  spotify: boolean;
  redirect: string;
}

export function PlaylistsPage() {
  const task = useStore((s) => s.task);
  const runs = useStore((s) => s.runs);
  const facets = useEngine<any>("library_facets", {});
  const { data, setData } = useEngine<Playlists>("playlists", {});
  const [link, setLink] = useState("");
  const [gemini, setGemini] = usePersisted("cm.playlists.gemini", true);
  const [client, setClient] = useState("");
  const [setup, setSetup] = useState(false);
  const run = [runs["playlist"], runs["playlist:preview"], runs["playlists_refresh"]].filter(Boolean).sort((a, b) => b.startedAt - a.startedAt)[0];
  const spotify = /spotify/i.test(link);
  return (
    <div className="page">
      <PageHead icon={<Link size={22} />} title="Playlist links" sub="Paste a playlist and CrateMate makes a Serato crate of the songs you own, then adds the others once you get them. Only the song list is read; no music is downloaded." />
      <NeedScan facets={facets.data} />
      <div className="card">
        <Field label="Playlist, album or DJ mix link">
          <input className="input mono" value={link} placeholder="https://music.youtube.com/playlist?list=…" onChange={(e) => setLink(e.target.value)} data-testid="playlist-link" />
        </Field>
        <div className="field-help">YouTube and YouTube Music playlists need no account. DJ mixes work when the video's description has a timed tracklist.</div>
        <GeminiOption on={gemini} set={setGemini} />
        {spotify && data && !data.spotify && <Callout action={<a className="btn sm" href="#/songs">Use a CSV</a>}>
          The quickest way for Spotify: save the playlist as CSV with Exportify, then open that file in Compare a song list. Or <button className="link" style={{ margin: 0 }} onClick={() => setSetup(true)}>set up Spotify</button> once, which needs a Premium account.
        </Callout>}
        <div className="row" style={{ marginTop: 14 }}>
          <button className="btn lg" disabled={!!task || !link.trim()} onClick={() => runTask("playlist", { link, gemini, dry_run: true })} data-testid="playlist-preview">
            <Eye size={16} /> Preview
          </button>
          <button className="btn primary lg" disabled={!!task || !link.trim()} onClick={() => runTask("playlist", { link, gemini })} data-testid="playlist-run">
            <Play size={16} /> Make crate
          </button>
          <Working names={["playlist"]} />
        </div>
      </div>
      {run && (
        <div className="card">
          {run.status === "error" && <Callout tone="error">{run.error}</Callout>}
          <SongMatches run={run} />
        </div>
      )}
      {data && data.playlists.length > 0 && (
        <div className="card" data-testid="playlist-list">
          <div className="row">
            <div className="card-title" style={{ margin: 0 }}>
              Your playlists
            </div>
            <span className="spacer" />
            <button className="btn" disabled={!!task} onClick={() => runTask("playlists_refresh", { gemini })}>
              <RefreshCw size={15} /> Read them again
            </button>
          </div>
          {data.playlists.map((p) => (
            <div className="checklist-item" key={p.id}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontWeight: 600 }}>{p.name}</div>
                <div className="small muted ellipsis">{p.crate ? p.crate.replaceAll("%%", " › ") : "No crate yet"}</div>
              </div>
              <span className="badge">
                {p.have} of {p.total}
              </span>
              <button className="btn ghost sm" title="The crate stays in Serato" onClick={async () => setData((await ask<Playlists>("forget_playlist", { id: p.id })) ?? data)}>
                Forget
              </button>
            </div>
          ))}
        </div>
      )}
      <div className="card">
        <div className="row">
          <div>
            <div className="card-title" style={{ margin: 0 }}>
              Spotify {data?.spotify && <span className="badge green">Signed in</span>}
            </div>
            <div className="small muted">Optional, and only worth it for playlists you read again often. A CSV in Compare a song list does the same.</div>
          </div>
          <span className="spacer" />
          {data?.spotify ? (
            <button className="btn" onClick={async () => setData((await ask<Playlists>("spotify_logout")) ?? data)}>
              Sign out
            </button>
          ) : (
            <button className="btn" onClick={() => setSetup(!setup)}>
              {setup ? "Hide" : "Set up"}
            </button>
          )}
        </div>
        {setup && !data?.spotify && (
          <>
            <ol className="steps" style={{ marginTop: 12 }}>
              <li>
                <span>
                  Open{" "}
                  <button className="link" onClick={() => openUrl("https://developer.spotify.com/dashboard")}>
                    Spotify's developer page
                  </button>{" "}
                  and create an app. Spotify asks for a Premium account.
                </span>
              </li>
              <li>
                <span className="selectable">
                  As Redirect URI enter <span className="mono">{data?.redirect}</span>
                </span>
              </li>
              <li>Copy the app's Client ID here and sign in in your browser. CrateMate can only read playlists.</li>
            </ol>
            <div className="row">
              <input className="input mono" placeholder="Client ID" aria-label="Spotify Client ID" value={client} onChange={(e) => setClient(e.target.value)} />
              <button className="btn primary" disabled={!!task || !client.trim()} onClick={() => runTask("spotify_login", { client_id: client })}>
                <Working names={["spotify_login"]} /> Sign in
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

export function WatchPage() {
  const app = useStore((s) => s.app);
  const w = app?.watch;
  const [folder, setFolder] = useState("");
  const folders = w?.folders ?? [];
  const save = async (p: Record<string, unknown>) => {
    if (!(await ask("set_watch", p))) return;
    setFolder("");
    refresh();
  };
  return (
    <div className="page">
      <PageHead icon={<Eye size={22} />} title="Watch folders" sub="CrateMate keeps an eye on your download folders while it's open. New songs are copied into your library and go through Autopilot by themselves: clean names, tags and cue points. Your downloads stay where they are." />
      <div className="cols">
        <div className="card">
          <label className="field-label">Folders to watch</label>
          <div data-testid="watch-folders">
            {folders.map((f) => (
              <div className="checklist-item" key={f}>
                <Eye size={14} color="var(--muted)" />
                <span className="mono ellipsis" style={{ flex: 1 }} title={f}>
                  {f}
                </span>
                <button className="btn ghost sm" onClick={() => save({ folders: folders.filter((x) => x !== f), ...(folders.length === 1 ? { on: false } : {}) })}>
                  Remove
                </button>
              </div>
            ))}
          </div>
          <PathField value={folder} onChange={setFolder} placeholder="C:\Users\you\Downloads" dialogTitle="Folder to watch" testId="watch-folder" />
          <div className="field-help">Songs already in there are not imported; only what arrives from now on.</div>
          {folder.trim() && (
            <button className="btn primary" style={{ marginTop: 10 }} onClick={() => save({ folders: [...folders, folder.trim()], on: true })} data-testid="watch-save">
              {folders.length ? "Watch this one too" : "Watch this folder"}
            </button>
          )}
          <div style={{ marginTop: 14 }}>
            <Option title="Watch for new songs" help="Checked every 20 seconds while CrateMate is open. Unfinished downloads, and files still being copied, are left alone." on={!!w?.on} disabled={!folders.length} onChange={(on) => save({ on })} />
          </div>
        </div>
      </div>
    </div>
  );
}

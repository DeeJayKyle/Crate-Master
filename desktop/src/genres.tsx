// Settings → Genres & countries: which genres exist, where they are from, other names
// for them, the rules that tell them apart, and the artists whose country nobody knows yet.
import { useMemo, useState } from "react";
import { ChevronRight, Eye, Globe, ListMusic, Plus, SlidersHorizontal, RotateCcw, Search, X } from "lucide-react";
import { askFirst } from "./ask";
import { PageHead, usePersisted } from "./pages";
import { RunResults } from "./results";
import { runTask, useStore } from "./store";
import { ask, useEngine } from "./tracks";

interface World {
  tree: Record<string, string[]>;
  aliases: Record<string, string>;
  exceptions: string[];
  grouping: "country_genre" | "flat_genre" | "both";
  default: boolean;
  regions: Record<string, string>;
  countries: { name: string; word: string; region: string }[];
  bases: string[];
  unknown: { artist: string; paths: string[]; genres: string[] }[];
}
const GROUPING: [World["grouping"], string, string][] = [
  ["country_genre", "Country › Genre", "Genres › Uganda › Ugandan Dancehall"],
  ["flat_genre", "Genre only", "Genres › Ugandan Dancehall"],
  ["both", "Both", "The countries, and one crate per family such as Genres › All Dancehall"],
];

/** A field and a button; Enter adds too. */
function Add({ placeholder, onAdd, list, label, testId }: { placeholder: string; onAdd: (v: string) => void; list?: string; label: string; testId?: string }) {
  const [v, setV] = useState("");
  const go = () => {
    if (v.trim()) onAdd(v.trim());
    setV("");
  };
  return (
    <span className="row" style={{ gap: 6 }}>
      <input className="input sm" style={{ width: 190 }} placeholder={placeholder} aria-label={label} list={list} value={v} onChange={(e) => setV(e.target.value)} onKeyDown={(e) => e.key === "Enter" && go()} data-testid={testId} />
      <button className="btn sm" disabled={!v.trim()} onClick={go}>
        <Plus size={13} /> {label}
      </button>
    </span>
  );
}

type Part = "countries" | "rules" | "names";
const PARTS: [Part, string][] = [["countries", "Countries"], ["rules", "Rules"], ["names", "Other names"]];

export function GenresPage() {
  const { data, setData } = useEngine<World>("genre_world", {});
  const [q, setQ] = useState("");
  const [region, setRegion] = useState("");
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [alias, setAlias] = useState("");
  const [part, setPart] = usePersisted<Part>("cm.genres.part", "countries");
  const set = async (change: Partial<World> & { reset?: boolean }) => {
    const d = await ask<World>("genre_world", { set: change });
    if (d) setData(d);
  };
  const rows = useMemo(() => {
    if (!data) return [];
    const w = q.trim().toLowerCase();
    return Object.entries(data.tree)
      .filter(([c, g]) => (!region || data.regions[c] === region) && (!w || c.toLowerCase().includes(w) || g.some((x) => x.toLowerCase().includes(w))))
      .sort((a, b) => a[0].localeCompare(b[0]));
  }, [data, q, region]);
  if (!data) return <PageHead icon={<Globe size={22} />} title="Genres & countries" sub="Reading…" />;
  const tree = (country: string, genres: string[] | null) => {
    const next = { ...data.tree };
    if (genres) next[country] = genres;
    else delete next[country];
    set({ tree: next });
  };
  const genres = [...new Set(Object.values(data.tree).flat())].sort();
  const grouping = GROUPING.find((g) => g[0] === data.grouping)!;
  return (
    <>
      <PageHead icon={<Globe size={22} />} title="Genres & countries" sub="Tags only get genres from this list, with the artist's country in front: Ugandan Dancehall, Naija Afrobeat, UK Drill." />
      <div className="segmented" role="tablist" aria-label="Genres & countries" style={{ marginBottom: 16 }}>
        {PARTS.map(([v, label]) => (
          <button key={v} role="tab" aria-selected={part === v} className={part === v ? "on" : ""} onClick={() => setPart(v)} data-testid={`genres-${v}`}>
            {label}
          </button>
        ))}
      </div>

      {part === "countries" && (
      <>
      <div className="card" style={{ marginTop: 0 }}>
        <div className="option">
          <div className="option-text">
            <div className="option-title">Genre crates in Serato</div>
            <div className="option-help mono">{grouping[2]}</div>
          </div>
          <div className="segmented" role="radiogroup" aria-label="Genre crates in Serato">
            {GROUPING.map(([v, label]) => (
              <button key={v} role="radio" aria-checked={data.grouping === v} className={data.grouping === v ? "on" : ""} onClick={() => set({ grouping: v })} data-testid={`grouping-${v}`}>
                {label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {data.unknown.length > 0 && <Unknown world={data} />}

      <div className="card" data-testid="genres">
        <div className="row wrap">
          <div className="card-title" style={{ margin: 0 }}>
            <ListMusic size={16} /> Countries and their genres
          </div>
          <span className="small muted">
            {Object.keys(data.tree).length} countries, {genres.length} genres
          </span>
          <span className="spacer" />
          {!data.default && (
            <button className="btn ghost sm" onClick={() => set({ reset: true })} title="Back to the built-in countries, genres and other names">
              <RotateCcw size={14} /> Reset
            </button>
          )}
        </div>
        <div className="row wrap" style={{ margin: "12px 0" }}>
          <div className="search">
            <Search size={15} />
            <input className="input" data-search placeholder="Search a country or genre…" aria-label="Search genres" value={q} onChange={(e) => setQ(e.target.value)} data-testid="genre-search" />
          </div>
          <select className="input" style={{ width: 170 }} aria-label="Part of the world" value={region} onChange={(e) => setRegion(e.target.value)}>
            <option value="">The whole world</option>
            {[...new Set(Object.values(data.regions))].sort().map((r) => (
              <option key={r}>{r}</option>
            ))}
          </select>
          <Add label="Add country" placeholder="Zambia" list="all-countries" testId="country-add" onAdd={(c) => { if (!data.tree[c]) tree(c, []); setQ(""); setRegion(""); setOpen(new Set([...open, c])); }} />
          <datalist id="all-countries">
            {data.countries.filter((c) => !data.tree[c.name]).map((c) => (
              <option key={c.name} value={c.name} />
            ))}
          </datalist>
        </div>
        <div className="countries">
          {rows.map(([country, list]) => {
            const on = open.has(country) || (!!q.trim() && rows.length < 6);
            const word = data.countries.find((c) => c.name === country)?.word ?? country;
            return (
              <section key={country} data-testid="country">
                <button className="country" aria-expanded={on} onClick={() => setOpen(new Set(on ? [...open].filter((x) => x !== country) : [...open, country]))}>
                  <ChevronRight size={14} className={`twist ${on ? "open" : ""}`} />
                  <strong>{country}</strong>
                  <span className="small muted ellipsis">{on ? data.regions[country] : list.join(", ") || "No genres yet"}</span>
                  <span className="small muted num">{list.length}</span>
                </button>
                {on && (
                  <div className="chips" style={{ padding: "4px 12px 14px 34px" }}>
                    {list.map((g) => (
                      <span className="chip" key={g}>
                        {g}
                        <button aria-label={`Remove ${g}`} onClick={() => tree(country, list.filter((x) => x !== g))}>
                          <X size={12} />
                        </button>
                      </span>
                    ))}
                    <Add label="Add subgenre" placeholder={`${word} House`} onAdd={(g) => !list.some((x) => x.toLowerCase() === g.toLowerCase()) && tree(country, [...list, g])} testId="subgenre-add" />
                    <button className="btn ghost sm" onClick={async () => (await askFirst({ title: `Remove ${country} and its ${list.length} genre(s)?`, yes: "Remove", danger: true, body: "New tags won't use them any more. Songs that have them keep them. “Reset” brings the built-in countries back." })) && tree(country, null)}>
                      Remove {country}
                    </button>
                  </div>
                )}
              </section>
            );
          })}
          {!rows.length && <div className="small muted" style={{ padding: 14 }}>Nothing found</div>}
        </div>
      </div>

      </>
      )}

      {part === "rules" && <Rules />}

      {part === "names" && (
      <div className="grid grid-2">
        <div className="card" style={{ marginTop: 0 }} data-testid="aliases">
          <div className="card-title">Other names</div>
          <div className="card-sub">Your own spellings, next to the thousands CrateMate knows already (dnb, Afro-Pop, UG Dancehall…).</div>
          {Object.entries(data.aliases).map(([from, to]) => (
            <div className="checklist-item" key={from}>
              <span style={{ flex: 1 }}>
                {from} <span className="muted">→</span> <strong>{to}</strong>
              </span>
              <button className="btn ghost sm icon" aria-label={`Remove ${from}`} onClick={() => set({ aliases: Object.fromEntries(Object.entries(data.aliases).filter(([k]) => k !== from)) })}>
                <X size={13} />
              </button>
            </div>
          ))}
          <div className="row wrap" style={{ marginTop: 10 }}>
            <input className="input sm" style={{ width: 150 }} placeholder="Band music" aria-label="Another name" value={alias} onChange={(e) => setAlias(e.target.value)} data-testid="alias-from" />
            <span className="muted">→</span>
            <Add label="Add alias" placeholder="Kadongo Kamu" list="all-genres" testId="alias-to" onAdd={(to) => { if (alias.trim()) set({ aliases: { ...data.aliases, [alias.trim()]: to } }); setAlias(""); }} />
          </div>
        </div>
        <div className="card" style={{ marginTop: 0 }} data-testid="exceptions">
          <div className="card-title">Never with a country</div>
          <div className="card-sub">These genres stay as they are, wherever the artist is from.</div>
          <div className="chips">
            {data.exceptions.map((g) => (
              <span className="chip" key={g}>
                {g}
                <button aria-label={`Remove ${g}`} onClick={() => set({ exceptions: data.exceptions.filter((x) => x !== g) })}>
                  <X size={12} />
                </button>
              </span>
            ))}
            <Add label="Add exception" placeholder="Techno" list="all-genres" testId="exception-add" onAdd={(g) => set({ exceptions: [...data.exceptions, g] })} />
          </div>
        </div>
      </div>
      )}
      <datalist id="all-genres">
        {[...new Set([...data.bases, ...genres])].map((g) => (
          <option key={g} value={g} />
        ))}
      </datalist>
    </>
  );
}

/** Artists with a genre but no country: choose one, and all their songs follow. */
function Unknown({ world }: { world: World }) {
  const task = useStore((s) => s.task);
  const run = useStore((s) => s.runs["link_countries:preview"]);
  const [all, setAll] = useState(false);
  const shown = all ? world.unknown : world.unknown.slice(0, 8);
  const link = (country: string, paths: string[]) => runTask("link_countries", { country, paths });
  return (
    <div className="card" data-testid="unknown-artists">
      <div className="row wrap">
        <div className="card-title" style={{ margin: 0 }}>
          Where are these artists from?
        </div>
        <span className="spacer" />
        <button className="btn sm" disabled={!!task} onClick={() => runTask("link_countries", { dry_run: true })}>
          <Eye size={13} /> Preview known ones
        </button>
        <button className="btn sm" disabled={!!task} onClick={() => runTask("link_countries")} title="Writes the country into every genre whose artist is known. Nothing is looked up online." data-testid="link-known">
          Fill in known ones
        </button>
      </div>
      <div className="card-sub">Their genre doesn't say a country and nobody could find one. Choose it and all their songs are tagged and move to the right crates.</div>
      {run && run.status === "done" && <RunResults run={run} />}
      {shown.map((a) => (
        <div className="checklist-item" key={a.artist}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <strong>{a.artist}</strong> <span className="small muted">{a.paths.length} song(s) · {a.genres.join(", ")}</span>
          </div>
          <select className="input sm" value="" aria-label={`Country of ${a.artist}`} disabled={!!task} onChange={(e) => link(e.target.value, a.paths)} data-testid="artist-country">
            <option value="">Choose a country…</option>
            {world.countries
              .slice()
              .sort((x, y) => x.name.localeCompare(y.name))
              .map((c) => (
                <option key={c.name}>{c.name}</option>
              ))}
          </select>
        </div>
      ))}
      {world.unknown.length > 8 && (
        <button className="link" style={{ marginTop: 10 }} onClick={() => setAll(!all)}>
          {all ? "Fewer" : `All ${world.unknown.length} artists`}
        </button>
      )}
    </div>
  );
}

interface Rule {
  genre: string;
  country: string;
  keywords: string[];
  seed_artists: string[];
  changed: boolean;
  builtin: boolean;
}
interface RuleBook {
  rules: Rule[];
  default: boolean;
  countries: string[];
}

/** Words or artists as chips; what is typed may hold several, with commas. */
function Words({ title, help, items, placeholder, onChange, testId }: { title: string; help: string; items: string[]; placeholder: string; onChange: (v: string[]) => void; testId: string }) {
  const add = (v: string) => {
    const more = v.split(",").map((x) => x.trim()).filter((x) => x && !items.some((y) => y.toLowerCase() === x.toLowerCase()));
    if (more.length) onChange([...items, ...more]);
  };
  return (
    <div style={{ marginTop: 10 }}>
      <div style={{ fontWeight: 600 }}>
        {title} <span className="small muted" style={{ fontWeight: 400 }}>{help}</span>
      </div>
      <div className="chips" style={{ marginTop: 6 }}>
        {items.map((x) => (
          <span className="chip" key={x}>
            {x}
            <button aria-label={`Remove ${x}`} onClick={() => onChange(items.filter((y) => y !== x))}>
              <X size={12} />
            </button>
          </span>
        ))}
        <Add label={`Add ${title.toLowerCase()}`} placeholder={placeholder} onAdd={add} testId={testId} />
      </div>
    </div>
  );
}

/** What tells each genre: words in titles and tags, artists who stand for it, and its country. */
function Rules() {
  const { data, setData } = useEngine<RuleBook>("genre_rules", {});
  const [q, setQ] = useState("");
  const [open, setOpen] = useState("");
  if (!data) return null;
  const send = async (change: Record<string, unknown>) => {
    const d = await ask<RuleBook>("genre_rules", change);
    if (d) setData(d);
    return !!d;
  };
  const save = (r: Rule, change: Partial<Rule>) => {
    const { country, keywords, seed_artists } = { ...r, ...change };
    return send({ set: { [r.genre]: { country, keywords, seed_artists } } });
  };
  const w = q.trim().toLowerCase();
  const rows = data.rules.filter((r) => !w || [r.genre, r.country, ...r.keywords, ...r.seed_artists].some((x) => x.toLowerCase().includes(w)));
  return (
    <div className="card" data-testid="genre-rules">
      <div className="row wrap">
        <div className="card-title" style={{ margin: 0 }}>
          <SlidersHorizontal size={16} /> Genre rules
        </div>
        <span className="small muted">{data.rules.length} genres</span>
        <span className="spacer" />
        {!data.default && (
          <button className="btn ghost sm" onClick={() => send({ reset: true })} title="Back to the built-in rules">
            <RotateCcw size={14} /> Reset
          </button>
        )}
      </div>
      <div className="card-sub">Gemini gets the rules that fit a song: by a keyword in its name or video tags, by its artist, or by the artist's country.</div>
      <div className="row wrap" style={{ marginBottom: 12 }}>
        <div className="search">
          <Search size={15} />
          <input className="input" placeholder="Search a genre, word or artist…" aria-label="Search genre rules" value={q} onChange={(e) => setQ(e.target.value)} data-testid="rule-search" />
        </div>
        <Add
          label="Add rule"
          placeholder="Zed Beats"
          list="all-genres"
          testId="rule-add"
          onAdd={async (g) => {
            const known = data.rules.find((r) => r.genre.toLowerCase() === g.toLowerCase());
            if (known || (await send({ set: { [g]: { country: "", keywords: [], seed_artists: [] } } }))) {
              setOpen(known?.genre ?? g);
              setQ("");
            }
          }}
        />
      </div>
      <div className="countries">
        {rows.map((r) => {
          const on = open === r.genre;
          return (
            <section key={r.genre} data-testid="rule">
              <button className="country" aria-expanded={on} onClick={() => setOpen(on ? "" : r.genre)}>
                <ChevronRight size={14} className={`twist ${on ? "open" : ""}`} />
                <strong>{r.genre}</strong>
                <span className="small muted ellipsis">{on ? "" : [...r.keywords, ...r.seed_artists].join(", ") || "No keywords or artists yet"}</span>
                <span className="small muted">{r.changed ? "changed" : r.country}</span>
              </button>
              {on && (
                <div style={{ padding: "4px 12px 14px 34px" }}>
                  <label className="row" style={{ gap: 8 }}>
                    <span style={{ fontWeight: 600 }}>Country</span>
                    <select className="input sm" style={{ width: 190 }} value={r.country} onChange={(e) => save(r, { country: e.target.value })} data-testid="rule-country">
                      <option value="">Any country</option>
                      {data.countries.map((c) => (
                        <option key={c}>{c}</option>
                      ))}
                    </select>
                  </label>
                  <Words title="Keywords" help="words in a title, a genre or video tags" items={r.keywords} placeholder="log drum" onChange={(keywords) => save(r, { keywords })} testId="rule-keyword" />
                  <Words title="Artists" help="who stand for this genre" items={r.seed_artists} placeholder="Kabza De Small" onChange={(seed_artists) => save(r, { seed_artists })} testId="rule-artist" />
                  <button className="btn ghost sm" style={{ marginTop: 10 }} onClick={() => send({ remove: r.genre })}>
                    Remove this rule
                  </button>
                </div>
              )}
            </section>
          );
        })}
        {!rows.length && <div className="small muted" style={{ padding: 14 }}>Nothing found</div>}
      </div>
    </div>
  );
}

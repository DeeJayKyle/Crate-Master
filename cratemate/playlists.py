"""Song lists, playlist links and Spotify."""

import base64
import hashlib
import json
import os
import re
import time
import unicodedata
from pathlib import Path


from .core import (
    _many,
    requests,
    CONFIG_DIR, C_GREEN, C_RESET, C_YELLOW, GEMINI_API_KEY, IS_WINDOWS, _clean_path_input,
    _end_progress, _report, _start_progress, get_library_dir, load_config, parse_library_filename,
    save_config,
)
from .undo import _save_undo
from .db import _db
from .taggers import (
    _YT_OFFICIAL, _YT_TITLE_JUNK, _artist_tokens, _gemini_json, _title_similarity, _ytmusic_client,
    strip_version_info,
)
from .dj_export import export_serato_crates

# ── SONG LISTS & PLAYLIST LINKS ─────────────────────────────────────────────

STORES = {"Beatport": "https://www.beatport.com/search?q=",
          "Bandcamp": "https://bandcamp.com/search?q=",
          "Traxsource": "https://www.traxsource.com/search?term=",
          "Apple Music": "https://music.apple.com/search?term="}


def store_links(artist: str, title: str) -> dict[str, str]:
    from urllib.parse import quote_plus
    q = quote_plus(f"{artist} {title}".strip())
    return {name: url + q for name, url in STORES.items()}


_STAMP = r"[\[(]?(?:\d{1,2}:)?\d{1,3}:\d{2}[\])]?"


def _split_song(text: str) -> tuple[str, str] | None:
    """"01. Artist - Title" → (artist, title); None when it's no song."""
    text = re.sub(r"https?://\S+", "", text).strip().strip('"')
    text = re.sub(r"^\s*(?:\d{1,3}[.)]\s+|[•*#]\s*)", "", text)
    text = re.sub(rf"^{_STAMP}\s*[-–—|]?\s*|\s*[-–—|]?\s*{_STAMP}$", "", text).strip()
    text = re.sub(r"^\d{1,3}[.)]\s+", "", text)
    parts = re.split(r"\s+[-–—]\s+", text, maxsplit=1)
    if len(parts) != 2 or not all(p.strip() for p in parts):
        return None
    if re.fullmatch(r"(?:id|unknown)\??", parts[0].strip(), re.I) and \
            re.fullmatch(r"(?:id|unknown)\??", parts[1].strip(), re.I):
        return None
    return parts[0].strip(), parts[1].strip()


def parse_song_list(text: str) -> list[tuple[str, str]]:
    """Songs from pasted lines or CSV text (Exportify, Rekordbox, Excel...)."""
    import csv
    text = text.lstrip("\ufeff").strip()
    songs: list[tuple[str, str]] = []
    first = text.split("\n", 1)[0].lower()
    if re.search(r"artist", first) and re.search(r"title|track|song|name", first) and \
            re.search(r"[,;\t]", first):
        sep = max(",;\t", key=first.count)
        rows = csv.reader(text.splitlines(), delimiter=sep)
        head = [h.strip().lower() for h in next(rows)]
        a = next(i for i, h in enumerate(head) if "artist" in h and "uri" not in h)
        t = next((i for i, h in enumerate(head) if h in ("title", "track name", "track title",
                                                         "song", "name", "track", "song name")), None)
        if t is None:
            raise ValueError("The list has no title column.")
        for r in rows:
            if len(r) > max(a, t) and r[t].strip():
                songs.append((r[a].strip().replace(";", ", "), r[t].strip()))
    else:
        songs = [s for line in text.splitlines() if (s := _split_song(line))]
    seen, out = set(), []
    for s in songs:
        k = (s[0].lower(), s[1].lower())
        if k not in seen:
            seen.add(k)
            out.append(s)
    return out


def _song_norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()


def _song_version(title: str) -> str:
    """The version that makes it another recording: "skrillex remix" or ""."""
    m = re.findall(r"[\[(]([^\])]+)[\])]|\s-\s([^-]+)$", title or "")
    for a, b in m:
        v = _song_norm(a or b)
        if re.search(r"\b(remix|rmx|edit|bootleg|flip|rework|vip|dub|mix|live|acoustic|instrumental"
                     r"|remaster\w*|version)\b", v):
            return "" if re.fullmatch(
                r"(original|extended|radio|club|full|main|album|\d{4}|clean|dirty)?\s*"
                r"(mix|edit|version|remaster\w*)( \d{4})?", v) else v
    return ""


def match_songs(songs: list[tuple[str, str]], use_gemini: bool = False) -> list[dict]:
    """Find each song in the library: status "have", "unclear" or "missing"."""
    with _db() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT path,artist,title,name,bitrate FROM tracks WHERE missing=0")]
    if not rows:
        raise ValueError("Scan your library first.")
    by_title: dict[str, list[dict]] = {}
    by_word: dict[str, set[int]] = {}
    for i, r in enumerate(rows):
        r["base"] = _song_norm(strip_version_info(r["title"] or ""))
        r["ver"] = _song_version(r["title"]) or _song_version(
            f"({parse_library_filename(r['name'])[2]})")
        r["who"] = {_song_norm(x) for x in _artist_tokens(r["artist"] or "")}
        by_title.setdefault(r["base"], []).append(r)
        for w in {w[:3] for w in r["base"].split()}:
            by_word.setdefault(w, set()).add(i)
    out, unclear = [], []
    for artist, title in songs:
        base, ver = _song_norm(strip_version_info(title)), _song_version(title)
        who = {_song_norm(x) for x in _artist_tokens(artist)}
        item = {"artist": artist, "title": title, "status": "missing", "path": "", "match": ""}
        out.append(item)
        same = [r for r in by_title.get(base, []) if r["who"] & who]
        exact = [r for r in same if r["ver"] == ver]
        if exact:
            best = max(exact, key=lambda r: r["bitrate"] or 0)
            item.update(status="have", path=best["path"], match=best["name"])
            continue
        near = same
        if not near:
            ids: dict[int, int] = {}
            for w in {w[:3] for w in base.split()}:
                for i in by_word.get(w, ()):
                    ids[i] = ids.get(i, 0) + 1
            scored = []
            for i in sorted(ids, key=lambda k: -ids[k])[:500]:
                r = rows[i]
                t = _title_similarity(base, r["base"])
                a = max((_title_similarity(x, y) for x in who for y in r["who"]), default=0)
                if t >= 0.6 and a >= 0.6 and t + a >= 1.5:
                    scored.append((t + a, i))
            near = [rows[i] for _, i in sorted(scored, reverse=True)[:4]]
            if near and max(scored)[0] >= 1.9 and near[0]["ver"] == ver:
                item.update(status="have", path=near[0]["path"], match=near[0]["name"])
                continue
        if near:
            item.update(status="unclear", path=near[0]["path"], match=near[0]["name"])
            unclear.append((item, near[:4]))
    if unclear and use_gemini and GEMINI_API_KEY:
        _gemini_match(unclear)
    for item in out:
        if item["status"] != "have":
            item["links"] = store_links(item["artist"], item["title"])
    return out


def _gemini_match(unclear: list) -> None:
    """Let Gemini decide which close matches are the same recording."""
    print(f"  Looking up {_many(len(unclear), 'unclear match')} online...")
    for i in range(0, len(unclear), 40):
        batch = unclear[i:i + 40]
        ask = [{"song": f"{it['artist']} - {it['title']}", "files": [r["name"] for r in near]}
               for it, near in batch]
        try:
            got = _gemini_json(
                "For each song, say which file is the same recording. A different remix, live "
                "or cover version is NOT the same; 'Original Mix', 'Extended Mix' and 'Radio "
                "Edit' of one song ARE. Spelling may differ. Answer a JSON list of numbers, one "
                "per song: the file's position starting at 1, or 0 for none.\n" + json.dumps(ask))
        except ValueError as e:
            print(f"    {C_YELLOW}{e}{C_RESET}")
            return
        if not isinstance(got, list) or len(got) != len(batch):
            continue
        for (it, near), n in zip(batch, got):
            if isinstance(n, int) and 1 <= n <= len(near):
                it.update(status="have", path=near[n - 1]["path"], match=near[n - 1]["name"],
                          by="Gemini")
            elif n == 0:
                it.update(status="missing", path="", match="", by="Gemini")


def _report_matches(name: str, items: list[dict], **extra) -> None:
    have = sum(x["status"] == "have" for x in items)
    unclear = sum(x["status"] == "unclear" for x in items)
    print(f"  {name}: {have} of {len(items)} in your library, {unclear} unclear, "
          f"{len(items) - have - unclear} missing")
    _report("song_matches", name=name, songs=items, have=have, unclear=unclear, **extra)


def compare_song_list(text: str = "", file: str = "", use_gemini: bool = False) -> list[dict]:
    """Which songs of a list are in the library. Only reads."""
    if file:
        p = Path(os.path.expanduser(_clean_path_input(file)))
        if not p.is_file() or p.suffix.lower() not in (".txt", ".csv", ".tsv", ".m3u", ".m3u8"):
            raise ValueError("Choose a text or CSV file.")
        raw = p.read_bytes()
        text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace")
        if p.suffix.lower().startswith(".m3u"):
            text = "\n".join(re.sub(r"^#EXTINF:[^,]*,", "", x) if x.startswith("#EXTINF") else ""
                             for x in text.splitlines())
    songs = parse_song_list(text)
    if not songs:
        raise ValueError("No songs found. Use one “Artist - Title” per line, or a CSV with "
                         "Artist and Title columns.")
    items = match_songs(songs, use_gemini)
    _report_matches("Song list", items)
    return items


def parse_playlist_link(link: str) -> tuple[str, str, str]:
    """(service, kind, id) of a Spotify or YouTube link."""
    from urllib.parse import parse_qs, urlparse
    link = link.strip()
    m = re.fullmatch(r"spotify:(playlist|album):(\w{10,40})", link)
    if m:
        return "spotify", m[1], m[2]
    u = urlparse(link if "://" in link else "https://" + link)
    host = (u.hostname or "").lower()
    if host in ("open.spotify.com", "play.spotify.com"):
        m = re.search(r"/(playlist|album)/(\w{10,40})", u.path)
        if m:
            return "spotify", m[1], m[2]
    if host in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"):
        q = parse_qs(u.query)
        lst = (q.get("list") or [""])[0]
        if re.fullmatch(r"[\w-]{10,80}", lst) and not lst.startswith("RD"):
            return "youtube", "playlist", lst
        m = re.fullmatch(r"/(?:live/|shorts/)?([\w-]{11})", u.path)
        vid = (q.get("v") or [m[1] if m and u.path != "/watch" else ""])[0]
        if re.fullmatch(r"[\w-]{11}", vid):
            return "youtube", "mix", vid
    raise ValueError("Paste a Spotify playlist or album, a YouTube or YouTube Music playlist, "
                     "or a YouTube DJ mix.")


def parse_mix_tracklist(text: str) -> list[tuple[str, str]]:
    """The timestamped "12:34 Artist - Title" lines of a mix's description."""
    out = []
    for line in text.splitlines():
        if re.search(rf"(?:^|\s){_STAMP}(?:\s|$)", line.strip()) and (s := _split_song(line)):
            out.append(s)
    return out


def read_playlist(link: str) -> tuple[str, list[tuple[str, str]]]:
    """A playlist's name and songs. Only the song list is read, no audio."""
    service, kind, pid = parse_playlist_link(link)
    if service == "spotify":
        return _spotify_playlist(kind, pid)
    yt = _ytmusic_client()
    if yt is None:
        raise ValueError("YouTube Music isn't available right now.")
    try:
        if kind == "mix":
            v = (yt.get_song(pid) or {}).get("videoDetails") or {}
            songs = parse_mix_tracklist(v.get("shortDescription") or "")
            if not songs:
                raise ValueError("No tracklist found: the video's description has no "
                                 "“12:34 Artist - Title” lines. Paste the tracklist into "
                                 "Compare a song list instead.")
            return v.get("title") or "DJ mix", songs
        p = yt.get_playlist(pid, limit=None) or {}
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001 — ytmusicapi raises many kinds
        raise ValueError(f"YouTube couldn't open that link (is it public?): {str(e)[:100]}") from None
    songs = []
    for t in p.get("tracks") or []:
        title = _YT_TITLE_JUNK.sub("", t.get("title") or "").strip()
        who = ", ".join(a.get("name", "") for a in t.get("artists") or [] if a.get("name"))
        if t.get("videoType") not in _YT_OFFICIAL and (s := _split_song(title)):
            songs.append(s)
        elif title and who:
            songs.append((re.sub(r"\s+-\s+Topic$", "", who), title))
    if not songs:
        raise ValueError("That playlist is empty or private.")
    return p.get("title") or "YouTube playlist", songs


# ── Spotify (the user's own Spotify app; sign-in with PKCE, no secret) ──

SPOTIFY_FILE = CONFIG_DIR / "spotify.json"
SPOTIFY_REDIRECT = "http://127.0.0.1:8898/callback"


def _spotify_state() -> dict:
    try:
        d = json.loads(SPOTIFY_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_spotify(d: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    SPOTIFY_FILE.write_text(json.dumps(d), encoding="utf-8")
    if not IS_WINDOWS:
        SPOTIFY_FILE.chmod(0o600)


def spotify_sign_out() -> None:
    SPOTIFY_FILE.unlink(missing_ok=True)


def spotify_sign_in(client_id: str) -> None:
    """Open the browser for Spotify's own sign-in page and wait for it."""
    import http.server
    import secrets
    import webbrowser
    from urllib.parse import parse_qs, urlencode, urlparse
    client_id = client_id.strip()
    if not re.fullmatch(r"[0-9a-f]{32}", client_id):
        raise ValueError("A Spotify Client ID is 32 letters and digits.")
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(16)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    answer: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            ok = u.path == "/callback" and q.get("state") == state
            if ok:
                answer.update(q)
            self.send_response(200 if ok else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("You can close this tab and go back to CrateMate.".encode()
                             if ok else b"")

        def log_message(self, *a):
            pass

    try:
        server = http.server.HTTPServer(("127.0.0.1", 8898), Handler)
    except OSError:
        raise ValueError("Port 8898 is in use, so Spotify can't answer. Try again later.") from None
    with server:
        server.timeout = 1
        webbrowser.open("https://accounts.spotify.com/authorize?" + urlencode({
            "client_id": client_id, "response_type": "code", "redirect_uri": SPOTIFY_REDIRECT,
            "scope": "playlist-read-private playlist-read-collaborative", "state": state,
            "code_challenge_method": "S256", "code_challenge": challenge}))
        print("  Waiting for you to sign in to Spotify in your browser...")
        progress = _start_progress(180, "Waiting for Spotify")
        try:
            for i in range(180):
                progress.update(i)  # also notices Cancel
                server.handle_request()
                if answer:
                    break
        finally:
            _end_progress(progress)
    if "code" not in answer:
        raise ValueError("Spotify sign-in wasn't completed.")
    _spotify_token({"grant_type": "authorization_code", "code": answer["code"],
                    "redirect_uri": SPOTIFY_REDIRECT, "client_id": client_id,
                    "code_verifier": verifier}, client_id)
    print(f"  {C_GREEN}Signed in to Spotify{C_RESET}")


def _spotify_token(form: dict, client_id: str) -> str:
    try:
        r = requests.post("https://accounts.spotify.com/api/token", data=form, timeout=20)
    except requests.RequestException:
        raise ValueError("Spotify can't be reached.") from None
    if r.status_code != 200:
        raise ValueError("Spotify refused the sign-in. Sign in again under Playlist links.")
    d = r.json()
    _save_spotify({"client_id": client_id, "access": d["access_token"],
                   "refresh": d.get("refresh_token") or form.get("refresh_token", ""),
                   "until": time.time() + int(d.get("expires_in", 3600)) - 60})
    return d["access_token"]


def _spotify_playlist(kind: str, pid: str) -> tuple[str, list[tuple[str, str]]]:
    s = _spotify_state()
    if not s.get("refresh"):
        raise ValueError("Sign in to Spotify first (Playlist links). Or export the playlist as "
                         "CSV and use Compare a song list.")
    token = s["access"] if s.get("until", 0) > time.time() else _spotify_token(
        {"grant_type": "refresh_token", "refresh_token": s["refresh"],
         "client_id": s["client_id"]}, s["client_id"])

    def get(url: str) -> dict:
        try:
            r = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=20)
        except requests.RequestException:
            raise ValueError("Spotify can't be reached.") from None
        if r.status_code in (403, 404):
            raise ValueError("Spotify doesn't let your app read this list (a private list, one of "
                             "Spotify's own, or no Premium). Export it as CSV and use Compare a "
                             "song list.")
        if r.status_code != 200:
            raise ValueError(f"Spotify answered with an error ({r.status_code}).")
        return r.json()
    base = "https://api.spotify.com/v1"
    head = get(f"{base}/{kind}s/{pid}")
    url = f"{base}/playlists/{pid}/items?limit=50" if kind == "playlist" else \
        f"{base}/albums/{pid}/tracks?limit=50"
    songs = []
    for _ in range(200):
        page = get(url)
        for it in page.get("items") or []:
            t = (it.get("item") or it.get("track")) if kind == "playlist" else it
            if isinstance(t, dict) and t.get("name") and t.get("artists"):
                songs.append((", ".join(a["name"] for a in t["artists"]), t["name"]))
        url = page.get("next") or ""
        if not url.startswith(base + "/"):
            break
    if not songs:
        raise ValueError("That list has no songs CrateMate can read.")
    return head.get("name") or "Spotify playlist", songs


def get_playlists() -> list[dict]:
    p = load_config().get("playlists")
    return p if isinstance(p, list) else []


def _save_playlist(entry: dict) -> None:
    config = load_config()
    rest = [p for p in get_playlists() if p["id"] != entry["id"]]
    config["playlists"] = sorted([*rest, entry], key=lambda p: p["name"].lower())
    save_config(config)


def forget_playlist(pid: str) -> list[dict]:
    """Stop following a playlist. Its Serato crate stays."""
    config = load_config()
    config["playlists"] = [p for p in get_playlists() if p["id"] != pid]
    save_config(config)
    return get_playlists()


def import_playlist(link: str, dry_run: bool = False, use_gemini: bool = False,
                    crate: bool = True) -> dict:
    """Read a playlist link, find its songs and put them in a Serato crate."""
    pid = ":".join(parse_playlist_link(link))
    name, songs = read_playlist(link)
    saved = next((p for p in get_playlists() if p["id"] == pid), None)
    entry = {"id": pid, "link": link.strip(), "name": name,
             "songs": [list(s) for s in songs], "crate": (saved or {}).get("crate", "")}
    return _playlist_to_crate(entry, dry_run, use_gemini, crate)


def _playlist_to_crate(entry: dict, dry_run: bool, use_gemini: bool, crate: bool) -> dict:
    items = match_songs([tuple(s) for s in entry["songs"]], use_gemini)
    have = [x for x in items if x["status"] == "have"]
    entry.update(have=len(have), total=len(items), at=int(time.time()))
    note = ""
    if crate and have:
        if not entry["crate"]:
            safe = re.sub(r'[<>:"/\\|?*%\x00-\x1f]', " ", entry["name"])
            entry["crate"] = "Playlists%%" + (re.sub(r"\s+", " ", safe).strip(" .")[:80] or "Playlist")
        undo: list[dict] = []
        try:
            plan = export_serato_crates({entry["crate"]: [Path(x["path"]) for x in have]},
                                        get_library_dir(), dry_run, undo)
            added = sum(c["added"] for c in plan)
            note = (f"{_many(added, 'song')} {'would be added' if dry_run else 'added'} to the Serato "
                    f"crate {entry['crate'].replace('%%', ' › ')}")
        except ValueError as e:
            note = str(e)
        finally:
            _save_undo(f"Playlist crate {entry['name']}"[:80], undo)
        print(f"  {note}")
    if not dry_run:
        _save_playlist(entry)
    _report_matches(entry["name"], items, playlist=entry["id"], note=note, dry_run=dry_run)
    return entry


def refresh_playlists(online: bool = True, use_gemini: bool = False) -> None:
    """Match saved playlists again, so newly bought songs join their crates.
    With ``online`` their song lists are read again first."""
    for p in get_playlists():
        try:
            if online:
                import_playlist(p["link"], False, use_gemini)
            else:
                _playlist_to_crate(p, False, use_gemini, True)
        except ValueError as e:
            print(f"  {C_YELLOW}{p['name']}: {e}{C_RESET}")

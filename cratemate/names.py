"""Artist, title and mix from file names, and safe file names back."""

import re
import unicodedata
from pathlib import Path

# ── FILENAME PARSING ────────────────────────────────────────────────────────

def parse_filename(filepath: str | Path) -> tuple[str, str, str]:
    """Extract artist, title, and mix info from a filename.

    Handles common patterns:
        Artist - Title (Extended Mix)
        01 - Artist - Title
        01. Artist - Title (DJ X Remix)
        Artist - Title [Original Mix]
        Artist_-_Title_(Extended)
    """
    stem = Path(filepath).stem

    # Normalize underscores and multiple spaces
    stem = stem.replace("_", " ")
    stem = re.sub(r"\s+", " ", stem).strip()

    # Scene format: "05-artist-title-hash" — if all dashes (no spaces around them),
    # replace dashes with " - " for proper splitting later
    if " - " not in stem and " – " not in stem and "-" in stem:
        # Split on dashes, skip leading track number and trailing hash
        dash_parts = stem.split("-")
        # Strip leading number
        if dash_parts and re.match(r"^\d{1,3}$", dash_parts[0].strip()):
            dash_parts = dash_parts[1:]
        # Strip trailing short hash-like segment
        if dash_parts and re.match(r"^[a-f0-9]{4,10}$", dash_parts[-1].strip(), re.IGNORECASE):
            dash_parts = dash_parts[:-1]
        if len(dash_parts) >= 2:
            stem = " - ".join(p.strip() for p in dash_parts)
        elif dash_parts:
            stem = dash_parts[0].strip()

    # Remove year in parens before mix extraction so "(2026)" isn't grabbed
    stem = re.sub(r"\((?:19|20)\d{2}\)", "", stem).strip()

    # Extract mix info from parentheses or brackets
    mix = ""
    mix_patterns = [
        r"\(([^)]*(?:Mix|Remix|Edit|Dub|Rework|Bootleg|VIP|Extended|Original|Radio|Club|Instrumental|Vocal|Acapella|Acoustic)[^)]*)\)",
        r"\[([^\]]*(?:Mix|Remix|Edit|Dub|Rework|Bootleg|VIP|Extended|Original|Radio|Club|Instrumental|Vocal|Acapella|Acoustic)[^\]]*)\]",
    ]
    for pat in mix_patterns:
        m = re.search(pat, stem, re.IGNORECASE)
        if m:
            mix = m.group(1).strip()
            stem = stem[:m.start()].strip() + " " + stem[m.end():].strip()
            stem = stem.strip()
            break

    # If no parens, check for "- Extended Mix" / "- Remix" at the end
    if not mix:
        m = re.search(
            r"[-–]\s*((?:Extended|Original|Radio|Club|Instrumental|Vocal)\s*(?:Mix)?|[^-]*?Remix|[^-]*?Edit|[^-]*?Dub|[^-]*?Rework|[^-]*?Bootleg|[^-]*?VIP)\s*$",
            stem, re.IGNORECASE,
        )
        if m:
            mix = m.group(1).strip()
            stem = stem[:m.start()].strip()

    # Remove leading track numbers: "01 - ", "01. ", "01 Title", "A1 ", "10A - "
    stem = re.sub(r"^(?:\d{1,3}[A-Za-z]?|[A-Z]\d{1,2})\s*[.\-–)\]]\s*", "", stem).strip()
    # "01 Title" with no separator (only if followed by a capital letter)
    stem = re.sub(r"^(\d{1,3})\s+(?=[A-Z])", "", stem).strip()
    # "Track 01 - "
    stem = re.sub(r"^Track\s*\d+\s*[-–.]\s*", "", stem, flags=re.IGNORECASE).strip()

    # Remove scene release suffixes: -zzzz, -idc, -e55b3645, etc.
    stem = re.sub(r"-[a-z0-9]{2,8}$", "", stem, flags=re.IGNORECASE).strip()

    # Remove website watermarks
    stem = re.sub(r"\s*[-–]?\s*www\.[a-z0-9.-]+\.[a-z]{2,4}", "", stem, flags=re.IGNORECASE).strip()

    # Remove trailing BPM/key info: "(Clean) 6A 144", "3A 143", "135" at end
    stem = re.sub(r"\s*\(Clean\)", "", stem, flags=re.IGNORECASE).strip()
    stem = re.sub(r"\s+\d{1,2}[A-B]\s+\d{2,3}\s*$", "", stem).strip()
    stem = re.sub(r"\s+\d{2,3}\s*$", "", stem).strip()  # trailing BPM only

    # Remove duplicate parenthetical sections (e.g. "(Extended) (Extended)")
    stem = re.sub(r"(\([^)]+\))\s*\1", r"\1", stem).strip()

    # Remove common junk tags
    junk_patterns = [
        r"\[FREE\s*(?:DOWNLOAD|DL)\]", r"\(FREE\s*(?:DOWNLOAD|DL)\)",
        r"\[OUT NOW\]", r"\(OUT NOW\)",
        r"\[PREVIEW\]", r"\(PREVIEW\)",
        r"\[CLIP\]", r"\(CLIP\)",
        r"\[MASTER\]", r"\(MASTER\)",
        r"\[AVENU\]", r"\[SNKRS\d*\]",  # label tags in brackets
    ]
    for pat in junk_patterns:
        stem = re.sub(pat, "", stem, flags=re.IGNORECASE)
    stem = re.sub(r"\s+", " ", stem).strip()

    # Split into artist and title
    # Try " - " first (most common), then " – " (en-dash)
    parts = re.split(r"\s+[-–]\s+", stem)
    if len(parts) >= 3:
        # e.g. "01 - Artist - Title" — skip leading numeric parts
        non_numeric = [(i, p.strip()) for i, p in enumerate(parts)
                       if not re.match(r"^\d{1,3}[A-Za-z]?$", p.strip())]
        if len(non_numeric) >= 2:
            artist, title = non_numeric[-2][1], non_numeric[-1][1]
        elif len(non_numeric) == 1:
            artist, title = "", non_numeric[0][1]
        else:
            artist, title = parts[-2].strip(), parts[-1].strip()
    elif len(parts) == 2:
        a, t = parts[0].strip(), parts[1].strip()
        # If "artist" is just a number, it's a track number not an artist
        if re.match(r"^\d{1,3}[A-Za-z]?$", a):
            artist, title = "", t
        else:
            artist, title = a, t
    else:
        # Can't split — use whole thing as title, artist unknown
        artist, title = "", stem.strip()

    # Clean up extra whitespace and dashes
    artist = re.sub(r"\s+", " ", artist).strip()
    title = re.sub(r"\s+", " ", title).strip()

    # Title-case if everything is lowercase or uppercase
    if artist == artist.lower() or artist == artist.upper():
        artist = smart_title(artist)
    if title == title.lower() or title == title.upper():
        title = smart_title(title)

    # Normalize mix casing
    if mix and (mix == mix.lower() or mix == mix.upper()):
        mix = smart_title(mix)

    return artist, title, mix


def smart_title(s: str) -> str:
    """Title-case but preserve common patterns like 'DJ', 'MC', etc."""
    words = s.split()
    result = []
    always_upper = {"dj", "mc", "vip", "uk", "us", "ii", "iii", "iv"}
    always_lower = {"a", "an", "the", "and", "or", "but", "in", "on", "at",
                    "to", "for", "of", "vs", "vs.", "ft", "ft.", "feat", "feat."}
    for i, w in enumerate(words):
        wl = w.lower()
        if wl in always_upper:
            result.append(w.upper())
        elif i > 0 and wl in always_lower:
            result.append(wl)
        else:
            result.append(w.capitalize())
    return " ".join(result)


# ── SAFE FILENAME ───────────────────────────────────────────────────────────

_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL",
                     *(f"COM{i}" for i in range(1, 10)),
                     *(f"LPT{i}" for i in range(1, 10))}
SAFE_NAME_MAX = 150  # chars per name component — leaves room for folders + ext


def safe_filename(s: str, max_len: int = SAFE_NAME_MAX) -> str:
    """Make a string safe for use as a filename on Windows, macOS and Linux."""
    # Normalize unicode
    s = unicodedata.normalize("NFC", s)
    # Replace slash with comma (common for collabs: "Artist1/Artist2")
    s = s.replace("/", ", ")
    # Control characters (tabs, newlines, NUL...) are invalid or invisible
    s = "".join(" " if unicodedata.category(c) == "Cc" else c for c in s)
    # Remove other unsafe chars
    s = re.sub(r'[<>:"|?*\\]', "", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        s = s[:max_len].rstrip()
    s = s.strip(". ")
    return s


def safe_component(s: str) -> str:
    """safe_filename() for a whole path component (e.g. a genre folder).
    Windows refuses device names like CON, NUL or COM1 as file/folder names."""
    s = safe_filename(s) or "_"
    if s.split(".")[0].strip().upper() in _WINDOWS_RESERVED:
        s = "_" + s
    return s

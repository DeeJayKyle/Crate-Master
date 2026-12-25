"""A djay Pro library made up for the tests, in djay's own record format.

As a program: python djay_fixture.py MediaLibrary.db '[{"title": …, "cues": [[1, 2.5, "Intro", 2]]}]'"""

import json
import sqlite3
import struct
import sys
from pathlib import Path


class Blob:
    def __init__(self, kind, **fields):
        self.kind, self.items = kind, fields


def encode(blob: Blob) -> bytes:
    out, texts = bytearray(b"TSAF\3\0\3\0" + b"\0" * 12), []

    def text(s):
        if s in texts:
            out.extend((0x05, texts.index(s)))
        else:
            texts.append(s)
            out.extend(b"\x08" + s.encode() + b"\0")

    def number(kind, fmt, v):
        out.append(kind)
        size = struct.calcsize(fmt)
        out.extend(b"\0" * (-len(out) % size) + struct.pack("<" + fmt, v))

    def value(v):
        if isinstance(v, Blob):
            out.append(0x2B)
            text(v.kind)
            for name, x in v.items.items():
                if x is not None:
                    value(x)
                    text(name)
            out.append(0)
        elif isinstance(v, str):
            text(v)
        elif isinstance(v, float):
            number(0x14, "d", v) if v > 1e6 else number(0x13, "f", v)  # a date
        elif isinstance(v, int):
            out.extend((0x0F, v))
        else:
            number(0x0B, "I", len(v))
            for x in v:
                value(x)
    value(blob)
    return bytes(out)


def write_library(db: Path, songs: list[dict], lists: dict | None = None) -> Path:
    """songs: title, artist, duration, addresses, cues [[slot, sec, name, colour number, end]], bpm, key (djay's
    number). ``lists``: {collection: {key: record}} besides them; song n has the key f"{n:032x}"."""
    db = Path(db)
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE IF NOT EXISTS database2 (rowid INTEGER PRIMARY KEY, collection CHAR, key CHAR, data BLOB, metadata BLOB)")
    con.execute("DELETE FROM database2")
    for i, s in enumerate(songs):
        key = f"{i:032x}"
        name = Blob("ADCMediaItemTitleID", uuid=key, title=s["title"], artist=s.get("artist"), duration=float(s.get("duration", 0)))
        cues = [Blob("ADCCuePoint", time=float(c[1]), endTime=float(c[4] if len(c) > 4 else -1), comment=c[2], number=c[0],
                     colorIndex=c[3]) for c in s.get("cues", [])]
        records = {"localMediaItemLocations": Blob("ADCMediaItemLocation", uuid=key, titleIDs=[name], sourceURIs=s.get("addresses", [])),
                   "mediaItemUserData": Blob("ADCMediaItemUserData", uuid=key, titleIDs=[name], cuePoints=cues or None)}
        if s.get("bpm"):
            records["mediaItemAnalyzedData"] = Blob("ADCMediaItemAnalyzedData", uuid=key, bpm=float(s["bpm"]), keySignatureIndex=s.get("key"))
        con.executemany("INSERT INTO database2 (collection, key, data) VALUES (?, ?, ?)",
                        [(k, key, encode(r)) for k, r in records.items()])
    for kind, records in (lists or {}).items():
        con.executemany("INSERT INTO database2 (collection, key, data) VALUES (?, ?, ?)",
                        [(kind, k, encode(r)) for k, r in records.items()])
    con.commit()
    con.close()
    return db


if __name__ == "__main__":
    write_library(Path(sys.argv[1]), json.loads(sys.argv[2]))

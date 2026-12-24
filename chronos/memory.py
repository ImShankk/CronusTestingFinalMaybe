"""Searchable memory: an index over the vault and past conversations.

The vault stays the source of truth: plain markdown, readable and editable in
Obsidian or the app. This index is a disposable cache in state/memory.db.
Delete it and it rebuilds. Edit a note and the next search picks the change
up, because a file is re-read whenever its size or modified time changes.

Two searches run side by side and their results are merged:
  by words    with stemming (SQLite FTS5, BM25 ranking): "decide" finds
              "decided", and a note's title and headings count for more
  by meaning  (meaning.py) "how much is my rent" finds "due on the first,
              640 pounds". Every bullet, paragraph and exchange has its own
              numbers, worked out in the background (`learn`). Without the
              model, words alone are used.
Each hit says exactly where it came from and which search found it, so
nothing is ever presented as remembered that isn't written down.

A fact that's only true for a while ends with "(until 2026-12-30)". After
that day it's still found, but further down and marked as out of date.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from chronos import history, meaning
from chronos.config import STATE_DIR
from chronos.log import log

DB_PATH = STATE_DIR / "memory.db"
SCHEMA = "4"                    # bump when chunking changes: the cache rebuilds itself
CHUNK_CHARS = 1400
CHAT = "chat:"                    # key prefix for conversation days
RANK = 10                       # how much a place further down either list costs (smaller: more)
CLOSE = 0.25                    # how alike a question and a piece have to be (tests/desktop/test_real_meaning.py)

STOP = set("""a an the and or but of to in on at for with about from by as into is are was were be been being
it its this that these those what which who whom whose when where why how did do does done doing we i me my
mine you your yours our ours us he him his she her hers they them their theirs have has had having any some
there here if so can could would should will shall just ever all last also than then there's it's i'm we've
say said tell told talk talked mention mentioned remember know knew think thought please chronos""".split())
_WORD = re.compile(r"\w+", re.UNICODE)
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_DATE_NAME = re.compile(r"(\d{4}-\d{2}-\d{2})")
UNTIL = re.compile(r"\s*\((?:only |true |valid )?(?:until|till|expires?)(?: on)?:? (\d{4}-\d{2}-\d{2})\)", re.I)
_BULLET = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+")


# ---- reading notes ----------------------------------------------------------------

def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Simple `key: value` YAML frontmatter; returns (fields, body)."""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    for i in range(1, min(len(lines), 60)):
        if lines[i].strip() == "---":
            fields = {}
            for line in lines[1:i]:
                k, sep, v = line.partition(":")
                if sep and k.strip() and not k.startswith((" ", "\t", "-")):
                    fields[k.strip().lower()] = v.split("#")[0].strip().strip("'\"")
            return fields, "\n".join(lines[i + 1:])
    return {}, text


def _windows(text: str, limit: int = CHUNK_CHARS) -> list[str]:
    """Split a long section at paragraph, then line, boundaries."""
    if len(text) <= limit:
        return [text]
    out, buf = [], ""
    for para in re.split(r"\n\s*\n", text):
        pieces = [para] if len(para) <= limit else para.splitlines() or [para]
        for piece in pieces:
            while len(piece) > limit:              # one enormous line
                out.append(piece[:limit])
                piece = piece[limit:]
            if buf and len(buf) + len(piece) + 2 > limit:
                out.append(buf)
                buf = ""
            buf = f"{buf}\n\n{piece}" if buf else piece
    if buf:
        out.append(buf)
    return [w.strip() for w in out if w.strip()]


def chunk_note(body: str) -> list[tuple[str, str]]:
    """(heading trail, text) per section. Headings inside code fences don't count."""
    sections: list[tuple[str, str]] = []
    trail: list[tuple[int, str]] = []
    buf: list[str] = []
    in_code = False

    def flush():
        text = "\n".join(buf).strip()
        # the top-level heading is the note's own title; the trail starts below it
        head = " \u203a ".join(t for lvl, t in trail if lvl > 1 or len(trail) == 1)
        if text:      # a heading with nothing under it is carried by its subsections' trails
            sections.extend((head, w) for w in _windows(text))
        buf.clear()

    for line in body.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            in_code = not in_code
        m = None if in_code else _HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            while trail and trail[-1][0] >= level:
                trail.pop()
            trail.append((level, m.group(2).strip()))
        else:
            buf.append(line)
    flush()
    return sections or [("", "")]


@dataclass
class Piece:
    """One thing a note says: a bullet, a paragraph, a table row."""
    head: str                       # the headings it's under
    text: str                       # exactly as it is in the file
    start: int                      # its first line in the file, from 0
    end: int                        # the line after its last
    tail: int                       # ...and after everything nested under it
    until: str = ""                 # the last day it's true, if it says so

    @property
    def words(self) -> str:
        return " ".join(_BULLET.sub("", self.text).split())

    def over(self, today: str) -> bool:
        return bool(self.until) and self.until < today


def _until(text: str) -> str:
    m = UNTIL.search(text)
    try:
        return date.fromisoformat(m.group(1)).isoformat() if m else ""
    except ValueError:
        return ""


def pieces(text: str) -> list[Piece]:
    """What a note says, piece by piece, with where each one is in the file."""
    lines = text.splitlines()
    fields, body = parse_frontmatter(text)
    whole = _until(f"(until {fields['until']})") if fields.get("until") else ""
    i = len(lines) - len(body.splitlines()) if body != text else 0
    out: list[Piece] = []
    trail: list[tuple[int, str]] = []

    def add(start: int, end: int, tail: int = 0) -> None:
        head = " \u203a ".join(t for lvl, t in trail if lvl > 1 or len(trail) == 1)
        said = "\n".join(lines[start:end])
        if _WORD.search(said):
            out.append(Piece(head, said, start, end, tail or end, _until(said) or whole))

    while i < len(lines):
        line = lines[i]
        m = _HEADING.match(line)
        if m:
            while trail and trail[-1][0] >= len(m.group(1)):
                trail.pop()
            trail.append((len(m.group(1)), m.group(2).strip()))
            i += 1
        elif not line.strip():
            i += 1
        elif line.lstrip().startswith(("```", "~~~")):
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith(line.lstrip()[:3]):
                j += 1
            add(i, min(j + 1, len(lines)))
            i = j + 1
        elif (m := _BULLET.match(line)):
            deep = len(m.group(1).expandtabs(4))
            j = i + 1                       # its own words: up to the next bullet, blank line or heading
            while j < len(lines) and lines[j].strip() and not _BULLET.match(lines[j]) and not _HEADING.match(lines[j]):
                j += 1
            k = j                           # what's nested under it
            while k < len(lines) and (n := _BULLET.match(lines[k])) and len(n.group(1).expandtabs(4)) > deep:
                k += 1
                while k < len(lines) and lines[k].strip() and not _BULLET.match(lines[k]) and not _HEADING.match(lines[k]):
                    k += 1
            add(i, j, k)
            i = j
        elif line.lstrip().startswith("|"):
            if not re.fullmatch(r"[\s|:-]+", line):
                add(i, i + 1)
            i += 1
        else:
            j = i + 1
            while j < len(lines) and lines[j].strip() and not _BULLET.match(lines[j]) and not _HEADING.match(lines[j]) \
                    and not lines[j].lstrip().startswith(("|", "```", "~~~")):
                j += 1
            add(i, j)
            i = j
    return out


def _in_words(title: str, head: str, text: str) -> str:
    """A piece as the meaning model reads it: with the note and heading it's
    under, because "Allergic to peanuts" doesn't say who is."""
    names = [] if _DATE_NAME.search(title) or title.lower() in ("vault-index", "active priorities", "conversation") else [title]
    if names and head and head.lower() != title.lower():
        names.append(head)
    return (", ".join(names) + ": " if names else "") + " ".join(text.split())[:1500]


def conversation_chunks(path: Path) -> list[tuple[str, str]]:
    out = []
    for line in history.read_lines(path):
        try:
            turn = json.loads(line)
        except ValueError:
            continue
        you, said = str(turn.get("you") or "").strip(), str(turn.get("chronos") or "").strip()
        if not (you or said) or turn.get("source") in ("checkpoint", "reminder", "follow-up"):
            continue                         # the same reminder every day would crowd out what was said about it
        try:
            at = datetime.fromtimestamp(float(turn.get("t"))).strftime("%I:%M %p").lstrip("0")
        except (TypeError, ValueError, OSError):
            at = ""
        out.append((at, f"You: {you}\nChronos: {said}"))
    return out


# ---- queries ------------------------------------------------------------------------

def fts_query(q: str, op: str = "AND", loose: bool = False) -> str | None:
    """Turn what someone typed into a safe FTS5 query: quoted phrases stay
    phrases, filler words drop out, longer words match as prefixes. `loose`
    cuts long words to their first four letters, so "decide" also reaches
    "decision" (the stemmer files them under different roots)."""
    phrases = [p for p in re.findall(r'"([^"]+)"', q or "") if _WORD.search(p)]
    rest = re.sub(r'"[^"]*"', " ", q or "")
    words = [w.lower() for w in _WORD.findall(rest)]
    content = [w for w in words if w not in STOP and (len(w) > 1 or w.isdigit())] or words    # not the t of "can't"
    if loose:
        content = [w[:4] if len(w) >= 6 and w.isalpha() else w for w in content]
    terms = ['"' + " ".join(_WORD.findall(p.lower())) + '"' for p in phrases]
    terms += [f'"{w}"*' if len(w) >= 4 else f'"{w}"' for w in dict.fromkeys(content)]
    if not terms:
        return None
    return f" {op} ".join(terms)


def _shingles(text: str, n: int = 3) -> set[str]:
    words = [w.lower() for w in _WORD.findall(text)]
    return {" ".join(words[i:i + n]) for i in range(max(0, len(words) - n + 1))}


# ---- the index ----------------------------------------------------------------------

class MemoryIndex:
    def __init__(self, vault: str | Path, db: str | Path | None = None,
                 conversations: str | Path | None = None, model: meaning.Meaning | None = None):
        self.vault = Path(vault)
        self.db = Path(db or DB_PATH)
        self._conv = Path(conversations) if conversations else None
        self._model = model
        self._lock = threading.Lock()
        self._fresh_at = 0.0

    @property
    def conversations(self) -> Path:
        return self._conv or history.HIST_DIR

    def model(self) -> meaning.Meaning | None:
        """The meaning model, if it's here and switched on."""
        m = self._model or meaning.ENGINE
        return m if m.here() and (self._model or meaning.on()) else None

    # -- storage
    def _connect(self) -> sqlite3.Connection:
        self.db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(self.db), timeout=15, isolation_level=None)
        try:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA secure_delete=ON")      # what's deleted is overwritten, not just unlisted
            con.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
            row = con.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
            if row is None or row[0] != SCHEMA:
                con.executescript("""
                    DROP TABLE IF EXISTS docs; DROP TABLE IF EXISTS chunks; DROP TABLE IF EXISTS pieces;
                    CREATE TABLE docs(path TEXT PRIMARY KEY, source TEXT, mtime REAL, size INTEGER,
                                      title TEXT, status TEXT, project TEXT, type TEXT, date TEXT, until TEXT);
                    CREATE VIRTUAL TABLE chunks USING fts5(path UNINDEXED, source UNINDEXED, title, heading,
                                      body, date UNINDEXED, until UNINDEXED,
                                      tokenize='porter unicode61 remove_diacritics 2');
                    CREATE TABLE pieces(id INTEGER PRIMARY KEY, path TEXT, source TEXT, title TEXT, heading TEXT,
                                      body TEXT, date TEXT, until TEXT, vec BLOB);
                    CREATE INDEX pieces_path ON pieces(path);
                """)
                con.execute("INSERT OR REPLACE INTO meta VALUES('schema', ?)", (SCHEMA,))
            return con
        except BaseException:
            con.close()           # an open handle would keep a damaged file from being replaced
            raise

    def _files(self):
        root = self.vault
        if root.is_dir():
            for p in root.rglob("*.md"):
                rel = p.relative_to(root)
                if any(part.startswith(".") for part in rel.parts) or "template" in p.stem.lower():
                    continue          # templates are blank forms, not memories
                yield rel.as_posix(), "note", p
        conv = self.conversations
        if conv.is_dir():
            for p in conv.glob("*.jsonl"):
                yield CHAT + p.stem, "conversation", p

    def _index(self, con, key: str, source: str, path: Path, st) -> None:
        con.execute("DELETE FROM chunks WHERE path=?", (key,))
        today, ends = date.today().isoformat(), ""
        if source == "note":
            text = path.read_text(encoding="utf-8", errors="replace")
            said = pieces(text)
            over = [p for p in said if p.over(today)]
            ends = min((p.until for p in said if p.until and not p.over(today)), default="")
            if over:                        # out of date: apart from the rest, so it can be marked
                lines = text.splitlines()
                for p in over:
                    lines[p.start:p.end] = [""] * (p.end - p.start)
                text = "\n".join(lines)
            fm, body = parse_frontmatter(text)
            title = path.stem
            m = _DATE_NAME.search(path.stem)
            day = m.group(1) if m else datetime.fromtimestamp(st.st_mtime).date().isoformat()
            parts = [(h, t, "") for h, t in chunk_note(body) if t or not over] + [(p.head, p.text, p.until) for p in over]
            small = [(p.head, p.words, p.until) for p in said]
            meta = (fm.get("status", ""), fm.get("project", ""), fm.get("type", ""))
        else:
            title = f"Conversation {path.stem}"
            day = path.stem
            parts = small = [(h, t, "") for h, t in conversation_chunks(path)]
            meta = ("", "", "conversation")
        con.execute("INSERT OR REPLACE INTO docs VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (key, source, st.st_mtime, st.st_size, title, *meta, day, ends))
        con.executemany("INSERT INTO chunks(path, source, title, heading, body, date, until) VALUES(?,?,?,?,?,?,?)",
                        [(key, source, title, head, text, day, until) for head, text, until in parts])
        # what hasn't changed keeps its numbers
        had = {(r["heading"], r["body"]): r["vec"] for r in
               con.execute("SELECT heading, body, vec FROM pieces WHERE path=? AND vec IS NOT NULL", (key,))}
        con.execute("DELETE FROM pieces WHERE path=?", (key,))
        con.executemany("INSERT INTO pieces(path, source, title, heading, body, date, until, vec) VALUES(?,?,?,?,?,?,?,?)",
                        [(key, source, title, head, text, day, until, had.get((head, text)))
                         for head, text, until in small if len(_WORD.findall(text)) > 2])

    def refresh(self, force: bool = False) -> dict:
        """Bring the index in line with the files. Cheap when nothing changed."""
        with self._lock:
            if not force and time.monotonic() - self._fresh_at < 1.5:
                return {"changed": 0, "removed": 0, "skipped": True}
            try:
                stats = self._refresh(force)
            except sqlite3.DatabaseError as e:
                msg = str(e).lower()
                if not any(w in msg for w in ("not a database", "malformed", "corrupt", "no such table")):
                    raise                    # busy or locked: not damage, don't throw the cache away
                # a damaged cache is just deleted: the vault is the real memory
                self._drop()
                stats = self._refresh(True)
            self._fresh_at = time.monotonic()
            return stats

    def _refresh(self, force: bool) -> dict:
        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            today = date.today().isoformat()          # a day later, more may be out of date
            known = {r["path"]: (r["mtime"], r["size"]) if not r["until"] or r["until"] >= today else None
                     for r in con.execute("SELECT path, mtime, size, until FROM docs")}
            seen, changed = set(), 0
            for key, source, path in self._files():
                try:
                    st = path.stat()
                except OSError:
                    continue
                seen.add(key)
                if force or known.get(key) != (st.st_mtime, st.st_size):
                    try:
                        self._index(con, key, source, path, st)
                        changed += 1
                    except OSError:
                        seen.discard(key)
            gone = [k for k in known if k not in seen]
            for k in gone:
                for table in ("chunks", "docs", "pieces"):
                    con.execute(f"DELETE FROM {table} WHERE path=?", (k,))
            con.execute("INSERT OR REPLACE INTO meta VALUES('refreshed', ?)", (str(time.time()),))
            con.execute("COMMIT")
            return {"changed": changed, "removed": len(gone)}
        except BaseException:
            try:
                con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            con.close()

    def _drop(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(str(self.db) + suffix)
            except OSError:
                pass

    def rebuild(self) -> dict:
        with self._lock:
            self._drop()
            self._fresh_at = 0.0
        return self.refresh(force=True)

    def learn(self, at_most: int = 64) -> int:
        """Work out the meaning of pieces that are new, a few at a time.
        Returns how many are left."""
        model = self.model()
        if model is None:
            return 0
        con = self._connect()
        try:
            new = con.execute("SELECT id, title, heading, body FROM pieces WHERE vec IS NULL ORDER BY date DESC, id "
                              "LIMIT ?", (at_most,)).fetchall()
            if new:
                import numpy as np
                vecs = model.embed([_in_words(r["title"].split(" ")[0] if r["title"].startswith("Conversation ") else
                                              r["title"], r["heading"], r["body"]) for r in new]).astype(np.float16)
                with self._lock:             # it may have been edited meanwhile: only the very same words get these
                    con.execute("BEGIN IMMEDIATE")
                    con.executemany("UPDATE pieces SET vec=? WHERE id=? AND body=?",
                                    [(v.tobytes(), r["id"], r["body"]) for v, r in zip(vecs, new)])
                    con.execute("COMMIT")
            return con.execute("SELECT COUNT(*) FROM pieces WHERE vec IS NULL").fetchone()[0]
        finally:
            con.close()

    def scrub(self) -> None:
        """After something's been forgotten: nothing of it stays in the file,
        not even in the parts SQLite no longer uses."""
        self._fresh_at = 0.0
        self.refresh()
        with self._lock:
            con = self._connect()
            try:
                con.execute("INSERT INTO chunks(chunks) VALUES('optimize')")
                con.execute("VACUUM")
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                con.close()

    # -- reading
    def _alike(self, query: str, source: str | None, n: int, days: tuple[str, str] | None = None) -> tuple[list[tuple[float, sqlite3.Row]], set | None]:
        """The pieces closest in meaning, best first; and every place that has
        something close (None: can't tell)."""
        model = self.model()
        if model is None:
            return [], None
        try:
            import numpy as np
            self.learn(32)                   # what was written a moment ago should be found too
            con = self._connect()
            try:
                where = "vec IS NOT NULL" + (" AND source = ?" if source else "") + (" AND date BETWEEN ? AND ?" if days else "")
                rows = con.execute(f"SELECT id, path, heading, vec FROM pieces WHERE {where}",
                                   (*((source,) if source else ()), *(days or ()))).fetchall()
                if not rows:
                    return [], None
                near = np.frombuffer(b"".join(r["vec"] for r in rows), dtype=np.float16).reshape(len(rows), -1) \
                    .astype(np.float32) @ model.embed([" ".join(query.split())])[0]
                best = [int(i) for i in np.argsort(-near)[:n] if near[i] >= CLOSE]
                got = {r["id"]: r for r in con.execute(
                    "SELECT pieces.*, docs.status, docs.project, docs.type FROM pieces JOIN docs ON docs.path = pieces.path "
                    f"WHERE id IN ({','.join('?' * len(best))})", [rows[i]["id"] for i in best])}
                return ([(float(near[i]), got[rows[i]["id"]]) for i in best if rows[i]["id"] in got],
                        {(rows[i]["path"], rows[i]["heading"]) for i in np.flatnonzero(near >= CLOSE)})
            finally:
                con.close()
        except Exception as e:               # searching by words still works
            log(f"[memory] search by meaning failed, using words alone: {e!r}")
            return [], None

    def search(self, query: str, limit: int = 8, scope: str = "all", days: tuple[str, str] | None = None) -> list[dict]:
        """Best first. `days`: only what was said on them, dated notes of
        them, and notes last changed on them (first and last, 2026-12-21)."""
        limit = max(1, min(int(limit or 8), 30))
        self.refresh()
        source = {"notes": "note", "note": "note", "conversations": "conversation",
                  "conversation": "conversation"}.get((scope or "all").lower())
        rows: list[sqlite3.Row] = []
        alike, about = self._alike(query, source, limit * 4, days)
        # strict, then looser, then any word at all; first pass that finds something wins
        for op, loose, weight in (("AND", False, 1.0), ("AND", True, 0.8), ("OR", False, 0.5)):
            q = fts_query(query, op, loose)
            if not q:
                return []
            rows = self._run(q, source, limit * 4, days)
            if op == "OR" and about is not None:      # sharing one word isn't enough: it has to be close too
                rows = [r for r in rows if (r["path"], r["heading"]) in about]
            if rows:
                break
        # both lists, merged by rank: what both found comes first
        found: dict[tuple, dict] = {}
        for i, r in enumerate(rows):
            f = found.setdefault((r["path"], r["heading"], r["until"]), {"row": r, "snip": r["snip"], "score": 0.0, "how": "words"})
            f["score"] = max(f["score"], weight / (RANK + i))
        for i, (near, r) in enumerate(alike):
            f = found.setdefault((r["path"], r["heading"], r["until"]), {"row": r, "snip": "", "score": 0.0, "how": "meaning"})
            if f.get("near"):
                continue                        # the closest piece under this heading speaks for it
            f["near"] = near
            f["score"] += 1 / (RANK + i)
            said = r["body"] if len(r["body"]) <= 400 else r["body"][:400] + " \u2026"
            if f["how"] == "words" and not _same_words(said, f["snip"]):
                f["how"], f["snip"] = "both", f"{said} \u2026 {f['snip']}"
            elif f["how"] == "meaning":
                f["snip"] = said
        today = date.today().isoformat()
        for f in found.values():
            if f["row"]["until"] and f["row"]["until"] < today:
                f["score"] /= 2
        out, per = [], {}
        for f in sorted(found.values(), key=lambda f: -f["score"]):
            r = f["row"]
            if per.get(r["path"], 0) >= 2:      # no note hogs the results
                continue
            per[r["path"]] = per.get(r["path"], 0) + 1
            conv = r["source"] == "conversation"
            out.append({
                "source": r["source"],
                "path": r["path"][len(CHAT):] + ".jsonl" if conv else r["path"],
                "file": str((self.conversations / (r["path"][len(CHAT):] + ".jsonl")) if conv
                            else (self.vault / r["path"])),
                "title": r["title"], "heading": r["heading"], "date": r["date"],
                "snippet": f["snip"], "status": r["status"], "project": r["project"],
                "type": r["type"], "score": round(f["score"], 3), "how": f["how"],
                "over": r["until"] if r["until"] and r["until"] < today else "",
            })
            if len(out) >= limit:
                break
        return out

    def _run(self, q: str, source: str | None, n: int, days: tuple[str, str] | None = None) -> list[sqlite3.Row]:
        sql = ("SELECT chunks.path, chunks.source, chunks.title, chunks.heading, chunks.date, chunks.until, "
               "snippet(chunks, 4, char(2), char(3), ' \u2026 ', 30) AS snip, "
               "bm25(chunks, 0, 0, 6.0, 3.0, 1.0, 0, 0) AS score, docs.status, docs.project, docs.type "
               "FROM chunks JOIN docs ON docs.path = chunks.path WHERE chunks MATCH ?")
        args: list = [q]
        if source:
            sql += " AND chunks.source = ?"
            args.append(source)
        if days:
            sql += " AND chunks.date BETWEEN ? AND ?"
            args += days
        sql += " ORDER BY score LIMIT ?"
        args.append(n)
        con = self._connect()
        try:
            return con.execute(sql, args).fetchall()
        except sqlite3.OperationalError:
            return []                       # an unparseable query finds nothing, it doesn't crash
        finally:
            con.close()

    def stats(self) -> dict:
        self.refresh()
        con = self._connect()
        try:
            by = {r[0]: r[1] for r in con.execute("SELECT source, COUNT(*) FROM docs GROUP BY source")}
            chunks = con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            row = con.execute("SELECT value FROM meta WHERE key='refreshed'").fetchone()
            left = con.execute("SELECT COUNT(*) FROM pieces WHERE vec IS NULL").fetchone()[0]
        finally:
            con.close()
        size = sum(os.path.getsize(str(self.db) + s) for s in ("", "-wal") if os.path.exists(str(self.db) + s))
        by_meaning = "off" if not (self._model or meaning.on()) else "waiting" if self.model() is None else "on"
        return {"notes": by.get("note", 0), "conversation_days": by.get("conversation", 0),
                "meaning": by_meaning, "to_learn": left,
                "sections": chunks, "size_kb": round(size / 1024), "refreshed": float(row[0]) if row else None}

    def duplicates(self, threshold: float = 0.5, limit: int = 25) -> list[dict]:
        """Pairs of notes that look like the same thing written twice: near-
        identical names, or mostly the same text. For a person to review;
        nothing is merged or deleted automatically."""
        notes = []
        for key, source, path in self._files():
            if source != "note" or "template" in path.stem.lower():
                continue
            try:
                body = parse_frontmatter(path.read_text(encoding="utf-8", errors="replace"))[1]
            except OSError:
                continue
            notes.append((key, path.stem.lower(), _shingles(body)))
        out = []
        for i in range(len(notes)):
            ka, na, sa = notes[i]
            for kb, nb, sb in notes[i + 1:]:
                # dated notes (2026-10-23 vs 2026-10-24) are a series, not twins
                words_a, words_b = _DATE_NAME.sub("", na), _DATE_NAME.sub("", nb)
                name = (difflib.SequenceMatcher(None, na, nb).ratio()
                        if re.search(r"[^\W\d_]", words_a) and re.search(r"[^\W\d_]", words_b) else 0.0)
                overlap = len(sa & sb) / len(sa | sb) if len(sa) >= 20 and len(sb) >= 20 else 0.0
                if name >= 0.9 or overlap >= threshold:
                    why = []
                    if name >= 0.9:
                        why.append("near-identical names" if na != nb else "same name in two folders")
                    if overlap >= threshold:
                        why.append(f"{round(overlap * 100)}% the same text")
                    out.append({"a": ka, "b": kb, "score": round(max(name if name >= 0.9 else 0, overlap), 3),
                                "why": ", ".join(why)})
        out.sort(key=lambda d: -d["score"])
        return out[:limit]


def _same_words(piece: str, snippet: str) -> bool:
    """Whether the words found already show this piece."""
    flat = lambda s: " ".join(_WORD.findall(s.lower()))
    a, b = flat(piece), flat(snippet)
    return a in b or b in a


_DEFAULT: dict[str, MemoryIndex] = {}


def index_for(vault: str | Path) -> MemoryIndex:
    """One index per vault per process."""
    key = os.path.normcase(str(Path(vault).resolve()))
    if key not in _DEFAULT:
        _DEFAULT[key] = MemoryIndex(vault)
    return _DEFAULT[key]


def format_hits(hits: list[dict]) -> str:
    """Search results as the model reads them: where each came from, then
    the matching words in context (marked **like this**)."""
    if not hits:
        return ""
    lines = []
    for n, h in enumerate(hits, 1):
        snip = " ".join(str(h["snippet"] or "").split()).replace("\x02", "**").replace("\x03", "**")
        if h["source"] == "conversation":
            where = f"conversation on {h['date']}" + (f" at {h['heading']}" if h["heading"] else "")
        else:
            where = h["title"] + (f" \u203a {h['heading']}" if h["heading"] else "")
            tags = ", ".join(x for x in (h.get("status"), h.get("project")) if x)
            where += f"  ({tags})" if tags else ""
        if h.get("over"):
            where += f"  [OUT OF DATE: it was only true until {h['over']}]"
        if h.get("how") == "meaning":
            where += "  [close in meaning, not the same words: check it's really about this]"
        lines.append(f"{n}. {where}\n   file: {h['file']}\n   {snip}")
    return "\n".join(lines)

"""Searchable memory: a full-text index over the vault and past conversations.

The vault stays the source of truth: plain markdown, readable and editable in
Obsidian or the app. This index is a disposable cache in state/memory.db.
Delete it and it rebuilds. Edit a note and the next search picks the change
up, because a file is re-read whenever its size or modified time changes.

Search is keyword search with stemming (SQLite FTS5, BM25 ranking): "decide"
finds "decided", and a note's title and headings count for more than its
body. It is not meaning-based (semantic) search: "car" won't find "vehicle".
Each hit says exactly where it came from, so nothing is ever presented as
remembered that isn't written down.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

from chronos import history
from chronos.config import STATE_DIR

DB_PATH = STATE_DIR / "memory.db"
SCHEMA = "3"                    # bump when chunking changes: the cache rebuilds itself
CHUNK_CHARS = 1400
CHAT = "chat:"                    # key prefix for conversation days

STOP = set("""a an the and or but of to in on at for with about from by as into is are was were be been being
it its this that these those what which who whom whose when where why how did do does done doing we i me my
mine you your yours our ours us he him his she her hers they them their theirs have has had having any some
there here if so can could would should will shall just ever all last also than then there's it's i'm we've
say said tell told talk talked mention mentioned remember know knew think thought please chronos""".split())
_WORD = re.compile(r"\w+", re.UNICODE)
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_DATE_NAME = re.compile(r"(\d{4}-\d{2}-\d{2})")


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


def conversation_chunks(path: Path) -> list[tuple[str, str]]:
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            turn = json.loads(line)
        except ValueError:
            continue
        you, said = str(turn.get("you") or "").strip(), str(turn.get("chronos") or "").strip()
        if not (you or said) or turn.get("source") == "checkpoint":
            continue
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
    content = [w for w in words if w not in STOP] or words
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
                 conversations: str | Path | None = None):
        self.vault = Path(vault)
        self.db = Path(db or DB_PATH)
        self._conv = Path(conversations) if conversations else None
        self._lock = threading.Lock()
        self._fresh_at = 0.0

    @property
    def conversations(self) -> Path:
        return self._conv or history.HIST_DIR

    # -- storage
    def _connect(self) -> sqlite3.Connection:
        self.db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(self.db), timeout=15, isolation_level=None)
        try:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
            row = con.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
            if row is None or row[0] != SCHEMA:
                con.executescript("""
                    DROP TABLE IF EXISTS docs; DROP TABLE IF EXISTS chunks;
                    CREATE TABLE docs(path TEXT PRIMARY KEY, source TEXT, mtime REAL, size INTEGER,
                                      title TEXT, status TEXT, project TEXT, type TEXT, date TEXT);
                    CREATE VIRTUAL TABLE chunks USING fts5(path UNINDEXED, source UNINDEXED, title, heading,
                                      body, date UNINDEXED, tokenize='porter unicode61 remove_diacritics 2');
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
        if source == "note":
            fm, body = parse_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
            title = path.stem
            m = _DATE_NAME.search(path.stem)
            date = m.group(1) if m else datetime.fromtimestamp(st.st_mtime).date().isoformat()
            parts = chunk_note(body)
            meta = (fm.get("status", ""), fm.get("project", ""), fm.get("type", ""))
        else:
            title = f"Conversation {path.stem}"
            date = path.stem
            parts = conversation_chunks(path)
            meta = ("", "", "conversation")
        con.execute("INSERT OR REPLACE INTO docs VALUES(?,?,?,?,?,?,?,?,?)",
                    (key, source, st.st_mtime, st.st_size, title, *meta, date))
        con.executemany("INSERT INTO chunks(path, source, title, heading, body, date) VALUES(?,?,?,?,?,?)",
                        [(key, source, title, head, text, date) for head, text in parts])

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
            known = {r["path"]: (r["mtime"], r["size"]) for r in con.execute("SELECT path, mtime, size FROM docs")}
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
                con.execute("DELETE FROM chunks WHERE path=?", (k,))
                con.execute("DELETE FROM docs WHERE path=?", (k,))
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

    # -- reading
    def search(self, query: str, limit: int = 8, scope: str = "all") -> list[dict]:
        limit = max(1, min(int(limit or 8), 30))
        self.refresh()
        source = {"notes": "note", "note": "note", "conversations": "conversation",
                  "conversation": "conversation"}.get((scope or "all").lower())
        rows: list[sqlite3.Row] = []
        # strict, then looser, then any word at all; first pass that finds something wins
        for op, loose in (("AND", False), ("AND", True), ("OR", False)):
            q = fts_query(query, op, loose)
            if not q:
                return []
            rows = self._run(q, source, limit * 4)
            if rows:
                break
        out, per = [], {}
        for r in rows:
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
                "snippet": r["snip"], "status": r["status"], "project": r["project"],
                "type": r["type"], "score": round(-float(r["score"]), 3),
            })
            if len(out) >= limit:
                break
        return out

    def _run(self, q: str, source: str | None, n: int) -> list[sqlite3.Row]:
        sql = ("SELECT chunks.path, chunks.source, chunks.title, chunks.heading, chunks.date, "
               "snippet(chunks, 4, char(2), char(3), ' \u2026 ', 30) AS snip, "
               "bm25(chunks, 0, 0, 6.0, 3.0, 1.0, 0) AS score, docs.status, docs.project, docs.type "
               "FROM chunks JOIN docs ON docs.path = chunks.path WHERE chunks MATCH ?")
        args: list = [q]
        if source:
            sql += " AND chunks.source = ?"
            args.append(source)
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
        finally:
            con.close()
        size = sum(os.path.getsize(str(self.db) + s) for s in ("", "-wal") if os.path.exists(str(self.db) + s))
        return {"notes": by.get("note", 0), "conversation_days": by.get("conversation", 0),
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
        lines.append(f"{n}. {where}\n   file: {h['file']}\n   {snip}")
    return "\n".join(lines)

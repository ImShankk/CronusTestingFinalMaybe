"""Lists you can tick: shopping, packing, things to do.

Kept in state/lists.json, shared by the engine, the tools, the app and the
phone, and changed in one place (`change`). You name lists and things loosely
("the shopping list", "milk"), so both are looked up the same way everywhere;
a name that could mean two things is asked about, never guessed.

A list that's deleted can be put back for a week.
"""
from __future__ import annotations

import difflib
import re
from datetime import datetime, timedelta

from chronos.reminders import LockedJson

MAX_LISTS, MAX_ITEMS, MAX_TEXT = 60, 400, 300
BACK_FOR = timedelta(days=7)


def _tidy(text, limit: int = MAX_TEXT) -> str:
    return " ".join(str(text or "").split())[:limit].strip()


def _key(name: str) -> str:
    """"My Shopping List" and "shopping" are the same one."""
    n = re.sub(r"[^\w\s]", " ", str(name or "").lower().replace("-", " ").replace("'", ""))
    words = [w for w in n.split() if w not in ("the", "my", "our", "a", "list")]
    return " ".join(words) or " ".join(n.split())


def _one(name: str) -> str:
    """"groceries" and "grocery", "boxes" and "box": the same word."""
    return " ".join(re.sub(r"ies$", "y", w) if len(w) > 4 and w.endswith("ies") else re.sub(r"(?<=x|z|h|s)es$|(?<!s)s$", "", w) for w in name.split())


def _find(wanted: str, things: list[dict], name=lambda x: x["name"], loose: bool = False) -> list[dict]:
    """The ones `wanted` could mean, surest kind of match first. `loose`: also
    one that says less ("two pints of milk" for "milk"). Not for lists: the
    Christmas shopping isn't the shopping."""
    k = _key(wanted)
    if not k:
        return []
    keyed = [(_key(name(t)), t) for t in things]
    for same in (lambda a: a == k, lambda a: a.rstrip("s") == k.rstrip("s") or _one(a) == _one(k),
                 lambda a: f" {k} " in f" {a} " or a.startswith(k), lambda a: loose and f" {a} " in f" {k} "):
        found = [t for a, t in keyed if a and same(a)]
        if found:
            return found
    near = difflib.get_close_matches(k, [a for a, _ in keyed], n=3, cutoff=0.82)
    return [t for a, t in keyed if a in near]


def _said(names: list[str]) -> str:
    q = [f"\u201c{n}\u201d" for n in names]
    return q[0] if len(q) == 1 else f"{', '.join(q[:-1])} and {q[-1]}"


class Lists(LockedJson):
    def _empty(self) -> dict:
        return {"next_id": 1, "items": [], "gone": []}

    @staticmethod
    def _load_one(d: dict) -> dict:
        if not isinstance(d["id"], int) or not isinstance(d["name"], str):
            raise ValueError("not a list")
        things = [{"id": int(t["id"]), "text": str(t["text"]), "done": bool(t.get("done"))} for t in d["things"]]
        return {**d, "things": things}

    def all(self) -> list[dict]:
        """[{"id", "name", "things": [{"id", "text", "done"}]}], in the order they were made."""
        return [x for x in (self._good(self._load_one, d) for d in self._read()["items"]) if x]

    def gone(self, now: datetime) -> list[dict]:
        """Deleted lately, newest first."""
        since = (now - BACK_FOR).timestamp()
        return [x for x in reversed(self._read().get("gone") or []) if float(x.get("gone") or 0) > since]

    def named(self, name: str, lists: list[dict] | None = None) -> dict:
        """The list with that name. LookupError if there's none, or more than one it could be."""
        lists = self.all() if lists is None else lists
        found = _find(name, lists)
        if len(found) == 1:
            return found[0]
        if found:
            raise LookupError(f"That could be {_said([f['name'] for f in found])}. Which one?")
        raise LookupError(f"There's no list called \u201c{_tidy(name, 60)}\u201d. " +
                          (f"There {'is' if len(lists) == 1 else 'are'} {_said([x['name'] for x in lists])}." if lists else "There are no lists yet."))

    def change(self, name: str, *, now: datetime, add=(), tick=(), untick=(), remove=(), clear_ticked: bool = False,
               rename: str = "", delete: bool = False, put_back: bool = False, only: int | None = None,
               by: str = "") -> tuple[dict | None, list[str]]:
        """Change one list, made first if something's added to one that isn't
        there. `only`: the list's number, from a page. Things are given in
        words, or as numbers from a page. Returns (the list as it is now, what
        was done, in sentences)."""
        with self._locked():
            data = self._read()
            lists = data["items"]
            good = [x for x in (self._good(self._load_one, d) for d in lists) if x]
            data["gone"] = [x for x in data.get("gone") or [] if float(x.get("gone") or 0) > (now - BACK_FOR).timestamp()][-20:]
            did: list[str] = []
            if put_back:
                back = _find(name, data["gone"])[-1:]
                if not back:
                    raise LookupError("There's no deleted list with that name. They can be put back for a week.")
                data["gone"] = [x for x in data["gone"] if x is not back[0]]
                x = {k: v for k, v in back[0].items() if k != "gone"}
                if any(g["name"].lower() == x["name"].lower() for g in good):
                    x["name"] += " (earlier)"
                lists.append(x)
                self._write(data)
                return self._load_one(x), [f"Put back {_said([x['name']])}."]
            if only is not None:
                here = next((g for g in good if g["id"] == only), None)
                if here is None:
                    raise LookupError("That list isn't there any more.")
            else:
                other = tick or untick or remove or delete or rename or clear_ticked
                # nothing but a name: a list called exactly that
                found = [g for g in _find(name, good) if add or other or _key(g["name"]) == _key(name)]
                if found or other:
                    here = self.named(name, good) if add or other else found[0]
                else:
                    label = _tidy(re.sub(r"^(?:the|my|our|a)\s+|\s+list$", "", _tidy(name, 80), flags=re.I), 60)
                    if not label:
                        raise ValueError("The list needs a name.")
                    if len(good) >= MAX_LISTS:
                        raise ValueError(f"There are {MAX_LISTS} lists already; delete one first.")
                    here = {"id": data["next_id"], "name": label[0].upper() + label[1:], "made": now.isoformat(timespec="seconds"),
                            "by": by, "things": []}
                    data["next_id"] += 1
                    lists.append(here)
                    good.append(here)
                    did.append(f"Made a new list, {_said([here['name']])}.")
            things = here["things"]
            for text in add:
                text = _tidy(text)
                if not text:
                    continue
                there = next((t for t in things if t["text"].lower() == text.lower()), None)
                if there and not there["done"]:
                    did.append(f"{_said([there['text']])} was already on it.")
                elif there:
                    there["done"] = False
                    did.append(f"{_said([there['text']])} is open again.")
                elif len(things) >= MAX_ITEMS:
                    raise ValueError(f"That list is full ({MAX_ITEMS} things).")
                else:
                    things.append({"id": max((t["id"] for t in things), default=0) + 1, "text": text, "done": False})
                    did.append(f"Added {_said([text])}.")
            for wanted, what in ((tick, "tick"), (untick, "untick"), (remove, "remove")):
                for w in wanted:
                    t = self._thing(w, things, now_done={"tick": False, "untick": True}.get(what))
                    if what == "remove":
                        things.remove(t)
                        did.append(f"Took off {_said([t['text']])}.")
                    else:
                        t["done"] = what == "tick"
                        did.append(f"{'Ticked' if t['done'] else 'Unticked'} {_said([t['text']])}.")
            if clear_ticked:
                n = sum(t["done"] for t in things)
                here["things"] = things = [t for t in things if not t["done"]]
                did.append(f"Took off {n} ticked thing{'s' * (n != 1)}." if n else "Nothing on it was ticked.")
            if rename and _tidy(rename, 60):
                if any(g is not here and g["name"].lower() == _tidy(rename, 60).lower() for g in good):
                    raise ValueError(f"There's already a list called {_said([_tidy(rename, 60)])}.")
                did.append(f"Renamed {_said([here['name']])} to {_said([_tidy(rename, 60)])}.")
                here["name"] = _tidy(rename, 60)
            at = next(i for i, d in enumerate(lists) if d.get("id") == here["id"])
            if delete:
                lists.pop(at)
                data["gone"].append({**here, "gone": now.timestamp()})
                did.append(f"Deleted the list {_said([here['name']])}. It can be put back for a week.")
                here = None
            else:
                lists[at] = here
            self._write(data)
            return here, did

    def stamp(self) -> int:
        """Changes when they do."""
        try:
            return round(self.path.stat().st_mtime * 1000)
        except OSError:
            return 0

    def page(self, now: datetime) -> dict:
        """What the app and the phone show."""
        return {"lists": [{k: x[k] for k in ("id", "name", "things")} for x in self.all()],
                "gone": [{"id": x["id"], "name": x["name"]} for x in self.gone(now)], "stamp": self.stamp()}

    def asked(self, data: dict, now: datetime, by: str) -> dict:
        """A change made on a page: {"id" of the list, or its "name"; "add",
        "tick", "untick", "remove", "rename", "clear_ticked", "delete",
        "put_back"}. Returns page(), and what was done."""
        def some(k, kind):
            v = data.get(k)
            return [kind(x) for x in (v if isinstance(v, list) else [] if v is None else [v])][:MAX_ITEMS]
        only = data.get("id")
        _, did = self.change(str(data.get("name") or ""), now=now, only=None if only is None else int(only), by=by,
                             add=some("add", str), tick=some("tick", int), untick=some("untick", int), remove=some("remove", int),
                             rename=str(data.get("rename") or ""), clear_ticked=bool(data.get("clear_ticked")),
                             delete=bool(data.get("delete")), put_back=bool(data.get("put_back")))
        return {**self.page(now), "did": " ".join(did)}

    @staticmethod
    def _thing(wanted, things: list[dict], now_done: bool | None) -> dict:
        """One thing on the list, by its number (from a page) or in words. Of
        two it could be, the one that's `now_done` (or isn't) is meant."""
        if isinstance(wanted, int):
            t = next((t for t in things if t["id"] == wanted), None)
            if t is None:
                raise LookupError("That isn't on the list any more.")
            return t
        found = _find(str(wanted), things, lambda t: t["text"], loose=True)
        if now_done is not None and len(found) > 1:
            found = [t for t in found if t["done"] == now_done] or found
        if len(found) == 1:
            return found[0]
        if found:
            raise LookupError(f"\u201c{_tidy(wanted, 60)}\u201d could be {_said([t['text'] for t in found[:5]])}. Which one?")
        raise LookupError(f"\u201c{_tidy(wanted, 60)}\u201d isn't on that list." +
                          (f" On it: {_said([t['text'] for t in things[:12]])}." if things else " It's empty."))


def shown(x: dict) -> str:
    """One list, in words Claude can read."""
    left = [t for t in x["things"] if not t["done"]]
    done = [t for t in x["things"] if t["done"]]
    head = f"{x['name']}: " + (f"{len(left)} to go" if left else "nothing left on it" if done else "empty") + (f", {len(done)} ticked" if done else "")
    return "\n".join([head, *(f"- [ ] {t['text']}" for t in left), *(f"- [x] {t['text']}" for t in done)])


__all__ = ["Lists", "shown"]

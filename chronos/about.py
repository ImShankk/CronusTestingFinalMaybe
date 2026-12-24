"""What Chronos knows about itself: what's new, and how to use it.

docs/WHATS_NEW.md is the list of what's new, newest first:

    ## 24 December 2026: What it's about
    - One thing that's different for you.

The app shows what came with the last updates until you've seen it.
state/news.json remembers which was the newest you've seen. For "how do I...?"
there's docs/GUIDE.md, short enough to be read whole, and the settings.
"""
from __future__ import annotations

import json
import os
import re

from chronos import update
from chronos.config import ROOT, STATE_DIR
from chronos.log import log

FILE = ROOT / "docs" / "WHATS_NEW.md"
GUIDE = ROOT / "docs" / "GUIDE.md"
SEEN = STATE_DIR / "news.json"
AT_MOST = 3                      # an app that hasn't kept track yet shows no more than this


def entries() -> list[dict]:
    """[{"date", "title", "lines": [...]}], newest first."""
    try:
        text = FILE.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    out = []
    for block in re.split(r"^## ", text, flags=re.M)[1:]:
        head, *rest = block.strip().splitlines()
        date, _, title = head.partition(": ")
        lines, body = [], [x for x in rest if x.strip()]
        for x in body:                                       # a line that isn't a new point carries on the last one
            if x.startswith("- ") or not lines:
                lines.append(x.removeprefix("- ").strip())
            else:
                lines[-1] += " " + x.strip()
        out.append({"date": date.strip(), "title": title.strip(), "lines": lines})
    return out


def _name(e: dict) -> str:
    return f"{e['date']}: {e['title']}"


def unseen() -> list[dict]:
    all_ = entries()
    try:
        last = json.loads(SEEN.read_text(encoding="utf-8")).get("seen")
    except (OSError, ValueError, AttributeError):
        last = None
    names = [_name(e) for e in all_]
    if last in names:
        return all_[:names.index(last)]
    if last is None and not update.record().get("to"):
        seen()                                               # a first installation: all of it is new, so none of it is news
        return []
    return all_[:AT_MOST]


def seen() -> None:
    all_ = entries()
    if not all_:
        return
    try:
        SEEN.parent.mkdir(parents=True, exist_ok=True)
        tmp = SEEN.with_suffix(".tmp")
        tmp.write_text(json.dumps({"seen": _name(all_[0])}), encoding="utf-8")
        os.replace(tmp, SEEN)
    except OSError as e:
        log(f"[about] couldn't write down what you've seen: {e!r}")


# ---- how do I...? ------------------------------------------------------------------
def guide() -> str:
    try:
        text = GUIDE.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return "The guide is missing."
    return text[text.index("\n- "):].replace("**", "").strip() if "\n- " in text else text


def settings() -> list[str]:
    """Every setting in the app, with how it's set now."""
    from chronos.api import SETTINGS
    from chronos.config import load
    cfg, out = load(), []
    for key, (kind, opts, label, when) in SETTINGS.items():
        v = cfg.get(key)
        said = ("on" if v else "off") if kind == "bool" else f"{len(v or [])} so far" if kind == "lines" else v if v not in ("", None) else "blank"
        out.append(f"{label.split(', one on each line')[0]}: {said}" + (f" (of {', '.join(map(str, opts))})" if kind == "choice" else "")
                   + ("" if when == "live" else " [from the next start]"))
    return out


def state(now: float) -> str:
    """The version, and how it stands with updates, in a sentence or two."""
    from chronos.config import load
    rec, version = update.record(), update.version()[:7]
    out = [f"Version {version or 'unknown'}."]
    if rec.get("held"):
        out.append(f"A newer one is waiting: {update.in_the_way(rec)}, so it wasn't put in. update_chronos would, and keep "
                   "those changes on a branch.")
    elif rec.get("status") == "undone":
        out.append(f"The last update didn't work here, so it {rec.get('why') or 'went back to the version before it'}.")
    elif rec.get("checked"):
        mins = max(0, round((now - float(rec["checked"])) / 60))
        ago = f"{mins} minute{'s' * (mins != 1)} ago" if mins < 90 else f"{round(mins / 60)} hours ago"
        out.append(f"Last looked for a newer one {ago}: {rec.get('why')}.")
    if not load().get("auto_update", True):
        out.append("Automatic updates are switched off (auto_update in chronos.json).")
    return " ".join(out)

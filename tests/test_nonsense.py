"""Every request of the pages and the phone, with nonsense in every field: a
polite no each time, never a crash, and nothing that only opens or changes
something real because the field was odd."""
import json
import re
from datetime import timedelta
from urllib.parse import quote

import pytest
from test_phone import _paired, _req, served  # noqa: F401

from chronos import about, config

ODD = [None, "", " ", -1, 0, 7, 10 ** 30, 1.5, float("1e400"), True, [], [None], ["x", {}], {}, {"a": 1}, "x" * 5000, "../../etc/passwd",
       "C:\\Windows\\win.ini", "\x00", "\ud800", "NaN", "'; DROP TABLE x; --", "2026-99-99"]
# these reach out of the test: another program, the update, the disk
LEAVE = ("/api/phone/setup", "/api/phone/off", "/api/update/now", "/api/backups", "/api/report", "/api/voice", "/api/memory/reindex")


@pytest.mark.parametrize("who", ["window", "phone"])
def test_nonsense_gets_a_polite_no(served, who, tmp_path, monkeypatch):  # noqa: F811
    a, _ = served
    monkeypatch.setattr(about, "SEEN", tmp_path / "news.json")
    for text in ("one", "water the plants"):              # (True and 1.5 do count as number one)
        a.store.add(text, a.now() + timedelta(days=1))
    a.store.cancel(1)
    a.routines.add(name="One", instruction="x", when=a.now() + timedelta(days=1), repeat="daily", now=a.now())
    a.routines.remove(1)
    a.routines.add(name="Tidy", instruction="tidy up", when=a.now() + timedelta(days=1), repeat="daily", now=a.now())
    a.lists.change("shopping", now=a.now(), add=["milk"])
    if who == "phone":
        host, h = None, _paired(a)[1]
    else:
        host, h = f"127.0.0.1:{a.server.port}", {"X-Chronos-Token": a.server.token}
    text = (config.ROOT / "chronos" / ("phone.py" if who == "phone" else "api.py")).read_text(encoding="utf-8")
    all_of = sorted(set(re.findall(r'path == "(/(?:api|phone)/[^"]+)"', text)))
    fields = set(re.findall(r'(?:data|q)(?:\.get\(|\[)"(\w+)"', text))
    assert len(all_of) > 12 and len(fields) > 6
    bad = []
    for path in all_of:
        if path.startswith(LEAVE) or path == "/phone/unpair":
            continue
        for odd in ODD:
            body = json.dumps(dict.fromkeys(fields, odd)).encode()
            for method, p, data in (("POST", path, body), ("GET", path + "?" + "&".join(f"{f}={quote(str(odd), errors='replace')[:300]}" for f in fields), None)):
                st, out, _ = _req(a, method, p, data, host=host, headers=h)
                if st >= 500:
                    bad.append(f"{method} {path} {str(odd)[:30]!r}: {st} {out[:120]!r}")
        for data in (b"", b"[]", b"null", b"{", b"\xff\xfe", b'"x"'):
            st, out, _ = _req(a, "POST", path, data, host=host, headers=h)
            if st >= 500:
                bad.append(f"POST {path} {data!r}: {st} {out[:120]!r}")
    assert [r.text for r in a.store.all()] == ["water the plants"] and [r.name for r in a.routines.all()] == ["Tidy"]
    assert any(x["name"] == "Shopping" and x["things"][0]["text"] == "milk" for x in a.lists.all())
    assert not bad, f"{len(bad)}:\n" + "\n".join(bad[:60])

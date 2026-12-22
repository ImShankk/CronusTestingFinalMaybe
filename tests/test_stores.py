"""Reminders, routines and paired phones survive a damaged file, a busy disk
and a nonsense entry. Losing them quietly is the worst thing Chronos can do
with them."""
import json
import os
import threading
from datetime import datetime, timedelta, timezone

import pytest

from chronos import config, reminders
from chronos.phone import Devices
from chronos.reminders import ReminderStore, Unreadable
from chronos.routines import RoutineStore

NOW = datetime(2026, 7, 1, 9, 0, tzinfo=timezone.utc)
DAMAGE = [b"", b'{"next_id": 3, "items": [{"id": 1, "te', b"\x00" * 400, b"[]", b'{"items": "none"}', b"\xff\xfe\x00"]


@pytest.fixture
def store(tmp_path):
    s = ReminderStore(tmp_path / "reminders.json")
    s.add("call mum", NOW + timedelta(hours=1), now=NOW)
    s.add("water the plants", NOW + timedelta(hours=2), repeat="daily", now=NOW)
    return s


@pytest.mark.parametrize("junk", DAMAGE)
def test_a_damaged_file_comes_back_from_its_copy(store, junk):
    store.path.write_bytes(junk)
    assert [r.text for r in store.all()] == ["call mum", "water the plants"]
    assert store.path.with_name("reminders.damaged.json").read_bytes() == junk      # kept, to look at
    assert ReminderStore(store.path).restored()["from_backup"] is True              # any process can tell you
    assert store.restored() is None                                                 # once
    r, made = store.add("new one", NOW + timedelta(hours=3), now=NOW)
    assert made and r.id == 3 and len(store.all()) == 3


def test_adding_to_a_damaged_file_does_not_empty_it(store):
    """This is how the whole list used to vanish: unreadable, so treated as
    empty, so the next reminder was written over it."""
    store.path.write_bytes(b"{ damaged")
    store.add("new one", NOW + timedelta(hours=3), now=NOW)
    assert [r.text for r in store.all()] == ["call mum", "water the plants", "new one"]


def test_with_no_copy_the_damaged_file_is_still_kept(store):
    store._backup.unlink()
    store.path.write_bytes(b"{ damaged")
    assert store.all() == [] and store.restored()["from_backup"] is False
    assert store.path.with_name("reminders.damaged.json").read_bytes() == b"{ damaged"


def test_a_file_from_before_there_were_copies_gets_one(store):
    store._backup.unlink()
    store.back_up()
    store.path.write_bytes(b"")
    assert len(store.all()) == 2


def test_a_file_that_cannot_be_read_is_never_overwritten(store, monkeypatch):
    before = store.path.read_bytes()
    monkeypatch.setattr(reminders.time, "sleep", lambda s: None)
    real = type(store.path).read_bytes

    def locked(self):
        if self == store.path:
            raise PermissionError("in use by another program")
        return real(self)
    with monkeypatch.context() as m:
        m.setattr(type(store.path), "read_bytes", locked)
        with pytest.raises(Unreadable):
            store.add("new one", NOW + timedelta(hours=3), now=NOW)
        with pytest.raises(Unreadable):
            store.pop_due(NOW + timedelta(hours=5))
    assert store.path.read_bytes() == before and not store._lockfile.exists()


def test_one_nonsense_entry_does_not_stop_the_rest(store):
    data = json.loads(store.path.read_text())
    odd = [{"id": 90}, {"id": 91, "text": "x", "due": "tomorrow-ish"}, {"id": 92, "text": "x", "due": "2026-07-01T09:30:00"},
           {"id": 93, "text": "x", "due": NOW.isoformat(), "repeat": "sometimes"}, {"text": None, "due": None}]
    data["items"] = odd[:2] + data["items"] + odd[2:]
    store.path.write_text(json.dumps(data))
    assert [r.text for r in store.all()] == ["call mum", "water the plants"]
    assert [r.text for r, _ in store.pop_due(NOW + timedelta(hours=5))] == ["call mum", "water the plants"]
    left = json.loads(store.path.read_text())["items"]
    assert all(o in left for o in odd) and len(left) == len(odd) + 1       # skipped, not thrown away
    assert store.add("another", NOW + timedelta(hours=9), now=NOW)[1] and store.cancel(90) is None


def test_two_processes_meeting_a_damaged_file_mend_it_once(store):
    store.path.write_bytes(b"{ damaged")
    got = []
    ts = [threading.Thread(target=lambda: got.append(len(ReminderStore(store.path).all()))) for _ in range(8)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert got == [2] * 8


def test_a_full_disk_leaves_the_old_file(store, monkeypatch):
    before = store.path.read_bytes()

    def full(fd):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(reminders.os, "fsync", full)
    with pytest.raises(OSError):
        store.add("new one", NOW + timedelta(hours=3), now=NOW)
    assert store.path.read_bytes() == before


def test_routines_and_phones_are_protected_too(tmp_path):
    r = RoutineStore(tmp_path / "routines.json")
    r.add(name="Brief", instruction="read the news", when=NOW + timedelta(hours=1), now=NOW)
    r.path.write_bytes(b"")
    assert [x.name for x in r.all()] == ["Brief"] and r.notices() == []
    d = Devices(tmp_path / "phone.json")
    _, token = d.pair(d.start_pairing(), "iPhone")
    d.path.write_bytes(b"\x00\x00")
    assert d.find(token)["name"] == "iPhone"                 # still paired


def test_one_nonsense_routine_does_not_stop_the_rest(tmp_path):
    r = RoutineStore(tmp_path / "routines.json")
    r.add(name="Brief", instruction="read the news", when=NOW + timedelta(hours=1), now=NOW)
    data = json.loads(r.path.read_text())
    data["items"].insert(0, {"id": 9, "name": "Odd", "at": "whenever"})
    r.path.write_text(json.dumps(data))
    assert [x.name for x in r.due(NOW + timedelta(hours=2))] == ["Brief"]
    assert r.add(name="Other", instruction="x", when=NOW + timedelta(hours=1), now=NOW)[1]


def test_a_slip_in_the_settings_file_is_not_lost(tmp_path):
    p = tmp_path / "chronos.json"
    p.write_text('{"user_name": "Sam",\n "speed": 1.1,,}')
    config.save_key("hands_free", True, p)
    assert json.loads(p.read_text()) == {"hands_free": True}
    assert "Sam" in (tmp_path / "chronos.damaged.json").read_text()


def test_a_busy_approvals_file_is_not_emptied(tmp_path, monkeypatch):
    from chronos import approvals
    from pathlib import Path
    a = approvals.Approvals(tmp_path / "approvals.json")
    a.add("read:account:gmail", "read your email")
    before = a.path.read_text()

    def busy(self, *k, **kw):
        raise PermissionError("busy")
    with monkeypatch.context() as m:
        m.setattr(Path, "read_text", busy)
        a.add("open:app:notepad", "x")
        assert not a.has("read:account:gmail")               # unreadable: ask, don't assume
        assert a.tidy() == 0
    assert a.path.read_text() == before


def test_a_damaged_list_of_calendars_comes_back(tmp_path):
    """Losing it would mean finding every calendar's private address again."""
    from datetime import datetime, timezone

    from chronos import watch
    page = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nEND:VCALENDAR\r\n"
    h = watch.Heads(tmp_path / "watch.json")
    h.add_feed("https://example.com/a.ics", "Work", True, datetime.now(timezone.utc), fetch=lambda u: page)
    h.set(quiet_from="23:00")
    h.back_up()
    h.path.write_bytes(b"")
    assert [f["name"] for f in h.feeds()] == ["Work"] and h.prefs()["quiet_from"] == "23:00" and h.restored()["from_backup"]

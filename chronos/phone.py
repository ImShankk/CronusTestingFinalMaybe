"""Chronos on the phone: a home-screen web app served by the engine.

The phone reaches this PC through Tailscale (a private network between
your own devices), which also gives it the HTTPS address iPhone Safari
needs before it will use the microphone. Nothing is opened to the internet.

  Devices      paired phones (state/phone.json): a hashed sign-in token
               each, plus where to send its notifications
  PhoneVoice   Chronos's own voice, rendered on this PC and sent to the
               phone a sentence at a time (same interface as the mouth)
  VoiceRouter  sends speech to the PC speakers or the phone
  PhoneApi     the /phone/... requests the phone app makes

Pairing: the PC shows an 8-digit code (and a QR code with a link that holds
it) for 10 minutes; the phone trades it for a long random token kept in an
HttpOnly cookie. Every request after that must carry the cookie, and every
change must also carry a custom header no other web page can send.
"""
from __future__ import annotations

import hashlib
import io
import json
import queue
import secrets
import threading
import time
from collections import deque
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import numpy as np

from chronos import activity, clock, files, find, history, share, webpush
from chronos.bus import numbers
from chronos.log import log
from chronos.reminders import LockedJson

COOKIE = "chronos_phone"
PAIR_TTL_S = 600
PAIR_USES = 3            # Safari and the home-screen app may each need it once
PAIR_FAILS = 5           # wrong codes before the code stops working
SEEN_S = 35              # the phone long-polls every 20 s while it's open
POLL_WAIT_S = 20
MAX_AUDIO = 8_000_000    # a 90 s recording is well under 1 MB


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def push_help(status: int, reason: str) -> str:
    """What a push service's answer means, in plain words."""
    if 200 <= status < 300:
        return "Apple accepted it. If nothing shows, check Settings > Notifications > Chronos, and Focus modes."
    if status in (404, 410):
        return "This phone dropped its notification sign-up. Turn notifications on again in the menu."
    if status == 403 or "Jwt" in reason or "Vapid" in reason:
        return f"Apple refused this PC's signature ({reason or status})."
    if status == 0:
        return f"The PC couldn't reach Apple's push service ({reason or 'no connection'})."
    return f"Apple refused it: {reason or status}."


def device_name(user_agent: str) -> str:
    ua = user_agent or ""
    for key, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android phone")):
        if key in ua:
            return name
    return "Browser"


class PairError(Exception):
    pass


class Devices(LockedJson):
    def _empty(self) -> dict:
        return {"next_id": 1, "items": [], "pairing": None}

    def __init__(self, path: Path):
        super().__init__(path)
        self._seen_written: dict[int, float] = {}

    def all(self) -> list[dict]:
        return list(self._read()["items"])

    def start_pairing(self, now: float | None = None) -> str:
        """A fresh 8-digit code; any earlier one stops working."""
        now = now or time.time()
        code = f"{secrets.randbelow(10 ** 8):08d}"
        with self._locked():
            data = self._read()
            data["pairing"] = {"hash": _hash(code), "expires": now + PAIR_TTL_S, "uses": 0, "fails": 0}
            self._write(data)
        return code

    def pairing(self, now: float | None = None) -> dict | None:
        p = self._read().get("pairing")
        now = now or time.time()
        if not p or p["expires"] <= now or p["uses"] >= PAIR_USES or p["fails"] >= PAIR_FAILS:
            return None
        return {"expires_in": int(p["expires"] - now), "uses_left": PAIR_USES - p["uses"]}

    def cancel_pairing(self) -> None:
        with self._locked():
            data = self._read()
            data["pairing"] = None
            self._write(data)

    def pair(self, code: str, name: str, now: float | None = None) -> tuple[dict, str]:
        now = now or time.time()
        code = "".join(ch for ch in str(code) if ch.isdigit())
        with self._locked():
            data = self._read()
            p = data.get("pairing")
            if not p or p["expires"] <= now or p["uses"] >= PAIR_USES or p["fails"] >= PAIR_FAILS:
                raise PairError("No pairing code is active. On the PC, open Chronos, go to Phone "
                                "and press Pair a phone.")
            if not secrets.compare_digest(_hash(code), p["hash"]):
                p["fails"] += 1
                self._write(data)
                left = PAIR_FAILS - p["fails"]
                raise PairError("That code isn't right." + (f" {left} {'try' if left == 1 else 'tries'} left." if left else
                                                            " The code has stopped working; make a new one."))
            p["uses"] += 1
            token = secrets.token_urlsafe(32)
            dev = {"id": data["next_id"], "name": name, "token": _hash(token), "created": now,
                   "last_seen": now, "push": None}
            data["next_id"] += 1
            data["items"].append(dev)
            self._write(data)
        return self.public(dev), token

    def find(self, token: str) -> dict | None:
        if not token:
            return None
        h = _hash(token)
        for d in self._read()["items"]:
            if secrets.compare_digest(d.get("token", ""), h):
                return d
        return None

    def seen(self, dev_id: int, now: float | None = None) -> None:
        """Note when a device was last here (written at most every 5 minutes)."""
        now = now or time.time()
        if now - self._seen_written.get(dev_id, 0) < 300:
            return
        self._seen_written[dev_id] = now
        self._change(dev_id, lambda d: d.update(last_seen=now))

    def set_push(self, dev_id: int, sub: dict | None) -> bool:
        return self._change(dev_id, lambda d: d.update(push=sub))

    def rename(self, dev_id: int, name: str) -> bool:
        return self._change(dev_id, lambda d: d.update(name=name[:40]))

    def remove(self, dev_id: int) -> bool:
        with self._locked():
            data = self._read()
            keep = [d for d in data["items"] if d["id"] != dev_id]
            if len(keep) == len(data["items"]):
                return False
            data["items"] = keep
            self._write(data)
            return True

    def _change(self, dev_id: int, fn) -> bool:
        with self._locked():
            data = self._read()
            for d in data["items"]:
                if d["id"] == dev_id:
                    fn(d)
                    self._write(data)
                    return True
            return False

    @staticmethod
    def public(d: dict) -> dict:
        return {"id": d["id"], "name": d.get("name", ""), "created": d.get("created"),
                "last_seen": d.get("last_seen"), "notifications": bool(d.get("push"))}


# ---- voice --------------------------------------------------------------------------
def encode_mp3(audio: np.ndarray, rate: int = 24000) -> bytes:
    import soundfile as sf
    buf = io.BytesIO()
    sf.write(buf, np.clip(audio, -1, 1), rate, format="MP3", subtype="MPEG_LAYER_III")
    return buf.getvalue()


class PhoneVoice:
    """Speech for the phone: each sentence is rendered with the same voice as
    the PC (one at a time; the voice model isn't shared mid-sentence),
    encoded to MP3 and kept for the phone to fetch. The phone plays them in
    order. If the phone has its sound off, nothing is rendered: the words
    still appear."""

    def __init__(self, bus, engine=lambda: None, lock: threading.Lock | None = None):
        self.bus = bus
        self.engine = engine                  # () -> a synth engine, or None
        self.lock = lock or threading.Lock()
        self.wanted = True                    # the phone has its sound on
        self.on_drained = None
        self._gen = 0
        self._pending = 0
        self._plock = threading.Lock()
        self._idle = threading.Event()
        self._idle.set()
        self._q: queue.Queue = queue.Queue()
        self._seq = numbers()
        self.clips: deque[dict] = deque(maxlen=40)
        self._stop = threading.Event()
        threading.Thread(target=self._loop, name="phone-voice", daemon=True).start()

    @property
    def speaking(self) -> bool:
        return not self._idle.is_set()

    def say(self, text: str, on_start=None, exact: bool = False) -> None:
        from chronos import words
        from chronos.speakable import speakable
        from chronos.speech import for_speech
        spoken = for_speech(text)
        spoken = speakable(spoken if exact else words.spoken(spoken))
        if not spoken:
            return
        with self._plock:
            self._pending += 1
            self._idle.clear()
            self._q.put((self._gen, spoken, on_start))

    def ring(self) -> None:
        """The bell of a timer, in turn with what's being said."""
        from chronos.mouth import bell
        with self._plock:
            self._pending += 1
            self._idle.clear()
            self._q.put((self._gen, bell(), None))

    def stop(self) -> None:
        with self._plock:
            self._gen += 1
            self._pending = 0
            try:
                while True:
                    self._q.get_nowait()
            except queue.Empty:
                pass
            self.clips.clear()
            self._idle.set()
        self.bus.bump()

    def set_ticking(self, on: bool) -> None:
        pass                                  # the phone shows thinking; no tick down the line

    def wait_done(self, timeout: float | None = None) -> bool:
        return self._idle.wait(timeout)

    def shutdown(self) -> None:
        self.stop()
        self._stop.set()

    def clips_after(self, seq: int) -> list[dict]:
        return [{"seq": c["seq"], "ms": c["ms"]} for c in list(self.clips) if c["seq"] > seq]

    def clip(self, seq: int) -> bytes | None:
        for c in list(self.clips):
            if c["seq"] == seq:
                return c["mp3"]
        return None

    def _render(self, text: str | np.ndarray) -> np.ndarray | None:
        if isinstance(text, np.ndarray):
            return text if self.wanted else None
        engine = self.engine()
        if engine is None or not self.wanted:
            return None
        with self.lock:
            parts = [a for a in engine.synth(text) if a is not None and a.size]
        return np.concatenate(parts).astype(np.float32) if parts else None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                gen, text, on_start = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            if gen != self._gen:
                continue
            try:
                audio = self._render(text)
                if audio is not None and gen == self._gen:
                    mp3 = encode_mp3(audio)
                    self.clips.append({"seq": next(self._seq), "mp3": mp3, "ms": int(audio.size / 24)})
            except Exception as e:
                log(f"[phone] voice failed for {text[:60]!r}: {e!r}")
            if gen == self._gen:
                if on_start is not None:
                    try:
                        on_start()
                    except Exception:
                        pass
                self._finish(gen)
            self.bus.bump()

    def _finish(self, gen: int) -> None:
        with self._plock:
            if gen != self._gen:
                return
            self._pending = max(0, self._pending - 1)
            done = self._pending == 0
            if done:
                self._idle.set()
        if done:
            cb = self.on_drained
            if cb:
                try:
                    cb()
                except Exception:
                    pass


class VoiceRouter:
    """What the rest of Chronos calls "the mouth": speech goes to the PC
    speakers or to the phone, depending on where the conversation is."""

    def __init__(self, pc, phone: PhoneVoice):
        self.pc = pc
        self.phone = phone
        self.target = "pc"

    @property
    def engine(self):
        return self.pc.engine

    @engine.setter
    def engine(self, value) -> None:
        self.pc.engine = value

    def __getattr__(self, name):
        # anything else (the PC mouth's internals) reads from the PC mouth
        return getattr(self.__dict__["pc"], name)

    @property
    def on_drained(self):
        return self.pc.on_drained

    @on_drained.setter
    def on_drained(self, fn) -> None:
        self.pc.on_drained = fn
        self.phone.on_drained = fn

    def warm(self):
        return self.pc.warm()

    @property
    def speaking(self) -> bool:
        return self.pc.speaking or self.phone.speaking

    def say(self, text: str, on_start=None, to: str | None = None, exact: bool = False) -> None:
        (self.phone if (to or self.target) == "phone" else self.pc).say(text, on_start=on_start, exact=exact)

    def ring(self, to: str | None = None) -> None:
        (self.phone if (to or self.target) == "phone" else self.pc).ring()

    def stop(self) -> None:
        self.pc.stop()
        self.phone.stop()

    def set_ticking(self, on: bool) -> None:
        self.pc.set_ticking(bool(on) and self.target == "pc")

    def wait_done(self, timeout: float | None = None) -> bool:
        end = time.monotonic() + (timeout if timeout is not None else 1e9)
        ok = self.pc.wait_done(timeout)
        return self.phone.wait_done(max(0.0, end - time.monotonic())) and ok

    def shutdown(self) -> None:
        self.pc.shutdown()
        self.phone.shutdown()


# ---- the phone's requests -----------------------------------------------------------
class PhoneError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


def _object(body: bytes) -> dict:
    data = json.loads(body or b"{}")
    if not isinstance(data, dict):
        raise ValueError("not an object")
    return data


class PhoneApi:
    """Everything under /phone/. `handle` returns (status, content type,
    body, extra headers); the face server does the HTTP."""

    def __init__(self, app):
        self.app = app

    # -- helpers --
    @staticmethod
    def token_from(headers) -> str:
        c = SimpleCookie()
        try:
            c.load(headers.get("Cookie") or "")
        except Exception:
            return ""
        m = c.get(COOKIE)
        return m.value if m else ""

    @staticmethod
    def cookie(token: str, secure: bool, clear: bool = False) -> str:
        parts = [f"{COOKIE}={'' if clear else token}", "Path=/", "HttpOnly", "SameSite=Strict",
                 "Max-Age=0" if clear else f"Max-Age={400 * 86400}"]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)

    def _json(self, obj, code: int = 200, headers: dict | None = None):
        return code, "application/json", json.dumps(obj, ensure_ascii=False).encode("utf-8"), headers or {}

    # -- dispatch --
    def handle(self, method: str, raw_path: str, headers, body: bytes, secure: bool):
        app = self.app
        u = urlsplit(raw_path)
        path, q = u.path, {k: v[0] for k, v in parse_qs(u.query).items()}
        if method == "POST" and headers.get("X-Chronos-Phone") != "1":
            return self._json({"error": "forbidden"}, 403)
        try:
            if path == "/phone/pair" and method == "POST":
                data = _object(body)
                try:
                    dev, token = app.devices.pair(data.get("code", ""), device_name(headers.get("User-Agent", "")))
                except PairError as e:
                    return self._json({"error": str(e)}, 403)
                activity.record("phone", event="paired", device=dev["name"], id=dev["id"])
                log(f"[phone] paired device #{dev['id']} ({dev['name']})")
                return self._json({"paired": True, "device": dev},
                                  headers={"Set-Cookie": self.cookie(token, secure)})
            dev = app.devices.find(self.token_from(headers))
            if path == "/phone/hello" and method == "GET":
                if dev is None:
                    return self._json({"paired": False})
                got = {"paired": True, "device": app.devices.public(dev), "push_key": app.push_keys.public(),
                       "name": app.name, "user": app.cfg.get("user_name") or ""}
                if q.get("turns"):                    # opening the app is one trip to the PC, not one for each of these
                    app.phone_here(True)
                    got |= {"turns": self._turns(q["turns"]), "state": self.state(0)}
                return self._json(got)
            if dev is None:
                return self._json({"error": "not paired"}, 401)
            app.devices.seen(dev["id"])
            if method == "GET":
                return self._get(dev, path, q)
            if path == "/phone/listen":
                return self._listen(dev, body, headers.get("Content-Type", ""))
            return self._post(dev, path, _object(body), secure)
        except PhoneError as e:
            return self._json({"error": str(e)}, e.code)
        except (ValueError, TypeError, KeyError, OverflowError) as e:
            return self._json({"error": f"bad request: {e}"}, 400)

    def _get(self, dev, path, q):
        app = self.app
        if path == "/phone/state":
            app.phone_here(True)
            app.phone_voice.wanted = q.get("voice", "1") == "1"
            v = int(q.get("v", -1))
            if v == app.bus.version:
                app.bus.wait_change(v, float(q.get("wait", POLL_WAIT_S)))
            if app.phone_visible:                 # it may have been put away while this waited
                app.phone_here(True)
            # what was said meanwhile, read before how things are now: nothing falls between the two
            more = {"turns": self._turns(q["turns"])} if q.get("turns") else {}
            return self._json({**self.state(int(q.get("clip", 0))), **more})
        if path == "/phone/audio":
            mp3 = app.phone_voice.clip(int(q.get("seq", 0)))
            if mp3 is None:
                return self._json({"error": "gone"}, 404)
            return 200, "audio/mpeg", mp3, {}
        if path == "/phone/lists":
            return self._json(app.lists.page(app.now()))
        if path == "/phone/files":
            return self._json({"files": app.shared.all()})
        if path == "/phone/history":
            return self._json({"turns": self._turns(q.get("limit", 40))})
        raise PhoneError(404, "not found")

    @staticmethod
    def _turns(n) -> list[dict]:
        """The last `n` things said, with the cards that were shown with them."""
        return [{"t": t.get("t"), "you": t.get("you", ""), "chronos": t.get("chronos", ""), "source": t.get("source", ""),
                 **({"cards": t["cards"]} if t.get("cards") else {})} for t in history.recent(max(1, min(int(n), 200)))]

    # -- files: these don't come through `handle`, since they can be large --
    def give(self, headers, raw_path: str):
        """A file that was put on the phone: share.Given, or a refusal like handle's."""
        if self.app.devices.find(self.token_from(headers)) is None:
            return self._json({"error": "not paired"}, 401)
        q = parse_qs(urlsplit(raw_path).query)
        fid = (q.get("id") or [""])[0]
        got = self.app.shared.open(int(fid)) if fid.isdigit() else None
        return got or self._json({"error": "That file isn't there any more. Ask for it again."}, 404)

    def take(self, headers, raw_path: str, body):
        """A file from the phone. Nothing of it is read before it's clear who sends it."""
        dev = self.app.devices.find(self.token_from(headers))
        if dev is None or headers.get("X-Chronos-Phone") != "1":
            return self._json({"error": "not paired"}, 401)
        size = headers.get("Content-Length") or ""
        name = (parse_qs(urlsplit(raw_path).query).get("name") or [""])[0]
        try:
            to = share.receive(body, int(size) if size.isdigit() else 0, name, find.downloads())
        except files.FilesError as e:
            return self._json({"error": str(e)}, 400)
        except TimeoutError:
            return self._json({"error": "The connection went quiet. Send it again."}, 400)
        self.app.devices.seen(dev["id"])
        activity.record("phone", event="sent a file", device=dev["name"], id=dev["id"], name=to.name, size=int(size))
        log(f"[phone] #{dev['id']} sent a file ({int(size) / 1e6:.1f} MB)")
        self.app._from_thread("sent", str(to), dev["id"])
        return self._json({"name": to.name, "folder": to.parent.name})

    def _post(self, dev, path, data, secure):
        app = self.app
        if path == "/phone/ask":
            text = str(data.get("text", "")).strip()[:4000]
            if text:
                app.phone_here(True)
                app.phone_device = dev["id"]
                app._from_thread("phone", text, None)
            return self._json({"ok": True})
        if path == "/phone/permit":
            app._from_thread("permit", str(data.get("id", "")), bool(data.get("allow")), "phone")
            return self._json({"ok": True})
        if path == "/phone/interrupt":
            app._from_thread("interrupt")
            return self._json({"ok": True})
        if path == "/phone/task/cancel":
            wid = str(data.get("id", ""))
            if wid not in [str(w["id"]) for w in app.bus.snapshot()["tasks"]]:
                raise PhoneError(404, "that isn't running any more")
            app._from_thread("work_stop", wid, "phone")
            return self._json({"ok": True})
        if path == "/phone/reminder":        # one that has just gone off: again later, or done
            try:
                at = app.put_off(int(data.get("id", 0)), str(data.get("when") or ""), "phone")
            except LookupError as e:
                raise PhoneError(404, str(e.args[0]))
            except ValueError as e:
                raise PhoneError(400, str(e))
            return self._json({"when": clock.spoken_when(at, app.now()) if at else ""})
        if path == "/phone/lists":
            try:
                return self._json(app.change_list(data, "phone"))
            except LookupError as e:
                raise PhoneError(404, str(e.args[0]))
            except (ValueError, TypeError, OverflowError) as e:
                raise PhoneError(400, str(e))
        if path == "/phone/dismiss":
            app.bus.dismiss_card(int(data.get("seq", 0)))
            return self._json({"ok": True})
        if path == "/phone/hidden":
            app.phone_here(False)
            return self._json({"ok": True})
        if path == "/phone/push":
            sub = data.get("subscription")
            if sub is not None:
                if not (isinstance(sub, dict) and webpush.allowed(str(sub.get("endpoint", "")))
                        and (sub.get("keys") or {}).get("p256dh") and (sub.get("keys") or {}).get("auth")):
                    raise PhoneError(400, "not a usable push subscription")
                sub = {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["keys"]["p256dh"],
                                                             "auth": sub["keys"]["auth"]}}
            app.devices.set_push(dev["id"], sub)
            activity.record("phone", event="notifications on" if sub else "notifications off",
                            device=dev["name"], id=dev["id"])
            return self._json({"notifications": bool(sub)})
        if path == "/phone/test":
            if not dev.get("push"):
                raise PhoneError(409, "notifications aren't on for this phone")
            # sent here and now, so the phone hears what Apple said
            try:
                status, reason = webpush.send_detailed(app.push_keys, dev["push"],
                                                       {"title": app.name, "body": "Notifications work.",
                                                        "tag": "test", "url": "/m/"})
            except Exception as e:
                status, reason = 0, repr(e)[:200]
            activity.record("phone", event="notified", what="test", device=dev["name"], id=dev["id"],
                            ok=200 <= status < 300, status=status, reason=reason)
            log(f"[phone] test notification to #{dev['id']}: {status} {reason}")
            if status in (404, 410):
                app.devices.set_push(dev["id"], None)
            return self._json({"ok": 200 <= status < 300, "status": status, "reason": reason,
                               "help": push_help(status, reason)})
        if path == "/phone/unpair":
            app.devices.remove(dev["id"])
            activity.record("phone", event="unpaired", device=dev["name"], id=dev["id"], by="phone")
            return self._json({"paired": False}, headers={"Set-Cookie": self.cookie("", secure, clear=True)})
        raise PhoneError(404, "not found")

    def _listen(self, dev, body: bytes, ctype: str):
        """A hold-to-talk recording from the phone: transcribed here with the
        same speech recognition as the PC, then handled as if said aloud."""
        app = self.app
        if not body:
            raise PhoneError(400, "no audio")
        from faster_whisper.audio import decode_audio
        try:
            audio = decode_audio(io.BytesIO(body), sampling_rate=16000)
        except Exception as e:
            log(f"[phone] couldn't read the recording ({ctype}): {e!r}")
            raise PhoneError(415, "couldn't read that recording")
        started = time.monotonic() - audio.size / 16000
        ears = app.phone_ears()
        text = ears.transcribe(audio.astype(np.float32)) if ears is not None else ""
        if text:
            app.phone_device = dev["id"]
            app._from_thread("phone", text, started)
        return self._json({"text": text, "seconds": round(audio.size / 16000, 1)})

    def state(self, clip_seq: int) -> dict:
        app = self.app
        s = app.bus.snapshot()
        return {
            "version": s["version"], "state": s["state"], "activity": s["activity"],
            "captions": s["captions"], "cards": s["cards"], "pending": s["pending"],
            "coming": s["reminders"], "rang": s["rang"], "lists": s["lists"], "past": s["past"], "ts": s["ts"], "tasks": s["tasks"], "looking": time.time() - s["screen_at"] < 4,
            "clips": app.phone_voice.clips_after(clip_seq),
            "phone_turn": app.mouth.target == "phone",
            "brain": app.brain_ok, "name": app.name, "pages": s["info"].get("pages", ""),
        }

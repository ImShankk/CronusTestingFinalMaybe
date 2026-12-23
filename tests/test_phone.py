"""Phase 8: Chronos on the phone. QR codes, Web Push encryption, pairing,
the phone's requests and who may make them, speech routed to the phone, and
reminders and routine results going wherever the person is."""
import asyncio
import http.client
import io
import json
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from chronos import history, phone, presence, qr, tailscale, webpush
from chronos.bus import Bus
from chronos.reminders import FOLLOW_UP

from test_routines import RoutineBrain, _app, _routine, _run


# ---- QR codes -----------------------------------------------------------------------
def _decode(m):
    """An independent reader: format bits, unmask, zigzag, de-interleave,
    check every block's error correction, then parse byte mode."""
    size = len(m)
    ver = (size - 17) // 4
    fmt = 0
    for i in range(6):
        fmt |= m[i][8] << i                     # (x=8, y=i)
    fmt |= m[7][8] << 6
    fmt |= m[8][8] << 7
    fmt |= m[8][7] << 8
    for i in range(9, 15):
        fmt |= m[8][14 - i] << i
    mask = next(k for k in range(8) if qr.format_bits(k) == fmt)
    second = sum(m[8][size - 1 - i] << i for i in range(8)) | sum(m[size - 15 + i][8] << i for i in range(8, 15))
    assert second == fmt                         # both copies agree
    sym = qr._Symbol(ver)
    sym.function_patterns()
    order = []
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for y in rows:
            for x in (col, col - 1):
                if not sym.fixed[y][x]:
                    order.append((x, y))
        upward = not upward
        col -= 2
    bits = [int(m[y][x]) ^ int(qr.MASKS[mask](x, y) == 0) for x, y in order]
    nblocks, ecc = qr._NUM_BLOCKS[ver], qr._ECC_PER_BLOCK[ver]
    raw = qr._raw_modules(ver) // 8
    words = [int("".join(map(str, bits[i * 8:i * 8 + 8])), 2) for i in range(raw)]
    nshort = nblocks - raw % nblocks
    shortlen = raw // nblocks
    lens = [shortlen - ecc + (0 if i < nshort else 1) for i in range(nblocks)]
    blocks = [[] for _ in range(nblocks)]
    k = 0
    for i in range(max(lens)):
        for b in range(nblocks):
            if i < lens[b]:
                blocks[b].append(words[k])
                k += 1
    eccs = [[] for _ in range(nblocks)]
    for i in range(ecc):
        for b in range(nblocks):
            eccs[b].append(words[k])
            k += 1
    div = qr._rs_divisor(ecc)
    for b in range(nblocks):
        assert qr.rs_remainder(blocks[b], div) == eccs[b]
    data = [w for blk in blocks for w in blk]
    bitstr = "".join(f"{w:08b}" for w in data)
    assert bitstr[:4] == "0100"
    cc = 8 if ver <= 9 else 16
    n = int(bitstr[4:4 + cc], 2)
    body = bitstr[4 + cc:4 + cc + 8 * n]
    return bytes(int(body[i:i + 8], 2) for i in range(0, len(body), 8)).decode("utf-8"), ver


@pytest.mark.parametrize("text", ["hi", "https://desktop-abc.tail1234.ts.net/m/#pair=12345678",
                                  "x" * 70, "y" * 140, "z" * 200])
def test_qr_codes_read_back_exactly(text):
    got, ver = _decode(qr.matrix(text))
    assert got == text and 1 <= ver <= 10


def test_qr_constants_match_the_standard():
    assert qr.format_bits(0) == 0b101010000010010            # level M, mask 0
    assert qr.format_bits(1) == 0b101000100100101            # level M, mask 1
    assert qr.version_bits(7) == 0x07C94
    assert qr.alignment_positions(7) == [6, 22, 38]
    with pytest.raises(ValueError):
        qr.matrix("x" * 300)
    assert qr.svg("hello").startswith("<svg") and "<path" in qr.svg("hello")
    assert len(qr.terminal("hello").splitlines()) >= 12


# ---- Web Push -------------------------------------------------------------------------
def _subscriber():
    ua = ec.generate_private_key(ec.SECP256R1())
    auth = b"0123456789abcdef"
    return ua, {"p256dh": webpush.b64u(webpush._raw_public(ua)), "auth": webpush.b64u(auth)}, auth


def _decrypt(body: bytes, ua, auth: bytes) -> bytes:
    """The phone's side of RFC 8291, written out separately."""
    salt, rs, idlen = body[:16], int.from_bytes(body[16:20], "big"), body[20]
    as_public = body[21:21 + idlen]
    ct = body[21 + idlen:]
    assert rs == 4096 and idlen == 65
    shared = ua.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public))
    ua_public = webpush._raw_public(ua)
    ikm = webpush._hkdf(auth, shared, b"WebPush: info\x00" + ua_public + as_public, 32)
    cek = webpush._hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = webpush._hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    plain = AESGCM(cek).decrypt(nonce, ct, None)
    assert plain.endswith(b"\x02")
    return plain[:-1]


def test_a_notification_is_readable_only_with_the_phones_keys():
    ua, keys, auth = _subscriber()
    body = webpush.encrypt(b'{"body":"Reminder: call Sam."}', keys["p256dh"], keys["auth"])
    assert b"call Sam" not in body
    assert _decrypt(body, ua, auth) == b'{"body":"Reminder: call Sam."}'
    other = ec.generate_private_key(ec.SECP256R1())
    with pytest.raises(Exception):
        _decrypt(body, other, auth)


def test_the_vapid_signature_verifies(tmp_path):
    k = webpush.Keys(tmp_path / "push_key.pem")
    token = k.jwt("https://web.push.apple.com")
    head, claims, sig = token.split(".")
    c = json.loads(webpush.unb64u(claims))
    assert c["aud"] == "https://web.push.apple.com" and c["sub"].startswith("mailto:") and c["exp"] > time.time()
    raw = webpush.unb64u(sig)
    pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), webpush.unb64u(k.public()))
    pub.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
               f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
    assert webpush.Keys(tmp_path / "push_key.pem").public() == k.public()     # kept, not remade


def test_only_real_push_services_are_contacted(monkeypatch):
    monkeypatch.delenv("CHRONOS_PUSH_TEST", raising=False)
    assert webpush.allowed("https://web.push.apple.com/QK2...")
    assert webpush.allowed("https://fcm.googleapis.com/fcm/send/abc")
    assert not webpush.allowed("https://evil.example/web.push.apple.com")
    assert not webpush.allowed("http://web.push.apple.com/x")
    assert not webpush.allowed("http://127.0.0.1:9/x")
    monkeypatch.setenv("CHRONOS_PUSH_TEST", "1")
    assert webpush.allowed("http://127.0.0.1:9/x")


class _PushService:
    """A stand-in push service on localhost that records what it's sent."""

    def __init__(self, status=201):
        got = self.got = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                got.append(({k.lower(): v for k, v in self.headers.items()}, self.rfile.read(n)))
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()
        self.srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}/push/abc"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def test_sending_one_notification_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("CHRONOS_PUSH_TEST", "1")
    ua, keys, auth = _subscriber()
    svc = _PushService()
    try:
        k = webpush.Keys(tmp_path / "k.pem")
        assert webpush.send(k, {"endpoint": svc.url, "keys": keys}, {"title": "Chronos", "body": "hi"}) == 201
        headers, body = svc.got[0]
        assert headers["content-encoding"] == "aes128gcm" and int(headers["ttl"]) > 0
        assert headers["authorization"].startswith("vapid t=") and f"k={k.public()}" in headers["authorization"]
        assert json.loads(_decrypt(body, ua, auth)) == {"title": "Chronos", "body": "hi"}
    finally:
        svc.close()
    with pytest.raises(ValueError):
        webpush.send(k, {"endpoint": "https://evil.example/x", "keys": keys}, {})


# ---- pairing ---------------------------------------------------------------------------
def test_pairing_codes_are_short_lived_and_limited(tmp_path):
    d = phone.Devices(tmp_path / "phone.json")
    with pytest.raises(phone.PairError):
        d.pair("12345678", "iPhone")                         # nothing active
    code = d.start_pairing(now=1000)
    with pytest.raises(phone.PairError):
        d.pair(code, "iPhone", now=1000 + phone.PAIR_TTL_S + 1)   # expired
    code = d.start_pairing(now=2000)
    dev, token = d.pair(f"{code[:4]} {code[4:]}", "iPhone", now=2001)   # spaces are fine
    assert dev["name"] == "iPhone" and "token" not in dev
    assert token not in (tmp_path / "phone.json").read_text()           # only a hash is kept
    assert d.find(token)["id"] == dev["id"] and d.find("nope") is None and d.find("") is None
    d.pair(code, "iPhone", now=2002)
    d.pair(code, "iPhone", now=2003)
    with pytest.raises(phone.PairError):
        d.pair(code, "iPhone", now=2004)                     # three uses at most
    code = d.start_pairing(now=3000)
    for _ in range(phone.PAIR_FAILS):
        with pytest.raises(phone.PairError):
            d.pair("00000000" if code != "00000000" else "11111111", "x", now=3001)
    with pytest.raises(phone.PairError):
        d.pair(code, "x", now=3002)                          # too many wrong tries: dead
    assert d.set_push(dev["id"], {"endpoint": "https://web.push.apple.com/a", "keys": {}})
    assert phone.Devices.public(d.find(token))["notifications"]
    assert d.remove(dev["id"]) and d.find(token) is None and not d.remove(dev["id"])


# ---- speech to the phone -------------------------------------------------------------------
class _PcMouth:
    def __init__(self):
        self.said, self.ticking, self.engine, self.on_drained = [], [], None, None
        self.speaking = False

    def say(self, text, on_start=None, exact=False):
        self.said.append(text)

    def stop(self):
        pass

    def set_ticking(self, on):
        self.ticking.append(on)

    def wait_done(self, timeout=None):
        return True

    def shutdown(self):
        pass


def test_the_router_sends_speech_where_the_conversation_is():
    from test_flow import FakeEngine
    bus = Bus()
    pc = _PcMouth()
    pv = phone.PhoneVoice(bus, engine=lambda: FakeEngine())
    r = phone.VoiceRouter(pc, pv)
    try:
        r.say("On the PC.")
        assert pc.said == ["On the PC."] and not pv.clips
        r.target = "phone"
        started = []
        r.say("On the phone.", on_start=lambda: started.append(1))
        assert pv.wait_done(5) and started == [1]
        assert len(pv.clips) == 1 and (pv.clips[0]["mp3"][:3] == b"ID3" or pv.clips[0]["mp3"][:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"))
        assert pv.clips_after(0)[0]["ms"] > 0 and pv.clip(pv.clips[0]["seq"]) and pv.clip(999) is None
        r.set_ticking(True)
        assert pc.ticking[-1] is False                       # no clock tick for a phone turn
        r.say("Back to the PC.", to="pc")
        assert pc.said[-1] == "Back to the PC."
        pv.wanted = False                                    # the phone's sound is off
        r.say("Words only.", on_start=lambda: started.append(2))
        assert pv.wait_done(5) and started == [1, 2] and len(pv.clips) == 1
        r.stop()
        assert not pv.clips
    finally:
        r.shutdown()


def test_the_phones_long_poll_wakes_on_a_change():
    bus = Bus()
    v = bus.version
    threading.Timer(0.2, lambda: bus.caption("chronos", "Hello")).start()
    t = time.time()
    assert bus.wait_change(v, 5) != v and time.time() - t < 2
    v = bus.version
    t = time.time()
    assert bus.wait_change(v, 0.2) == v and time.time() - t >= 0.19


# ---- the phone's requests over HTTP ----------------------------------------------------------
HOST = "desktop-test.tail1234.ts.net"


@pytest.fixture
def served(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    a.cfg["phone_host"] = HOST
    a.server.publish = False
    got = []
    a._from_thread = lambda *item: got.append(item)
    a.server.start()
    try:
        yield a, got
    finally:
        a.server.stop()
        a.mouth.shutdown()


def _req(a, method, path, body=None, host=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", a.server.port, timeout=10)
    h = {"Host": host or HOST}
    h.update(headers or {})
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    out = r.read()
    c.close()
    return r.status, out, r


def _paired(a, secure=True):
    code = a.devices.start_pairing()
    st, out, r = _req(a, "POST", "/phone/pair", {"code": code},
                      headers={"X-Chronos-Phone": "1", "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)",
                               **({"X-Forwarded-Proto": "https"} if secure else {})})
    assert st == 200, out
    cookie = r.getheader("Set-Cookie")
    return cookie, {"Cookie": cookie.split(";")[0], "X-Chronos-Phone": "1"}


def test_over_tailscale_only_the_phone_app_is_reachable(served):
    a, _ = served
    for path in ("/", "/app", "/state", "/api/health", "/voicelab/x.html"):
        st, _, _ = _req(a, "GET", path)
        assert st == 403, path
    st, _, _ = _req(a, "GET", "/api/health", headers={"X-Chronos-Token": a.server.token})
    assert st == 403                                     # even with the PC's token
    st, _, _ = _req(a, "POST", "/ask", {"text": "x"}, headers={"X-Chronos-Token": a.server.token})
    assert st == 403
    st, out, _ = _req(a, "GET", "/m/")
    assert st == 200 and b"Pair this phone" in out and a.server.token.encode() not in out
    assert _req(a, "GET", "/m/sw.js")[0] == 200 and _req(a, "GET", "/m/manifest.webmanifest")[0] == 200
    assert _req(a, "GET", "/m/../chronos.json")[0] in (403, 404)
    assert _req(a, "GET", "/m/", host="evil.example")[0] == 403          # any other name: refused
    assert _req(a, "GET", "/m/", host=f"127.0.0.1:{a.server.port}")[0] == 200   # this PC can try it
    a.cfg["phone_host"] = ""
    assert _req(a, "GET", "/m/")[0] == 403                                # phone access off


def test_pairing_sets_a_cookie_and_every_request_needs_it(served):
    a, got = served
    assert _req(a, "GET", "/phone/state")[0] == 401
    st, out, _ = _req(a, "GET", "/phone/hello")
    assert st == 200 and json.loads(out) == {"paired": False}
    assert _req(a, "POST", "/phone/pair", {"code": "12345678"})[0] == 403          # no custom header
    st, out, _ = _req(a, "POST", "/phone/pair", {"code": "12345678"}, headers={"X-Chronos-Phone": "1"})
    assert st == 403 and "No pairing code" in json.loads(out)["error"]
    cookie, h = _paired(a)
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Secure" in cookie
    st, out, _ = _req(a, "GET", "/phone/hello", headers=h)
    hello = json.loads(out)
    assert hello["paired"] and hello["device"]["name"] == "iPhone" and hello["push_key"] == a.push_keys.public()
    assert _req(a, "POST", "/phone/ask", {"text": "hi"}, headers={"Cookie": h["Cookie"]})[0] == 403   # cookie alone: no
    assert _req(a, "POST", "/phone/ask", {"text": "What's on today?"}, headers=h)[0] == 200
    assert got[-1] == ("phone", "What's on today?", None)
    assert _req(a, "POST", "/phone/permit", {"id": "ab12", "allow": True}, headers=h)[0] == 200
    assert got[-1] == ("permit", "ab12", True, "phone")
    st, out, _ = _req(a, "POST", "/phone/unpair", {}, headers=h)
    assert st == 200 and a.devices.all() == []
    assert _req(a, "GET", "/phone/state", headers=h)[0] == 401
    _, h2 = _paired(a, secure=False)
    assert _req(a, "GET", "/phone/hello", headers=h2)[0] == 200


def test_the_state_long_poll_and_voice_clips(served):
    a, _ = served
    _, h = _paired(a)
    st, out, _ = _req(a, "GET", "/phone/state?v=-1&clip=0&voice=0", headers=h)
    s = json.loads(out)
    assert st == 200 and {"version", "state", "captions", "pending", "clips", "coming"} <= set(s)
    assert a._on_phone() and a.phone_voice.wanted is False
    t = time.time()
    _req(a, "GET", f"/phone/state?v={s['version']}&wait=0.3", headers=h)
    assert time.time() - t >= 0.25                                       # waited for a change
    a.phone_voice.wanted = True
    a.mouth.say("Hello from the PC.", to="phone")
    assert a.phone_voice.wait_done(5)
    seq = a.phone_voice.clips[-1]["seq"]
    st, mp3, r = _req(a, "GET", f"/phone/audio?seq={seq}", headers=h)
    assert st == 200 and r.getheader("Content-Type") == "audio/mpeg" and len(mp3) > 100
    assert _req(a, "GET", "/phone/audio?seq=9999", headers=h)[0] == 404
    assert _req(a, "POST", "/phone/hidden", {}, headers=h)[0] == 200 and not a._on_phone()


def test_notifications_can_only_point_at_a_push_service(served, monkeypatch):
    monkeypatch.delenv("CHRONOS_PUSH_TEST", raising=False)
    a, _ = served
    _, h = _paired(a)
    bad = {"endpoint": "https://evil.example/x", "keys": {"p256dh": "a", "auth": "b"}}
    assert _req(a, "POST", "/phone/push", {"subscription": bad}, headers=h)[0] == 400
    good = {"endpoint": "https://web.push.apple.com/abc", "keys": {"p256dh": "p", "auth": "q"}, "extra": 1}
    st, out, _ = _req(a, "POST", "/phone/push", {"subscription": good}, headers=h)
    assert st == 200 and json.loads(out)["notifications"]
    assert a.devices.all()[0]["push"] == {"endpoint": good["endpoint"], "keys": good["keys"]}
    _req(a, "POST", "/phone/push", {"subscription": None}, headers=h)
    assert a.devices.all()[0]["push"] is None


def test_hold_to_talk_from_the_phone(served, monkeypatch):
    a, got = served
    _, h = _paired(a)
    heard = []

    class Ears:
        def transcribe(self, audio):
            heard.append(audio.size)
            return "what time is it"
    monkeypatch.setattr(a, "phone_ears", lambda: Ears())
    import soundfile as sf
    buf = io.BytesIO()
    sf.write(buf, (np.sin(np.arange(48000) * 0.05) * 0.3).astype(np.float32), 24000, format="WAV")
    st, out, _ = _req(a, "POST", "/phone/listen", buf.getvalue(), headers={**h, "Content-Type": "audio/wav"})
    assert st == 200 and json.loads(out)["text"] == "what time is it"
    assert 31000 < heard[0] < 33000                       # 2 s, resampled to 16 kHz
    assert got[-1][:2] == ("phone", "what time is it")
    assert _req(a, "POST", "/phone/listen", b"not audio", headers={**h, "Content-Type": "audio/mp4"})[0] == 415


# ---- the engine: answered where asked, delivered where you are -------------------------------------
class _Notes:
    def __init__(self, a):
        self.sent = []
        a.notify = lambda kind, title, body, tag="", only=None, **kw: self.sent.append((kind, body))


def _away(monkeypatch, a):
    monkeypatch.setattr(presence, "idle_seconds", lambda: 900.0)
    a.last_activity = time.monotonic() - 3600


def test_a_question_from_the_phone_is_answered_on_the_phone(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch, RoutineBrain(reply="Two meetings, the first at nine."))
    notes = _Notes(a)
    a.phone_here(True)

    async def go():
        await a.handle_text("What's on today?", via="phone")
        await a.turn
        assert a.phone_voice.wait_done(5)
        return len(a.phone_voice.clips)
    assert _run(a, go) == 1                              # spoken on the phone...
    assert a.mouth.target == "phone" and a.last_via == "phone"
    assert history.recent(1)[-1]["source"] == "phone"
    assert notes.sent == []                              # ...and seen there, so no notification


def test_a_phone_put_away_gets_the_reply_as_a_notification(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch, RoutineBrain(reply="Found three flights under 400 dollars."))
    notes = _Notes(a)
    a.phone_here(False)

    async def go():
        await a.handle_text("Find me flights", via="phone")
        await a.turn
    _run(a, go)
    assert notes.sent == [("reply", "Found three flights under 400 dollars.")]


def test_talking_at_the_pc_takes_the_voice_back(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch, RoutineBrain(reply="Done."))

    async def go():
        await a.handle_text("hi", via="phone")
        await a.turn
        await a.handle_text("and now here")
        await a.turn
    _run(a, go)
    assert a.mouth.target == "pc" and a.last_via == "pc"


def test_a_phone_cant_hang_up_the_pc(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)

    async def go():
        return await a.handle_text("goodbye chronos", via="phone")
    assert _run(a, go) is True


def test_where_you_are(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    monkeypatch.setattr(presence, "idle_seconds", lambda: 5.0)
    assert a._where() == "pc"
    _away(monkeypatch, a)
    assert a._where() == "away"
    a.phone_here(True)
    assert a._where() == "phone"
    a.phone_seen = time.monotonic() - phone.SEEN_S - 1
    assert a._where() == "away"                          # the app went quiet
    a.last_via, a.last_activity = "phone", time.monotonic()
    assert a._where() == "away"                          # talking on the phone isn't being at the PC
    a.cfg["away_detection"] = False
    assert a._where() == "pc"


def test_routine_results_go_where_you_are(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    notes = _Notes(a)
    r = _routine(a)
    _away(monkeypatch, a)
    a.routines.hold(r, "Rain from noon.", None)

    async def go():
        await a._routine_tick()
        assert len(a.routines.notices()) == 1            # away, no notifications: it waits
        code = a.devices.start_pairing()
        d, _ = a.devices.pair(code, "iPhone")
        a.devices.set_push(d["id"], {"endpoint": "https://web.push.apple.com/a", "keys": {"p256dh": "p", "auth": "q"}})
        await a._routine_tick()
        assert a.routines.notices() == [] and notes.sent == [("routine", "Rain from noon.")]
        assert history.recent(1)[-1]["chronos"] == "Rain from noon."
        a.routines.hold(r, "Your parcel is out for delivery.", None)
        a.phone_here(True)
        await a._routine_tick()
        assert a.phone_voice.wait_done(5)
        assert a.routines.notices() == [] and len(a.phone_voice.clips) == 1   # spoken on the phone
        assert len(notes.sent) == 1
    _run(a, go)


async def _one_reminder_pass(a):
    a.loop = asyncio.get_running_loop()
    task = asyncio.create_task(a.reminder_loop())
    await asyncio.sleep(0.4)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


def test_reminders_reach_you_away_from_the_pc(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    notes = _Notes(a)
    pc_said = []
    monkeypatch.setattr(a.mouth.pc, "say", lambda text, on_start=None, exact=False: pc_said.append(text))
    now = a.now()
    a.store.add("call Sam", now - timedelta(seconds=5), now=now - timedelta(minutes=1))
    a.store.add("did you stretch?", now - timedelta(seconds=5), now=now - timedelta(minutes=1), kind=FOLLOW_UP)
    _away(monkeypatch, a)
    code = a.devices.start_pairing()
    d, _ = a.devices.pair(code, "iPhone")
    a.devices.set_push(d["id"], {"endpoint": "https://web.push.apple.com/a", "keys": {"p256dh": "p", "auth": "q"}})
    _run(a, lambda: _one_reminder_pass(a))
    kinds = sorted(k for k, _ in notes.sent)
    assert kinds == ["follow-up", "reminder"]            # both reach the phone
    assert any("call Sam" in t for t in pc_said)        # a reminder is also said out loud here
    assert not any("stretch" in t for t in pc_said)     # a follow-up isn't said to an empty room
    assert a.store.all() == []


def test_reminders_are_spoken_on_the_phone_while_its_open(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    notes = _Notes(a)
    a.store.add("take the bins out", a.now() - timedelta(seconds=5), now=a.now() - timedelta(minutes=1))
    _away(monkeypatch, a)
    a.phone_here(True)

    async def go():
        await _one_reminder_pass(a)
        assert a.phone_voice.wait_done(5)
        return len(a.phone_voice.clips)
    assert _run(a, go) >= 1 and notes.sent == []


def test_an_ask_reaches_a_phone_in_a_pocket(tmp_path, monkeypatch):
    from chronos import risk

    a = _app(tmp_path, monkeypatch)
    notes = _Notes(a)
    a.mouth.target = "phone"
    a.phone_here(False)

    async def go():
        a.loop = asyncio.get_running_loop()
        t = asyncio.create_task(a._gate("Bash", {"command": "Remove-Item C:\\x.txt"}, None))
        await asyncio.sleep(0.2)
        assert a.pending is not None
        a._answer_pending(True)
        return await t
    res = _run(a, go)
    assert type(res).__name__ == "PermissionResultAllow"
    assert notes.sent and notes.sent[0][0] == "ask"


def test_the_desktop_api_pairs_and_unpairs(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(tailscale, "status", lambda: {"installed": False, "running": False, "host": "",
                                                          "state": "not installed"})
        p = a.server.api.get("/api/phone", {})
        assert p["tailscale"]["installed"] is False and p["devices"] == [] and p["pairing"] is None
        r = a.server.api.post("/api/phone/pair", {})
        assert len(r["code"]) == 8 and f"#pair={r['code']}" in r["url"] and r["qr"].startswith("<svg")
        assert r["url"].startswith("http://127.0.0.1:") and not r["remote"]
        a.cfg["phone_host"] = HOST
        r = a.server.api.post("/api/phone/pair", {})
        assert r["url"] == f"https://{HOST}/m/#pair={r['code']}" and r["remote"]
        d, _ = a.devices.pair(r["code"], "iPhone")
        assert a.server.api.get("/api/phone", {})["devices"][0]["name"] == "iPhone"
        assert a.server.api.post("/api/phone/remove", {"id": d["id"]}) == {"removed": d["id"]}
    finally:
        a.mouth.shutdown()


def test_tailscale_setup_reports_each_step(monkeypatch):
    monkeypatch.setattr(tailscale, "exe", lambda: None)
    assert tailscale.serve(8790)["download"]
    monkeypatch.setattr(tailscale, "exe", lambda: "tailscale.exe")
    status_json = json.dumps({"BackendState": "Running", "Self": {"DNSName": "Desktop-X.tail1.ts.net."}})
    calls = []

    def run(args, timeout=15):
        calls.append(args)
        if args[:2] == ["status", "--json"]:
            return 0, status_json
        if args[0] == "serve" and "--bg" in args:
            return 1, "Serve is not enabled on your tailnet.\nTo enable, visit:\n\n  https://login.tailscale.com/f/serve?node=abc\n"
        return 0, ""
    monkeypatch.setattr(tailscale, "_run", run)
    r = tailscale.serve(8790)
    assert r["enable_url"] == "https://login.tailscale.com/f/serve?node=abc" and not r["ok"]
    assert ["serve", "--bg", "--https=443", "http://127.0.0.1:8790"] in calls      # serve, never funnel
    monkeypatch.setattr(tailscale, "_run", lambda args, timeout=15: (0, status_json))
    r = tailscale.serve(8790)
    assert r == {"ok": True, "host": "desktop-x.tail1.ts.net", "url": "https://desktop-x.tail1.ts.net/m/"}
    serve_json = json.dumps({"Web": {"desktop-x.tail1.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8790"}}}}})
    monkeypatch.setattr(tailscale, "_run", lambda args, timeout=15: (0, serve_json))
    assert tailscale.serving(8790) is True and tailscale.serving(8795) is False


# ---- reminders ring where they were set ------------------------------------------------------
def _push_phone(a):
    code = a.devices.start_pairing()
    d, _ = a.devices.pair(code, "iPhone")
    a.devices.set_push(d["id"], {"endpoint": "https://web.push.apple.com/a", "keys": {"p256dh": "p", "auth": "q"}})
    return d["id"]


def test_a_reminder_set_on_the_phone_remembers_it(tmp_path, monkeypatch):
    from chronos import tools

    a = _app(tmp_path, monkeypatch)
    monkeypatch.setattr(tools, "STORE", a.store)
    monkeypatch.setattr(tools, "ORIGIN", {"via": "phone", "device": 7, "push": True})
    out = asyncio.run(tools.set_reminder.handler({"text": "stretch", "when": "in 10 seconds"}))
    assert "ring on the phone" in out["content"][0]["text"]
    r = a.store.all()[0]
    assert (r.origin, r.device) == ("phone", 7)
    monkeypatch.setattr(tools, "ORIGIN", {"via": "phone", "device": 7, "push": False})
    out = asyncio.run(tools.set_reminder.handler({"text": "drink water", "when": "in 1 minute"}))
    assert "Notifications are off" in out["content"][0]["text"]
    monkeypatch.setattr(tools, "ORIGIN", {"via": "pc"})
    asyncio.run(tools.set_reminder.handler({"text": "at the desk", "when": "in 2 minutes"}))
    assert [r.origin for r in a.store.all()] == ["phone", "phone", ""]


def test_a_reminder_set_on_the_phone_rings_on_the_phone_even_at_the_pc(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    notes = _Notes(a)
    pc_said = []
    monkeypatch.setattr(a.mouth.pc, "say", lambda text, on_start=None, exact=False: pc_said.append(text))
    dev = _push_phone(a)
    now = a.now()
    a.store.add("stretch", now - timedelta(seconds=1), now=now - timedelta(minutes=1), origin="phone", device=dev)
    a.store.add("at the desk", now - timedelta(seconds=1), now=now - timedelta(minutes=1))
    monkeypatch.setattr(presence, "idle_seconds", lambda: 5.0)          # sitting at the PC
    a.phone_here(False)                                                 # phone in a pocket
    _run(a, lambda: _one_reminder_pass(a))
    assert [b for _, b in notes.sent] == ["Reminder: stretch."]        # the phone one went to the phone
    assert any("stretch" in t for t in pc_said)                         # and is said here since you're here
    assert any("at the desk" in t for t in pc_said)                     # the PC one stays on the PC


def test_a_phone_reminder_is_spoken_in_the_open_app(tmp_path, monkeypatch):
    a = _app(tmp_path, monkeypatch)
    notes = _Notes(a)
    said = []
    monkeypatch.setattr(a.mouth, "say", lambda text, on_start=None, to=None, exact=False: said.append((to, text)))
    dev = _push_phone(a)
    a.store.add("stretch", a.now() - timedelta(seconds=1), now=a.now() - timedelta(minutes=1),
                origin="phone", device=dev)
    monkeypatch.setattr(presence, "idle_seconds", lambda: 5.0)
    a.phone_here(True)
    _run(a, lambda: _one_reminder_pass(a))
    assert [t for t, _ in said] == ["phone", "phone"]                         # all of it on the phone
    assert said[-1] == ("phone", "Reminder: stretch.")
    assert notes.sent == [("reminder", "Reminder: stretch.")]               # and a real notification too


def test_a_turn_from_the_phone_tells_the_tools(tmp_path, monkeypatch):
    from chronos import tools

    seen = []

    class Peek(RoutineBrain):
        async def ask(self, text):
            seen.append(dict(tools.ORIGIN))
            async for x in super().ask(text):
                yield x
    a = _app(tmp_path, monkeypatch, Peek(reply="Okay."))
    _push_phone(a)
    a.phone_here(True)
    a.phone_device = 1

    async def go():
        await a.handle_text("remind me in 10 seconds", via="phone")
        await a.turn
        await a.handle_text("and here", via="pc")
        await a.turn
    _run(a, go)
    assert seen == [{"via": "phone", "device": 1, "push": True}, {"via": "pc"}]
    assert tools.ORIGIN == {}

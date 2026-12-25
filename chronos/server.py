"""The face server: serves face/index.html and the live state on localhost.

  GET  /            the face (an empty page until it's unlocked, below)
  GET  /state       the bus snapshot, polled by the face; without the token,
                    only whether Chronos is running and busy
  POST /unlock      {"ticket"}: swap a one-time ticket for this launch's token
  POST /ask         {"text"}: type to Chronos from the face
  POST /permit      {"id", "allow"}: answer a permission ask by click
  POST /interrupt   stop talking / cancel the turn
  POST /card        {"title", "text"}: put something on screen (the MCP tool)
  POST /dismiss     {"seq"}: close a card
  POST /show        open the face in a window (a second launch asks for this)
  POST /quit        {"quiet"}: close Chronos
  GET  /app         the full desktop app page
  GET|POST /api/... the full app's data (chronos/api.py); token required for reads too
  GET  /m/...       the phone app (face/phone/); GET|POST /phone/... its requests
                    (chronos/phone.py), signed in by a paired device's cookie

Bound to 127.0.0.1 only. The phone reaches it through `tailscale serve`,
which passes requests on from this PC's private Tailscale address; those
arrive with that name (phone_host) as their Host and may only use the
phone's pages and requests, nothing else.

Whoever holds this launch's token can speak for you: ask, change settings,
and answer Chronos's permission questions. So it is never in a served page,
a file, or the environment Chronos's own commands run in, where any program
on this PC (a script Chronos was talked into running, say) could pick it up.
Chronos's windows get it after the # in their address, which a browser never
sends anywhere; a window in an ordinary browser gets a ticket there instead,
because its address shows up in the process list, and a ticket works once.

state/face.json holds a lesser token, for the tool server of a typed session:
it can put a card on screen, show the face or close Chronos, nothing more.

A web page in another tab can't use either: the custom header forces a CORS
preflight that this server never grants, and Host is checked, which shuts the
DNS-rebinding door.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

from chronos.config import FACE_DIR, STATE_DIR
from chronos.log import log

FACE_FILE = STATE_DIR / "face.json"
PHONE_DIR = FACE_DIR / "phone"
PHONE_FILES = {"": ("index.html", "text/html; charset=utf-8"),
               "sw.js": ("sw.js", "text/javascript; charset=utf-8"),
               "manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
               "icon-180.png": ("icon-180.png", "image/png"),
               "icon-192.png": ("icon-192.png", "image/png"),
               "icon-512.png": ("icon-512.png", "image/png"),
               # how cards are drawn: all three pages use it
               "cards.js": ("cards.js", "text/javascript; charset=utf-8"),
               # Chronos's voice on screen (Newsreader, SIL Open Font License)
               "newsreader.woff2": ("newsreader.woff2", "font/woff2")}
TICKET_S = 120
LESSER = ("/card", "/dismiss", "/show", "/quit")      # all the token in face.json is good for
REOPEN = ("Chronos needs reopening", "Quit Chronos from its icon by the clock, then open it again.")


def pages() -> str:
    """Changes when the pages do. One left open while Chronos was updated sees
    that by it, and loads itself again."""
    h = hashlib.sha256()
    for f in (FACE_DIR / "app.html", FACE_DIR / "index.html", PHONE_DIR / "index.html", PHONE_DIR / "cards.js"):
        try:
            h.update(f.read_bytes())
        except OSError:
            pass
    return h.hexdigest()[:12]


class FaceServer:
    def __init__(self, bus, port: int, on_input=None, publish: bool = True):
        self.bus = bus
        bus.set_info(pages=pages())
        self.port = port
        self.on_input = on_input or (lambda *a: None)
        # publish=False (the demo) keeps state/face.json pointing at the real face
        self.publish = publish
        # The desktop app hands its engine a token, so the pages it has open
        # keep working when it restarts a crashed engine.
        # Taken out of the environment at once: commands Chronos runs inherit it.
        self.token = os.environ.pop("CHRONOS_FACE_TOKEN", "") or secrets.token_urlsafe(24)
        self.lesser_token = secrets.token_urlsafe(24)
        self._tickets: dict[str, float] = {}
        self._httpd: ThreadingHTTPServer | None = None
        self.api = None                  # chronos.api.DesktopApi, set by the app
        self.phone = None                # chronos.phone.PhoneApi, set by the app
        self.phone_host = lambda: ""     # this PC's Tailscale name, once phone access is on

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def window_url(self) -> str:
        """The face's address for a browser window: unlocks once, for two minutes."""
        ticket = secrets.token_urlsafe(24)
        self._tickets[ticket] = time.monotonic() + TICKET_S
        return f"{self.url}#t={ticket}"

    def _redeem(self, ticket: str) -> bool:
        return time.monotonic() < self._tickets.pop(ticket, 0.0)

    def _outline(self) -> dict:
        """What anyone on this PC may know: it's running, and whether it's busy."""
        s = self.bus.snapshot()
        busy = bool(s["pending"] or s["activity"] or s["tasks"])
        return dict(s, locked=True, state="thinking" if busy and s["state"] == "idle" else s["state"], activity="",
                    captions=[], reminders=[], tasks=[], pending=None, rang=[], info={"name": s["info"].get("name", "Chronos")},
                    cards=[{"seq": 1, "title": REOPEN[0], "text": REOPEN[1], "ts": s["ts"]}])

    def start(self) -> None:
        """Raises OSError if the port is taken (another Chronos is running)."""
        server = self

        class Handler(BaseHTTPRequestHandler):
            # keep-alive: the face polls 25 times a second, so reuse the connection
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _may(self, path: str = "") -> bool:
                sent = self.headers.get("X-Chronos-Token", "")
                return (secrets.compare_digest(sent, server.token)
                        or path in LESSER and secrets.compare_digest(sent, server.lesser_token))

            def _host_ok(self) -> bool:
                host = (self.headers.get("Host") or "").lower()
                return host in (f"127.0.0.1:{server.port}", f"localhost:{server.port}")

            def _remote(self) -> bool:
                """Came from the phone through Tailscale (exactly this PC's name)."""
                want = (server.phone_host() or "").lower()
                host = (self.headers.get("Host") or "").lower()
                return bool(want) and host in (want, f"{want}:443")

            def _phone_path(self, path: str) -> bool:
                return path == "/m" or path.startswith("/m/") or path.startswith("/phone/")

            def _phone(self, method: str, path: str):
                if path == "/m":
                    self.send_response(302)
                    self.send_header("Location", "/m/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                if path.startswith("/m/"):
                    item = PHONE_FILES.get(path[3:])
                    if method != "GET" or item is None or not (PHONE_DIR / item[0]).is_file():
                        return self._send(b"not found", "text/plain", 404)
                    keep = {"Cache-Control": "max-age=2592000"} if item[1].startswith("font/") else None
                    page = (PHONE_DIR / item[0]).read_bytes()
                    if item[0] == "index.html":       # the phone keeps the page: it has to know which one it has
                        page = page.replace(b"%PAGES%", str(server.bus.info.get("pages") or "").encode())
                    return self._packed(page, item[1], extra=keep)
                if server.phone is None:
                    return self._send(b'{"error":"not available"}', "application/json", 503)
                if path == "/phone/file" and method == "GET":
                    got = server.phone.give(self.headers, self.path)
                    return self._send(got[2], got[1], got[0]) if isinstance(got, tuple) else self._give(got)
                if path == "/phone/upload" and method == "POST":
                    self.connection.settimeout(60)            # a phone that goes quiet halfway doesn't hold this for ever
                    code, ctype, out, _ = server.phone.take(self.headers, self.path, self.rfile)
                    if code == 401:
                        self._skip()                          # (nothing of it has been read)
                    elif code != 200:
                        self.close_connection = True          # the rest of it may still be on its way
                    return self._send(out, ctype, code)
                body = b""
                if method == "POST":
                    from chronos.phone import MAX_AUDIO
                    n = int(self.headers.get("Content-Length") or 0)
                    if n > MAX_AUDIO:
                        self.close_connection = True
                        return self._send(b'{"error":"too big"}', "application/json", 413)
                    body = self.rfile.read(n) if n else b""
                secure = self.headers.get("X-Forwarded-Proto", "").lower() == "https"
                code, ctype, out, extra = server.phone.handle(method, self.path, self.headers, body, secure)
                return self._packed(out, ctype, code, extra)

            def _packed(self, body: bytes, ctype: str, code: int = 200, extra: dict | None = None):
                """Words get much smaller, and the phone may be a long way off."""
                if len(body) > 1400 and re.match(r"text/|application/(json|manifest)", ctype) \
                        and "gzip" in (self.headers.get("Accept-Encoding") or ""):
                    body, extra = gzip.compress(body, 5, mtime=0), {**(extra or {}), "Content-Encoding": "gzip", "Vary": "Accept-Encoding"}
                return self._send(body, ctype, code, extra)

            def _send(self, body: bytes, ctype: str, code: int = 200, extra: dict | None = None):
                self.send_response(code)
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Type", ctype)
                if "Cache-Control" not in (extra or {}):
                    self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _give(self, g):
                """A file for the phone, or the piece of it that was asked for. Always as
                something to save, never as a page: a web page among them can't act as this one."""
                from chronos.share import part_of
                with g.file as f:
                    part = part_of(self.headers.get("Range", ""), g.size)
                    first, last = part or (0, g.size - 1)
                    if part and first >= g.size:
                        return self._send(b"", "text/plain", 416, {"Content-Range": f"bytes */{g.size}"})
                    self.send_response(206 if part else 200)
                    if part:
                        self.send_header("Content-Range", f"bytes {first}-{last}/{g.size}")
                    for k, v in (("Content-Type", g.kind), ("Content-Length", str(last - first + 1)), ("Accept-Ranges", "bytes"),
                                 ("Content-Disposition", f"attachment; filename*=UTF-8''{quote(g.name, safe='')}"),
                                 ("Content-Security-Policy", "sandbox; default-src 'none'"), ("X-Content-Type-Options", "nosniff"),
                                 ("Cache-Control", "no-store")):
                        self.send_header(k, v)
                    self.end_headers()
                    f.seek(first)
                    left = last - first + 1
                    while left > 0 and (block := f.read(min(left, 1 << 18))):
                        self.wfile.write(block)
                        left -= len(block)
                    if left > 0:                              # it got shorter meanwhile: better cut off than wrong
                        self.close_connection = True

            def do_GET(self):
                try:
                    path = self.path.split("?")[0]
                    remote = not self._host_ok()
                    if remote and not self._remote():
                        return self._send(b"forbidden", "text/plain", 403)
                    if self._phone_path(path):
                        return self._phone("GET", path)
                    if remote:                 # over Tailscale: the phone's pages only
                        return self._send(b"forbidden", "text/plain", 403)
                    if path in ("/", "/index.html", "/app"):
                        page = "app.html" if path == "/app" else "index.html"
                        return self._send((FACE_DIR / page).read_bytes(), "text/html; charset=utf-8")
                    if path.startswith("/api/"):
                        if not self._may():
                            return self._send(b"forbidden", "text/plain", 403)
                        q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
                        return self._api(server.api.get if server.api else None, path, q)
                    if path == "/state":
                        snap = server.bus.snapshot() if self._may() else server._outline()
                        return self._send(json.dumps(snap).encode(), "application/json")
                    if path.startswith("/voicelab/"):          # the audition page and its samples
                        return self._lab(path[len("/voicelab/"):])
                    if path == "/favicon.ico":
                        ico = FACE_DIR / "chronos.ico"
                        if ico.exists():
                            return self._send(ico.read_bytes(), "image/x-icon")
                        return self._send(b"", "image/x-icon", 204)
                    return self._send(b"not found", "text/plain", 404)
                except ConnectionError:
                    pass
                except Exception as e:
                    log(f"[face] GET error: {e!r}")
                    self._fail()

            def _lab(self, rel):
                root = (STATE_DIR / "voicelab").resolve()
                p = (root / rel).resolve()
                kinds = {".html": "text/html; charset=utf-8", ".wav": "audio/wav"}
                if root not in p.parents or p.suffix not in kinds or not p.is_file():
                    return self._send(b"not found", "text/plain", 404)
                return self._send(p.read_bytes(), kinds[p.suffix])

            def _api(self, fn, path, arg):
                from chronos.api import ApiError
                if fn is None:
                    return self._send(b'{"error":"not available"}', "application/json", 503)
                try:
                    body, code = json.dumps(fn(path, arg)), 200
                except ApiError as e:
                    body, code = json.dumps({"error": str(e)}), e.code
                except (ValueError, TypeError, KeyError, OverflowError) as e:
                    body, code = json.dumps({"error": f"bad request: {e}"}), 400
                return self._send(body.encode("utf-8"), "application/json", code)

            def _fail(self):
                try:
                    self._send(b'{"error":true}', "application/json", 500)
                except Exception:
                    self.close_connection = True

            def _skip(self, limit: int = 64_000):
                """Take in what a refused request sent. Left unread, it would be
                taken for the next request, and Windows may drop the connection
                before the answer arrives."""
                n = int(self.headers.get("Content-Length") or 0)
                if n > limit:
                    self.close_connection = True
                elif n > 0:
                    self.rfile.read(n)

            def do_POST(self):
                try:
                    path = self.path.split("?")[0]
                    if self._phone_path(path) and (self._host_ok() or self._remote()):
                        return self._phone("POST", path)
                    if not self._host_ok() or not (path == "/unlock" or self._may(path)):
                        self._skip()
                        return self._send(b"forbidden", "text/plain", 403)
                    cap = 2_100_000 if self.path.startswith("/api/") else 64_000   # notes can be long
                    n = int(self.headers.get("Content-Length") or 0)
                    if n > cap:
                        n, self.close_connection = cap, True
                    try:
                        data = json.loads(self.rfile.read(n) or b"{}")
                    except ValueError:
                        return self._send(b"bad json", "text/plain", 400)
                    if not isinstance(data, dict):
                        return self._send(b"bad json", "text/plain", 400)
                    if path == "/unlock":
                        if not server._redeem(str(data.get("ticket", ""))):
                            return self._send(b"forbidden", "text/plain", 403)
                        return self._send(json.dumps({"token": server.token}).encode(), "application/json")
                    if path.startswith("/api/"):
                        return self._api(server.api.post if server.api else None, path, data)
                    if path == "/card":
                        server.bus.card(str(data.get("title", "")), str(data.get("text", "")), rich=True)
                    elif path == "/dismiss":
                        server.bus.dismiss_card(int(data.get("seq", 0)))
                    elif path == "/ask":
                        text = str(data.get("text", "")).strip()[:4000]
                        if text:
                            server.on_input("ask", text)
                    elif path == "/permit":
                        server.on_input("permit", str(data.get("id", "")), bool(data.get("allow")))
                    elif path == "/oops":            # a page found a mistake in itself
                        log(f"[page] {str(data.get('page', ''))[:20]}: {str(data.get('text', ''))[:600]!r}")
                    elif path == "/unshow":
                        server.on_input("shown", None)
                    elif path == "/interrupt":
                        server.on_input("interrupt")
                    elif path == "/show":
                        server.on_input("show")
                    elif path == "/quit":
                        server.on_input("quit", bool(data.get("quiet")))
                    else:
                        return self._send(b"not found", "text/plain", 404)
                    return self._send(b'{"ok":true}', "application/json")
                except ConnectionError:
                    pass
                except Exception as e:
                    log(f"[face] POST error: {e!r}")
                    self._fail()

        class Server(ThreadingHTTPServer):
            # On Windows "reuse address" lets a SECOND process bind a port that
            # is already being served, so two Chronoses would run at once.
            # Elsewhere it only skips the minute's wait after a restart.
            allow_reuse_address = sys.platform != "win32"

        self._httpd = Server(("127.0.0.1", self.port), Handler)
        self._httpd.daemon_threads = True
        threading.Thread(target=self._httpd.serve_forever, name="face", daemon=True).start()
        if self.publish:
            try:
                STATE_DIR.mkdir(parents=True, exist_ok=True)
                FACE_FILE.write_text(json.dumps({"port": self.port, "token": self.lesser_token,
                                                 "pid": os.getpid()}), encoding="utf-8")
            except OSError:
                pass
        log(f"[face] serving {self.url}")

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
        try:
            info = json.loads(FACE_FILE.read_text(encoding="utf-8"))
            if info.get("pid") == os.getpid():
                FACE_FILE.unlink()
        except (OSError, ValueError):
            pass

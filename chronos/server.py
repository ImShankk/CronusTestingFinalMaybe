"""The face server: serves face/index.html and the live state on localhost.

  GET  /            the face (with this launch's token baked in)
  GET  /state       the bus snapshot, polled by the face ~14 times a second
  POST /ask         {"text"}: type to Chronos from the face
  POST /permit      {"id", "allow"}: answer a permission ask by click
  POST /interrupt   stop talking / cancel the turn
  POST /card        {"title", "text"}: put something on screen (the MCP tool)
  POST /dismiss     {"seq"}: close a card
  GET  /app         the full desktop app page
  GET|POST /api/... the full app's data (chronos/api.py); token required for reads too

Bound to 127.0.0.1 only. The POSTs can make the agent act, so each needs a
random per-launch token that only the served page (and the local MCP tool,
via state/face.json) can know: a web page in some other tab can't read it,
and a custom header forces a CORS preflight that this server never grants.
Host is checked too, which shuts the DNS-rebinding door.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from chronos.config import FACE_DIR, STATE_DIR
from chronos.log import log

FACE_FILE = STATE_DIR / "face.json"


class FaceServer:
    def __init__(self, bus, port: int, on_input=None, publish: bool = True):
        self.bus = bus
        self.port = port
        self.on_input = on_input or (lambda *a: None)
        # publish=False (the demo) keeps state/face.json pointing at the real face
        self.publish = publish
        # The desktop app hands its engine a token, so the pages it has open
        # keep working when it restarts a crashed engine.
        self.token = os.environ.get("CHRONOS_FACE_TOKEN") or secrets.token_urlsafe(24)
        self._httpd: ThreadingHTTPServer | None = None
        self.api = None                  # chronos.api.DesktopApi, set by the app

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def start(self) -> None:
        """Raises OSError if the port is taken (another Chronos is running)."""
        server = self

        class Handler(BaseHTTPRequestHandler):
            # keep-alive: the face polls 25 times a second, so reuse the connection
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _host_ok(self) -> bool:
                host = (self.headers.get("Host") or "").lower()
                return host in (f"127.0.0.1:{server.port}", f"localhost:{server.port}")

            def _send(self, body: bytes, ctype: str, code: int = 200):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                try:
                    if not self._host_ok():
                        return self._send(b"forbidden", "text/plain", 403)
                    path = self.path.split("?")[0]
                    if path in ("/", "/index.html", "/app"):
                        page = "app.html" if path == "/app" else "index.html"
                        html = (FACE_DIR / page).read_text(encoding="utf-8")
                        html = html.replace("__CHRONOS_TOKEN__", server.token)
                        return self._send(html.encode("utf-8"), "text/html; charset=utf-8")
                    if path.startswith("/api/"):
                        if not secrets.compare_digest(self.headers.get("X-Chronos-Token", ""), server.token):
                            return self._send(b"forbidden", "text/plain", 403)
                        q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
                        return self._api(server.api.get if server.api else None, path, q)
                    if path == "/state":
                        return self._send(json.dumps(server.bus.snapshot()).encode(), "application/json")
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
                except (ValueError, TypeError, KeyError) as e:
                    body, code = json.dumps({"error": f"bad request: {e}"}), 400
                return self._send(body.encode("utf-8"), "application/json", code)

            def _fail(self):
                try:
                    self._send(b'{"error":true}', "application/json", 500)
                except Exception:
                    self.close_connection = True

            def do_POST(self):
                try:
                    if not self._host_ok() or not secrets.compare_digest(
                            self.headers.get("X-Chronos-Token", ""), server.token):
                        return self._send(b"forbidden", "text/plain", 403)
                    cap = 2_100_000 if self.path.startswith("/api/") else 64_000   # notes can be long
                    n = min(int(self.headers.get("Content-Length") or 0), cap)
                    try:
                        data = json.loads(self.rfile.read(n) or b"{}")
                    except ValueError:
                        return self._send(b"bad json", "text/plain", 400)
                    path = self.path.split("?")[0]
                    if path.startswith("/api/"):
                        return self._api(server.api.post if server.api else None, path, data)
                    if path == "/card":
                        server.bus.card(str(data.get("title", "")), str(data.get("text", "")))
                    elif path == "/dismiss":
                        server.bus.dismiss_card(int(data.get("seq", 0)))
                    elif path == "/ask":
                        text = str(data.get("text", "")).strip()[:4000]
                        if text:
                            server.on_input("ask", text)
                    elif path == "/permit":
                        server.on_input("permit", str(data.get("id", "")), bool(data.get("allow")))
                    elif path == "/interrupt":
                        server.on_input("interrupt")
                    elif path == "/quit":
                        server.on_input("quit")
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
            allow_reuse_address = False

        self._httpd = Server(("127.0.0.1", self.port), Handler)
        self._httpd.daemon_threads = True
        threading.Thread(target=self._httpd.serve_forever, name="face", daemon=True).start()
        if self.publish:
            try:
                STATE_DIR.mkdir(parents=True, exist_ok=True)
                FACE_FILE.write_text(json.dumps({"port": self.port, "token": self.token,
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

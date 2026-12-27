"""Reusable localhost fake for exercising the AI sidecar client.

Not a test module itself (the filename does not start with ``test``). Tests
use ``FakeSidecar`` as a context manager, point ``AI_SIDECAR_URL`` at its
``base_url``, and inspect ``.requests`` for method, full path (including any
query string), lowercased headers and parsed JSON body. An optional
``handler(call)`` callback returns ``(status, payload_dict)``; ``bytes`` or
``str`` payloads are sent raw so malformed-JSON cases can be simulated.
"""

import json
import threading
import urllib.parse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable


@dataclass(frozen=True)
class RecordedRequest:
    """One request observed by the fake sidecar."""

    method: str
    path: str
    headers: dict
    body: Any


class _FakeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        # Broken pipes from timed-out test clients are expected; stay quiet.
        pass


class FakeSidecar:
    """Threaded 127.0.0.1:0 HTTP server with optional bearer-token auth."""

    def __init__(self, token=None, handler=None):
        self.token = token
        self._handler = handler or _default_handler
        self.requests: list[RecordedRequest] = []
        self._lock = threading.Lock()
        self._server: _FakeServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        server = self._server
        if server is None:
            raise RuntimeError("FakeSidecar is not running")
        host, port = server.server_address[:2]
        return f"http://{host}:{port}"

    @property
    def port(self) -> int:
        server = self._server
        if server is None:
            raise RuntimeError("FakeSidecar is not running")
        return int(server.server_address[1])

    def start(self) -> "FakeSidecar":
        if self._server is not None:
            return self
        owner = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, fmt, *args):
                pass

            def _dispatch(self):
                headers = {key.lower(): value for key, value in self.headers.items()}
                body = None
                length_raw = headers.get("content-length")
                if length_raw:
                    try:
                        length = int(length_raw)
                    except ValueError:
                        length = 0
                    if length > 0:
                        raw = self.rfile.read(length)
                        try:
                            body = json.loads(raw.decode("utf-8"))
                        except (UnicodeDecodeError, ValueError):
                            body = None
                record = RecordedRequest(
                    self.command.upper(), self.path, headers, body
                )
                with owner._lock:
                    owner.requests.append(record)
                if owner.token and headers.get("authorization") != f"Bearer {owner.token}":
                    status, payload = 401, {"error": "Unauthorized"}
                else:
                    try:
                        status, payload = owner._handler(record)
                    except Exception as exc:
                        status, payload = 500, {"error": f"fake sidecar handler error: {exc}"}
                self._respond(status, payload)

            def _respond(self, status, payload):
                if isinstance(payload, (bytes, bytearray)):
                    data = bytes(payload)
                elif isinstance(payload, str):
                    data = payload.encode("utf-8")
                else:
                    data = json.dumps(payload).encode("utf-8")
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

            do_GET = _dispatch
            do_POST = _dispatch
            do_PUT = _dispatch
            do_PATCH = _dispatch
            do_DELETE = _dispatch

        server = _FakeServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.02},
            name="fake-sidecar",
            daemon=True,
        )
        self._server = server
        self._thread = thread
        thread.start()
        return self

    def stop(self) -> None:
        server = self._server
        thread = self._thread
        self._server = None
        self._thread = None
        if server is None:
            return
        try:
            server.shutdown()
        finally:
            server.server_close()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5.0)

    def __enter__(self) -> "FakeSidecar":
        self.start()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        self.stop()
        return False


def _default_handler(call: RecordedRequest):
    path = urllib.parse.urlsplit(call.path).path.rstrip("/") or "/"
    if call.method == "GET" and path == "/health":
        return 200, {"status": "ok"}
    if call.method == "GET" and path == "/providers":
        return 200, {"providers": []}
    if call.method == "POST" and path == "/providers/refresh":
        return 200, {"providers": []}
    if call.method == "POST" and path == "/providers/key":
        return 200, {"ok": True}
    if call.method == "POST" and path == "/test":
        return 200, {"ok": True}
    return 404, {"error": "Not found"}

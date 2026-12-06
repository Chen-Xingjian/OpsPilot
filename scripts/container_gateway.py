"""Loopback-only rehearsal router; not a production ingress implementation."""

import http.client
import ssl
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "transfer-encoding",
        "upgrade",
        "proxy-authorization",
        "proxy-authenticate",
        "te",
        "trailer",
    }
)


@contextmanager
def gateway(
    cert: Path, key: Path, port: int, api_port: int, web_port: int
) -> Iterator[None]:
    """Route one origin to actual TLS API and HTTP static services, without logs."""
    trusted = ssl.create_default_context(cafile=str(cert))
    expected_host = f"127.0.0.1:{port}"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)

    class Handler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            self.request.settimeout(8)
            super().setup()

        def log_message(self, format: str, *args: object) -> None:
            pass

        def handle_request(self) -> None:
            names = [name.lower() for name in self.headers]
            raw_target = self.requestline.split()[1]
            if len(names) != len(set(names)) or self.headers.get_all("Host") != [
                expected_host
            ]:
                self.send_error(400, "Invalid local origin")
                return
            if (
                len(self.path) > 8192
                or not self.path.startswith("/")
                or raw_target.startswith("//")
                or self.headers.get_all("Transfer-Encoding") is not None
                or self.headers.get_all("Content-Length") not in (None, ["0"])
            ):
                self.send_error(400, "Unsupported request")
                return
            is_api = self.path.partition("?")[0] == "/api" or self.path.startswith(
                "/api/"
            )
            if self.command not in {"GET", "HEAD"} and not (
                is_api and self.command in {"POST", "OPTIONS"}
            ):
                self.send_error(405)
                return
            upstream = (
                http.client.HTTPSConnection(
                    "127.0.0.1", api_port, context=trusted, timeout=8
                )
                if is_api
                else http.client.HTTPConnection("127.0.0.1", web_port, timeout=8)
            )
            nominated = {
                part.strip().lower()
                for part in self.headers.get("Connection", "").split(",")
            }
            headers = {
                k: v
                for k, v in self.headers.items()
                if k.lower() not in HOP | nominated
                and not k.lower().startswith(("x-forwarded-", "forwarded"))
                and k.lower() not in {"host", "content-length"}
            }
            headers["Host"] = expected_host
            try:
                upstream.request(self.command, self.path, headers=headers)
                response = upstream.getresponse()
                data = response.read(8 * 1024 * 1024 + 1)
                if len(data) > 8 * 1024 * 1024:
                    raise ValueError("Upstream response exceeds local bound")
                self.send_response(response.status)
                response_nominated = {
                    part.strip().lower()
                    for part in response.getheader("Connection", "").split(",")
                }
                for k, v in response.getheaders():
                    if k.lower() not in HOP | response_nominated | {
                        "content-length",
                        "server",
                        "date",
                    }:
                        self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)
            except (OSError, ValueError, http.client.HTTPException):
                self.send_error(503, "Local rehearsal service unavailable")
            finally:
                upstream.close()

        do_GET = handle_request
        do_HEAD = handle_request
        do_POST = handle_request
        do_OPTIONS = handle_request

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.socket = context.wrap_socket(
        server.socket, server_side=True, do_handshake_on_connect=False
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

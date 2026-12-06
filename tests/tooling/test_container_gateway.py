"""Exercise the local rehearsal gateway with actual TLS and HTTP sockets."""

import http.client
import json
import socket
import ssl
import threading
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from scripts.container_gateway import gateway

from app.auth.workbench_lab import certificate


@dataclass
class Lab:
    port: int
    context: ssl.SSLContext
    observations: list[dict[str, Any]]

    @property
    def host(self) -> str:
        return f"127.0.0.1:{self.port}"

    def request(
        self, method: str = "GET", path: str = "/api/health"
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        connection = http.client.HTTPSConnection(
            "127.0.0.1", self.port, context=self.context, timeout=3
        )
        try:
            connection.request(method, path)
            response = connection.getresponse()
            return response.status, response.getheaders(), response.read()
        finally:
            connection.close()

    def raw(
        self, headers: list[tuple[str, str]], *, path: str = "/api/health"
    ) -> tuple[int, bytes]:
        with (
            socket.create_connection(("127.0.0.1", self.port), timeout=3) as plain,
            self.context.wrap_socket(plain, server_hostname="127.0.0.1") as tls,
        ):
            request = f"GET {path} HTTP/1.1\r\n" + "".join(
                f"{name}: {value}\r\n" for name, value in headers
            )
            if not any(name.lower() == "connection" for name, _ in headers):
                request += "Connection: close\r\n"
            tls.sendall((request + "\r\n").encode())
            response = http.client.HTTPResponse(tls)
            response.begin()
            try:
                return response.status, response.read()
            finally:
                response.close()


@contextmanager
def upstream(
    observations: list[dict[str, Any]],
    surface: str,
    cert: Path | None = None,
    key: Path | None = None,
) -> Iterator[int]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def respond(self) -> None:
            record = {
                "surface": surface,
                "method": self.command,
                "path": self.path,
                "headers": list(self.headers.items()),
            }
            observations.append(record)
            data = json.dumps(record).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "X-Internal-Hop")
            self.send_header("X-Internal-Hop", "must-not-reach-client")
            self.send_header("Set-Cookie", "first=one; Secure; HttpOnly")
            self.send_header("Set-Cookie", "second=two; Secure; HttpOnly")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        do_GET = respond
        do_HEAD = respond
        do_POST = respond
        do_OPTIONS = respond

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    if cert is not None:
        assert key is not None
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(
        target=lambda: server.serve_forever(poll_interval=0.01), daemon=True
    )
    thread.start()
    try:
        yield int(server.server_port)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        assert not thread.is_alive()


def unused_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


@contextmanager
def actual_lab(directory: Path, *, untrusted_api: bool = False) -> Iterator[Lab]:
    directory.mkdir(exist_ok=True)
    cert, key = certificate(directory)
    api_cert, api_key = cert, key
    if untrusted_api:
        foreign = directory / "untrusted"
        foreign.mkdir()
        api_cert, api_key = certificate(foreign)
    observations: list[dict[str, Any]] = []
    port = unused_port()
    with ExitStack() as stack:
        api = stack.enter_context(upstream(observations, "api", api_cert, api_key))
        web = stack.enter_context(upstream(observations, "web"))
        stack.enter_context(gateway(cert, key, port, api, web))
        yield Lab(port, ssl.create_default_context(cafile=str(cert)), observations)


@pytest.fixture
def lab(tmp_path: Path) -> Iterator[Lab]:
    with actual_lab(tmp_path) as value:
        yield value


@pytest.mark.parametrize(
    ("path", "surface"),
    [
        ("/", "web"),
        ("/workbench?tab=orders", "web"),
        ("/assets/app.js", "web"),
        ("/apiary?name=api", "web"),
        ("/api", "api"),
        ("/api?probe=1", "api"),
        ("/api/health?probe=one%20two", "api"),
    ],
)
def test_real_tls_routes_exact_api_prefix_and_keeps_query(
    lab: Lab, path: str, surface: str
) -> None:
    status, _, body = lab.request(path=path)
    assert status == 200
    record = json.loads(body)
    assert record["surface"] == surface
    assert record["path"] == path
    assert dict(record["headers"])["Host"] == lab.host


@pytest.mark.parametrize("method", ["GET", "HEAD", "POST", "OPTIONS"])
def test_real_tls_permits_only_documented_api_methods(lab: Lab, method: str) -> None:
    status, _, body = lab.request(method)
    assert status == 200
    assert lab.observations[-1]["method"] == method
    if method == "HEAD":
        assert body == b""


@pytest.mark.parametrize("method", ["POST", "OPTIONS", "PUT", "DELETE", "TRACE"])
def test_static_mutations_and_unsupported_methods_never_reach_upstream(
    lab: Lab, method: str
) -> None:
    status, _, _ = lab.request(method, "/workbench")
    assert 400 <= status < 600
    assert lab.observations == []


@pytest.mark.parametrize(
    "headers",
    [[], [("Host", "evil.example")], [("Host", "localhost:1234")]],
)
def test_missing_or_wrong_host_never_reaches_either_upstream(
    lab: Lab, headers: list[tuple[str, str]]
) -> None:
    status, _ = lab.raw(headers)
    assert status == 400
    assert lab.observations == []


@pytest.mark.parametrize(
    "name", ["Host", "Authorization", "Cookie", "Origin", "X-CSRF-Token"]
)
def test_duplicate_authority_headers_fail_closed_even_with_mixed_case(
    lab: Lab, name: str
) -> None:
    headers = [("Host", lab.host)]
    if name == "Host":
        headers.append(("hOsT", lab.host))
    else:
        headers.extend([(name, "first"), (name.lower(), "conflicting")])
    status, _ = lab.raw(headers)
    assert status == 400
    assert lab.observations == []


@pytest.mark.parametrize(
    "framing",
    [
        [("Content-Length", "1")],
        [("Content-Length", "0"), ("content-length", "1")],
        [("Content-Length", "0"), ("Content-Length", "0")],
        [("Transfer-Encoding", "chunked")],
        [("Transfer-Encoding", "")],
    ],
)
def test_body_or_ambiguous_framing_is_rejected_before_upstream(
    lab: Lab, framing: list[tuple[str, str]]
) -> None:
    status, _ = lab.raw([("Host", lab.host), *framing])
    assert status == 400
    assert lab.observations == []


def test_proxy_and_connection_nominated_headers_do_not_reach_upstream(lab: Lab) -> None:
    status, body = lab.raw(
        [
            ("Host", lab.host),
            ("X-Forwarded-Proto", "http"),
            ("X-Forwarded-Host", "evil.example"),
            ("Forwarded", "for=attacker;proto=http;host=evil.example"),
            ("Connection", "X-Local-Hop"),
            ("X-Local-Hop", "must-not-reach-upstream"),
            ("Proxy-Authorization", "fixture-no-authority"),
            ("Authorization", "Bearer fixture-public-only"),
            ("Cookie", "session=fixture-public-only"),
            ("Origin", f"https://{lab.host}"),
        ]
    )
    assert status == 200
    received = {k.lower(): v for k, v in json.loads(body)["headers"]}
    assert not any(k.startswith("x-forwarded-") for k in received)
    assert not {"forwarded", "x-local-hop", "proxy-authorization"} & received.keys()
    assert received["host"] == lab.host
    assert received["authorization"] == "Bearer fixture-public-only"
    assert received["cookie"] == "session=fixture-public-only"
    assert received["origin"] == f"https://{lab.host}"


def test_response_hop_headers_are_removed_and_multiple_cookies_preserved(
    lab: Lab,
) -> None:
    status, headers, _ = lab.request()
    assert status == 200
    lower = [(key.lower(), value) for key, value in headers]
    assert not {"connection", "x-internal-hop"} & {key for key, _ in lower}
    assert [value for key, value in lower if key == "set-cookie"] == [
        "first=one; Secure; HttpOnly",
        "second=two; Secure; HttpOnly",
    ]


@pytest.mark.parametrize(
    "path",
    [
        "https://evil.example/api/health",
        "//evil.example/api/health",
        " //evil.example/api/health",
        "\t//evil.example/api/health",
        "/" + "a" * 8193,
    ],
)
def test_unsafe_raw_request_targets_do_not_reach_upstream(lab: Lab, path: str) -> None:
    status, _ = lab.raw([("Host", lab.host)], path=path)
    assert 400 <= status < 500
    assert lab.observations == []


def test_api_tls_rejects_untrusted_certificate_without_http_fallback(
    tmp_path: Path,
) -> None:
    with actual_lab(tmp_path, untrusted_api=True) as value:
        status, _, body = value.request()
        assert status == 503
        assert value.observations == []
        assert b"CERTIFICATE_VERIFY_FAILED" not in body
        assert b"PRIVATE KEY" not in body


def test_gateway_closes_its_listener_when_body_raises(tmp_path: Path) -> None:
    port = 0
    with (
        pytest.raises(RuntimeError, match="owned test interruption"),
        actual_lab(tmp_path) as value,
    ):
        port = value.port
        assert value.request()[0] == 200
        raise RuntimeError("owned test interruption")
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=0.5)


def test_idle_tcp_client_cannot_block_other_tls_requests(lab: Lab) -> None:
    with socket.create_connection(("127.0.0.1", lab.port), timeout=3):
        assert lab.request()[0] == 200


def test_invalid_tls_key_does_not_keep_a_listener(tmp_path: Path) -> None:
    cert, _ = certificate(tmp_path)
    broken = tmp_path / "invalid-key.pem"
    broken.write_text("not a private key")
    port = unused_port()
    with pytest.raises(ssl.SSLError), gateway(cert, broken, port, 1, 2):
        pytest.fail("Invalid TLS configuration must not start")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", port))

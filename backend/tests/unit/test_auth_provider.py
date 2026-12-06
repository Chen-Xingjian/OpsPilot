"""Real RSA signatures with isolated HTTP transport for the Cognito boundary."""

import base64
import gzip
import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2 as httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.auth.config import AuthConfig
from app.auth.provider import AuthFailure, CognitoProvider, Identity

_NONCE = "n" * 43
_VERIFIER = "v" * 43
_NONCE_HASH = hashlib.sha256(_NONCE.encode()).hexdigest()
_SUBJECT = "b129b144-73bb-493d-9476-e9fd4ecaf891"


@pytest.fixture
def config() -> AuthConfig:
    return AuthConfig(
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Test",
        client_id="testclient",
        domain="https://opspilot-test.auth.ap-southeast-1.amazoncognito.com",
        origin="https://opspilot.example.test",
        database_url="postgresql+psycopg://127.0.0.1/opspilot_n08_unit",
    )


@pytest.fixture(scope="module")
def key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def claims(config: AuthConfig) -> dict[str, Any]:
    now = int(time.time())
    return {
        "sub": _SUBJECT,
        "iss": config.issuer,
        "aud": config.client_id,
        "exp": now + 300,
        "iat": now - 1,
        "nonce": _NONCE,
        "token_use": "id",
    }


def signing_key(key: rsa.RSAPrivateKey) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(
        jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())
    )
    result.update({"kid": "test-key", "alg": "RS256", "use": "sig"})
    return result


def signed(
    key: rsa.RSAPrivateKey,
    claims: dict[str, Any],
    headers: dict[str, Any] | None = None,
) -> str:
    return jwt.encode(
        claims, key, algorithm="RS256", headers=headers or {"kid": "test-key"}
    )


def adapter(
    config: AuthConfig,
    key: rsa.RSAPrivateKey,
    token: str,
    *,
    jwks: object | None = None,
    seen: list[httpx.Request] | None = None,
) -> CognitoProvider:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if request.url.path == "/oauth2/token":
            return httpx.Response(
                200,
                json={
                    "id_token": token,
                    "access_token": "unused-access-token",
                    "refresh_token": "unused-refresh-token",
                    "token_type": "Bearer",
                },
            )
        assert str(request.url) == config.issuer + "/.well-known/jwks.json"
        return httpx.Response(
            200, json=jwks if jwks is not None else {"keys": [signing_key(key)]}
        )

    return CognitoProvider(
        config,
        http_client=httpx.Client(
            transport=httpx.MockTransport(handle), trust_env=False
        ),
    )


def assert_failure(action: Callable[[], object]) -> None:
    with pytest.raises(AuthFailure) as raised:
        action()
    assert str(raised.value) == "Authentication failed"
    assert raised.value.__suppress_context__


def test_authorization_url_pins_oidc_pkce_callback(config: AuthConfig) -> None:
    url = urlsplit(
        CognitoProvider(config).authorization_url("state", _NONCE, _VERIFIER)
    )
    assert url.scheme + "://" + url.netloc == config.domain
    assert url.path == "/oauth2/authorize"
    assert parse_qs(url.query) == {
        "response_type": ["code"],
        "client_id": [config.client_id],
        "redirect_uri": [config.callback_url],
        "scope": ["openid"],
        "state": ["state"],
        "nonce": [_NONCE],
        "code_challenge": [
            base64.urlsafe_b64encode(hashlib.sha256(_VERIFIER.encode()).digest())
            .rstrip(b"=")
            .decode()
        ],
        "code_challenge_method": ["S256"],
        "prompt": ["login"],
    }


@pytest.mark.parametrize("secret", [None, "test-confidential-client-secret"])
def test_signed_identity_only_and_fixed_exchange(
    config: AuthConfig,
    key: rsa.RSAPrivateKey,
    claims: dict[str, Any],
    secret: str | None,
) -> None:
    config = replace(config, client_secret=secret)
    claims.update({"azp": config.client_id, "cognito:groups": ["admin"]})
    seen: list[httpx.Request] = []
    provider = adapter(config, key, signed(key, claims), seen=seen)
    identity = provider.exchange("test-code", _VERIFIER, _NONCE_HASH)
    assert identity == Identity(_SUBJECT, datetime.fromtimestamp(claims["exp"], UTC))
    assert set(vars(identity)) == {"subject", "expires_at"}
    assert len(seen) == 2
    assert str(seen[0].url) == config.domain + "/oauth2/token"
    assert seen[0].method == "POST"
    assert parse_qs(seen[0].content.decode()) == {
        "grant_type": ["authorization_code"],
        "client_id": [config.client_id],
        "code": ["test-code"],
        "redirect_uri": [config.callback_url],
        "code_verifier": [_VERIFIER],
    }
    if secret is None:
        assert "authorization" not in seen[0].headers
    else:
        assert (
            seen[0].headers["authorization"]
            == "Basic "
            + base64.b64encode(f"{config.client_id}:{secret}".encode()).decode()
        )
    assert seen[1].method == "GET"
    assert "authorization" not in seen[1].headers
    assert all(item.extensions["timeout"]["read"] == 5.0 for item in seen)


@pytest.mark.parametrize(
    ("claim", "value"),
    [
        ("aud", "other-client"),
        ("aud", ["testclient"]),
        ("iss", "https://attacker.example"),
        ("nonce", "different-nonce"),
        ("nonce", 123),
        ("exp", 1),
        ("exp", "9999999999"),
        ("exp", True),
        ("iat", 9999999999),
        ("iat", "1"),
        ("iat", True),
        ("token_use", "access"),
        ("sub", ""),
        ("sub", "s" * 257),
        ("sub", "subject with spaces"),
        ("sub", 123),
        ("azp", "other-client"),
        ("nbf", 9999999999),
    ],
)
def test_reject_invalid_signed_claims(
    config: AuthConfig,
    key: rsa.RSAPrivateKey,
    claims: dict[str, Any],
    claim: str,
    value: object,
) -> None:
    claims[claim] = value
    provider = adapter(config, key, signed(key, claims))
    assert_failure(lambda: provider.exchange("code", _VERIFIER, _NONCE_HASH))


@pytest.mark.parametrize(
    "claim", ["sub", "iss", "aud", "exp", "iat", "nonce", "token_use"]
)
def test_reject_missing_required_claim(
    config: AuthConfig, key: rsa.RSAPrivateKey, claims: dict[str, Any], claim: str
) -> None:
    del claims[claim]
    provider = adapter(config, key, signed(key, claims))
    assert_failure(lambda: provider.exchange("code", _VERIFIER, _NONCE_HASH))


@pytest.mark.parametrize("algorithm", ["HS256", "none"])
def test_reject_algorithm_confusion_before_jwks_fetch(
    config: AuthConfig, key: rsa.RSAPrivateKey, claims: dict[str, Any], algorithm: str
) -> None:
    token = jwt.encode(
        claims,
        "test-signing-secret-with-enough-entropy" if algorithm == "HS256" else "",
        algorithm=algorithm,
        headers={"kid": "test-key"},
    )
    seen: list[httpx.Request] = []
    provider = adapter(config, key, token, seen=seen)
    assert_failure(lambda: provider.exchange("code", _VERIFIER, _NONCE_HASH))
    assert len(seen) == 1


def test_reject_wrong_signature(
    config: AuthConfig, key: rsa.RSAPrivateKey, claims: dict[str, Any]
) -> None:
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    provider = adapter(config, key, signed(other_key, claims))
    assert_failure(lambda: provider.exchange("code", _VERIFIER, _NONCE_HASH))


@pytest.mark.parametrize("field", ["jku", "jwk", "x5u", "crit", "b64"])
def test_reject_header_key_overrides(
    config: AuthConfig, key: rsa.RSAPrivateKey, claims: dict[str, Any], field: str
) -> None:
    token = signed(
        key,
        claims,
        {
            "kid": "test-key",
            field: False if field == "b64" else "https://attacker.example/key",
        },
    )
    seen: list[httpx.Request] = []
    provider = adapter(config, key, token, seen=seen)
    assert_failure(lambda: provider.exchange("code", _VERIFIER, _NONCE_HASH))
    assert len(seen) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"kid": "different-key"},
        {"alg": "HS256"},
        {"kty": "oct"},
        {"use": "enc"},
        {"n": "invalid"},
        {"key_ops": ["sign"]},
        {"d": "private-part"},
        {"x5u": "https://attacker.example/key"},
    ],
)
def test_reject_invalid_jwk(
    config: AuthConfig,
    key: rsa.RSAPrivateKey,
    claims: dict[str, Any],
    change: dict[str, Any],
) -> None:
    jwk = signing_key(key)
    jwk.update(change)
    provider = adapter(config, key, signed(key, claims), jwks={"keys": [jwk]})
    assert_failure(lambda: provider.exchange("code", _VERIFIER, _NONCE_HASH))


@pytest.mark.parametrize("shape", ["duplicate", "empty", "many", "wrong-type"])
def test_reject_ambiguous_or_malformed_key_set(
    config: AuthConfig, key: rsa.RSAPrivateKey, claims: dict[str, Any], shape: str
) -> None:
    jwk = signing_key(key)
    keys: object = {
        "duplicate": [jwk, jwk],
        "empty": [],
        "many": [jwk] * 17,
        "wrong-type": jwk,
    }[shape]
    provider = adapter(config, key, signed(key, claims), jwks={"keys": keys})
    assert_failure(lambda: provider.exchange("code", _VERIFIER, _NONCE_HASH))


@pytest.mark.parametrize("endpoint", ["token", "jwks"])
@pytest.mark.parametrize(
    "failure",
    [
        "status",
        "redirect",
        "timeout",
        "oversize",
        "stream-oversize",
        "invalid-json",
        "duplicate-json",
        "array-json",
        "nan-json",
        "compressed",
        "wrong-content-type",
    ],
)
def test_reject_transport_and_response_failures(
    config: AuthConfig,
    key: rsa.RSAPrivateKey,
    claims: dict[str, Any],
    endpoint: str,
    failure: str,
) -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if endpoint == "jwks" and request.url.path == "/oauth2/token":
            return httpx.Response(200, json={"id_token": signed(key, claims)})
        if failure == "timeout":
            raise httpx.ReadTimeout("sensitive provider diagnostic", request=request)
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "https://attacker.example"})
        if failure == "status":
            return httpx.Response(400, json={"error": "sensitive provider diagnostic"})
        headers = {"content-type": "application/json"}
        content = b"{}"
        if failure == "oversize":
            headers["content-length"] = "65537"
        elif failure == "stream-oversize":
            content = b" " * 65537
            headers["content-length"] = "0"
        elif failure == "invalid-json":
            content = b"not json with sensitive diagnostic"
        elif failure == "duplicate-json":
            content = b'{"id_token":"one", "id_token":"two"}'
        elif failure == "array-json":
            content = b"[]"
        elif failure == "nan-json":
            content = b'{"value":NaN}'
        elif failure == "compressed":
            # An empty gzip representation remains valid for the transport parser.
            content = gzip.compress(b"{}")
            headers["content-encoding"] = "gzip"
        elif failure == "wrong-content-type":
            headers["content-type"] = "text/html"
        return httpx.Response(200, headers=headers, content=content)

    provider = CognitoProvider(
        config,
        http_client=httpx.Client(
            transport=httpx.MockTransport(handle),
            follow_redirects=True,
            trust_env=False,
        ),
    )
    assert_failure(lambda: provider.exchange("code", _VERIFIER, _NONCE_HASH))
    assert len(seen) == (2 if endpoint == "jwks" else 1)
    assert all(request.url.host != "attacker.example" for request in seen)


@pytest.mark.parametrize("token", [None, 42, "", "not.a.jwt", "x" * 16385])
def test_reject_missing_or_malformed_token(config: AuthConfig, token: object) -> None:
    provider = CognitoProvider(
        config,
        http_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"id_token": token})
            ),
            trust_env=False,
        ),
    )
    assert_failure(lambda: provider.exchange("code", _VERIFIER, _NONCE_HASH))


@pytest.mark.parametrize(
    ("code", "verifier", "nonce_hash"),
    [
        ("", _VERIFIER, _NONCE_HASH),
        ("code", "short", _NONCE_HASH),
        ("code", _VERIFIER, "bad-hash"),
    ],
)
def test_reject_invalid_exchange_inputs_without_network(
    config: AuthConfig, code: str, verifier: str, nonce_hash: str
) -> None:
    def unexpected(request: httpx.Request) -> httpx.Response:
        pytest.fail("Invalid inputs must not make a provider request")

    provider = CognitoProvider(
        config,
        http_client=httpx.Client(
            transport=httpx.MockTransport(unexpected), trust_env=False
        ),
    )
    assert_failure(lambda: provider.exchange(code, verifier, nonce_hash))


def test_default_client_disables_environment_and_redirects(
    config: AuthConfig,
    key: rsa.RSAPrivateKey,
    claims: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_client = httpx.Client
    seen: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"id_token": signed(key, claims)})
        return httpx.Response(200, json={"keys": [signing_key(key)]})

    def client(**kwargs: Any) -> httpx.Client:
        seen.append(kwargs)
        return real_client(**kwargs, transport=httpx.MockTransport(handle))

    monkeypatch.setattr(httpx, "Client", client)
    result = CognitoProvider(config).exchange("code", _VERIFIER, _NONCE_HASH)
    assert result.subject == _SUBJECT
    assert seen[0]["trust_env"] is False
    assert seen[0]["follow_redirects"] is False
    assert seen[0]["timeout"].read == 5.0


def test_reject_success_status_with_oauth_error(
    config: AuthConfig, key: rsa.RSAPrivateKey, claims: dict[str, Any]
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/oauth2/token"
        return httpx.Response(
            200,
            json={"id_token": signed(key, claims), "error": "sensitive-error-detail"},
        )

    provider = CognitoProvider(
        config,
        http_client=httpx.Client(
            transport=httpx.MockTransport(handle), trust_env=False
        ),
    )
    assert_failure(lambda: provider.exchange("code", _VERIFIER, _NONCE_HASH))


def test_reject_weak_rsa_key_before_signature_decode(
    config: AuthConfig, key: rsa.RSAPrivateKey, claims: dict[str, Any]
) -> None:
    weak_key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    provider = adapter(
        config, key, signed(key, claims), jwks={"keys": [signing_key(weak_key)]}
    )
    assert_failure(lambda: provider.exchange("code", _VERIFIER, _NONCE_HASH))


def test_exchange_deadline_stops_before_second_network_request(
    config: AuthConfig,
    key: rsa.RSAPrivateKey,
    claims: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from app.auth import provider as provider_module

    times = iter([0.0, 0.0, 16.0])
    monkeypatch.setattr(
        provider_module, "time", SimpleNamespace(monotonic=lambda: next(times))
    )
    seen: list[httpx.Request] = []
    provider = adapter(config, key, signed(key, claims), seen=seen)
    assert_failure(lambda: provider.exchange("code", _VERIFIER, _NONCE_HASH))
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("state", "nonce", "verifier"),
    [
        ("", _NONCE, _VERIFIER),
        ("state&callback=attacker", _NONCE, _VERIFIER),
        ("state", "", _VERIFIER),
        ("state", _NONCE, "short"),
        ("state", _NONCE, "v" * 129),
    ],
)
def test_authorization_rejects_malformed_generated_values(
    config: AuthConfig, state: str, nonce: str, verifier: str
) -> None:
    with pytest.raises(AuthFailure, match="^Authentication failed$"):
        CognitoProvider(config).authorization_url(state, nonce, verifier)

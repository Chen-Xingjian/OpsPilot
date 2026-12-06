"""Bounded Cognito authorization-code exchange with verified OIDC identity."""

import base64
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast
from urllib.parse import urlencode

import httpx2 as httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from jwt.types import JWKDict

from app.auth.config import AuthConfig

_RESPONSE_LIMIT = 65536
_TOKEN_LIMIT = 16384
_TIMEOUT = httpx.Timeout(5.0)
_EXCHANGE_SECONDS = 15.0
_REQUIRED_CLAIMS = ["sub", "iss", "aud", "exp", "iat", "nonce", "token_use"]


class AuthFailure(Exception):
    """Public authentication failure that never includes provider credentials."""

    def __init__(self) -> None:
        super().__init__("Authentication failed")


@dataclass(frozen=True)
class Identity:
    subject: str
    expires_at: datetime


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise AuthFailure()
        result[key] = value
    return result


def _json_constant(value: str) -> object:
    raise AuthFailure()


def _verifier(value: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", value) is not None


class CognitoProvider:
    """Fetch keys only from the configured issuer and discard provider tokens."""

    def __init__(
        self, config: AuthConfig, http_client: httpx.Client | None = None
    ) -> None:
        self.config = config
        # Injected clients are an explicit trusted test seam, never request input.
        self._http_client = http_client

    def authorization_url(self, state: str, nonce: str, verifier: str) -> str:
        if not _verifier(verifier) or any(
            re.fullmatch(r"[A-Za-z0-9_-]{1,256}", value) is None
            for value in (state, nonce)
        ):
            raise AuthFailure()
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).rstrip(b"=")
        return (
            self.config.domain
            + "/oauth2/authorize?"
            + urlencode(
                {
                    "response_type": "code",
                    "client_id": self.config.client_id,
                    "redirect_uri": self.config.callback_url,
                    "scope": "openid",
                    "state": state,
                    "nonce": nonce,
                    "code_challenge": challenge.decode("ascii"),
                    "code_challenge_method": "S256",
                    "prompt": "login",
                }
            )
        )

    def exchange(self, code: str, verifier: str, nonce_hash: str) -> Identity:
        """Return only identity after all cryptographic and protocol checks pass."""
        try:
            if (
                not re.fullmatch(r"[\x21-\x7e]{1,4096}", code)
                or not _verifier(verifier)
                or not re.fullmatch(r"[a-f0-9]{64}", nonce_hash)
            ):
                raise AuthFailure()
            deadline = time.monotonic() + _EXCHANGE_SECONDS
            if self._http_client is not None:
                return self._exchange(
                    self._http_client, code, verifier, nonce_hash, deadline
                )
            with httpx.Client(
                trust_env=False, follow_redirects=False, timeout=_TIMEOUT
            ) as client:
                return self._exchange(client, code, verifier, nonce_hash, deadline)
        except Exception:
            # No provider exception text, response body, code or token escapes here.
            raise AuthFailure() from None

    def _json(
        self,
        client: httpx.Client,
        method: str,
        url: str,
        deadline: float,
        *,
        data: dict[str, str] | None = None,
        auth: httpx.BasicAuth | None = None,
    ) -> dict[str, Any]:
        if time.monotonic() >= deadline:
            raise AuthFailure()
        with client.stream(
            method,
            url,
            data=data,
            auth=auth,
            headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            timeout=_TIMEOUT,
            follow_redirects=False,
        ) as response:
            if (
                response.status_code != 200
                or response.headers.get("content-encoding", "identity") != "identity"
                or response.headers.get("content-type", "").split(";", 1)[0].lower()
                != "application/json"
            ):
                raise AuthFailure()
            length = response.headers.get("content-length")
            if length is not None and not 0 <= int(length) <= _RESPONSE_LIMIT:
                raise AuthFailure()
            body = bytearray()
            for chunk in response.iter_bytes():
                if (
                    len(body) + len(chunk) > _RESPONSE_LIMIT
                    or time.monotonic() >= deadline
                ):
                    raise AuthFailure()
                body.extend(chunk)
            result: object = json.loads(
                body, object_pairs_hook=_object, parse_constant=_json_constant
            )
            if not isinstance(result, dict):
                raise AuthFailure()
            return result

    def _exchange(
        self,
        client: httpx.Client,
        code: str,
        verifier: str,
        nonce_hash: str,
        deadline: float,
    ) -> Identity:
        credentials = (
            httpx.BasicAuth(self.config.client_id, self.config.client_secret)
            if self.config.client_secret is not None
            else None
        )
        response = self._json(
            client,
            "POST",
            self.config.domain + "/oauth2/token",
            deadline,
            data={
                "grant_type": "authorization_code",
                "client_id": self.config.client_id,
                "code": code,
                "redirect_uri": self.config.callback_url,
                "code_verifier": verifier,
            },
            auth=credentials,
        )
        token = response.get("id_token")
        if (
            "error" in response
            or not isinstance(token, str)
            or not 1 <= len(token) <= _TOKEN_LIMIT
        ):
            raise AuthFailure()
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if (
            header.get("alg") != "RS256"
            or not isinstance(kid, str)
            or not 1 <= len(kid) <= 256
            or any(name in header for name in ("jku", "jwk", "x5u", "crit", "b64"))
        ):
            raise AuthFailure()
        keys = self._json(
            client,
            "GET",
            self.config.issuer + "/.well-known/jwks.json",
            deadline,
        ).get("keys")
        if not isinstance(keys, list) or not 1 <= len(keys) <= 16:
            raise AuthFailure()
        matching = [
            key for key in keys if isinstance(key, dict) and key.get("kid") == kid
        ]
        if len(matching) != 1:
            raise AuthFailure()
        key = matching[0]
        if (
            key.get("kty") != "RSA"
            or key.get("alg") != "RS256"
            or key.get("use") != "sig"
            or not isinstance(key.get("n"), str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,1024}", key["n"])
            or not isinstance(key.get("e"), str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,16}", key["e"])
            or ("key_ops" in key and key["key_ops"] != ["verify"])
            or any(name in key for name in ("d", "p", "q", "jku", "x5u"))
        ):
            raise AuthFailure()
        public_key = jwt.PyJWK.from_dict(cast(JWKDict, key), algorithm="RS256").key
        if (
            not isinstance(public_key, RSAPublicKey)
            or not 2048 <= public_key.key_size <= 4096
        ):
            raise AuthFailure()
        claims = jwt.decode(
            token,
            public_key,
            algorithms=["RS256"],
            issuer=self.config.issuer,
            audience=self.config.client_id,
            options={"require": _REQUIRED_CLAIMS, "strict_aud": True},
            leeway=0,
        )
        subject, nonce = claims["sub"], claims["nonce"]
        issued_at, expires_at = claims["iat"], claims["exp"]
        if (
            claims["token_use"] != "id"
            or not isinstance(subject, str)
            or not 1 <= len(subject) <= 256
            or any(ord(character) < 33 or ord(character) > 126 for character in subject)
            or not isinstance(nonce, str)
            or not 1 <= len(nonce) <= 256
            or type(issued_at) is not int
            or type(expires_at) is not int
            or not 0 <= issued_at < expires_at
            or ("azp" in claims and claims["azp"] != self.config.client_id)
            or not hmac.compare_digest(
                hashlib.sha256(nonce.encode("utf-8")).hexdigest(), nonce_hash
            )
            or time.monotonic() >= deadline
        ):
            raise AuthFailure()
        return Identity(
            subject=subject, expires_at=datetime.fromtimestamp(expires_at, UTC)
        )

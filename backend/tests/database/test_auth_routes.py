"""Authentication HTTP boundaries backed by real PostgreSQL and a test provider."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, func, select

from app.auth.config import AuthConfig
from app.auth.provider import AuthFailure, CognitoProvider, Identity
from app.auth.routes import LOGIN_COOKIE, SESSION_COOKIE
from app.auth.store import SessionStore, digest
from app.config import Settings
from app.db import models as m
from app.db.migrate import migrate
from app.main import create_app

SUBJECT = "mapped-provider-subject"
USER = "auth-user"
ORG = "auth-org"
CODE = "authorization-code-for-test"


class TestProvider:
    __test__ = False

    def __init__(self, config: AuthConfig) -> None:
        self.config = config
        self.subject = SUBJECT
        self.calls: list[tuple[str, str, str]] = []
        self.fail = False

    def authorization_url(self, state: str, nonce: str, verifier: str) -> str:
        return CognitoProvider(self.config).authorization_url(state, nonce, verifier)

    def exchange(self, code: str, verifier: str, nonce_hash: str) -> Identity:
        self.calls.append((code, verifier, nonce_hash))
        if self.fail:
            raise AuthFailure() from RuntimeError("provider-secret-must-not-escape")
        return Identity(self.subject, datetime.now(UTC) + timedelta(minutes=30))


@dataclass
class Harness:
    config: AuthConfig
    store: SessionStore
    provider: TestProvider

    def client(self, store: SessionStore | None = None) -> TestClient:
        application = create_app(
            Settings(),
            auth_config=self.config,
            auth_store=store if store is not None else self.store,
            auth_provider=self.provider,
        )
        return TestClient(
            application, base_url=self.config.origin, follow_redirects=False
        )


@pytest.fixture
def harness(empty_db: Engine) -> Harness:
    url = empty_db.url.render_as_string(hide_password=False)
    migrate(url)
    with empty_db.begin() as connection:
        connection.execute(m.organizations.insert().values(id=ORG))
        connection.execute(m.users.insert().values(id=USER, identity_subject=SUBJECT))
        connection.execute(
            m.memberships.insert().values(org_id=ORG, user_id=USER, role="service")
        )
    config = AuthConfig(
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_test",
        client_id="testclient123",
        domain="https://opspilot.auth.ap-southeast-1.amazoncognito.com",
        origin="https://app.test",
        database_url=url,
    )
    return Harness(config, SessionStore(empty_db), TestProvider(config))


@pytest.fixture
def client(harness: Harness) -> Iterator[TestClient]:
    with harness.client() as instance:
        yield instance


def begin(client: TestClient) -> tuple[str, str, dict[str, list[str]]]:
    response = client.get("/api/auth/login")
    assert response.status_code == 303
    url = urlsplit(response.headers["location"])
    assert url.scheme == "https"
    assert url.netloc == "opspilot.auth.ap-southeast-1.amazoncognito.com"
    assert url.path == "/oauth2/authorize"
    query = parse_qs(url.query)
    binding = client.cookies.get(LOGIN_COOKIE)
    assert binding is not None
    return query["state"][0], binding, query


def authenticate(client: TestClient) -> dict[str, str]:
    state, _, _ = begin(client)
    callback = client.get("/api/auth/callback", params={"code": CODE, "state": state})
    assert callback.status_code == 303
    assert callback.headers["location"] == "/auth"
    response = client.get("/api/me")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, dict)
    assert set(body) == {"user_id", "org_id", "role", "csrf_token"}
    assert all(isinstance(value, str) for value in body.values())
    return body


def assert_private(response_headers: dict[str, str]) -> None:
    assert response_headers.get("cache-control") == "no-store"
    assert response_headers.get("referrer-policy") == "no-referrer"


def test_complete_flow_cookie_flags_scope_and_logout(
    harness: Harness, client: TestClient
) -> None:
    status = client.get("/api/auth/status")
    assert status.status_code == 200 and status.json() == {"mode": "cognito"}
    assert client.get("/api/me").status_code == 401
    login = client.get("/api/auth/login")
    assert login.status_code == 303
    query = parse_qs(urlsplit(login.headers["location"]).query)
    assert query["response_type"] == ["code"]
    assert query["redirect_uri"] == [harness.config.callback_url]
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == ["openid"]
    login_cookie = login.headers["set-cookie"].lower()
    for flag in ["secure", "httponly", "samesite=lax", "path=/"]:
        assert flag in login_cookie
    assert "domain=" not in login_cookie
    assert_private(dict(login.headers))
    callback = client.get(
        "/api/auth/callback", params={"code": CODE, "state": query["state"][0]}
    )
    assert callback.status_code == 303
    assert callback.headers["location"] == "/auth"
    cookies = callback.headers.get_list("set-cookie")
    session_cookie = next(
        value for value in cookies if value.startswith(SESSION_COOKIE)
    )
    for flag in ["secure", "httponly", "samesite=lax", "path=/"]:
        assert flag in session_cookie.lower()
    assert "domain=" not in session_cookie.lower()
    assert_private(dict(callback.headers))
    me = client.get("/api/me", headers={"X-User-ID": "forged", "X-Org-ID": "forged"})
    assert me.status_code == 200
    identity = me.json()
    assert set(identity) == {"user_id", "org_id", "role", "csrf_token"}
    assert identity["user_id"] == USER
    assert identity["org_id"] == ORG
    assert identity["role"] == "service"
    assert len(identity["csrf_token"]) >= 32
    assert_private(dict(me.headers))
    assert harness.provider.calls[0][0] == CODE
    assert harness.provider.calls[0][2] == digest(query["nonce"][0])
    assert client.cookies.get(LOGIN_COOKIE) is None
    logout = client.post(
        "/api/auth/logout",
        headers={
            "Origin": harness.config.origin,
            "X-CSRF-Token": identity["csrf_token"],
        },
    )
    assert logout.status_code == 200
    target = urlsplit(logout.json()["logout_url"])
    assert target.scheme + "://" + target.netloc == harness.config.domain
    assert target.path == "/logout"
    assert parse_qs(target.query) == {
        "client_id": [harness.config.client_id],
        "logout_uri": [harness.config.origin + "/auth"],
    }
    assert client.cookies.get(SESSION_COOKIE) is None
    assert client.get("/api/me").status_code == 401
    with harness.store.engine.connect() as connection:
        session = connection.execute(select(m.sessions)).mappings().one()
        assert session["revoked_at"] is not None
        assert identity["csrf_token"] not in str(dict(session))
        assert CODE not in str(dict(session))


def test_callback_and_session_work_across_application_instances(
    harness: Harness, client: TestClient
) -> None:
    state, binding, _ = begin(client)
    second_engine = create_engine(harness.store.engine.url)
    try:
        with harness.client(SessionStore(second_engine)) as second:
            second.cookies.set(LOGIN_COOKIE, binding)
            callback = second.get(
                "/api/auth/callback", params={"code": CODE, "state": state}
            )
            assert callback.status_code == 303
            client.cookies.clear()
            client.cookies.update(second.cookies)
            identity = client.get("/api/me").json()
            assert identity["user_id"] == USER
            assert (
                second.post(
                    "/api/auth/logout",
                    headers={
                        "Origin": harness.config.origin,
                        "X-CSRF-Token": identity["csrf_token"],
                    },
                ).status_code
                == 200
            )
            assert client.get("/api/me").status_code == 401
    finally:
        second_engine.dispose()


def test_callback_replay_is_denied_even_with_original_browser_binding(
    harness: Harness, client: TestClient
) -> None:
    state, binding, _ = begin(client)
    params = {"code": CODE, "state": state}
    assert client.get("/api/auth/callback", params=params).status_code == 303
    client.cookies.set(LOGIN_COOKIE, binding)
    assert client.get("/api/auth/callback", params=params).status_code >= 400
    assert len(harness.provider.calls) == 1
    with harness.store.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.sessions)) == 1


@pytest.mark.parametrize(
    "defect", ["missing_state", "wrong_state", "missing_binding", "wrong_binding"]
)
def test_callback_requires_state_and_matching_browser_binding(
    harness: Harness, client: TestClient, defect: str
) -> None:
    state, _, _ = begin(client)
    params = {"code": CODE, "state": state}
    if defect == "missing_state":
        params.pop("state")
    elif defect == "wrong_state":
        params["state"] = "wrong-state"
    else:
        client.cookies.clear()
        if defect == "wrong_binding":
            client.cookies.set(LOGIN_COOKIE, "wrong-binding")
    response = client.get("/api/auth/callback", params=params)
    assert 400 <= response.status_code < 500
    assert not harness.provider.calls
    assert client.get("/api/me").status_code == 401


def test_expired_login_cannot_exchange_or_create_a_session(
    harness: Harness, client: TestClient
) -> None:
    state, _, _ = begin(client)
    with harness.store.engine.begin() as connection:
        connection.execute(
            m.login_attempts.update().values(
                created_at=func.now() - timedelta(minutes=10),
                expires_at=func.now() - timedelta(minutes=5),
            )
        )
    response = client.get("/api/auth/callback", params={"code": CODE, "state": state})
    assert 400 <= response.status_code < 500
    assert not harness.provider.calls
    assert client.get("/api/me").status_code == 401


def test_expired_session_is_denied_at_http_boundary(
    harness: Harness, client: TestClient
) -> None:
    authenticate(client)
    with harness.store.engine.begin() as connection:
        connection.execute(
            m.sessions.update().values(
                created_at=func.clock_timestamp() - timedelta(minutes=3),
                expires_at=func.clock_timestamp() - timedelta(minutes=1),
            )
        )
    assert client.get("/api/me").status_code == 401


@pytest.mark.parametrize(
    "defect", ["missing_origin", "wrong_origin", "missing_csrf", "wrong_csrf"]
)
def test_logout_rejects_cross_site_and_unconfirmed_requests_without_revocation(
    harness: Harness, client: TestClient, defect: str
) -> None:
    identity = authenticate(client)
    headers = {"Origin": harness.config.origin, "X-CSRF-Token": identity["csrf_token"]}
    if defect == "missing_origin":
        headers.pop("Origin")
    elif defect == "wrong_origin":
        headers["Origin"] = "https://attacker.invalid"
    elif defect == "missing_csrf":
        headers.pop("X-CSRF-Token")
    else:
        headers["X-CSRF-Token"] = "wrong" * 16
    assert client.post("/api/auth/logout", headers=headers).status_code == 403
    assert client.get("/api/me").status_code == 200
    with harness.store.engine.connect() as connection:
        assert connection.scalar(select(m.sessions.c.revoked_at)) is None


@pytest.mark.parametrize(
    "url", ["http://app.test/api/auth/login", "https://attacker.invalid/api/auth/login"]
)
def test_login_rejects_http_and_untrusted_host(
    harness: Harness, client: TestClient, url: str
) -> None:
    response = client.get(url)
    assert 400 <= response.status_code < 500
    assert "location" not in response.headers
    assert "set-cookie" not in response.headers
    with harness.store.engine.connect() as connection:
        assert (
            connection.scalar(select(func.count()).select_from(m.login_attempts)) == 0
        )


@pytest.mark.parametrize("field", ["code", "state"])
def test_duplicate_callback_parameters_are_not_ambiguously_interpreted(
    harness: Harness, client: TestClient, field: str
) -> None:
    state, _, _ = begin(client)
    params = (("code", CODE), ("state", state), (field, "duplicate-secret"))
    response = client.get("/api/auth/callback", params=params)
    assert 400 <= response.status_code < 500
    assert not harness.provider.calls
    assert "duplicate-secret" not in response.text


@pytest.mark.parametrize("mapping", ["unmapped", "ambiguous"])
def test_unknown_or_ambiguous_membership_cannot_become_a_session(
    harness: Harness, client: TestClient, mapping: str
) -> None:
    if mapping == "unmapped":
        harness.provider.subject = "not-provisioned"
    else:
        with harness.store.engine.begin() as connection:
            connection.execute(m.organizations.insert().values(id="second-org"))
            connection.execute(
                m.memberships.insert().values(
                    org_id="second-org", user_id=USER, role="admin"
                )
            )
    state, _, _ = begin(client)
    response = client.get("/api/auth/callback", params={"code": CODE, "state": state})
    assert 400 <= response.status_code < 500
    assert client.get("/api/me").status_code == 401
    with harness.store.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.sessions)) == 0


def test_successful_reauthentication_rotates_and_revokes_the_old_cookie(
    harness: Harness, client: TestClient
) -> None:
    first_identity = authenticate(client)
    old_cookie = client.cookies.get(SESSION_COOKIE)
    assert old_cookie is not None
    second_identity = authenticate(client)
    assert client.cookies.get(SESSION_COOKIE) != old_cookie
    assert second_identity["csrf_token"] != first_identity["csrf_token"]
    with harness.client() as previous_browser:
        previous_browser.cookies.set(SESSION_COOKIE, old_cookie)
        assert previous_browser.get("/api/me").status_code == 401
    assert client.get("/api/me").status_code == 200
    with harness.store.engine.connect() as connection:
        rows = connection.execute(select(m.sessions.c.revoked_at)).all()
        assert len(rows) == 2
        assert sum(row[0] is not None for row in rows) == 1


def test_provider_failure_is_not_reflected_and_consumes_callback_once(
    harness: Harness, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    harness.provider.fail = True
    state, binding, _ = begin(client)
    params = {"code": "secret-provider-code", "state": state}
    response = client.get("/api/auth/callback", params=params)
    assert response.status_code >= 400
    for secret in [
        "provider-secret-must-not-escape",
        "secret-provider-code",
        state,
        binding,
    ]:
        assert secret not in response.text
        assert secret not in caplog.text
    assert client.get("/api/me").status_code == 401
    client.cookies.set(LOGIN_COOKIE, binding)
    client.get("/api/auth/callback", params=params)
    assert len(harness.provider.calls) == 1


def test_cancelled_login_consumes_state_without_exposing_provider_error(
    harness: Harness, client: TestClient
) -> None:
    state, binding, _ = begin(client)
    response = client.get(
        "/api/auth/callback",
        params={
            "state": state,
            "error": "access_denied",
            "error_description": "provider-private-description",
        },
    )
    assert response.status_code == 400
    assert "provider-private-description" not in response.text
    assert not harness.provider.calls
    client.cookies.set(LOGIN_COOKIE, binding)
    assert (
        client.get(
            "/api/auth/callback", params={"code": CODE, "state": state}
        ).status_code
        == 400
    )
    assert not harness.provider.calls


def test_current_membership_revocation_invalidates_the_http_session(
    harness: Harness, client: TestClient
) -> None:
    authenticate(client)
    with harness.store.engine.begin() as connection:
        connection.execute(m.memberships.update().values(active=False))
    assert client.get("/api/me").status_code == 401


@pytest.mark.parametrize("header", ["Origin", "X-CSRF-Token"])
def test_duplicate_logout_security_headers_are_rejected(
    harness: Harness, client: TestClient, header: str
) -> None:
    identity = authenticate(client)
    values = {
        "Origin": harness.config.origin,
        "X-CSRF-Token": identity["csrf_token"],
    }
    headers = [*values.items(), (header, values[header])]
    assert client.post("/api/auth/logout", headers=headers).status_code == 403
    assert client.get("/api/me").status_code == 200


def test_duplicate_host_cannot_create_a_login_attempt(
    harness: Harness, client: TestClient
) -> None:
    response = client.get(
        "/api/auth/login", headers=[("Host", "app.test"), ("Host", "app.test")]
    )
    assert response.status_code == 400
    with harness.store.engine.connect() as connection:
        assert (
            connection.scalar(select(func.count()).select_from(m.login_attempts)) == 0
        )


@pytest.mark.parametrize("separate_headers", [False, True])
def test_duplicate_session_cookies_are_not_ambiguously_interpreted(
    client: TestClient, separate_headers: bool
) -> None:
    authenticate(client)
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    cookie = f"{SESSION_COOKIE}={token}"
    headers = (
        [("Cookie", cookie), ("Cookie", cookie)]
        if separate_headers
        else [("Cookie", f"{cookie}; {cookie}")]
    )
    assert client.get("/api/me", headers=headers).status_code == 401
    assert client.get("/api/me").status_code == 200


def test_duplicate_callback_binding_cookie_is_rejected_before_exchange(
    harness: Harness, client: TestClient
) -> None:
    state, binding, _ = begin(client)
    cookie = f"{LOGIN_COOKIE}={binding}"
    response = client.get(
        "/api/auth/callback",
        params={"code": CODE, "state": state},
        headers={"Cookie": f"{cookie}; {cookie}"},
    )
    assert response.status_code == 400
    assert not harness.provider.calls

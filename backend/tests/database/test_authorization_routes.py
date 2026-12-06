"""HTTP authorization denies data, not merely UI controls or status changes."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select

from app.auth.config import AuthConfig
from app.auth.routes import SESSION_COOKIE
from app.auth.store import SessionStore
from app.config import Settings
from app.db import models as m
from app.main import create_app

from .test_authorization import AS_OF, SENTINEL, seed_authorization, token


@pytest.fixture
def api(empty_db: Engine) -> Iterator[tuple[TestClient, Engine]]:
    seed_authorization(empty_db)
    shift = datetime.now(UTC) - AS_OF
    with empty_db.begin() as connection:
        connection.execute(
            m.policies.update().values(
                valid_from=m.policies.c.valid_from + shift,
                valid_to=m.policies.c.valid_to + shift,
            )
        )
    configuration = AuthConfig(
        issuer="https://cognito-idp.ap-southeast-1.amazonaws.com/ap-southeast-1_Test",
        client_id="testclient",
        domain="https://test.auth.ap-southeast-1.amazoncognito.com",
        origin="https://app.test",
        database_url=empty_db.url.render_as_string(hide_password=False),
    )
    app = create_app(
        Settings(), auth_config=configuration, auth_store=SessionStore(empty_db)
    )
    with TestClient(app, base_url=configuration.origin) as client:
        yield client, empty_db


def headers(actor: str = "service-a") -> dict[str, str]:
    return {"Cookie": f"{SESSION_COOKIE}={token(actor)}"}


def test_positive_read_is_minimal_and_no_store(api: tuple[TestClient, Engine]) -> None:
    client, _ = api
    response = client.get("/api/orders/order-service-a", headers=headers())
    assert response.status_code == 200
    assert response.json()["id"] == "order-service-a"
    assert response.json()["amount"] == "123.45"
    assert not {"org_id", "owner_user_id", "customer_id", "source_import_id"} & set(
        response.json()
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"


@pytest.mark.parametrize(
    "resource",
    [
        "orders/order-",
        "tickets/ticket-",
        "agent/runs/order_support-",
        "agent/runs/order_support-{actor}/events",
    ],
)
def test_foreign_and_missing_objects_have_identical_safe_errors(
    api: tuple[TestClient, Engine], resource: str
) -> None:
    client, _ = api
    errors = []
    for actor in ("peer-a", "service-b", "missing"):
        path = (
            resource.format(actor=actor) if "{actor}" in resource else resource + actor
        )
        result = client.get("/api/" + path, headers=headers())
        assert result.status_code == 404
        body = result.json()
        assert set(body) == {"code", "message", "request_id"}
        assert SENTINEL not in result.text and actor not in result.text
        body.pop("request_id")
        errors.append(body)
    assert errors[0] == errors[1] == errors[2]


def test_role_cannot_be_elevated_by_headers_or_query(
    api: tuple[TestClient, Engine],
) -> None:
    client, _ = api
    forged = {
        **headers("analyst-a"),
        "X-Role": "admin",
        "X-User-Id": "service-a",
        "X-Org-Id": "org-a",
    }
    assert client.get("/api/orders/order-service-a", headers=forged).status_code == 403
    denied = client.get(
        "/api/orders/order-service-a?org_id=org-a&role=admin", headers=headers()
    )
    assert denied.status_code == 422
    assert "order-service-a" not in denied.text
    assert (
        client.get(
            "/api/agent/runs/service_analysis-service-a", headers=headers()
        ).status_code
        == 404
    )
    assert (
        client.get(
            "/api/agent/runs/service_analysis-admin-a", headers=headers("admin-a")
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/orders/order-service-a", headers=headers("admin-a")
        ).status_code
        == 404
    )


def test_events_hide_arbitrary_payload_and_checkpoints_are_private(
    api: tuple[TestClient, Engine],
) -> None:
    client, _ = api
    result = client.get(
        "/api/agent/runs/order_support-service-a/events", headers=headers()
    )
    assert result.status_code == 200
    assert result.json()["events"]
    for item in result.json()["events"]:
        assert set(item) == {"sequence", "kind", "created_at"}
    assert SENTINEL not in result.text
    for actor in ("service-a", "admin-a"):
        assert (
            client.get(
                "/api/agent/runs/order_support-service-a/checkpoints/read-order",
                headers=headers(actor),
            ).status_code
            == 404
        )


@pytest.mark.parametrize(
    "suffix",
    ["?after=-1", "?after=0&after=1", "?after=9223372036854775808", "?org_id=org-b"],
)
def test_event_cursor_and_scope_injection_are_rejected(
    api: tuple[TestClient, Engine], suffix: str
) -> None:
    client, _ = api
    result = client.get(
        "/api/agent/runs/order_support-service-a/events" + suffix, headers=headers()
    )
    assert result.status_code == 422 and SENTINEL not in result.text


def test_policy_parameters_only_narrow_current_scope(
    api: tuple[TestClient, Engine],
) -> None:
    client, _ = api
    for query in (
        "",
        "?region=SG&region=MY",
        "?region=SG&as_of=2000-01-01",
        "?region=ZZ",
        "?region=SG&role=admin",
    ):
        response = client.get("/api/policies" + query, headers=headers())
        assert response.status_code == 422
    response = client.get("/api/policies?region=SG", headers=headers())
    assert response.status_code == 200
    records = response.json()["policies"]
    assert {row["document_id"] for row in records} == {
        "service-current",
        "shared-current",
        "starts-now",
    }
    for row in records:
        detail = client.get(
            f"/api/policies/{row['document_id']}/1?region=SG", headers=headers()
        )
        assert detail.status_code == 200
        assert detail.json() == row
    denied = client.get("/api/policies/other-org/1?region=SG", headers=headers())
    assert denied.status_code == 404 and SENTINEL not in denied.text
    oversized = client.get("/api/policies?" + "x" * 8193, headers=headers())
    assert oversized.status_code == 422


def test_revocation_and_current_role_apply_without_ui(
    api: tuple[TestClient, Engine],
) -> None:
    client, engine = api
    assert (
        client.get("/api/orders/order-service-a", headers=headers()).status_code == 200
    )
    with engine.begin() as connection:
        connection.execute(
            m.memberships.update()
            .where(m.memberships.c.user_id == "service-a")
            .values(role="analyst")
        )
    assert (
        client.get("/api/orders/order-service-a", headers=headers()).status_code == 403
    )
    with engine.begin() as connection:
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.id == "session-service-a")
            .values(revoked_at=func.clock_timestamp())
        )
    result = client.get("/api/orders/order-service-a", headers=headers())
    assert result.status_code == 401 and "123.45" not in result.text


def test_expiry_denies_every_public_object_read(api: tuple[TestClient, Engine]) -> None:
    client, engine = api
    with engine.begin() as connection:
        connection.execute(
            m.sessions.update()
            .where(m.sessions.c.id == "session-service-a")
            .values(
                created_at=func.now() - timedelta(hours=2),
                expires_at=func.now() - timedelta(hours=1),
            )
        )
    for path in (
        "/api/orders/order-service-a",
        "/api/tickets/ticket-service-a",
        "/api/agent/runs/order_support-service-a",
        "/api/agent/runs/order_support-service-a/events",
        "/api/policies?region=SG",
    ):
        result = client.get(path, headers=headers())
        assert result.status_code == 401 and SENTINEL not in result.text


def test_no_write_surface_or_untrusted_transport(
    api: tuple[TestClient, Engine],
) -> None:
    client, engine = api
    with engine.connect() as connection:
        before = connection.scalar(select(func.count()).select_from(m.tickets))
    for actor in ("service-a", "analyst-a", "admin-a"):
        result = client.post("/api/tickets/ticket-service-a", headers=headers(actor))
        assert result.status_code == 405
    for extra in ({"Host": "evil.test"}, {"Origin": "https://evil.test"}):
        assert (
            client.get(
                "/api/orders/order-service-a", headers={**headers(), **extra}
            ).status_code
            == 400
        )
    assert (
        client.get(
            "http://app.test/api/orders/order-service-a", headers=headers()
        ).status_code
        == 400
    )
    assert client.get("/api/orders/order-service-a").status_code == 401
    body = client.request(
        "GET",
        "/api/orders/order-service-a",
        headers=headers(),
        content=b"private-input",
    )
    assert body.status_code == 400 and "private-input" not in body.text
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(m.tickets)) == before

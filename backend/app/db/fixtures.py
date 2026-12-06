"""Import validated frozen synthetic business facts in one caller transaction."""

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from data.validate import descendant, validate_directory
from sqlalchemy import Connection

from app.db import models as m


def import_fixtures(connection: Connection, directory: Path) -> dict[str, int]:
    manifest_bytes = (directory / "manifest.json").read_bytes()
    validate_directory(directory)
    manifest = json.loads(manifest_bytes)
    captured = {}
    for name, expected in manifest["hashes"].items():
        content = descendant(directory, name).read_bytes()
        if "sha256:" + hashlib.sha256(content).hexdigest() != expected:
            raise ValueError("Fixture changed after validation")
        captured[name] = content
    if (directory / "manifest.json").read_bytes() != manifest_bytes:
        raise ValueError("Manifest changed after validation")
    digest = hashlib.sha256(manifest_bytes).hexdigest()
    source_id = "n05-" + digest[:48]
    connection.execute(
        m.imports.insert(),
        {
            "id": source_id,
            "dataset_version": manifest["dataset_version"],
            "manifest_sha256": digest,
            "imported_at": datetime.now(UTC),
            "as_of": datetime.fromisoformat(manifest["as_of"]),
        },
    )

    def rows(name: str) -> list[dict[str, Any]]:
        return [json.loads(line) for line in captured[name + ".jsonl"].splitlines()]

    def mapped(row: dict[str, Any], mapping: dict[str, str]) -> dict[str, Any]:
        result = {target: row[source] for target, source in mapping.items()}
        for key, value in result.items():
            if key.endswith("_at") or key in {"valid_from", "valid_to"}:
                result[key] = datetime.fromisoformat(value) if value else None
        return result

    connection.execute(
        m.organizations.insert(), [{"id": r["org_id"]} for r in rows("organizations")]
    )
    actors = rows("actors")
    connection.execute(m.users.insert(), [{"id": r["actor_id"]} for r in actors])
    connection.execute(
        m.memberships.insert(),
        [
            {"org_id": r["org_id"], "user_id": r["actor_id"], "role": r["role"]}
            for r in actors
        ],
    )
    connection.execute(
        m.customers.insert(),
        [{"id": r["customer_id"], "org_id": r["org_id"]} for r in rows("customers")],
    )
    order_fields = {
        k: k
        for k in (
            "org_id",
            "customer_id",
            "status",
            "region",
            "currency",
            "created_at",
            "promised_at",
            "delivered_at",
            "cancelled_at",
        )
    }
    order_fields.update(id="order_id", owner_user_id="owner_actor_id")
    connection.execute(
        m.orders.insert(),
        [
            {
                **mapped(r, order_fields),
                "amount": Decimal(r["amount"]),
                "source_import_id": source_id,
            }
            for r in rows("orders")
        ],
    )
    policy_fields = {
        k: k
        for k in (
            "document_id",
            "version",
            "org_id",
            "region",
            "acl_roles",
            "title",
            "status",
            "source_path",
            "source_sha256",
            "valid_from",
            "valid_to",
        )
    }
    connection.execute(
        m.policies.insert(),
        [
            {**mapped(r, policy_fields), "source_import_id": source_id}
            for r in rows("policies")
        ],
    )
    ticket_fields = {
        k: k
        for k in (
            "org_id",
            "order_id",
            "source_kind",
            "category",
            "status",
            "created_at",
            "resolved_at",
        )
    }
    ticket_fields.update(id="ticket_id", user_id="actor_id")
    connection.execute(
        m.historical_tickets.insert(),
        [
            {**mapped(r, ticket_fields), "source_import_id": source_id}
            for r in rows("tickets")
        ],
    )
    return {
        "orders": len(rows("orders")),
        "policy_versions": len(rows("policies")),
        "historical_tickets": len(rows("tickets")),
    }

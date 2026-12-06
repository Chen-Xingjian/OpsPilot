"""Independently verify the N05 local fixture contract without generator imports."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path, PurePosixPath
from typing import Any

type Record = dict[str, Any]
type MetricKey = tuple[str, str, str, str]

ROOT = Path(__file__).resolve().parents[1]
START = datetime(2026, 9, 1, tzinfo=UTC)
END = datetime(2026, 10, 1, tzinfo=UTC)
ORG_IDS = {"syn-org-a", "syn-org-b"}
REGION_CURRENCY = {"SG": "SGD", "MY": "MYR"}
COUNTS = {
    "organizations.jsonl": 2,
    "actors.jsonl": 40,
    "customers.jsonl": 200,
    "orders.jsonl": 5000,
    "tickets.jsonl": 1000,
    "metrics.jsonl": 120,
    "policies.jsonl": 28,
}
FIELDS = {
    "organizations.jsonl": {"org_id", "synthetic"},
    "actors.jsonl": {"actor_id", "org_id", "role", "synthetic"},
    "customers.jsonl": {"customer_id", "org_id", "synthetic"},
    "orders.jsonl": {
        "order_id",
        "org_id",
        "owner_actor_id",
        "customer_id",
        "region",
        "currency",
        "amount",
        "status",
        "created_at",
        "promised_at",
        "delivered_at",
        "cancelled_at",
        "synthetic",
    },
    "tickets.jsonl": {
        "ticket_id",
        "org_id",
        "order_id",
        "actor_id",
        "category",
        "status",
        "created_at",
        "resolved_at",
        "source_kind",
        "synthetic",
    },
    "metrics.jsonl": {
        "date",
        "org_id",
        "region",
        "currency",
        "eligible_orders",
        "delayed_orders",
        "delay_rate",
        "synthetic",
    },
    "policies.jsonl": {
        "document_id",
        "version",
        "org_id",
        "region",
        "status",
        "valid_from",
        "valid_to",
        "acl_roles",
        "title",
        "source_kind",
        "source_path",
        "source_sha256",
        "synthetic",
    },
}
LIMITATIONS = [
    "Synthetic fixture data only; distributions are not representative of real "
    "businesses.",
    "Historical tickets do not prove confirmation or live-write authorization.",
    "Development fixtures are not sealed evaluation data; metrics are not service "
    "outcomes.",
    "Policy text is self-authored and synthetic, not legal or merchant policy.",
]
DISCLAIMER = (
    "Synthetic self-authored SOP for local fixtures only. "
    "No real organization, person, "
    "shipment, customer outcome, payment or message is represented. This document is "
    "not runtime evidence or authority to perform external actions."
)


def require(condition: bool, code: str, context: str) -> None:
    if not condition:
        raise ValueError(f"{code}: {context}")


def unique_object(pairs: list[tuple[str, Any]]) -> Record:
    value = dict(pairs)
    require(len(value) == len(pairs), "E_JSON", "duplicate object keys")
    return value


def reject_constant(_: str) -> None:
    raise ValueError("E_JSON: nonfinite JSON number")


def parse_json(text: str) -> Any:
    try:
        return json.loads(
            text, object_pairs_hook=unique_object, parse_constant=reject_constant
        )
    except json.JSONDecodeError as error:
        raise ValueError("E_JSON: malformed JSON") from error


def object_fields(value: Any, fields: set[str], context: str) -> Record:
    require(isinstance(value, dict), "E_SCHEMA", context)
    require(set(value) == fields, "E_SCHEMA", context)
    return dict(value)


def string(value: Any, context: str) -> str:
    require(type(value) is str and bool(value), "E_SCHEMA", context)
    return str(value)


def integer(value: Any, minimum: int, maximum: int, context: str) -> int:
    require(type(value) is int, "E_SCHEMA", context)
    require(minimum <= value <= maximum, "E_SCHEMA", context)
    return int(value)


def timestamp(value: Any, context: str) -> datetime:
    require(
        type(value) is str
        and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value) is not None,
        "E_TIME",
        context,
    )
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError as error:
        raise ValueError(f"E_TIME: {context}") from error


def digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def descendant(root: Path, value: Any) -> Path:
    name = string(value, "relative file path")
    path = PurePosixPath(name)
    require(
        not path.is_absolute()
        and path.as_posix() == name
        and name not in {"", "."}
        and ".." not in path.parts
        and not any(c in name for c in "\\\0\n\r"),
        "E_PATH",
        "file must be a canonical relative descendant",
    )
    current = root
    for part in path.parts:
        current = current / part
        require(not current.is_symlink(), "E_PATH", "symlink input is forbidden")
    require(current.is_file(), "E_PATH", "required regular file is missing")
    return current


def read_text(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeError) as error:
        raise ValueError("E_JSON: input is not readable UTF-8") from error


def read_rows(directory: Path, name: str) -> list[Record]:
    text = read_text(descendant(directory, name))
    require(text.endswith("\n"), "E_CANONICAL", name)
    rows = []
    for number, line in enumerate(text.splitlines(), 1):
        value = parse_json(line)
        row = object_fields(value, FIELDS[name], f"{name} line {number}")
        require(row["synthetic"] is True, "E_SYNTHETIC", name)
        rows.append(row)
    canonical = "".join(
        json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
        for row in rows
    )
    require(text == canonical, "E_CANONICAL", name)
    require(len(rows) == COUNTS[name], "E_COUNT", name)
    return rows


def keyed(rows: list[Record], field: str, context: str) -> dict[str, Record]:
    result = {}
    for row in rows:
        key = string(row[field], context)
        require(key not in result, "E_DUPLICATE", context)
        result[key] = row
    return result


def scoped_reference(
    row: Record, field: str, targets: dict[str, Record], context: str
) -> Record:
    key = string(row[field], context)
    require(key in targets, "E_REFERENCE", context)
    target = targets[key]
    require(row["org_id"] == target["org_id"], "E_SCOPE", context)
    return target


def dimensions(row: Record, context: str) -> None:
    require(type(row["org_id"]) is str and row["org_id"] in ORG_IDS, "E_SCOPE", context)
    require(
        type(row["region"]) is str and row["region"] in REGION_CURRENCY,
        "E_SCOPE",
        context,
    )
    require(row["currency"] == REGION_CURRENCY[row["region"]], "E_CURRENCY", context)


def validate_entities(tables: dict[str, list[Record]]) -> None:
    orgs = keyed(tables["organizations.jsonl"], "org_id", "organizations")
    require(set(orgs) == ORG_IDS, "E_SCOPE", "organizations")
    actors = keyed(tables["actors.jsonl"], "actor_id", "actors")
    customers = keyed(tables["customers.jsonl"], "customer_id", "customers")
    for suffix in ("a", "b"):
        for number in range(1, 21):
            actor_id = f"syn-actor-{suffix}-{number:02}"
            require(actor_id in actors, "E_REFERENCE", "actor identifier set")
            actor = actors[actor_id]
            require(
                actor["org_id"] == f"syn-org-{suffix}", "E_SCOPE", "actor membership"
            )
            require(actor["role"] in ("service", "analyst"), "E_SCHEMA", "actor role")
        for number in range(1, 101):
            customer_id = f"syn-customer-{suffix}-{number:03}"
            require(customer_id in customers, "E_REFERENCE", "customer identifier set")
            require(
                customers[customer_id]["org_id"] == f"syn-org-{suffix}",
                "E_SCOPE",
                "customer scope",
            )
    orders = keyed(tables["orders.jsonl"], "order_id", "orders")
    require(
        set(orders) == {f"syn-order-{n:06}" for n in range(1, 5001)},
        "E_REFERENCE",
        "order identifier set",
    )
    for row in orders.values():
        dimensions(row, "order dimensions")
        scoped_reference(row, "owner_actor_id", actors, "order owner")
        scoped_reference(row, "customer_id", customers, "order customer")
        require(
            type(row["amount"]) is str
            and re.fullmatch(r"(?:0|[1-9][0-9]{0,4})\.[0-9]{2}", row["amount"])
            is not None,
            "E_MONEY",
            "order amount",
        )
        status = row["status"]
        require(
            status in ("pending", "shipped", "delivered", "cancelled"),
            "E_STATUS",
            "order status",
        )
        created = timestamp(row["created_at"], "order creation")
        promised = timestamp(row["promised_at"], "order promise")
        require(
            START <= created < END
            and created < promised <= created + timedelta(days=7),
            "E_TIME",
            "order window/promise",
        )
        for field, terminal in (
            ("delivered_at", "delivered"),
            ("cancelled_at", "cancelled"),
        ):
            require(
                (row[field] is not None) == (status == terminal),
                "E_STATUS",
                "order terminal timestamp",
            )
            if row[field] is not None:
                require(created <= timestamp(row[field], field) < END, "E_TIME", field)
    for field, expected in (
        ("status", {"pending", "shipped", "delivered", "cancelled"}),
        ("region", set(REGION_CURRENCY)),
        ("org_id", ORG_IDS),
    ):
        require(
            {row[field] for row in orders.values()} == expected,
            "E_COUNT",
            f"order {field} coverage",
        )
    tickets = keyed(tables["tickets.jsonl"], "ticket_id", "tickets")
    require(
        set(tickets) == {f"syn-ticket-{n:06}" for n in range(1, 1001)},
        "E_REFERENCE",
        "ticket identifier set",
    )
    for row in tickets.values():
        order = scoped_reference(row, "order_id", orders, "ticket order")
        require(row["actor_id"] == order["owner_actor_id"], "E_SCOPE", "ticket actor")
        require(
            row["source_kind"] == "synthetic_history", "E_PROVENANCE", "ticket origin"
        )
        require(
            row["category"]
            in ("delivery_delay", "cancellation_question", "order_question"),
            "E_SCHEMA",
            "ticket category",
        )
        require(row["status"] in ("open", "resolved"), "E_STATUS", "ticket status")
        created = timestamp(row["created_at"], "ticket creation")
        require(
            timestamp(order["created_at"], "order creation") <= created < END,
            "E_TIME",
            "ticket creation range",
        )
        require(
            (row["resolved_at"] is not None) == (row["status"] == "resolved"),
            "E_STATUS",
            "ticket resolution timestamp",
        )
        if row["resolved_at"] is not None:
            require(
                created <= timestamp(row["resolved_at"], "ticket resolution") < END,
                "E_TIME",
                "ticket resolution range",
            )


def metric_oracle(orders: list[Record]) -> dict[MetricKey, tuple[int, int, str | None]]:
    """Recount the declared due-date cohorts directly from validated order rows."""
    facts = [
        (
            (row["org_id"], row["region"], row["currency"]),
            timestamp(row["promised_at"], "metric promise"),
            row["status"] == "cancelled",
            None
            if row["delivered_at"] is None
            else timestamp(row["delivered_at"], "metric delivery"),
        )
        for row in orders
    ]
    result = {}
    for offset in range(30):
        day_start = START + timedelta(days=offset)
        day_end = day_start + timedelta(days=1)
        for org_id in sorted(ORG_IDS):
            for region, currency in REGION_CURRENCY.items():
                eligible = delayed = 0
                for scope, promised, cancelled, delivered in facts:
                    if scope != (org_id, region, currency):
                        continue
                    if cancelled or not day_start <= promised < min(day_end, END):
                        continue
                    eligible += 1
                    if delivered is None or delivered > promised:
                        delayed += 1
                rate = (
                    None
                    if eligible == 0
                    else str(
                        (Decimal(delayed) / Decimal(eligible)).quantize(
                            Decimal("0.000001"), rounding=ROUND_HALF_UP
                        )
                    )
                )
                result[(day_start.date().isoformat(), org_id, region, currency)] = (
                    eligible,
                    delayed,
                    rate,
                )
    return result


def validate_metrics(rows: list[Record], orders: list[Record]) -> None:
    expected = metric_oracle(orders)
    seen = set()
    for row in rows:
        dimensions(row, "metric dimensions")
        day = string(row["date"], "metric date")
        try:
            require(date.fromisoformat(day).isoformat() == day, "E_TIME", "metric date")
        except ValueError as error:
            raise ValueError("E_TIME: metric date") from error
        key = (day, row["org_id"], row["region"], row["currency"])
        require(key not in seen, "E_DUPLICATE", "metric key")
        seen.add(key)
        eligible = integer(row["eligible_orders"], 0, 5000, "metric denominator")
        delayed = integer(row["delayed_orders"], 0, eligible, "metric numerator")
        rate = row["delay_rate"]
        require(
            rate is None
            or (
                type(rate) is str
                and re.fullmatch(r"(?:0\.[0-9]{6}|1\.000000)", rate) is not None
            ),
            "E_METRIC",
            "metric rate format",
        )
        require(
            key in expected and (eligible, delayed, rate) == expected[key],
            "E_METRIC",
            "independent metric reconciliation",
        )
    require(seen == set(expected), "E_METRIC", "complete 30-day metric grid")


def validate_policies(rows: list[Record], directory: Path) -> set[str]:
    catalog_value = parse_json(
        read_text(descendant(ROOT, "data/policies/catalog.json"))
    )
    require(
        isinstance(catalog_value, list) and len(catalog_value) == 28,
        "E_PROVENANCE",
        "source catalog",
    )
    catalog: dict[tuple[str, int], Record] = {}
    for value in catalog_value:
        item = object_fields(
            value, FIELDS["policies.jsonl"] - {"source_sha256"}, "source catalog row"
        )
        key = (
            string(item["document_id"], "catalog document"),
            integer(item["version"], 1, 28, "catalog version"),
        )
        require(key not in catalog, "E_DUPLICATE", "catalog document/version")
        catalog[key] = item
    seen: set[tuple[str, int]] = set()
    grouped: dict[str, list[Record]] = defaultdict(list)
    paths: set[str] = set()
    for row in rows:
        document_id = string(row["document_id"], "policy document")
        version = integer(row["version"], 1, 28, "policy version")
        key = (document_id, version)
        require(key not in seen, "E_DUPLICATE", "policy document/version")
        seen.add(key)
        match = re.fullmatch(r"syn-policy-([ab])-(0[1-9]|1[0-2])", document_id)
        require(match is not None, "E_SCHEMA", "policy document identifier")
        assert match is not None
        require(
            row["org_id"] == f"syn-org-{match[1]}" and row["region"] in ("SG", "MY"),
            "E_SCOPE",
            "policy scope",
        )
        require(
            row["status"] == "published"
            and row["source_kind"] == "self_authored_synthetic",
            "E_PROVENANCE",
            "policy origin/state",
        )
        string(row["title"], "policy title")
        roles = row["acl_roles"]
        require(
            isinstance(roles, list)
            and bool(roles)
            and all(
                type(role) is str and role in {"service", "analyst"} for role in roles
            ),
            "E_SCHEMA",
            "policy ACL",
        )
        require(len(set(roles)) == len(roles), "E_DUPLICATE", "policy ACL")
        start = timestamp(row["valid_from"], "policy valid_from")
        if row["valid_to"] is not None:
            require(
                start < timestamp(row["valid_to"], "policy valid_to"),
                "E_VERSION",
                "policy interval",
            )
        source_path = string(row["source_path"], "policy source path")
        require(
            source_path == f"policies/{document_id}-v{version}.md",
            "E_PATH",
            "policy source naming",
        )
        require(source_path not in paths, "E_DUPLICATE", "policy physical source")
        paths.add(source_path)
        content = descendant(directory, source_path).read_bytes()
        require(
            row["source_sha256"] == digest(content), "E_HASH", "policy source digest"
        )
        source = descendant(ROOT, "data/" + source_path).read_bytes()
        require(
            content == source,
            "E_PROVENANCE",
            "policy copy differs from authored source",
        )
        text = read_text(descendant(directory, source_path))
        require(
            DISCLAIMER in text
            and all(
                f"## {marker}" in text.splitlines() for marker in ("P01", "P02", "P03")
            ),
            "E_POLICY",
            "policy disclaimer/paragraph markers",
        )
        require(
            key in catalog
            and {k: v for k, v in row.items() if k != "source_sha256"} == catalog[key],
            "E_PROVENANCE",
            "policy metadata differs from source catalog",
        )
        grouped[document_id].append(row)
    require(seen == set(catalog), "E_PROVENANCE", "catalog/output policy coverage")
    require(
        len(grouped) == 24
        and Counter(len(items) for items in grouped.values()) == {1: 20, 2: 4},
        "E_COUNT",
        "policy logical/version counts",
    )
    for items in grouped.values():
        items.sort(key=lambda item: item["version"])
        require(
            [item["version"] for item in items] == list(range(1, len(items) + 1)),
            "E_VERSION",
            "consecutive policy versions",
        )
        require(
            len({(item["org_id"], item["region"]) for item in items}) == 1,
            "E_SCOPE",
            "stable policy scope",
        )
        for previous, current in zip(items, items[1:], strict=False):
            require(
                previous["valid_to"] is not None
                and timestamp(previous["valid_to"], "policy end")
                <= timestamp(current["valid_from"], "policy start"),
                "E_VERSION",
                "overlapping policy versions",
            )
    return paths


def _validate_directory(directory: Path) -> Record:
    require(
        ".." not in directory.parts, "E_PATH", "parent traversal in input directory"
    )
    absolute = directory.absolute()
    require(
        not any(path.is_symlink() for path in (absolute, *absolute.parents)),
        "E_PATH",
        "symlink input directory or ancestor is forbidden",
    )
    require(
        directory.is_dir() and not directory.is_symlink(), "E_PATH", "input directory"
    )
    manifest = object_fields(
        parse_json(read_text(descendant(directory, "manifest.json"))),
        {
            "schema_version",
            "seed",
            "generator_version",
            "dataset_version",
            "synthetic",
            "window_start",
            "window_end",
            "as_of",
            "provenance",
            "counts",
            "hashes",
            "source_hashes",
        },
        "manifest",
    )
    require(
        manifest["schema_version"] == "1.0"
        and manifest["generator_version"] == "n05-v1"
        and manifest["dataset_version"] == "synthetic-commerce-v1",
        "E_VERSION",
        "manifest versions",
    )
    integer(manifest["seed"], 0, 2**32 - 1, "manifest seed")
    require(manifest["synthetic"] is True, "E_SYNTHETIC", "manifest")
    require(
        timestamp(manifest["window_start"], "manifest start") == START
        and timestamp(manifest["window_end"], "manifest end") == END
        and timestamp(manifest["as_of"], "manifest as_of") == END,
        "E_TIME",
        "manifest window",
    )
    provenance = object_fields(
        manifest["provenance"],
        {"source_kind", "external_sources", "limitations"},
        "manifest provenance",
    )
    require(
        provenance["source_kind"] == "self_authored_synthetic"
        and provenance["external_sources"] is False
        and provenance["limitations"] == LIMITATIONS,
        "E_PROVENANCE",
        "manifest provenance/limitations",
    )
    counts = object_fields(manifest["counts"], set(COUNTS), "manifest counts")
    require(
        all(
            type(counts[name]) is int and counts[name] == value
            for name, value in COUNTS.items()
        ),
        "E_COUNT",
        "manifest counts",
    )
    hashes = manifest["hashes"]
    require(isinstance(hashes, dict), "E_SCHEMA", "output hashes")
    for name, expected in hashes.items():
        require(
            type(expected) is str
            and re.fullmatch(r"sha256:[0-9a-f]{64}", expected) is not None,
            "E_HASH",
            "output hash format",
        )
        require(
            digest(descendant(directory, name).read_bytes()) == expected,
            "E_HASH",
            "output hash mismatch",
        )
    actual = set()
    for path in directory.rglob("*"):
        require(not path.is_symlink(), "E_PATH", "symlink input is forbidden")
        if path.is_file():
            actual.add(path.relative_to(directory).as_posix())
        else:
            require(path.is_dir(), "E_PATH", "nonregular input")
    require(
        actual == set(hashes) | {"manifest.json"},
        "E_PATH",
        "unexpected or missing output files",
    )
    tables = {name: read_rows(directory, name) for name in COUNTS}
    validate_entities(tables)
    validate_metrics(tables["metrics.jsonl"], tables["orders.jsonl"])
    policies = validate_policies(tables["policies.jsonl"], directory)
    require(set(hashes) == set(COUNTS) | policies, "E_PATH", "output hash inventory")
    source_hashes = object_fields(
        manifest["source_hashes"],
        {
            "data/generate.py",
            "data/CONTRACT.md",
            "data/policies/catalog.json",
            *("data/" + path for path in policies),
        },
        "source hash inventory",
    )
    for name, expected in source_hashes.items():
        require(
            expected == digest(descendant(ROOT, name).read_bytes()),
            "E_HASH",
            "current source hash mismatch",
        )
    return {
        "status": "passed",
        "synthetic": True,
        "seed": manifest["seed"],
        "accepted": {name: len(rows) for name, rows in tables.items()},
        "rejected": 0,
        "logical_sops": 24,
        "policy_versions": 28,
        "metric_grid_rows": 120,
        "checks": [
            "strict_schema",
            "scoped_references",
            "time_money_state",
            "independent_metrics",
            "policy_versions_sources",
            "source_output_hashes",
        ],
        "limitations": LIMITATIONS,
    }


def validate_directory(directory: Path) -> Record:
    """Return a JSON-serializable report, or reject the entire directory."""
    try:
        return _validate_directory(directory)
    except (OSError, UnicodeError, TypeError, KeyError, OverflowError) as error:
        raise ValueError("E_SCHEMA: validation could not complete safely") from error


def main() -> int:
    if len(sys.argv) != 2:
        print(
            json.dumps(
                {"status": "failed", "error": "Usage: python -m data.validate DIR"}
            )
        )
        return 2
    try:
        report = validate_directory(Path(sys.argv[1]))
    except ValueError as error:
        print(json.dumps({"status": "failed", "error": str(error)}))
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

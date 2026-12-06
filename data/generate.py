"""Build reproducible synthetic commerce fixtures without external effects."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import sys
import tempfile
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path, PurePosixPath
from typing import TypedDict, cast

DEFAULT_SEED = 20261005
GENERATOR_VERSION = "n05-v1"
DATASET_VERSION = "synthetic-commerce-v1"
WINDOW_START = datetime(2026, 9, 1, tzinfo=UTC)
AS_OF = datetime(2026, 10, 1, tzinfo=UTC)
WINDOW_SECONDS = 30 * 24 * 60 * 60
DATA_DIRECTORY = Path(__file__).absolute().parent
REGIONS = (("SG", "SGD"), ("MY", "MYR"))
STATUSES = ("pending", "shipped", "delivered", "cancelled")
PROVENANCE_LIMITATIONS = [
    (
        "Synthetic fixture data only; distributions are not representative "
        "of real businesses."
    ),
    "Historical tickets do not prove confirmation or live-write authorization.",
    (
        "Development fixtures are not sealed evaluation data; "
        "metrics are not service outcomes."
    ),
    "Policy text is self-authored and synthetic, not legal or merchant policy.",
]
POLICY_DISCLAIMER = (
    "Synthetic self-authored SOP for local fixtures only. "
    "No real organization, person, "
    "shipment, customer outcome, payment or message is represented. This document is "
    "not runtime evidence or authority to perform external actions."
)
POLICY_FIELDS = {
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
    "synthetic",
}


class Order(TypedDict):
    """The public order fixture record; it supplies no runtime authority."""

    order_id: str
    org_id: str
    owner_actor_id: str
    customer_id: str
    region: str
    currency: str
    amount: str
    status: str
    created_at: str
    promised_at: str
    delivered_at: str | None
    cancelled_at: str | None
    synthetic: bool


def _json_bytes(value: object, *, pretty: bool = False) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
            indent=2 if pretty else None,
            separators=None if pretty else (",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def _json_lines(records: Iterable[object]) -> bytes:
    return b"".join(_json_bytes(record) for record in records)


def _sha256(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _timestamp(offset: int) -> str:
    return (WINDOW_START + timedelta(seconds=offset)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_timestamp(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _strict_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate catalog key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> object:
    raise ValueError(f"Non-finite JSON constant is not permitted: {value}")


def _safe_path(path: Path) -> Path:
    if ".." in path.parts:
        raise ValueError("Paths containing parent traversal are not permitted.")
    absolute = path.absolute()
    for item in (absolute, *absolute.parents):
        if item.is_symlink():
            raise ValueError("Symbolic links are not permitted in fixture paths.")
    return absolute


def _read_source(path: Path) -> bytes:
    path = _safe_path(path)
    if not path.is_file():
        raise ValueError(f"Required fixture source is not a regular file: {path.name}")
    with path.open("rb") as source:
        return source.read()


def _policy_path(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("A policy source_path must be a relative string.")
    path = PurePosixPath(value)
    if (
        len(path.parts) != 2
        or path.parts[0] != "policies"
        or value != path.as_posix()
        or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*\.md", path.name)
    ):
        raise ValueError(
            "A policy source must be a direct Markdown child of policies/."
        )
    return value


def _validate_policy_metadata(row: dict[str, object]) -> None:
    for name in ("document_id", "title"):
        value = row[name]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Policy {name} must be a nonempty string.")
    version = row["version"]
    if type(version) is not int or version < 1:
        raise ValueError("Policy versions must be positive integers.")
    if row["org_id"] not in ("syn-org-a", "syn-org-b"):
        raise ValueError("Policies must belong to a fixture organization.")
    match = re.fullmatch(
        r"syn-policy-([ab])-(0[1-9]|1[0-2])", cast(str, row["document_id"])
    )
    if match is None or row["org_id"] != f"syn-org-{match[1]}":
        raise ValueError("Policy identifiers must match their organization scope.")
    if row["region"] not in ("SG", "MY") or row["status"] != "published":
        raise ValueError("Policies must have a supported region and published status.")
    roles = row["acl_roles"]
    if (
        not isinstance(roles, list)
        or not roles
        or any(role not in ("service", "analyst") for role in roles)
        or len(set(roles)) != len(roles)
    ):
        raise ValueError("Policy roles must be a nonempty unique supported role list.")
    start = row["valid_from"]
    end = row["valid_to"]
    if not isinstance(start, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", start
    ):
        raise ValueError("Policy validity requires canonical UTC timestamps.")
    start_time = _parse_timestamp(start)
    if end is not None and (
        not isinstance(end, str)
        or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", end)
        or _parse_timestamp(end) <= start_time
    ):
        raise ValueError("Policy valid_to must be null or strictly after valid_from.")


def _load_policies() -> tuple[
    list[dict[str, object]], dict[str, bytes], dict[str, str]
]:
    catalog = _read_source(DATA_DIRECTORY / "policies" / "catalog.json")
    value: object = json.loads(
        catalog, object_pairs_hook=_strict_object, parse_constant=_reject_constant
    )
    if not isinstance(value, list) or len(value) != 28:
        raise ValueError("The policy catalog must contain exactly 28 records.")

    rows: list[dict[str, object]] = []
    copies: dict[str, bytes] = {}
    sources = {"data/policies/catalog.json": _sha256(catalog)}
    for raw in value:
        if not isinstance(raw, dict) or set(raw) != POLICY_FIELDS:
            raise ValueError("A policy catalog record has missing or unknown fields.")
        row = cast(dict[str, object], raw).copy()
        if row["synthetic"] is not True:
            raise ValueError(
                "Every policy must explicitly declare synthetic provenance."
            )
        if row["source_kind"] != "self_authored_synthetic":
            raise ValueError(
                "Only self-authored synthetic policy sources are permitted."
            )
        _validate_policy_metadata(row)
        relative = _policy_path(row["source_path"])
        if relative != f"policies/{row['document_id']}-v{row['version']}.md":
            raise ValueError("Policy source names must bind the document and version.")
        if relative in copies:
            raise ValueError("Each policy version must have a distinct source file.")
        content = _read_source(DATA_DIRECTORY / relative)
        text = content.decode("utf-8")
        if POLICY_DISCLAIMER not in text or any(
            f"## {marker}" not in text.splitlines() for marker in ("P01", "P02", "P03")
        ):
            raise ValueError("Policy sources require synthetic provenance and markers.")
        digest = _sha256(content)
        row["source_sha256"] = digest
        copies[relative] = content
        sources["data/" + relative] = digest
        rows.append(row)
    _validate_policy_versions(rows)
    rows.sort(key=lambda row: str(row["source_path"]))
    return rows, copies, sources


def _validate_policy_versions(rows: list[dict[str, object]]) -> None:
    documents: dict[str, list[dict[str, object]]] = {}
    for row in rows:
        documents.setdefault(cast(str, row["document_id"]), []).append(row)
    if len(documents) != 24:
        raise ValueError("The policy catalog requires exactly 24 logical documents.")
    if sorted(map(len, documents.values())) != [1] * 20 + [2] * 4:
        raise ValueError("Exactly four logical policies require two versions.")

    org_counts = {"syn-org-a": 0, "syn-org-b": 0}
    for versions in documents.values():
        versions.sort(key=lambda row: cast(int, row["version"]))
        first = versions[0]
        org_counts[cast(str, first["org_id"])] += 1
        if [row["version"] for row in versions] != list(range(1, len(versions) + 1)):
            raise ValueError("Policy versions must be unique and consecutive from 1.")
        for index, row in enumerate(versions):
            if row["org_id"] != first["org_id"] or row["region"] != first["region"]:
                raise ValueError(
                    "Logical policy versions must retain org/region scope."
                )
            if index:
                previous_end = versions[index - 1]["valid_to"]
                if previous_end is None or cast(str, previous_end) > cast(
                    str, row["valid_from"]
                ):
                    raise ValueError("Policy effective intervals must not overlap.")
    if set(org_counts.values()) != {12}:
        raise ValueError("Each fixture organization requires 12 logical policies.")


def _build_orders(rng: random.Random) -> list[Order]:
    orders: list[Order] = []
    for index in range(5000):
        suffix = "a" if index % 2 == 0 else "b"
        region, currency = REGIONS[(index // 2) % len(REGIONS)]
        status = STATUSES[(index // 4) % len(STATUSES)]
        created = rng.randrange(WINDOW_SECONDS)
        promised = created + rng.randint(1, 7 * 24 * 60 * 60)
        terminal = rng.randrange(created, WINDOW_SECONDS)
        amount = Decimal(rng.randrange(250001)) / Decimal(100)
        orders.append(
            {
                "order_id": f"syn-order-{index + 1:06d}",
                "org_id": f"syn-org-{suffix}",
                "owner_actor_id": f"syn-actor-{suffix}-{rng.randint(1, 20):02d}",
                "customer_id": f"syn-customer-{suffix}-{rng.randint(1, 100):03d}",
                "region": region,
                "currency": currency,
                "amount": format(amount, ".2f"),
                "status": status,
                "created_at": _timestamp(created),
                "promised_at": _timestamp(promised),
                "delivered_at": _timestamp(terminal) if status == "delivered" else None,
                "cancelled_at": _timestamp(terminal) if status == "cancelled" else None,
                "synthetic": True,
            }
        )
    return orders


def _is_delayed(order: Order) -> bool:
    delivered = order["delivered_at"]
    return delivered is None or delivered > order["promised_at"]


def _build_tickets(orders: list[Order], rng: random.Random) -> list[dict[str, object]]:
    tickets: list[dict[str, object]] = []
    for index, order in enumerate(rng.sample(orders, 1000), start=1):
        created = int(
            (_parse_timestamp(order["created_at"]) - WINDOW_START).total_seconds()
        )
        created = rng.randrange(created, WINDOW_SECONDS)
        resolved = rng.randrange(created, WINDOW_SECONDS)
        status = "open" if index % 2 else "resolved"
        category = "order_question"
        if order["status"] == "cancelled":
            category = "cancellation_question"
        elif _parse_timestamp(order["promised_at"]) < AS_OF and _is_delayed(order):
            category = "delivery_delay"
        tickets.append(
            {
                "ticket_id": f"syn-ticket-{index:06d}",
                "org_id": order["org_id"],
                "order_id": order["order_id"],
                "actor_id": order["owner_actor_id"],
                "category": category,
                "status": status,
                "created_at": _timestamp(created),
                "resolved_at": _timestamp(resolved) if status == "resolved" else None,
                "source_kind": "synthetic_history",
                "synthetic": True,
            }
        )
    return tickets


def _build_metrics(orders: list[Order]) -> list[dict[str, object]]:
    buckets: dict[tuple[str, str, str, str], list[int]] = {}
    for order in orders:
        promised = _parse_timestamp(order["promised_at"])
        if order["status"] == "cancelled" or not WINDOW_START <= promised < AS_OF:
            continue
        key = (
            promised.strftime("%Y-%m-%d"),
            order["org_id"],
            order["region"],
            order["currency"],
        )
        counts = buckets.setdefault(key, [0, 0])
        counts[0] += 1
        if _is_delayed(order):
            counts[1] += 1

    result: list[dict[str, object]] = []
    for day in range(30):
        date = (WINDOW_START + timedelta(days=day)).strftime("%Y-%m-%d")
        for suffix in ("a", "b"):
            org_id = f"syn-org-{suffix}"
            for region, currency in REGIONS:
                eligible, delayed = buckets.get(
                    (date, org_id, region, currency), [0, 0]
                )
                rate = None
                if eligible:
                    rate = format(
                        (Decimal(delayed) / Decimal(eligible)).quantize(
                            Decimal("0.000001"), rounding=ROUND_HALF_UP
                        ),
                        ".6f",
                    )
                result.append(
                    {
                        "date": date,
                        "org_id": org_id,
                        "region": region,
                        "currency": currency,
                        "eligible_orders": eligible,
                        "delayed_orders": delayed,
                        "delay_rate": rate,
                        "synthetic": True,
                    }
                )
    return result


def build_dataset(seed: int = DEFAULT_SEED) -> dict[str, bytes]:
    """Return the complete deterministic output without writing any file."""
    if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise ValueError("The seed must be an unsigned 32-bit integer.")
    rng = random.Random(seed)
    organizations: list[dict[str, object]] = []
    actors: list[dict[str, object]] = []
    customers: list[dict[str, object]] = []
    for suffix in ("a", "b"):
        org_id = f"syn-org-{suffix}"
        organizations.append({"org_id": org_id, "synthetic": True})
        for actor in range(1, 21):
            actors.append(
                {
                    "actor_id": f"syn-actor-{suffix}-{actor:02d}",
                    "org_id": org_id,
                    "role": "analyst" if actor % 4 == 0 else "service",
                    "synthetic": True,
                }
            )
        for customer in range(1, 101):
            customers.append(
                {
                    "customer_id": f"syn-customer-{suffix}-{customer:03d}",
                    "org_id": org_id,
                    "synthetic": True,
                }
            )

    orders = _build_orders(rng)
    policies, copies, sources = _load_policies()
    records: dict[str, Sequence[object]] = {
        "organizations.jsonl": organizations,
        "actors.jsonl": actors,
        "customers.jsonl": customers,
        "orders.jsonl": orders,
        "tickets.jsonl": _build_tickets(orders, rng),
        "metrics.jsonl": _build_metrics(orders),
        "policies.jsonl": policies,
    }
    output = {name: _json_lines(rows) for name, rows in records.items()}
    output.update(copies)
    for name in ("generate.py", "CONTRACT.md"):
        sources["data/" + name] = _sha256(_read_source(DATA_DIRECTORY / name))
    manifest = {
        "schema_version": "1.0",
        "seed": seed,
        "generator_version": GENERATOR_VERSION,
        "dataset_version": DATASET_VERSION,
        "synthetic": True,
        "window_start": _timestamp(0),
        "window_end": _timestamp(WINDOW_SECONDS),
        "as_of": _timestamp(WINDOW_SECONDS),
        "provenance": {
            "source_kind": "self_authored_synthetic",
            "external_sources": False,
            "limitations": PROVENANCE_LIMITATIONS,
        },
        "counts": {name: len(rows) for name, rows in records.items()},
        "hashes": {name: _sha256(content) for name, content in output.items()},
        "source_hashes": sources,
    }
    output["manifest.json"] = _json_bytes(manifest, pretty=True)
    return output


def _existing_matches(output: Path, expected: dict[str, bytes]) -> bool:
    if not output.exists():
        return False
    if not output.is_dir():
        raise ValueError("The output path must be a directory.")
    entries = list(output.rglob("*"))
    if not entries:
        return False
    files: dict[str, Path] = {}
    for entry in entries:
        if entry.is_symlink():
            raise ValueError("Existing output contains a symbolic link.")
        relative = entry.relative_to(output).as_posix()
        if entry.is_dir():
            if relative != "policies":
                raise ValueError("Existing output contains an unrelated directory.")
        elif entry.is_file():
            files[relative] = entry
        else:
            raise ValueError(
                "Existing output contains an unsupported filesystem entry."
            )
    if set(files) != set(expected):
        raise ValueError("Existing output has changed or contains unrelated files.")
    if any(path.read_bytes() != expected[name] for name, path in files.items()):
        raise ValueError("Existing output bytes differ; no files were replaced.")
    return True


def _publish(output: Path, expected: dict[str, bytes], *, check: bool) -> str:
    output = _safe_path(output)
    if _existing_matches(output, expected):
        return "Dataset matches" if check else "Dataset already matches"
    if check:
        raise ValueError("No complete dataset exists at the output path.")

    output.parent.mkdir(parents=True, exist_ok=True)
    _safe_path(output)
    staging = Path(tempfile.mkdtemp(prefix=f".{output.name}-n05-", dir=output.parent))
    try:
        for name, content in expected.items():
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as destination:
                destination.write(content)
        _safe_path(output)
        if output.exists() and any(output.iterdir()):
            raise ValueError(
                "Output changed during generation; no files were replaced."
            )
        os.rename(staging, output)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return "Dataset generated"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    try:
        dataset = build_dataset(args.seed)
        message = _publish(args.output, dataset, check=args.check)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{message}: {len(dataset)} files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

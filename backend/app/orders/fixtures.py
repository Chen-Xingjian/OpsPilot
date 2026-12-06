"""Read one verified, immutable local snapshot; expose only actor-owned orders."""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from data.validate import descendant, parse_json, validate_directory
from pydantic import BaseModel, ConfigDict

from app.orders.contracts import OrderFacts

DEFAULT_DIRECTORY = Path(__file__).resolve().parents[3] / "data/processed/n05"
DEMO_ACTOR_ID = "syn-actor-a-01"


class Actor(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    actor_id: str
    org_id: str
    role: Literal["service", "analyst"]
    synthetic: Literal[True]


@dataclass(frozen=True)
class ScopedOrder:
    org_id: str
    owner_actor_id: str
    facts: OrderFacts


@dataclass(frozen=True)
class FixtureSnapshot:
    actor: Actor
    orders_sha256: str
    orders: MappingProxyType[str, ScopedOrder]

    def owned_order(self, order_id: str) -> OrderFacts | None:
        order = self.orders.get(order_id)
        if order is None or (
            order.org_id != self.actor.org_id
            or order.owner_actor_id != self.actor.actor_id
        ):
            return None
        return order.facts


def load_snapshot(directory: Path = DEFAULT_DIRECTORY) -> FixtureSnapshot:
    """Validate the N05 source contract, then bind typed facts to captured bytes."""
    absolute = directory.absolute()
    if ".." in directory.parts or any(
        path.is_symlink() for path in (absolute, *absolute.parents)
    ):
        raise ValueError("Unsafe fixture directory")
    manifest_bytes = descendant(directory, "manifest.json").read_bytes()
    validate_directory(directory)
    if descendant(directory, "manifest.json").read_bytes() != manifest_bytes:
        raise ValueError("Fixture manifest changed during validation")
    manifest = parse_json(manifest_bytes.decode("utf-8"))
    captured = {
        name: descendant(directory, name).read_bytes()
        for name in ("actors.jsonl", "orders.jsonl")
    }
    for name, content in captured.items():
        actual = "sha256:" + hashlib.sha256(content).hexdigest()
        if manifest["hashes"][name] != actual:
            raise ValueError("Fixture bytes changed after validation")
    if descendant(directory, "manifest.json").read_bytes() != manifest_bytes:
        raise ValueError("Fixture manifest changed during snapshot loading")
    actors = [
        Actor.model_validate(parse_json(line))
        for line in captured["actors.jsonl"].decode("utf-8").splitlines()
    ]
    selected = [actor for actor in actors if actor.actor_id == DEMO_ACTOR_ID]
    if len(selected) != 1:
        raise ValueError("Required local fixture actor is unavailable")
    orders = {}
    for line in captured["orders.jsonl"].decode("utf-8").splitlines():
        row = parse_json(line)
        facts = OrderFacts.model_validate(
            {field: row[field] for field in OrderFacts.model_fields}
        )
        orders[facts.order_id] = ScopedOrder(
            org_id=row["org_id"], owner_actor_id=row["owner_actor_id"], facts=facts
        )
    return FixtureSnapshot(
        actor=selected[0],
        orders_sha256=manifest["hashes"]["orders.jsonl"],
        orders=MappingProxyType(orders),
    )

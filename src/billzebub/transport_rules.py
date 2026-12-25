"""Deterministic Singapore transport rules, checked after merchant memory and before Jev.

Each rule matches whole tokens of ``normalize_counterparty(counterparty)``.
Merchants that also run non-ride businesses use allowlists: Grab matches only
explicit ride forms (a bare "GRAB" does not), ComfortDelGro only taxi/cab forms,
Zig only the exact merchant "zig", and SMRT only when it is not SMRT Retail.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from billzebub.jev import JevCategory, normalize_category_label
from billzebub.recurrings import normalize_counterparty

RULE_MODEL = "sg_transport_rule"
RULE_REASON = "sg_transport_rule"
TRANSPORT = "transport"
RIDESHARE = "rideshare"
PUBLIC_TRANSPORT = "public_transport"

_RIDESHARE_CHILDREN = frozenset(
    {"taxi rideshare", "taxi and rideshare", "rideshare", "taxi", "taxis", "ride hailing"}
)
_PUBLIC_CHILDREN = frozenset(
    {"public transport", "public transit", "transit", "mrt bus", "mrt and bus"}
)

# Grab ride forms. Anything else that mentions Grab (Pay, Food, Mart, Rentals,
# Insure, for Business, a bare "GRAB") is not treated as a ride.
_GRAB_RIDE_TOKENS = frozenset({"grabcar", "grabtaxi", "grabhitch", "grabrentals"}) - {"grabrentals"}
_GRAB_RIDE_WORDS = frozenset({"ride", "rides", "transport", "car", "taxi", "taxis", "hitch"})
_GRAB_NON_RIDE_WORDS = frozenset(
    {
        "pay",
        "food",
        "mart",
        "express",
        "rentals",
        "rental",
        "insure",
        "insurance",
        "business",
        "gifts",
        "kitchen",
        "delivery",
    }
)
_TAXI_WORDS = frozenset({"taxi", "taxis", "cab", "cabs"})
_CDG_NON_TAXI_WORDS = frozenset(
    {"driving", "engineering", "rent", "rental", "rentacar", "inspection", "automotive"}
)


@dataclass(frozen=True, slots=True)
class TransportRule:
    rule_id: str
    group: str


def _contains_phrase(tokens: Sequence[str], phrase: tuple[str, ...]) -> bool:
    size = len(phrase)
    return any(tuple(tokens[i : i + size]) == phrase for i in range(len(tokens) - size + 1))


def _grab_ride(tokens: Sequence[str]) -> bool:
    words = set(tokens)
    if not ({"grab"} & words or _GRAB_RIDE_TOKENS & words):
        return False
    if words & _GRAB_NON_RIDE_WORDS:
        return False
    if _GRAB_RIDE_TOKENS & words:
        return True
    return bool(words & _GRAB_RIDE_WORDS)


def _cdg_taxi(tokens: Sequence[str]) -> bool:
    words = set(tokens)
    is_cdg = bool(words & {"comfortdelgro", "cdg"}) or _contains_phrase(
        tokens, ("comfort", "delgro")
    )
    if not is_cdg or words & _CDG_NON_TAXI_WORDS:
        return False
    return bool(words & _TAXI_WORDS)


def match_transport_rule(counterparty: str) -> TransportRule | None:
    """The transport rule for this Counterparty, or None."""
    key = normalize_counterparty(counterparty)
    if not key:
        return None
    tokens = key.split()
    words = set(tokens)
    if "tada" in words:
        return TransportRule("tada", RIDESHARE)
    if _grab_ride(tokens):
        return TransportRule("grab_ride", RIDESHARE)
    if "gojek" in words:
        return TransportRule("gojek", RIDESHARE)
    if _cdg_taxi(tokens):
        return TransportRule("comfortdelgro", RIDESHARE)
    if key == "zig":
        return TransportRule("zig", RIDESHARE)
    if "ryde" in words:
        return TransportRule("ryde", RIDESHARE)
    if "smrt" in words and words & _TAXI_WORDS:
        return TransportRule("smrt_taxi", RIDESHARE)
    if "simplygo" in words or _contains_phrase(tokens, ("simply", "go")):
        return TransportRule("simplygo", PUBLIC_TRANSPORT)
    if "smrt" in words and "retail" not in words:
        return TransportRule("smrt", PUBLIC_TRANSPORT)
    if {"sbs", "transit"} <= words:
        return TransportRule("sbs_transit", PUBLIC_TRANSPORT)
    if "transitlink" in words or _contains_phrase(tokens, ("transit", "link")):
        return TransportRule("transitlink", PUBLIC_TRANSPORT)
    return None


@dataclass(frozen=True, slots=True)
class RuleTarget:
    rule_id: str
    category_id: UUID
    category_name: str


def _child_group(name: str) -> str | None:
    label = normalize_category_label(name).replace("/", " ").replace("&", " ").replace("-", " ")
    label = " ".join(label.split())
    if label in _RIDESHARE_CHILDREN:
        return RIDESHARE
    if label in _PUBLIC_CHILDREN:
        return PUBLIC_TRANSPORT
    return None


def resolve_transport_category(
    rule: TransportRule,
    categories: Sequence[JevCategory],
) -> RuleTarget | None:
    """Map a rule to a Transport child (Taxi/Rideshare, Public transport) or Transport itself."""
    parents = [
        category
        for category in categories
        if category.parent_id is None and normalize_category_label(category.name) == TRANSPORT
    ]
    if len(parents) != 1:
        return None
    parent = parents[0]
    children = [
        category
        for category in categories
        if category.parent_id == parent.id and _child_group(category.name) == rule.group
    ]
    target = children[0] if len(children) == 1 else parent
    name = f"{parent.name} > {target.name}" if target is not parent else parent.name
    return RuleTarget(rule_id=rule.rule_id, category_id=target.id, category_name=name)

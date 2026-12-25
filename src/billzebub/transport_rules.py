"""Deterministic Singapore transport rules, checked after merchant memory and before Jev.

Each rule matches whole tokens of ``normalize_counterparty(counterparty)``.
Grab matches rides only: a Grab label that also names a non-ride Grab service
(GrabFood, GrabMart, GrabExpress, and similar) never matches.
"""

from __future__ import annotations

import re
import unicodedata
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


@dataclass(frozen=True, slots=True)
class TransportRule:
    rule_id: str
    group: str
    any_tokens: frozenset[str] = frozenset()
    all_tokens: frozenset[str] = frozenset()
    phrases: tuple[tuple[str, ...], ...] = ()


# Non-ride Grab services. Checked on the raw label too, because the normalizer
# drops one-letter tokens and noise words.
GRAB_NON_RIDE_TOKENS = frozenset(
    {
        "grabfood",
        "grabmart",
        "grabexpress",
        "grabpay",
        "grabgifts",
        "grabkitchen",
        "grabforbusiness",
        "food",
        "mart",
        "express",
        "gifts",
        "kitchen",
        "delivery",
        "deliveries",
        "groceries",
        "grocery",
        "parcel",
        "topup",
    }
)
_GRAB_NON_RIDE_PAIRS = frozenset({("top", "up")})

TRANSPORT_RULES: tuple[TransportRule, ...] = (
    TransportRule("tada", RIDESHARE, any_tokens=frozenset({"tada"})),
    TransportRule("grab_ride", RIDESHARE, any_tokens=frozenset({"grab"})),
    TransportRule("gojek", RIDESHARE, any_tokens=frozenset({"gojek"})),
    TransportRule(
        "comfortdelgro",
        RIDESHARE,
        any_tokens=frozenset({"comfortdelgro", "cdg"}),
        phrases=(("comfort", "delgro"),),
    ),
    TransportRule("zig", RIDESHARE, any_tokens=frozenset({"zig"})),
    TransportRule("ryde", RIDESHARE, any_tokens=frozenset({"ryde"})),
    TransportRule("simplygo", PUBLIC_TRANSPORT, any_tokens=frozenset({"simplygo"})),
    TransportRule("smrt", PUBLIC_TRANSPORT, any_tokens=frozenset({"smrt"})),
    TransportRule("sbs_transit", PUBLIC_TRANSPORT, all_tokens=frozenset({"sbs", "transit"})),
    TransportRule(
        "transitlink",
        PUBLIC_TRANSPORT,
        any_tokens=frozenset({"transitlink"}),
        phrases=(("transit", "link"),),
    ),
)


def _raw_tokens(value: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().casefold()
    return re.findall(r"[a-z0-9]+", folded)


def _contains_phrase(tokens: Sequence[str], phrase: tuple[str, ...]) -> bool:
    size = len(phrase)
    return any(tuple(tokens[i : i + size]) == phrase for i in range(len(tokens) - size + 1))


def grab_is_non_ride(counterparty: str) -> bool:
    raw = _raw_tokens(counterparty)
    if any(token in GRAB_NON_RIDE_TOKENS for token in raw):
        return True
    return any(_contains_phrase(raw, pair) for pair in _GRAB_NON_RIDE_PAIRS)


def _matches(rule: TransportRule, tokens: Sequence[str]) -> bool:
    token_set = set(tokens)
    if rule.any_tokens & token_set:
        return True
    if rule.all_tokens and rule.all_tokens <= token_set:
        return True
    return any(_contains_phrase(tokens, phrase) for phrase in rule.phrases)


def match_transport_rule(counterparty: str) -> TransportRule | None:
    """The first transport rule whose tokens appear in the normalized Counterparty."""
    key = normalize_counterparty(counterparty)
    if not key:
        return None
    tokens = key.split()
    for rule in TRANSPORT_RULES:
        if not _matches(rule, tokens):
            continue
        if rule.rule_id == "grab_ride" and grab_is_non_ride(counterparty):
            return None
        return rule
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

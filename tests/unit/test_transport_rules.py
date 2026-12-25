from uuid import uuid4

import pytest

from billzebub.jev import JevCategory
from billzebub.recurrings import normalize_counterparty
from billzebub.transport_rules import match_transport_rule, resolve_transport_category


@pytest.mark.parametrize(
    ("counterparty", "rule_id"),
    [
        ("TADA", "tada"),
        ("TADA — TADA", "tada"),
        ("TADA MOBILITY PTE. LTD. SINGAPORE SG", "tada"),
        ("GRAB* RIDES SINGAPORE SG", "grab_ride"),
        ("GRAB* RIDE", "grab_ride"),
        ("GRAB* TRANSPORT", "grab_ride"),
        ("GRAB* CAR", "grab_ride"),
        ("GRAB* TAXI", "grab_ride"),
        ("GRABCAR", "grab_ride"),
        ("GRABTAXI", "grab_ride"),
        ("GrabHitch", "grab_ride"),
        ("Grab — GrabCar", "grab_ride"),
        ("GOJEK", "gojek"),
        ("Comfort DelGro Taxi", "comfortdelgro"),
        ("ComfortDelGro Taxi", "comfortdelgro"),
        ("CDG Taxi", "comfortdelgro"),
        ("Comfort DelGro Cab", "comfortdelgro"),
        ("Zig", "zig"),
        ("ZIG — ZIG", "zig"),
        ("SMRT TAXIS", "smrt_taxi"),
        ("SIMPLY GO", "simplygo"),
        ("SIMPLY GO PTE LTD", "simplygo"),
        ("Ryde", "ryde"),
        ("SimplyGo", "simplygo"),
        ("SMRT", "smrt"),
        ("SBS Transit", "sbs_transit"),
        ("TransitLink", "transitlink"),
        ("TRANSIT LINK PTE LTD", "transitlink"),
    ],
)
def test_sg_transport_merchants_match_a_rule(counterparty: str, rule_id: str) -> None:
    rule = match_transport_rule(counterparty)
    assert rule is not None
    assert rule.rule_id == rule_id


@pytest.mark.parametrize(
    "counterparty",
    [
        "GrabFood",
        "Grab — GrabFood",
        "GRABFOOD SINGAPORE",
        "Grab Mart",
        "GrabMart",
        "GrabExpress",
        "Grab Pay top up",
        "GrabGifts",
        "Grab",
        "Grab — Grab",
        "GRAB SINGAPORE SG",
        "Grab Pay",
        "GRAB* PAY SINGAPORE",
        "Grab Rentals",
        "Grab Insure",
        "Grab for Business",
        "GRAB* RIDE PAY",
        "ComfortDelGro",
        "CDG",
        "ComfortDelGro Driving Centre",
        "CDG Engineering",
        "ComfortDelGro Rent-A-Car",
        "ZIG ZAG CAFE",
        "Zig Zag",
        "SMRT RETAIL",
        "SMRT Retail Pte Ltd",
        "Synthetic Grocer",
        "SBS",
        "Transit",
    ],
)
def test_non_ride_grab_and_unrelated_merchants_do_not_match(counterparty: str) -> None:
    assert match_transport_rule(counterparty) is None


def test_wallet_doubled_merchant_matches_the_statement_key() -> None:
    assert normalize_counterparty("TADA — TADA") == normalize_counterparty("TADA") == "tada"
    assert normalize_counterparty("TADA — Ride") == "tada ride"
    assert normalize_counterparty("Shop — Shop 2") == "shop shop"
    assert normalize_counterparty("Shop — Shop 2") != normalize_counterparty("Shop")
    assert normalize_counterparty("Shop 2 — Shop 2") == "shop"
    assert normalize_counterparty("AMZNPRIME* AMZNPRIME") == "amznprime amznprime"


def _category(name: str, parent: JevCategory | None = None) -> JevCategory:
    return JevCategory(
        id=uuid4(),
        name=name,
        parent_id=parent.id if parent is not None else None,
        parent_name=parent.name if parent is not None else None,
    )


def test_rule_maps_to_transport_child_when_the_tree_has_one() -> None:
    transport = _category("Transport")
    rides = _category("Taxi/Rideshare", transport)
    public = _category("Public transport", transport)
    dining = _category("Dining")
    catalog = (transport, rides, public, dining)
    tada = match_transport_rule("TADA")
    simplygo = match_transport_rule("SimplyGo")
    assert tada is not None
    assert simplygo is not None
    ride_target = resolve_transport_category(tada, catalog)
    public_target = resolve_transport_category(simplygo, catalog)
    assert ride_target is not None
    assert ride_target.category_id == rides.id
    assert ride_target.category_name == "Transport > Taxi/Rideshare"
    assert public_target is not None
    assert public_target.category_id == public.id


def test_smrt_taxis_maps_to_rideshare_child_not_public_transport() -> None:
    transport = _category("Transport")
    rides = _category("Taxi/Rideshare", transport)
    public = _category("Public transport", transport)
    smrt_taxi = match_transport_rule("SMRT TAXIS")
    assert smrt_taxi is not None
    target = resolve_transport_category(smrt_taxi, (transport, rides, public))
    assert target is not None
    assert target.category_id == rides.id


def test_rule_maps_to_transport_itself_without_children_and_skips_without_transport() -> None:
    transport = _category("Transport")
    tada = match_transport_rule("TADA")
    assert tada is not None
    target = resolve_transport_category(tada, (transport, _category("Dining")))
    assert target is not None
    assert target.category_id == transport.id
    assert resolve_transport_category(tada, (_category("Dining"),)) is None

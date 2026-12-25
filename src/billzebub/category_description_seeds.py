"""Default Category descriptions with Singapore examples, sent to Jev as Choice criteria.

Seeded by migration 0023 only where a Category has no description, so owner text
is never overwritten. Keys are casefolded Category names.
"""

from __future__ import annotations

TOP_LEVEL_DESCRIPTIONS: dict[str, str] = {
    "transport": ("TADA, Grab rides, Gojek, MRT/bus via SimplyGo, taxis, petrol, parking"),
    "dining": (
        "Hawker centres, kopitiams, restaurants, cafes, bubble tea, GrabFood and foodpanda delivery"
    ),
    "food & dining": (
        "Hawker centres, kopitiams, restaurants, cafes, bubble tea, GrabFood and foodpanda delivery"
    ),
    "food and dining": (
        "Hawker centres, kopitiams, restaurants, cafes, bubble tea, GrabFood and foodpanda delivery"
    ),
    "groceries": (
        "FairPrice, Sheng Siong, Cold Storage, Giant, Don Don Donki, wet markets, GrabMart"
    ),
    "shopping": (
        "Shopee, Lazada, Amazon, Uniqlo, department stores, pharmacies like Guardian and Watsons"
    ),
    "entertainment": ("Movies at Golden Village or Shaw, concerts, attractions, games, KTV"),
    "subscriptions": ("Netflix, Spotify, YouTube Premium, iCloud, Apple and Google subscriptions"),
    "bills & utilities": (
        "SP Group electricity and water, Singtel, StarHub, M1, Circles.Life, town council fees"
    ),
    "utilities": "SP Group electricity and water, Singtel, StarHub, M1, Circles.Life",
    "health": "Clinics, hospitals, dental, pharmacies, gyms and fitness classes",
    "healthcare": "Clinics, hospitals, dental, pharmacies, gyms and fitness classes",
    "travel": ("Singapore Airlines, Scoot, AirAsia, hotels, Agoda, Traveloka, overseas transport"),
    "personal care": "Haircuts, salons, barbers, spas, beauty products",
    "gifts & donations": "Gifts, ang bao, charity donations such as Giving.sg",
    "education": "Courses, tuition, books, online learning",
    "fees & charges": "Bank fees, annual card fees, late fees, admin charges",
}

CHILD_DESCRIPTIONS: dict[tuple[str, str], str] = {
    ("transport", "taxi/rideshare"): "TADA, Grab rides, Gojek, ComfortDelGro, Zig, Ryde taxis",
    ("transport", "taxi / rideshare"): "TADA, Grab rides, Gojek, ComfortDelGro, Zig, Ryde taxis",
    ("transport", "public transport"): (
        "SimplyGo MRT and bus fares, SMRT, SBS Transit, TransitLink top-ups"
    ),
    ("transport", "petrol"): "Shell, Esso, SPC, Caltex, Sinopec fuel",
    ("transport", "parking"): "HDB, URA and mall parking, parking.sg",
}

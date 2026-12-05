"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Listing:
    name: str
    url: str
    place_key: str


@dataclass
class Lead:
    place_key: str
    name: str | None = None
    category: str | None = None
    address: str | None = None
    phone: str | None = None
    website: str | None = None
    rating: float | None = None
    reviews: int | None = None
    maps_url: str | None = None
    query: str | None = None
    open_state: str | None = None
    hours: str | None = None
    price_level: str | None = None
    plus_code: str | None = None
    reviews_text: list = field(default_factory=list)

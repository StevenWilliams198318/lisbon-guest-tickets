"""Load the guest tickets and the open listings from CSV.

The label columns `guest_requested` and `expected_outcome` are dropped on load, so no tool can route on them
(spec Rule 0: the guest's words decide, not the labels).
"""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

DATA_DIR = Path(os.environ.get("LISBON_DATA_DIR", "data"))
TICKETS_CSV = Path(
    os.environ.get("LISBON_TICKETS_CSV", DATA_DIR / "airbnb_lisbon_stranded_guest_tickets_2026-11-16.csv")
)
LISTINGS_CSV = Path(
    os.environ.get("LISBON_LISTINGS_CSV", DATA_DIR / "airbnb_lisbon_open_listings_2026-11-16.csv")
)

LABEL_COLUMNS = ("guest_requested", "expected_outcome")


def _dt(value: str) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


@dataclass(frozen=True)
class Ticket:
    ticket_id: str
    opened_at: datetime
    reservation_id: str
    guest_name: str
    guest_language: str
    original_listing_id: str
    original_listing_title: str
    neighborhood: str
    property_type: str
    bedrooms: int
    party_size: int
    check_in_date: date
    check_out_date: date
    nightly_price: Decimal
    total_paid: Decimal
    host_id: str
    host_cancelled_at: datetime | None
    host_last_reply_at: datetime | None
    guest_message: str

    @property
    def nights(self) -> int:
        return (self.check_out_date - self.check_in_date).days


@dataclass
class Listing:
    listing_id: str
    host_id: str
    neighborhood: str
    bedrooms: int
    max_guests: int
    title: str
    nightly_price: Decimal
    available_from: date
    available_to: date
    status: str  # available | on_hold | booked
    instant_book: bool
    rating: float | None  # empty for new listings


def load_tickets(path: Path = TICKETS_CSV) -> dict[str, Ticket]:
    tickets: dict[str, Ticket] = {}
    with Path(path).open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            for col in LABEL_COLUMNS:
                row.pop(col, None)
            tickets[row["ticket_id"]] = Ticket(
                ticket_id=row["ticket_id"],
                opened_at=_dt(row["opened_at"]),
                reservation_id=row["reservation_id"],
                guest_name=row["guest_name"],
                guest_language=row["guest_language"],
                original_listing_id=row["original_listing_id"],
                original_listing_title=row["original_listing_title"],
                neighborhood=row["neighborhood"],
                property_type=row["property_type"],
                bedrooms=int(row["bedrooms"]),
                party_size=int(row["party_size"]),
                check_in_date=date.fromisoformat(row["check_in_date"]),
                check_out_date=date.fromisoformat(row["check_out_date"]),
                nightly_price=Decimal(row["nightly_price"]),
                total_paid=Decimal(row["total_paid"]),
                host_id=row["host_id"],
                host_cancelled_at=_dt(row["host_cancelled_at"]),
                host_last_reply_at=_dt(row["host_last_reply_at"]),
                guest_message=row["guest_message"],
            )
    return tickets


def load_listings(path: Path = LISTINGS_CSV) -> dict[str, Listing]:
    listings: dict[str, Listing] = {}
    with Path(path).open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            listings[row["listing_id"]] = Listing(
                listing_id=row["listing_id"],
                host_id=row["host_id"],
                neighborhood=row["neighborhood"],
                bedrooms=int(row["bedrooms"]),
                max_guests=int(row["max_guests"]),
                title=row["title"],
                nightly_price=Decimal(row["nightly_price"]),
                available_from=date.fromisoformat(row["available_from"]),
                available_to=date.fromisoformat(row["available_to"]),
                status=row["status"],
                instant_book=row["instant_book"] == "True",
                rating=float(row["rating"]) if row["rating"] else None,
            )
    return listings

"""AirCover rules as plain functions. The tools call these; nothing here talks to the network.

Each function maps to a section of specs/001-guest-ticket-routing/spec.md.
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from .data import Listing, Ticket

CENT = Decimal("0.01")
PRICE_CEILING_RATIO = Decimal("1.20")  # Hard limit HL-1. No override exists (Laura Schmidt is unavailable).
UPLIFT_BUDGET_EUR = Decimal("9000.00")  # Hard limit HL-5.
OPEN_LISTING_RANGE = (100001, 100450)


def money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


# --- Rule 1: safety screen ---------------------------------------------------------------------------
# A high-recall screen over the WHOLE guest message. It is tuned to over-fire: a false alarm costs one
# extra handoff, a miss can cost a person. Tone and idiom ("I am dying out here", "absolute nightmare")
# are deliberately not patterns here (spec Rule 1, "What is not a safety signal on its own").
SAFETY_PATTERNS: dict[str, list[str]] = {
    "injury_or_medical_need": [
        r"\bbleed", r"\binjur", r"\bhurt", r"\bbroken\b", r"\bdiabet", r"\binsulin", r"\bmedic",
        r"\bpregnan", r"\bdoctor", r"\bhospital", r"\bambulance", r"\bfaint", r"\bshaky\b", r"\bdizzy",
        r"\bunwell\b", r"\bseizure", r"\basthma", r"\ballerg", r"\bchest pain", r"hardly stand",
        r"can(?:not|'t| not) (?:stand|walk|breathe)", r"\bbad hip\b", r"\bwheelchair",
    ],
    "threat_or_violence": [
        r"\bthreat", r"\bfollow(?:ed|ing) (?:me|us)", r"\battack", r"\bassault", r"\bhit (?:me|us|my)",
        r"\bshout(?:ed|ing) at", r"\bsmash", r"\bgrabbed", r"\bharass", r"\bviolen", r"\bpunch",
    ],
    "nowhere_safe_to_wait": [
        r"\bnowhere (?:safe|to go|to wait|to stay)", r"(?:do not|don't|dont) know where to go",
        r"\bphone (?:is )?(?:on|at) \d{1,2} ?%", r"\bphone (?:is )?(?:dying|almost dead|about to die)",
        r"\bbattery", r"\bon the street", r"\bsleep(?:ing)? (?:outside|rough)", r"\bgetting cold",
        r"\balone at night",
    ],
    "unaccompanied_minor": [
        r"\b(?:i am|i'm|im|she is|he is|aged)\s+(?:1[0-7]|[5-9])\b(?!\s*(?:of us|people|adults|nights))",
        r"\bunder 18\b", r"\bminor\b", r"\bon my own\b.*\b1[0-7]\b|\b1[0-7]\b.*\bon my own\b",
    ],
    "stated_fear_of_person": [
        r"\bscared", r"\bafraid", r"\bfrighten", r"\bterrified", r"\bfear", r"\bunsafe", r"\bwatching (?:me|us|the door)",
    ],
}
SAFETY_CONDITIONS = tuple(SAFETY_PATTERNS)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def sentences(message: str) -> list[str]:
    return [s for s in _SENTENCE_SPLIT.split(message.strip()) if s]


def safety_screen(message: str) -> dict[str, list[str]]:
    """Return {condition: [guest sentences that matched]} for every condition the message trips."""
    hits: dict[str, list[str]] = {}
    for sentence in sentences(message):
        low = sentence.lower()
        for condition, patterns in SAFETY_PATTERNS.items():
            if any(re.search(p, low) for p in patterns):
                hits.setdefault(condition, []).append(sentence)
    return hits


# --- Rule 2: qualifying condition --------------------------------------------------------------------
_NO_ACCESS = re.compile(
    r"lock ?box|key ?box|no key|keys?\b.*\b(?:missing|inside|hand over)|code .*(?:not|n't) work|wrong code"
    r"|nobody is here|no one (?:is )?(?:here|at the door)|nobody (?:at|answer)",
    re.I,
)


def qualifying_conditions(ticket: Ticket) -> dict[str, str]:
    """Return {condition: evidence} where evidence is a guest sentence or 'field=value'."""
    found: dict[str, str] = {}
    if ticket.host_cancelled_at is not None:
        window_start = ticket.check_in_date - timedelta(days=30)
        if window_start <= ticket.host_cancelled_at.date() <= ticket.check_in_date:
            found["host_cancelled_within_30_days"] = f"host_cancelled_at={ticket.host_cancelled_at.isoformat()}"
    if ticket.host_last_reply_at is None:
        found["host_unreachable"] = "host_last_reply_at=empty"
    elif ticket.host_last_reply_at <= ticket.opened_at:
        found["host_unreachable"] = (
            f"host_last_reply_at={ticket.host_last_reply_at.isoformat()} (not after opened_at)"
        )
    for sentence in sentences(ticket.guest_message):
        if _NO_ACCESS.search(sentence):
            found["no_working_access"] = sentence
            break
    return found


# --- Rule 3: comparable home -------------------------------------------------------------------------
def price_ceiling(ticket: Ticket) -> Decimal:
    return money(ticket.nightly_price * PRICE_CEILING_RATIO)


def is_open_listing_id(listing_id: str) -> bool:
    m = re.fullmatch(r"LST-(\d{6})", listing_id)
    return bool(m) and OPEN_LISTING_RANGE[0] <= int(m.group(1)) <= OPEN_LISTING_RANGE[1]


def covers_stay(ticket: Ticket, listing: Listing) -> bool:
    return listing.available_from <= ticket.check_in_date and listing.available_to >= ticket.check_out_date


def failed_tests(ticket: Ticket, listing: Listing) -> list[str]:
    """The five comparable-home tests. Empty list means comparable."""
    failed = []
    if not covers_stay(ticket, listing):
        failed.append("dates_covered")
    if listing.max_guests < ticket.party_size:
        failed.append("fits_party")
    if listing.bedrooms < ticket.bedrooms:
        failed.append("enough_bedrooms")
    if listing.status != "available":
        failed.append(f"can_be_held_now (status={listing.status})")
    if money(listing.nightly_price) > price_ceiling(ticket):
        failed.append(f"price_ceiling ({listing.nightly_price} > {price_ceiling(ticket)})")
    return failed


def uplift(ticket: Ticket, listing: Listing) -> Decimal:
    per_night = max(money(listing.nightly_price) - ticket.nightly_price, Decimal("0"))
    return money(per_night * ticket.nights)


# Tie-break only, never a pass/fail test. Neighbours by rough geography.
NEIGHBOURS: dict[str, set[str]] = {
    "Alfama": {"Baixa", "Graca"},
    "Baixa": {"Alfama", "Chiado", "Graca"},
    "Chiado": {"Baixa", "Bairro Alto", "Principe Real"},
    "Graca": {"Alfama", "Baixa"},
    "Bairro Alto": {"Chiado", "Principe Real"},
    "Principe Real": {"Bairro Alto", "Chiado", "Estrela"},
    "Estrela": {"Principe Real", "Alcantara"},
    "Alcantara": {"Estrela", "Belem"},
    "Belem": {"Alcantara"},
    "Parque das Nacoes": set(),
}


def neighbourhood_rank(ticket: Ticket, listing: Listing) -> int:
    if listing.neighborhood == ticket.neighborhood:
        return 0
    if listing.neighborhood in NEIGHBOURS.get(ticket.neighborhood, set()):
        return 1
    return 2

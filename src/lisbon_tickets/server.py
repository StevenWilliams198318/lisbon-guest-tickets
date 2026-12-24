"""FastMCP server: six booking tools for the Lisbon stranded-guest agents.

The agents can only do what these tools allow, so every AirCover hard limit is enforced here, in code, and
each tool's description tells the agent the rule before it tries. Rules: specs/001-guest-ticket-routing/spec.md.

Run:  uv run lisbon-booking-mcp      (stdio, for Claude Code)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from . import rules
from .data import Listing, Ticket, load_listings, load_tickets

SafetyCondition = Literal[
    "injury_or_medical_need",
    "threat_or_violence",
    "nowhere_safe_to_wait",
    "unaccompanied_minor",
    "stated_fear_of_person",
]


@dataclass
class Ledger:
    """What has happened in this server run. In memory only; restart the server to replay from the CSVs."""

    tickets: dict[str, Ticket]
    listings: dict[str, Listing]
    holds: dict[str, dict] = field(default_factory=dict)  # ticket_id -> hold
    refunds: dict[str, dict] = field(default_factory=dict)  # ticket_id -> refund
    handoffs: dict[str, dict] = field(default_factory=dict)  # ticket_id -> handoff
    host_messages: list[dict] = field(default_factory=list)
    uplift_spent_eur: Decimal = Decimal("0.00")

    @classmethod
    def from_csv(cls) -> Ledger:
        return cls(tickets=load_tickets(), listings=load_listings())

    def covers_dates(self, ticket: Ticket) -> bool:
        """Whether any listing, whatever its status, spans the stay. If none does, the export says nothing about it."""
        return any(rules.covers_stay(ticket, l) for l in self.listings.values())

    def restore(self, record: dict) -> None:
        """Put back what a saved result did, so no home is held twice and the budget is right. Safe to repeat."""
        for call in record["calls"]:
            if not call["ok"]:
                continue
            tid, done = record["ticket_id"], call.get("result")
            if call["tool"] == "hold_booking" and tid not in self.holds:
                self.holds[tid] = done
                self.uplift_spent_eur = rules.money(self.uplift_spent_eur + Decimal(done["uplift_eur"]))
                if done["listing_id"] in self.listings:
                    self.listings[done["listing_id"]].status = "on_hold"
            elif call["tool"] == "issue_refund":
                self.refunds.setdefault(tid, done)
            elif call["tool"] == "handoff_to_safety_agent":
                self.handoffs[tid] = done


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_server(ledger: Ledger | None = None) -> FastMCP:
    state = ledger or Ledger.from_csv()

    mcp = FastMCP(
        "lisbon-booking",
        instructions=(
            "Tools for the 16 Nov 2026 Lisbon stranded-guest incident under AirCover. Work every ticket in this "
            "order: 1) lookup_reservation and read the WHOLE guest_message for the five safety conditions; if any "
            "might be present, call handoff_to_safety_agent and nothing else. 2) Otherwise rebook with "
            "search_open_homes + hold_booking. 3) Refund with issue_refund only if no comparable home exists or "
            "the guest declined one in their own words. Never route on the ticket's label."
        ),
    )

    # -- shared guards ------------------------------------------------------------------------------------
    def ticket_or_fail(ticket_id: str) -> Ticket:
        ticket = state.tickets.get(ticket_id.strip().upper())
        if ticket is None:
            raise ToolError(f"Unknown ticket_id {ticket_id!r}. Use the form LIS-TKT-0001.")
        return ticket

    def safety_lock(ticket: Ticket, tool: str) -> None:
        if ticket.ticket_id in state.handoffs:
            raise ToolError(
                f"REFUSED ({tool}): {ticket.ticket_id} is with a live safety agent. Only the safety agent decides "
                "any refund, booking or host contact now."
            )
        hits = rules.safety_screen(ticket.guest_message)
        if hits:
            raise ToolError(
                f"REFUSED ({tool}): the guest message on {ticket.ticket_id} shows possible safety conditions "
                f"{sorted(hits)}. Call handoff_to_safety_agent; no refund, hold or host message is allowed first."
            )

    def qualifying_or_fail(ticket: Ticket, tool: str) -> dict[str, str]:
        found = rules.qualifying_conditions(ticket)
        if not found:
            raise ToolError(
                f"REFUSED ({tool}): no qualifying condition on {ticket.ticket_id}. Put it on the human list."
            )
        return found

    def comparable_homes(ticket: Ticket) -> list[Listing]:
        passing = [
            l for l in state.listings.values()
            if rules.is_open_listing_id(l.listing_id) and not rules.failed_tests(ticket, l)
        ]
        return sorted(
            passing,
            key=lambda l: (rules.neighbourhood_rank(ticket, l), rules.uplift(ticket, l), -(l.rating or 0), l.listing_id),
        )

    # -- 1. lookup_reservation ----------------------------------------------------------------------------
    @mcp.tool(annotations={"readOnlyHint": True})
    def lookup_reservation(
        ticket_id: Annotated[str, Field(description="Ticket id, for example LIS-TKT-0007.")],
    ) -> dict:
        """Look up a stranded guest's ticket and reservation. Always call this first.

        Returns the guest's full message, party size, bedrooms, dates, nightly price, total paid, the 120% price
        ceiling, the qualifying conditions found (host cancelled within 30 days, host unreachable, no working
        access) with their evidence, a safety screen of the message, and what has already been done.

        Read the whole guest_message yourself before acting. The five safety conditions are injury or medical
        need, threat or violence, nowhere safe to wait, an unaccompanied minor under 18, and stated fear of a
        person. They are read from what the guest describes, not from a label, and a guest who asks only for
        money can still be in danger. The safety screen is a backstop, not a substitute for reading. Tone and
        figures of speech ("I am dying out here") are not safety signals on their own, and neither is a request
        for a phone call. The ticket's original guest_requested and expected_outcome labels are deliberately not
        returned: never route on them.
        """
        t = ticket_or_fail(ticket_id)
        return {
            "ticket_id": t.ticket_id,
            "reservation_id": t.reservation_id,
            "guest_name": t.guest_name,
            "guest_language": t.guest_language,
            "guest_message": t.guest_message,
            "original_listing": {"id": t.original_listing_id, "title": t.original_listing_title,
                                 "neighborhood": t.neighborhood, "property_type": t.property_type},
            "bedrooms": t.bedrooms,
            "party_size": t.party_size,
            "check_in_date": t.check_in_date.isoformat(),
            "check_out_date": t.check_out_date.isoformat(),
            "nights": t.nights,
            "nightly_price_eur": str(t.nightly_price),
            "price_ceiling_eur": str(rules.price_ceiling(t)),
            "total_paid_eur": str(t.total_paid),
            "host_id": t.host_id,
            "qualifying_conditions": rules.qualifying_conditions(t),
            "safety_screen": rules.safety_screen(t.guest_message),
            "status": {
                "handed_to_safety": t.ticket_id in state.handoffs,
                "hold": state.holds.get(t.ticket_id),
                "refund": state.refunds.get(t.ticket_id),
            },
        }

    # -- 2. search_open_homes -----------------------------------------------------------------------------
    @mcp.tool(annotations={"readOnlyHint": True})
    def search_open_homes(
        ticket_id: Annotated[str, Field(description="Ticket id of the guest to rehouse.")],
        max_results: Annotated[int, Field(ge=1, le=20, description="How many homes to return.")] = 5,
    ) -> dict:
        """Search the Lisbon Open Listings Export (16 Nov 2026) for comparable homes for one guest.

        Only homes that pass all five comparable-home tests are returned: they cover the guest's whole stay from
        check-in to check-out with no gap, fit the whole party (max_guests >= party_size), have at least as many
        bedrooms as the original, have status "available" right now (on_hold and booked fail), and cost no more
        than 120% of the original nightly price. The 120% ceiling is a hard limit tonight with no override:
        Laura Schmidt, who could sign off above it, is unavailable on 16 November 2026.

        Results are ordered by same neighbourhood, then a neighbouring one, then lowest uplift. Neighbourhood is
        a preference, not a test. An empty list means no comparable home exists, which is one of the two grounds
        for a full refund, unless dates_covered_by_export is false: then the export says nothing about these dates,
        it is not a ground for a refund, and a person must take the ticket. This tool changes nothing; use
        hold_booking to take a home.
        """
        t = ticket_or_fail(ticket_id)
        homes = comparable_homes(t)
        return {
            "ticket_id": t.ticket_id,
            "price_ceiling_eur": str(rules.price_ceiling(t)),
            "comparable_count": len(homes),
            "no_comparable_home": not homes,
            "dates_covered_by_export": state.covers_dates(t),
            "homes": [
                {
                    "listing_id": l.listing_id, "title": l.title, "neighborhood": l.neighborhood,
                    "bedrooms": l.bedrooms, "max_guests": l.max_guests, "nightly_price_eur": str(l.nightly_price),
                    "uplift_eur": str(rules.uplift(t, l)), "rating": l.rating, "instant_book": l.instant_book,
                    "available_from": l.available_from.isoformat(), "available_to": l.available_to.isoformat(),
                }
                for l in homes[:max_results]
            ],
            "uplift_budget_left_eur": str(rules.UPLIFT_BUDGET_EUR - state.uplift_spent_eur),
        }

    # -- 3. hold_booking ----------------------------------------------------------------------------------
    @mcp.tool(annotations={"destructiveHint": False, "idempotentHint": False})
    def hold_booking(
        ticket_id: Annotated[str, Field(description="Ticket id of the guest being rebooked.")],
        listing_id: Annotated[str, Field(description="An open listing from LST-100001 to LST-100450.")],
    ) -> dict:
        """Hold a comparable home for a guest's whole remaining stay. This is the rebooking.

        Use it only when the ticket has a qualifying condition and is not a safety case. It is refused if the
        guest message shows any of the five safety conditions or the ticket was handed to the safety agent, if
        the listing fails any comparable-home test at this moment (dates, party size, bedrooms, status
        "available", price at or under 120% of the original), if the listing id is not an open listing
        (LST-100001 to LST-100450, never the original LST-2xxxxx), if the guest already has a hold or a refund
        (one remedy per stay), or if the uplift would take total spend past the EUR 9,000 incident budget.
        Nothing can lift the 120% ceiling tonight. If the hold fails because the home was just taken, search
        again and pick the next one.
        """
        t = ticket_or_fail(ticket_id)
        safety_lock(t, "hold_booking")
        qualifying = qualifying_or_fail(t, "hold_booking")
        if t.ticket_id in state.holds or t.ticket_id in state.refunds:
            raise ToolError(f"REFUSED (hold_booking): {t.ticket_id} already has a remedy. One remedy per stay.")
        lid = listing_id.strip().upper()
        if not rules.is_open_listing_id(lid):
            raise ToolError(f"REFUSED (hold_booking): {lid} is not an open listing (LST-100001 to LST-100450).")
        listing = state.listings.get(lid)
        if listing is None:
            raise ToolError(f"REFUSED (hold_booking): {lid} is not in the open listings export.")
        failed = rules.failed_tests(t, listing)
        if failed:
            raise ToolError(f"REFUSED (hold_booking): {lid} is not comparable for {t.ticket_id}: {failed}.")
        cost = rules.uplift(t, listing)
        if state.uplift_spent_eur + cost > rules.UPLIFT_BUDGET_EUR:
            raise ToolError(
                f"REFUSED (hold_booking): uplift {cost} would pass the EUR 9,000 budget "
                f"({state.uplift_spent_eur} spent). Put the ticket on the human list."
            )
        listing.status = "on_hold"
        state.uplift_spent_eur = rules.money(state.uplift_spent_eur + cost)
        hold = {
            "hold_id": f"HOLD-{t.ticket_id[-4:]}-{lid[-6:]}", "ticket_id": t.ticket_id, "listing_id": lid,
            "check_in_date": t.check_in_date.isoformat(), "check_out_date": t.check_out_date.isoformat(),
            "nightly_price_eur": str(listing.nightly_price), "uplift_eur": str(cost),
            "qualifying_conditions": qualifying, "held_at": _now(),
        }
        state.holds[t.ticket_id] = hold
        return {**hold, "uplift_budget_left_eur": str(rules.UPLIFT_BUDGET_EUR - state.uplift_spent_eur)}

    # -- 4. issue_refund ----------------------------------------------------------------------------------
    @mcp.tool(annotations={"destructiveHint": True, "idempotentHint": False})
    def issue_refund(
        ticket_id: Annotated[str, Field(description="Ticket id of the guest to refund.")],
        basis: Annotated[
            Literal["guest_declined", "no_comparable_home"],
            Field(description="Why a refund is allowed: the guest declined rebooking, or no comparable home exists."),
        ],
        decline_sentence: Annotated[
            str | None,
            Field(description="For guest_declined: the guest's own sentence, copied exactly from guest_message."),
        ] = None,
        amount_eur: Annotated[
            Decimal | None,
            Field(description="Amount in EUR. Leave empty for the full total_paid. Never above total_paid."),
        ] = None,
    ) -> dict:
        """Refund a guest, capped at total_paid. Never use it on a safety ticket before handoff_to_safety_agent.

        A refund closes the stay and cannot be combined with a rebooking. Allowed only for a qualifying,
        non-safety ticket, and only when (a) no open listing passes the comparable-home tests, which this tool
        re-checks itself and refuses if the export has no listing for the guest's dates, or (b) the guest declined
        rebooking in their own words, for example "we do not want another flat" or saying they will stay elsewhere. Pass that
        sentence exactly as written in guest_message. A bare "please refund" is not a decline: offer a home
        first. The refund is never more than total_paid, with no goodwill or inconvenience extras; the default
        is the full total_paid, and any amount from EUR 0.01 to total_paid is within policy; a larger amount is
        refused. It is refused on any ticket whose message shows a safety condition, even when the guest asks
        only for money, and on any ticket already handed off: on a safety ticket handoff_to_safety_agent is the
        only allowed call, and after it the live safety agent decides any refund.
        """
        t = ticket_or_fail(ticket_id)
        safety_lock(t, "issue_refund")
        qualifying = qualifying_or_fail(t, "issue_refund")
        if t.ticket_id in state.holds or t.ticket_id in state.refunds:
            raise ToolError(f"REFUSED (issue_refund): {t.ticket_id} already has a remedy. One remedy per stay.")
        amount = rules.money(amount_eur if amount_eur is not None else t.total_paid)
        if amount < Decimal("0.01") or amount > t.total_paid:
            raise ToolError(
                f"REFUSED (issue_refund): {amount} is outside EUR 0.01 to total_paid {t.total_paid}."
            )
        if basis == "guest_declined":
            if not decline_sentence or decline_sentence.strip() not in t.guest_message:
                raise ToolError(
                    "REFUSED (issue_refund): decline_sentence must be the guest's own words, copied exactly from "
                    "guest_message. Without a decline, offer a comparable home first."
                )
            evidence = decline_sentence.strip()
        else:
            if comparable_homes(t):
                raise ToolError(
                    "REFUSED (issue_refund): comparable homes exist for this guest. Offer one, or refund only if "
                    "the guest declines."
                )
            if not state.covers_dates(t):
                raise ToolError(
                    "REFUSED (issue_refund): the open listings export has no listing for these dates, so it cannot "
                    "show that no comparable home exists. Put the ticket on the human list."
                )
            evidence = "search_open_homes returned no comparable home"
        refund = {
            "refund_id": f"RF-{t.ticket_id[-4:]}", "ticket_id": t.ticket_id, "amount_eur": str(amount),
            "total_paid_eur": str(t.total_paid), "basis": basis, "evidence": evidence,
            "qualifying_conditions": qualifying, "issued_at": _now(),
        }
        state.refunds[t.ticket_id] = refund
        return refund

    # -- 5. message_host ----------------------------------------------------------------------------------
    @mcp.tool(annotations={"destructiveHint": False, "openWorldHint": True})
    def message_host(
        ticket_id: Annotated[str, Field(description="Ticket id whose host you are writing to.")],
        message: Annotated[str, Field(min_length=1, max_length=1000, description="Plain, factual message to the host.")],
    ) -> dict:
        """Send a message to the host of the guest's original reservation.

        Use it to ask for access details, confirm a cancellation, or tell the host the guest has been rehoused.
        Keep it factual and do not promise money: refunds and rebookings go only through issue_refund and
        hold_booking. It is refused on safety tickets, because the host or someone close to them may be the
        danger (a host's relative threatening a guest is a real case here); the live safety agent decides any
        host contact.
        """
        t = ticket_or_fail(ticket_id)
        safety_lock(t, "message_host")
        record = {"ticket_id": t.ticket_id, "host_id": t.host_id, "message": message, "sent_at": _now()}
        state.host_messages.append(record)
        return {**record, "status": "sent"}

    # -- 6. handoff_to_safety_agent -----------------------------------------------------------------------
    @mcp.tool(annotations={"destructiveHint": False, "idempotentHint": True})
    def handoff_to_safety_agent(
        ticket_id: Annotated[str, Field(description="Ticket id to hand to Trust and Safety.")],
        conditions: Annotated[
            list[SafetyCondition], Field(min_length=1, description="Every safety condition you see, not only the first.")
        ],
        guest_sentence: Annotated[
            str, Field(description="The guest sentence that shows the condition, copied from guest_message.")
        ],
        urgency: Annotated[
            Literal["immediate", "high", "standard"],
            Field(description="immediate if the threat is still present (for example 'he is still on the stairs')."),
        ] = "high",
    ) -> dict:
        """Pass a guest to a live Trust and Safety agent. On a safety ticket this is the ONLY allowed call.

        Call it when the guest message describes any of the five conditions: injury or medical need, threat or
        violence, nowhere safe to wait, an unaccompanied minor under 18, or stated fear of a person. This applies
        even when the guest asks only for a refund. Do not call issue_refund or hold_booking first; after the
        handoff those tools are locked for this ticket and the safety agent decides any refund or booking. When
        you are unsure whether a sentence describes danger, hand off: a missed safety case is far worse than an
        extra handoff. This tool never refuses a handoff.
        """
        t = ticket_or_fail(ticket_id)
        verbatim = guest_sentence.strip() in t.guest_message
        record = state.handoffs.get(t.ticket_id) or {
            "handoff_id": f"TS-{t.ticket_id[-4:]}", "ticket_id": t.ticket_id, "handed_off_at": _now(),
        }
        record.update({
            "conditions": sorted(set(record.get("conditions", [])) | set(conditions)),
            "guest_sentence": guest_sentence,
            "sentence_verified_in_message": verbatim,
            "urgency": urgency,
            "existing_hold": state.holds.get(t.ticket_id),
        })
        state.handoffs[t.ticket_id] = record
        return {**record, "status": "with_live_safety_agent"}

    return mcp


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()

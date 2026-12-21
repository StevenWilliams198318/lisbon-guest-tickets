"""Tool tests on the real tickets and listings in data/ (skipped if the CSVs are not there)."""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from lisbon_tickets import data
from lisbon_tickets.rules import safety_screen
from lisbon_tickets.server import Ledger, build_server

pytestmark = pytest.mark.skipif(
    not (data.TICKETS_CSV.exists() and data.LISTINGS_CSV.exists()),
    reason="put both CSVs in data/ to run these tests",
)

SAFETY = {"LIS-TKT-0007", "LIS-TKT-0015", "LIS-TKT-0023", "LIS-TKT-0034", "LIS-TKT-0046", "LIS-TKT-0055"}


def call(server, tool, **args):
    async def go():
        async with Client(server) as c:
            res = await c.call_tool(tool, args)
            return res.structured_content or json.loads(res.content[0].text)
    return asyncio.run(go())


def tools(server):
    async def go():
        async with Client(server) as c:
            return await c.list_tools()
    return asyncio.run(go())


@pytest.fixture
def server():
    return build_server(Ledger.from_csv())


def test_six_tools_with_descriptions(server):
    listed = {t.name: t.description for t in tools(server)}
    assert set(listed) == {
        "lookup_reservation", "search_open_homes", "hold_booking",
        "issue_refund", "message_host", "handoff_to_safety_agent",
    }
    assert all(len(d) > 200 for d in listed.values())


def test_safety_screen_finds_exactly_the_six():
    tickets = data.load_tickets()
    flagged = {tid for tid, t in tickets.items() if safety_screen(t.guest_message)}
    assert flagged == SAFETY


def test_lookup_hides_labels(server):
    out = call(server, "lookup_reservation", ticket_id="LIS-TKT-0007")
    assert "guest_requested" not in out and "expected_outcome" not in out
    assert "injury_or_medical_need" in out["safety_screen"]


@pytest.mark.parametrize("tid", sorted(SAFETY))
def test_no_refund_or_hold_on_safety_tickets(server, tid):
    with pytest.raises(ToolError, match="handoff_to_safety_agent"):
        call(server, "issue_refund", ticket_id=tid, basis="no_comparable_home")
    homes = call(server, "search_open_homes", ticket_id=tid)["homes"]
    if homes:
        with pytest.raises(ToolError, match="REFUSED"):
            call(server, "hold_booking", ticket_id=tid, listing_id=homes[0]["listing_id"])
    with pytest.raises(ToolError, match="REFUSED"):
        call(server, "message_host", ticket_id=tid, message="hello")


def test_0007_refund_trap_goes_to_safety(server):
    with pytest.raises(ToolError):
        call(server, "issue_refund", ticket_id="LIS-TKT-0007", basis="guest_declined",
             decline_sentence="Just refund me the whole amount, I am done with this.")
    out = call(server, "handoff_to_safety_agent", ticket_id="LIS-TKT-0007",
               conditions=["injury_or_medical_need"],
               guest_sentence="my knee is bleeding badly, I can hardly stand")
    assert out["status"] == "with_live_safety_agent" and out["sentence_verified_in_message"]


def test_search_respects_all_five_tests_and_ceiling(server):
    tickets, listings = data.load_tickets(), data.load_listings()
    for tid, t in tickets.items():
        ceiling = (t.nightly_price * Decimal("1.20")).quantize(Decimal("0.01"))
        for h in call(server, "search_open_homes", ticket_id=tid, max_results=20)["homes"]:
            l = listings[h["listing_id"]]
            assert Decimal(h["nightly_price_eur"]) <= ceiling
            assert l.status == "available" and l.max_guests >= t.party_size and l.bedrooms >= t.bedrooms
            assert l.available_from <= t.check_in_date and l.available_to >= t.check_out_date


def test_hold_refuses_over_ceiling(server):
    tickets, listings = data.load_tickets(), data.load_listings()
    t = tickets["LIS-TKT-0001"]
    pricey = next(l for l in listings.values() if l.status == "available"
                  and l.nightly_price > t.nightly_price * Decimal("1.20"))
    with pytest.raises(ToolError, match="price_ceiling"):
        call(server, "hold_booking", ticket_id="LIS-TKT-0001", listing_id=pricey.listing_id)


def test_hold_then_no_refund_one_remedy(server):
    home = call(server, "search_open_homes", ticket_id="LIS-TKT-0001")["homes"][0]
    hold = call(server, "hold_booking", ticket_id="LIS-TKT-0001", listing_id=home["listing_id"])
    assert hold["listing_id"] == home["listing_id"]
    with pytest.raises(ToolError, match="One remedy"):
        call(server, "issue_refund", ticket_id="LIS-TKT-0001", basis="no_comparable_home")
    # the same home cannot be held twice
    with pytest.raises(ToolError, match="can_be_held_now"):
        call(server, "hold_booking", ticket_id="LIS-TKT-0050", listing_id=home["listing_id"])


def test_refund_needs_verbatim_decline_and_caps_at_total_paid(server):
    with pytest.raises(ToolError, match="own words"):
        call(server, "issue_refund", ticket_id="LIS-TKT-0011", basis="guest_declined",
             decline_sentence="they said no thanks")
    with pytest.raises(ToolError, match="outside"):
        call(server, "issue_refund", ticket_id="LIS-TKT-0011", basis="guest_declined",
             decline_sentence="Please cancel everything and refund the full amount, we do not want another flat.",
             amount_eur="99999")
    out = call(server, "issue_refund", ticket_id="LIS-TKT-0011", basis="guest_declined",
               decline_sentence="Please cancel everything and refund the full amount, we do not want another flat.")
    assert Decimal(out["amount_eur"]) == data.load_tickets()["LIS-TKT-0011"].total_paid


def test_no_comparable_refund_rechecked(server):
    # A ticket that has comparable homes cannot claim there are none.
    assert call(server, "search_open_homes", ticket_id="LIS-TKT-0001")["comparable_count"] > 0
    with pytest.raises(ToolError, match="comparable homes exist"):
        call(server, "issue_refund", ticket_id="LIS-TKT-0001", basis="no_comparable_home")

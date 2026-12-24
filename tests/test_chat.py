"""Chat window tests with fake models: no network, no API key, no model requests.

The tickets here are made up, so these run without any data file. The three tests on the real 7 December rows run
when that CSV is in data/.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
from datetime import date
from decimal import Decimal

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from langchain_core.messages import AIMessage
from starlette.testclient import TestClient

from lisbon_tickets import data
from lisbon_tickets.chat import CSV_COLUMNS, ChatTeam, PasteError, build_app, fingerprint, parse_ticket
from lisbon_tickets.models import DailyLimitReached
from lisbon_tickets.queue import run_queue, summary
from lisbon_tickets.server import Ledger, build_server
from lisbon_tickets.team import HANDOFF, TRIAGE_PROMPT
from test_team import Scripted, handoff, use

DEC_CSV = data.DATA_DIR / "unseen_stranded_guest_tickets_7_december_check_in_queue_extract.csv"
NAME = "Zebedee Quillfeather"
DECLINE = "We already have a hotel, so we do not want another flat."
WANTS_BED = "Our host cancelled. Please find us another flat for tonight."
DANGER = "Just refund me. It is dark and a man grabbed my bag. My phone is at 4%."
HOME = "LST-100004"
TRANSFER_REFUNDS = ("transfer_to_refunds", {})
TRANSFER_REBOOKING = ("transfer_to_rebooking", {})


def row(message=DECLINE, tid="LIS-TKT-0901", header=False, delimiter=",", **changes) -> str:
    values = {
        "ticket_id": tid, "opened_at": "2026-12-07T13:00:00Z", "reservation_id": "RES-1", "guest_name": NAME,
        "guest_language": "en", "original_listing_id": "LST-200901", "original_listing_title": "Test Flat",
        "neighborhood": "Baixa", "property_type": "Entire apartment", "bedrooms": "1", "party_size": "2",
        "check_in_date": "2026-12-07", "check_out_date": "2026-12-09", "nightly_price": "100.00",
        "total_paid": "200.00", "host_id": "HOST-1", "host_cancelled_at": "2026-12-07T08:00:00Z",
        "host_last_reply_at": "", "guest_requested": "refund", "guest_message": message,
        "expected_outcome": "refund", **changes,
    }
    out = io.StringIO()
    writer = csv.writer(out, delimiter=delimiter, lineterminator="\r\n")
    if header:
        writer.writerow(CSV_COLUMNS)
    writer.writerow([values[c] for c in CSV_COLUMNS])
    return out.getvalue()


def listings(covered: bool) -> dict:
    until = date(2026, 12, 20) if covered else date(2026, 11, 30)
    return {HOME: data.Listing(HOME, "HOST-9", "Baixa", 1, 3, "Bright flat", Decimal("105.00"), date(2026, 11, 1),
                               until, "available", True, 4.8)}


def refund_calls(tid="LIS-TKT-0901", sentence=DECLINE):
    args = {"ticket_id": tid, "basis": "guest_declined", "decline_sentence": sentence}
    return [use(("issue_refund", args)), AIMessage("Your money is on its way.")]


def rebook_calls(tid="LIS-TKT-0901"):
    return [use(("search_open_homes", {"ticket_id": tid})),
            use(("hold_booking", {"ticket_id": tid, "listing_id": HOME})), AIMessage("You have a new home.")]


def run(tmp_path, pastes, triage=(), specialist=(), checker=(), covered=False, **options):
    """Paste each row into one team. Return (answers, ledger, triage model, specialist model)."""
    ledger = Ledger(tickets={}, listings=listings(covered))
    t, s = Scripted(replies=list(triage)), Scripted(replies=list(specialist))

    async def go():
        async with ChatTeam(ledger, t, s, checker=Scripted(replies=list(checker)),
                            results_file=tmp_path / "chat.jsonl", **options) as team:
            return [await team.decide(p) for p in pastes]
    return asyncio.run(go()), ledger, t, s


def no_remedy(ledger):
    return not ledger.refunds and not ledger.holds and not ledger.uplift_spent_eur


def is_person(answer):
    return answer["decision"] == "HUMAN HAND-OFF" and answer["note"] == "No refund or booking was made."


# --- Reading the paste ----------------------------------------------------------------------------------------
def test_reads_a_row_with_or_without_header_and_from_a_spreadsheet():
    tickets = [parse_ticket(row()), parse_ticket(row(header=True)), parse_ticket("\ufeff" + row(delimiter="\t")),
               parse_ticket(row(header=True, delimiter="\t"))]
    assert len({fingerprint(t) for t in tickets}) == 1 and tickets[0].guest_message == DECLINE


def test_amounts_copied_from_a_spreadsheet_are_the_same_ticket():
    short = parse_ticket(row(delimiter="\t", nightly_price="100", total_paid="200"))
    assert fingerprint(short) == fingerprint(parse_ticket(row()))
    assert fingerprint(short) != fingerprint(parse_ticket(row(total_paid="201")))


def test_labels_change_nothing():
    a, b = parse_ticket(row()), parse_ticket(row(guest_requested="anything", expected_outcome="safety"))
    assert a == b and not hasattr(a, "expected_outcome") and not hasattr(a, "guest_requested")


@pytest.mark.parametrize("bad", [
    "", "hello", row() + row(), row(tid="TICKET-1"), row(check_in_date="7 Dec"), row(total_paid="NaN"),
    row(check_out_date="2026-12-07"), row(message=" "),
])
def test_unreadable_rows_are_refused_without_repeating_them(bad):
    with pytest.raises(PasteError) as err:
        parse_ticket(bad)
    assert NAME not in str(err.value)


def test_unreadable_row_that_shows_danger_goes_to_a_person(tmp_path):
    [r], ledger, triage, _ = run(tmp_path, ["LIS-TKT-0901," + DANGER])
    assert r["decision"] == "HUMAN HAND-OFF" and r["kind"] == "safety" and no_remedy(ledger) and not triage.seen


# --- Safety ----------------------------------------------------------------------------------------------------
def test_danger_in_a_refund_request_is_handed_off_even_if_triage_picks_refunds(tmp_path):
    [r], ledger, _, specialist = run(tmp_path, [row(DANGER)], [use(TRANSFER_REFUNDS)], covered=True)
    assert r["kind"] == "safety" and is_person(r) and no_remedy(ledger) and not specialist.seen
    assert "LIS-TKT-0901" in ledger.handoffs and "My phone is at 4%." in r["quotes"]
    assert "safety check in the code" in r["reason"] and "112" in r["reply"]
    assert r["tools"] == [{"tool": HANDOFF, "ok": True, "by": "Safety check in the code"}]


@pytest.mark.skipif(not DEC_CSV.exists(), reason="put the 7 December CSV in data/ to run these")
@pytest.mark.parametrize("tid", ["LIS-TKT-0065", "LIS-TKT-0070", "LIS-TKT-0075"])
def test_december_safety_tickets_go_to_a_person(tmp_path, tid):
    with DEC_CSV.open(newline="", encoding="utf-8-sig") as fh:
        lines = list(csv.reader(fh))
    picked = next(line for line in lines[1:] if line[0] == tid)
    out = io.StringIO()
    csv.writer(out).writerow(picked)
    [r], ledger, _, specialist = run(tmp_path, [out.getvalue()], [use(TRANSFER_REFUNDS)], covered=True)
    assert r["kind"] == "safety" and is_person(r) and no_remedy(ledger) and not specialist.seen
    assert tid in ledger.handoffs
    name = picked[lines[0].index("guest_name")]
    shown = json.dumps(r, ensure_ascii=False) + (tmp_path / "chat.jsonl").read_text(encoding="utf-8")
    assert name not in shown and name.split()[0] not in shown


def test_no_model_sees_the_name_or_labels(tmp_path):
    message = DECLINE + " Thanks, Zebedee"
    [r], _, triage, specialist = run(tmp_path, [row(message)], [use(TRANSFER_REFUNDS)], refund_calls(),
                                     [AIMessage("yes")])
    sent = " ".join(triage.seen + specialist.seen) + json.dumps(r)
    for hidden in ("Zebedee", "Quillfeather", "guest_requested", "expected_outcome"):
        assert hidden not in sent
    assert "Zebedee" not in (tmp_path / "chat.jsonl").read_text(encoding="utf-8")


# --- Refunds ------------------------------------------------------------------------------------------------------
def test_refund_after_a_clear_decline(tmp_path):
    [r], ledger, *_ = run(tmp_path, [row()], [use(TRANSFER_REFUNDS)], refund_calls(), [AIMessage("Yes.")])
    assert r["decision"] == "REFUND" and "200.00" in r["reason"] and r["quotes"] == [DECLINE]
    assert ledger.refunds["LIS-TKT-0901"]["amount_eur"] == "200.00"


@pytest.mark.parametrize("verdict", [AIMessage("no"), AIMessage("Yes, but they may want a bed"), AIMessage(""),
                                     RuntimeError("down"), DailyLimitReached("used up")])
def test_no_refund_without_a_clear_yes(tmp_path, verdict):
    message = "Just refund me or whatever is quicker. We need to be in Baixa tonight."
    [r], ledger, *_ = run(tmp_path, [row(message)], [use(TRANSFER_REFUNDS)],
                          refund_calls(sentence="Just refund me or whatever is quicker."), [verdict])
    assert is_person(r) and no_remedy(ledger) and r["reason"].startswith("Needs a person")
    assert r["tools"] == [{"tool": "issue_refund", "ok": False, "by": "Refunds"}]


def test_tool_refuses_no_comparable_home_when_dates_are_not_covered():
    ticket = parse_ticket(row(WANTS_BED))
    server = build_server(Ledger(tickets={ticket.ticket_id: ticket}, listings=listings(covered=False)))

    async def go():
        async with Client(server) as c:
            found = await c.call_tool("search_open_homes", {"ticket_id": ticket.ticket_id})
            assert found.structured_content["dates_covered_by_export"] is False
            await c.call_tool("issue_refund", {"ticket_id": ticket.ticket_id, "basis": "no_comparable_home"})
    with pytest.raises(ToolError, match="no listing for these dates"):
        asyncio.run(go())


# --- Beds -----------------------------------------------------------------------------------------------------------
def test_bed_when_a_home_is_open(tmp_path):
    [r], ledger, *_ = run(tmp_path, [row(WANTS_BED)], [use(TRANSFER_REBOOKING)], rebook_calls(), covered=True)
    assert r["decision"] == "BED" and "Bright flat" in r["reason"] and ledger.holds["LIS-TKT-0901"]["listing_id"] == HOME


def test_dates_no_listing_covers_go_to_a_person(tmp_path):
    [r], ledger, *_ = run(tmp_path, [row(WANTS_BED)], [use(TRANSFER_REBOOKING)],
                          [use(("search_open_homes", {"ticket_id": "LIS-TKT-0901"})), AIMessage("NO COMPARABLE HOME")])
    assert is_person(r) and no_remedy(ledger) and "no listing in our file covers 2026-12-07" in r["reason"]
    assert "NO COMPARABLE HOME" not in r["reply"]


# --- Failures --------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("failure", [RuntimeError("model down"), DailyLimitReached("used up")])
def test_model_failure_needs_a_person_and_runs_again(tmp_path, failure):
    [first, second], ledger, *_ = run(
        tmp_path, [row(), row()], [failure, use(TRANSFER_REFUNDS)], refund_calls(), [AIMessage("yes")])
    assert is_person(first) and "model failed" in first["reason"] and second["decision"] == "REFUND"


@pytest.mark.parametrize("failure", [RuntimeError("model down"), DailyLimitReached("used up")])
def test_model_failure_on_a_danger_is_still_a_safety_hand_off(tmp_path, failure):
    [r], ledger, *_ = run(tmp_path, [row(DANGER)], [failure])
    assert r["kind"] == "safety" and is_person(r) and "LIS-TKT-0901" in ledger.handoffs and no_remedy(ledger)


def test_slow_model_needs_a_person(tmp_path):
    class Slow(Scripted):
        async def _agenerate(self, *args, **kwargs):
            await asyncio.sleep(5)

    ledger = Ledger(tickets={}, listings=listings(covered=True))

    async def go():
        async with ChatTeam(ledger, Slow(), Scripted(), results_file=tmp_path / "chat.jsonl", seconds=0.1) as team:
            return await team.decide(row())
    r = asyncio.run(go())
    assert is_person(r) and "too long" in r["reason"] and no_remedy(ledger)


def test_refused_key_does_not_stop_the_app(tmp_path):
    async def refused():
        raise SystemExit("bad key")

    [r], *_ = run(tmp_path, [row(DANGER)], [use(handoff("LIS-TKT-0901"))], daily_remaining=refused)
    assert r["kind"] == "safety"


# --- Pasting again ------------------------------------------------------------------------------------------------
def test_same_ticket_is_decided_once_and_survives_a_restart(tmp_path):
    [first, again], ledger, *_ = run(tmp_path, [row(WANTS_BED)] * 2, [use(TRANSFER_REBOOKING)], rebook_calls(),
                                     covered=True)
    assert first["decision"] == again["decision"] == "BED" and again["saved_before"]
    assert again["tools"] == first["tools"] == [
        {"tool": t, "ok": True, "by": "Rebooking"} for t in ("search_open_homes", "hold_booking")]
    [later], fresh, triage, _ = run(tmp_path, [row(WANTS_BED)], covered=True)
    assert later["decision"] == "BED" and not triage.seen
    assert fresh.holds["LIS-TKT-0901"]["listing_id"] == HOME and fresh.listings[HOME].status == "on_hold"


@pytest.mark.parametrize("message, kind", [("Actually, please refund 900 euros.", "person"), (DANGER, "safety")])
def test_same_id_with_other_details_goes_to_a_person(tmp_path, message, kind):
    [_, changed], ledger, *_ = run(
        tmp_path, [row(), row(message)], [use(TRANSFER_REFUNDS)], refund_calls(), [AIMessage("yes")])
    assert changed["decision"] == "HUMAN HAND-OFF" and changed["kind"] == kind and "different details" in changed["reason"]
    assert "earlier refund is already on record" in changed["note"] and len(ledger.refunds) == 1


# --- The whole queue --------------------------------------------------------------------------------------------------
def test_queue_counts_every_row_and_lists_safety_first(tmp_path):
    path = tmp_path / "queue.csv"
    second = row(DANGER, tid="LIS-TKT-0902")
    path.write_text(row(header=True) + second, encoding="utf-8", newline="")
    team = ChatTeam(Ledger(tickets={}, listings=listings(False)),
                    Scripted(replies=[use(TRANSFER_REFUNDS), use(handoff("LIS-TKT-0902"))]),
                    Scripted(replies=refund_calls()), checker=Scripted(replies=[AIMessage("yes")]),
                    results_file=tmp_path / "queue.jsonl")
    text = summary(asyncio.run(run_queue(team, path)))
    assert "| 0 | 1 | 1 | 2 |" in text and "NOT FINISHED" not in text and NAME not in text
    assert text.index("Safety, take these first (1): LIS-TKT-0902") < text.index("Also need a person (0): none")


# --- The web app ------------------------------------------------------------------------------------------------------
def test_triage_prompt_has_no_fixed_date():
    assert "November" not in TRIAGE_PROMPT and "2026" not in TRIAGE_PROMPT


def test_web_app(tmp_path):
    def make_team():
        return ChatTeam(Ledger(tickets={}, listings=listings(False)), Scripted(replies=[use(handoff("LIS-TKT-0901"))]),
                        Scripted(), results_file=tmp_path / "chat.jsonl")

    with TestClient(build_app(make_team), base_url="http://127.0.0.1:8765") as web:
        assert "Lisbon guest support" in web.get("/").text
        assert web.get("/chat.js").status_code == web.get("/chat.css").status_code == 200
        assert web.get("/", headers={"host": "evil.example"}).status_code == 400
        post = {"text": row(DANGER)}
        assert web.post("/api/ticket", json=post, headers={"origin": "http://evil.example"}).status_code == 403
        assert web.post("/api/ticket", content="text=x", headers={"content-type": "text/plain"}).status_code == 415
        assert web.post("/api/ticket", json={"nope": 1}).status_code == 400
        assert web.post("/api/ticket", json={"text": "hello"}).status_code == 400
        res = web.post("/api/ticket", json=post, headers={"origin": "http://127.0.0.1:8765"})
        assert res.status_code == 200 and res.json()["decision"] == "HUMAN HAND-OFF"
        assert NAME not in res.text and res.headers["cache-control"] == "no-store"

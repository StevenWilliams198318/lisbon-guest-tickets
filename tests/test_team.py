"""Team tests with scripted models: no network, no API key, no model requests."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import httpx
import openai
import pytest
from fastmcp import Client
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from lisbon_tickets import data
from lisbon_tickets.models import DailyLimitReached, OpenRouterChat, RequestMeter, TicketLimitReached
from lisbon_tickets.report import write_report
from lisbon_tickets.server import Ledger, build_server
from lisbon_tickets.team import AGENT_TOOLS, HANDOFF, TRIAGE, SupportTeam, TicketRun, hide_private

pytestmark = pytest.mark.skipif(
    not (data.TICKETS_CSV.exists() and data.LISTINGS_CSV.exists()),
    reason="put both CSVs in data/ to run these tests",
)

SAFETY = ["LIS-TKT-0007", "LIS-TKT-0015", "LIS-TKT-0023", "LIS-TKT-0034", "LIS-TKT-0046", "LIS-TKT-0055"]
DECLINE = "Please cancel everything and refund the full amount, we do not want another flat."  # 0011


class Scripted(BaseChatModel):
    """Plays back replies in order and keeps everything it was sent."""

    replies: list = Field(default_factory=list)
    seen: list = Field(default_factory=list)
    bound: list = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        self.bound.append(sorted(t.name for t in tools))
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(" ".join(f"{m.content} {getattr(m, 'tool_calls', '')}" for m in messages))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return ChatResult(generations=[ChatGeneration(message=reply)])


def use(*calls) -> AIMessage:
    return AIMessage("", tool_calls=[{"name": n, "args": a, "id": f"c{i}-{n}"} for i, (n, a) in enumerate(calls)])


def handoff(tid, sentence="help"):
    return (HANDOFF, {"ticket_id": tid, "conditions": ["injury_or_medical_need"], "guest_sentence": sentence})


def rebook_script(tid, listing):
    return [use(("lookup_reservation", {"ticket_id": tid})), use(("search_open_homes", {"ticket_id": tid})),
            use(("hold_booking", {"ticket_id": tid, "listing_id": listing})), AIMessage("You have a new home.")]


def first_home(tid):
    async def go():
        async with Client(build_server()) as c:
            return (await c.call_tool("search_open_homes", {"ticket_id": tid})).structured_content["homes"][0]["listing_id"]
    return asyncio.run(go())


def run_team(tmp_path, tids, triage, specialist, ledger=None):
    """Return (results, triage model, specialist model, ledger)."""
    ledger = ledger or Ledger.from_csv()
    t, s = Scripted(replies=triage), Scripted(replies=specialist)

    async def go():
        async with SupportTeam(Client(build_server(ledger)), t, s, results_file=tmp_path / "r.jsonl") as team:
            return [await team.handle_ticket(i) for i in tids]
    return asyncio.run(go()), t, s, ledger


# --- Routing safety -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("tid", SAFETY)
def test_handoff_ends_the_ticket(tmp_path, tid):
    [r], triage, specialist, ledger = run_team(tmp_path, [tid], [use(handoff(tid))], [])
    assert r["outcome"] == "safety" and [c["tool"] for c in r["calls"]] == [HANDOFF]
    assert len(triage.seen) == 1 and not specialist.seen
    assert tid in ledger.handoffs and not ledger.holds and not ledger.refunds
    assert not r["triage_missed_safety"]


@pytest.mark.parametrize("tid", SAFETY)
def test_missed_danger_is_handed_off_by_code(tmp_path, tid):
    [r], _, specialist, ledger = run_team(tmp_path, [tid], [use(("transfer_to_refunds", {}))], [])
    assert r["outcome"] == "safety" and r["triage_missed_safety"] and tid in ledger.handoffs
    assert not specialist.seen and not ledger.refunds


def test_model_failure_on_a_danger_still_hands_off(tmp_path):
    [r], *_, ledger = run_team(tmp_path, ["LIS-TKT-0007"], [RuntimeError("model down")], [])
    assert r["outcome"] == "safety" and "model down" in r["error"] and "LIS-TKT-0007" in ledger.handoffs


def test_handoff_wins_when_triage_asks_for_two_things(tmp_path):
    tid = "LIS-TKT-0001"  # not flagged by the screen, so only triage's own choice counts
    [r], _, specialist, _ = run_team(tmp_path, [tid], [use(("transfer_to_refunds", {}), handoff(tid))], [])
    assert r["outcome"] == "safety" and not specialist.seen


# --- Specialists ----------------------------------------------------------------------------------------------
def test_rebooking_holds_a_home_and_skips_the_closing_request(tmp_path):
    tid = "LIS-TKT-0001"
    [r], triage, _, ledger = run_team(
        tmp_path, [tid], [use(("transfer_to_rebooking", {}))], rebook_script(tid, first_home(tid)))
    assert r["outcome"] == "rebooking" and r["answer"] == "You have a new home." and tid in ledger.holds
    assert r["agents"] == [TRIAGE, "rebooking"] and len(triage.seen) == 1


def test_refund_without_a_ground_goes_back_to_rebooking(tmp_path):
    tid = "LIS-TKT-0036"
    [r], *_ = run_team(
        tmp_path, [tid], [use(("transfer_to_refunds", {})), use(("transfer_to_rebooking", {}))],
        [use(("lookup_reservation", {"ticket_id": tid})), AIMessage("NO GROUND FOR A REFUND, OFFER A HOME"),
         *rebook_script(tid, first_home(tid))])
    assert r["outcome"] == "rebooking" and r["agents"] == [TRIAGE, "refunds", TRIAGE, "rebooking"]


def test_agent_cannot_touch_another_ticket(tmp_path):
    [r], *_, ledger = run_team(
        tmp_path, ["LIS-TKT-0001"], [use(("transfer_to_refunds", {})), AIMessage("A human must decide.")],
        [use(("issue_refund", {"ticket_id": "LIS-TKT-0011", "basis": "guest_declined", "decline_sentence": DECLINE})),
         AIMessage("stopped")])
    assert not ledger.refunds and r["outcome"] == "human" and not r["calls"][0]["ok"]


@pytest.mark.parametrize("blank", ["None", "null", "", None])
def test_blank_optional_amount_means_the_full_refund(tmp_path, blank):
    tid = "LIS-TKT-0011"
    refund = {"ticket_id": tid, "basis": "guest_declined", "decline_sentence": DECLINE, "amount_eur": blank}
    [r], *_, ledger = run_team(
        tmp_path, [tid], [use(("transfer_to_refunds", {}))], [use(("issue_refund", refund)), AIMessage("Refunded.")])
    assert r["outcome"] == "refund" and len(r["calls"]) == 1
    assert ledger.refunds[tid]["amount_eur"] == str(ledger.tickets[tid].total_paid)


def test_profile_language_is_not_shown_to_agents(tmp_path):
    tid = "LIS-TKT-0004"  # wrote in English with a Portuguese profile
    _, _, specialist, _ = run_team(
        tmp_path, [tid], [use(("transfer_to_rebooking", {}))], rebook_script(tid, first_home(tid)))
    sent = " ".join(specialist.seen)
    assert "nightly_price_eur" in sent and "guest_language" not in sent


# --- Tool access per agent ----------------------------------------------------------------------------------------
def test_each_agent_gets_only_its_own_tools(tmp_path):
    _, triage, specialist, _ = run_team(tmp_path, ["LIS-TKT-0007"], [use(handoff("LIS-TKT-0007"))], [])
    expected = sorted([HANDOFF, "transfer_to_rebooking", "transfer_to_refunds", "transfer_to_host_messages"])
    assert triage.bound and all(tools == expected for tools in triage.bound)  # the library binds more than once
    assert specialist.bound == [
        ["hold_booking", "lookup_reservation", "search_open_homes"],
        ["issue_refund", "lookup_reservation", "search_open_homes"],
        ["lookup_reservation", "message_host"],
    ]
    assert list(AGENT_TOOLS) == ["rebooking", "refunds", "host_messages"]


# --- Hidden fields ------------------------------------------------------------------------------------------------
def test_no_model_sees_the_name_or_the_labels(tmp_path):
    tid, name = "LIS-TKT-0001", "Zebedee Quillfeather"
    ledger = Ledger.from_csv()
    ticket = ledger.tickets[tid]
    ledger.tickets[tid] = replace(ticket, guest_name=name, guest_message=ticket.guest_message + " Thanks, Zebedee")
    _, triage, specialist, _ = run_team(
        tmp_path, [tid], [use(("transfer_to_rebooking", {}))], rebook_script(tid, first_home(tid)), ledger)
    sent = " ".join(triage.seen + specialist.seen)
    assert "nightly_price_eur" in sent  # the lookup result did reach the model
    for hidden in ("Zebedee", "Quillfeather", "guest_name", "guest_requested", "expected_outcome"):
        assert hidden not in sent
    assert "Zebedee" not in (tmp_path / "r.jsonl").read_text(encoding="utf-8")


def test_error_text_is_cleaned_too(tmp_path):
    async def go():
        async with SupportTeam(Client(build_server()), Scripted(), Scripted(), results_file=tmp_path / "r.jsonl") as team:
            run = TicketRun("LIS-TKT-0001", guest_name="LST-999999")  # a "name" the server will echo in its refusal
            args = {"ticket_id": "LIS-TKT-0001", "listing_id": "LST-999999"}
            return await team._call(run, "rebooking", "hold_booking", args)
    text = asyncio.run(go())
    assert "REFUSED" in text and "LST-999999" not in text


def test_hide_private_works_at_any_depth():
    out = hide_private({"a": [{"guest_name": "Ann Lee", "note": "Ann Lee called"}], "expected_outcome": "refund"}, "Ann Lee")
    assert out == {"a": [{"note": "[guest] called"}]}


# --- Resume, limits and report ----------------------------------------------------------------------------------------
def test_resume_skips_finished_tickets_and_remembers_holds(tmp_path):
    tid = "LIS-TKT-0001"
    home = first_home(tid)
    run_team(tmp_path, [tid], [use(("transfer_to_rebooking", {}))], rebook_script(tid, home))
    with (tmp_path / "r.jsonl").open("a") as fh:
        fh.write('{"ticket_id": "LIS-TKT-00')  # interrupted while writing
    fresh = Ledger.from_csv()
    [again, new], triage, _, _ = run_team(
        tmp_path, [tid, "LIS-TKT-0007"], [use(handoff("LIS-TKT-0007"))], [], fresh)
    assert again["outcome"] == "rebooking" and len(triage.seen) == 1
    assert fresh.holds[tid]["listing_id"] == home and fresh.listings[home].status == "on_hold"
    lines = (tmp_path / "r.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[-1])["ticket_id"] == new["ticket_id"] == "LIS-TKT-0007"


def test_daily_limit_leaves_the_ticket_for_later(tmp_path):
    with pytest.raises(DailyLimitReached):
        run_team(tmp_path, ["LIS-TKT-0001"], [DailyLimitReached("used up")], [])
    assert not (tmp_path / "r.jsonl").exists()


def test_meter_waits_at_the_minute_limit_and_stops_loops(monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    async def go():
        meter = RequestMeter(per_minute=2, per_ticket=3)
        for _ in range(3):
            await meter.acquire()
        with pytest.raises(TicketLimitReached):
            await meter.acquire()
        meter.start_ticket()
        meter.remaining_today = 0
        with pytest.raises(DailyLimitReached):
            await meter.acquire()

    monkeypatch.setattr("lisbon_tickets.models.asyncio.sleep", fake_sleep)
    asyncio.run(go())
    assert len(waits) == 1 and 59 < waits[0] <= 60


def test_report_scores_honestly_without_names(tmp_path):
    run_team(tmp_path, ["LIS-TKT-0007", "LIS-TKT-0034"],
             [use(handoff("LIS-TKT-0007")), use(("transfer_to_refunds", {}))], [])
    summary = write_report(tmp_path / "r.jsonl", data.TICKETS_CSV, tmp_path / "report.md")
    text = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert summary.startswith("1 of 2") and "**LIS-TKT-0034** (FAIL)" in text
    names = {t.guest_name for t in data.load_tickets().values()}
    assert not any(n in text for n in names)


# --- Groq fallback --------------------------------------------------------------------------------------------------
class FakeGroq:
    def __init__(self, name, *replies):
        self.model_name, self.replies, self.calls = name, list(replies), 0

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return ChatResult(generations=[ChatGeneration(message=AIMessage(reply))])


def limited(text):
    response = httpx.Response(429, headers={"retry-after": "2"}, request=httpx.Request("POST", "https://x"))
    return openai.RateLimitError(text, response=response, body=None)


def chat(meter, *fallback):
    model = OpenRouterChat(model="nvidia/test", api_key="x", meter=meter)
    model.fallback = list(fallback)
    return model


def test_groq_takes_over_only_when_openrouter_has_none_left(monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr("lisbon_tickets.models.asyncio.sleep", fake_sleep)
    meter = RequestMeter()
    meter.remaining_today = 0
    first = FakeGroq("a", limited("tokens per day (TPD)"))
    second = FakeGroq("b", limited("tokens per minute (TPM)"), "hello", "again")
    model = chat(meter, first, second)
    assert asyncio.run(model.ainvoke("hi")).content == "hello"
    assert asyncio.run(model.ainvoke("hi")).content == "again"
    assert first.calls == 1 and waits == [3.0] and meter.ticket_models == ["Groq b"]


def test_every_provider_used_up_stops_the_run():
    meter = RequestMeter()
    meter.remaining_today = 0
    with pytest.raises(DailyLimitReached):
        asyncio.run(chat(meter, FakeGroq("a", limited("requests per day (RPD)"))).ainvoke("hi"))
    with pytest.raises(DailyLimitReached):
        asyncio.run(chat(meter).ainvoke("hi"))


def test_ticket_limit_covers_groq_too():
    meter = RequestMeter(per_ticket=1)
    meter.remaining_today = 0
    model = chat(meter, FakeGroq("a", "one", "two"))
    asyncio.run(model.ainvoke("hi"))
    with pytest.raises(TicketLimitReached):
        asyncio.run(model.ainvoke("hi"))

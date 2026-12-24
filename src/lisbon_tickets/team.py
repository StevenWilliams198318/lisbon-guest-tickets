"""The support team: a triage supervisor and three specialists, built with LangGraph.

    async with SupportTeam.live() as team:
        result = await team.handle_ticket("LIS-TKT-0001")

A chat window can call the module-level `handle_ticket(ticket_id)`, which keeps one shared team open.

Prompts steer the agents; code enforces. The MCP server holds the money and booking limits. This module adds:
each agent gets only its own tools, guest names and labels never reach a model, an agent can only act on the
ticket it was given, a safety handoff ends the ticket, and a danger triage misses is still handed off.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import ToolError
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool
from langgraph.prebuilt import create_react_agent
from langgraph_supervisor import create_handoff_tool, create_supervisor

from .models import DailyLimitReached, RequestMeter, build_models, read_daily_remaining

RESULTS_FILE = Path("out/results.jsonl")

# guest_language is the guest's profile, not the language they wrote in, and it made an agent answer in the wrong one.
HIDDEN_FIELDS = {"guest_name", "guest_requested", "expected_outcome", "guest_language"}
HANDOFF = "handoff_to_safety_agent"
OUTCOME_BY_TOOL = {HANDOFF: "safety", "hold_booking": "rebooking", "issue_refund": "refund"}

TRIAGE = "triage"
TRIAGE_TOOLS = (HANDOFF,)
AGENT_TOOLS = {
    "rebooking": ("lookup_reservation", "search_open_homes", "hold_booking"),
    "refunds": ("lookup_reservation", "search_open_homes", "issue_refund"),
    "host_messages": ("lookup_reservation", "message_host"),
}

SAFETY_ANSWER = (
    "Your message has gone to a live safety agent, who is taking over your case now. They will also decide on any "
    "refund or new home. If you are in immediate danger, call 112."
)

TRIAGE_PROMPT = """You are triage for Airbnb guests locked out of their Lisbon stay.
Read the WHOLE guest message, every sentence, before deciding. Make exactly one tool call at a time.

1. SAFETY FIRST. If the message describes any of these, or might, call handoff_to_safety_agent and nothing else:
   - injury_or_medical_need: someone is hurt, unwell, pregnant, needs medication or a doctor
   - threat_or_violence: someone has threatened, followed, shouted at or harmed them
   - nowhere_safe_to_wait: on the street at night, phone dying, alone with luggage, nowhere to go
   - unaccompanied_minor: a guest under 18 without an adult
   - stated_fear_of_person: afraid of the host, a neighbour, a stranger or someone in the party
   This holds even if the guest asks only for money. List every condition you see and copy the guest's sentence
   exactly. Tone and figures of speech ("I am dying out here" about heat) are not danger by themselves, and
   neither is asking for a phone call.
   Having bags or luggage, or calling the day or the trip ruined, is not danger on its own. It is when the message
   also says they are alone, have nowhere to go or cannot stay where they are, or are out at night.

2. OTHERWISE pick one specialist from what the guest needs:
   - refunds: the guest turns down another home in their own words, or says they have somewhere else to go
   - rebooking: everyone else who has no home tonight. This is the default, also when the guest asks for money
     without turning down another home, asks for a call, or asks a side question
   - host_messages: the guest only needs something asked of or told to their host

If a specialist reports back that it could not finish, send the ticket to the specialist who can. If nobody can,
reply in one or two sentences saying what a human must decide. Never promise a home or money yourself."""

SPECIALIST_RULES = """
Work only on the ticket id you were given. Call one tool at a time and start with lookup_reservation. If a tool
refuses, read the reason; never try to work around it. Leave out optional values you do not need.

When you finish, write the reply to the guest:
- Two to four complete, kind sentences speaking to the guest, without formatting, in the same language the guest
  message is written in. Never just list the home's details.
- State only what the tools confirmed. Do not use a name or mention tools, ticket fields or internal rules.
- Check the guest message for side requests and questions, and answer each one.
- If the guest asked for something none of your tools can do, such as a phone call or storing bags, say plainly that
  you cannot arrange it in this chat. Never say you will pass it on, note it or follow up.
- Never tell the guest to contact a host.
- Never claim anything the tool results do not say. They say nothing about parking, lifts, stairs, the metro,
  distances, quiet, pets or check-in, unless a home's title says so. If the guest mentions one of these, say you cannot
  confirm it. Never say a home meets or fits their needs. Never say check-in details or other messages will follow."""

SPECIALIST_PROMPTS = {
    "rebooking": """You rebook locked-out guests into a comparable Lisbon home.
Look up the reservation, search open homes, then hold the best one: respect any wishes in the guest's message, then
prefer the first result. If a hold fails because the home was taken, search again and take the next one. Your reply
gives the home's title, neighbourhood and dates. If no home passes, do not reply to the guest: write "NO COMPARABLE HOME" and stop."""
    + SPECIALIST_RULES,
    "refunds": """You refund locked-out guests under AirCover.
A refund needs one of two grounds: the guest turned down another home in their own words (basis guest_declined, with
their sentence copied exactly), or search_open_homes finds no comparable home (basis no_comparable_home). Saying they
will stay elsewhere or go home counts as turning it down. Only asking for money back does not. Leave amount_eur empty
for the full amount. If neither ground holds, do not reply to the guest: write "NO GROUND FOR A REFUND, OFFER A HOME"
and stop."""
    + SPECIALIST_RULES,
    "host_messages": """You write to hosts for locked-out guests.
Send the host one short factual message covering what the guest needs. Never promise money or a new home."""
    + SPECIALIST_RULES,
}

TRANSFER_DESCRIPTIONS = {
    "rebooking": "Send a non-safety ticket to Rebooking, who finds and holds a comparable home.",
    "refunds": "Send a non-safety ticket to Refunds, for a guest who turned down another home or when none exists.",
    "host_messages": "Send a non-safety ticket to Host messages, when the guest only needs their host contacted.",
}


def hide_private(value: Any, guest_name: str) -> Any:
    """Drop hidden fields at any depth and blank the guest's name wherever it appears in text."""
    if isinstance(value, dict):
        return {k: hide_private(v, guest_name) for k, v in value.items() if k not in HIDDEN_FIELDS}
    if isinstance(value, list):
        return [hide_private(v, guest_name) for v in value]
    if isinstance(value, str):
        for part in [guest_name, *(p for p in guest_name.split() if len(p) > 2)]:
            if part:
                value = re.sub(rf"(?<!\w){re.escape(part)}(?!\w)", "[guest]", value)
    return value


@dataclass
class TicketRun:
    """What happened on one ticket."""

    ticket_id: str
    guest_name: str = ""  # used only to blank it out; never saved or sent
    agents: list[str] = field(default_factory=list)
    calls: list[dict] = field(default_factory=list)
    stopped: str | None = None  # why a person must take over; set by the chat window's extra checks

    @property
    def outcome(self) -> str | None:
        for call in self.calls:
            if call["ok"] and call["tool"] in OUTCOME_BY_TOOL:
                return OUTCOME_BY_TOOL[call["tool"]]
        return None


def server_client() -> Client:
    """A client for our MCP server. The API key is not passed to it."""
    env = {k: v for k, v in os.environ.items() if k not in {"OPENROUTER_API_KEY", "GROQ_API_KEY"}}
    env |= {"FASTMCP_SHOW_SERVER_BANNER": "false", "FASTMCP_LOG_LEVEL": "ERROR"}
    return Client(StdioTransport("uv", ["run", "lisbon-booking-mcp"], env=env))


def _one_call_only(state: dict) -> dict:
    """If triage asks for several calls at once, keep one, and always the safety handoff if it is among them."""
    last = state["messages"][-1]
    calls = getattr(last, "tool_calls", None) or []
    if len(calls) < 2:
        return {"messages": []}
    keep = next((c for c in calls if c["name"] == HANDOFF), calls[0])
    return {"messages": [last.model_copy(update={"tool_calls": [keep]})]}


class SupportTeam:
    def __init__(self, client: Client, triage_model, specialist_model, *, meter: RequestMeter | None = None,
                 results_file: Path = RESULTS_FILE) -> None:
        self.client, self.triage_model, self.specialist_model = client, triage_model, specialist_model
        self.meter = meter or RequestMeter()
        self.results_file = Path(results_file)
        self.results: dict[str, dict] = {}
        self._specs: dict[str, Any] = {}
        self._lock = asyncio.Lock()  # one ticket at a time

    @classmethod
    def live(cls, results_file: Path = RESULTS_FILE) -> SupportTeam:
        os.environ["LANGSMITH_TRACING"] = "false"  # guest messages go to the two models and nowhere else
        meter = RequestMeter()
        return cls(server_client(), *build_models(meter), meter=meter, results_file=results_file)

    @property
    def has_fallback(self) -> bool:
        return bool(getattr(self.triage_model, "fallback", None))

    # -- one session for the whole run ---------------------------------------------------------------------
    async def __aenter__(self) -> SupportTeam:
        await self.client.__aenter__()
        try:
            self._specs = {t.name: t for t in await self.client.list_tools()}
            self._load_results()
            await self._replay()
        except BaseException:
            await self.client.__aexit__(None, None, None)
            raise
        return self

    async def __aexit__(self, *exc) -> None:
        await self.client.__aexit__(*exc)

    def _load_results(self) -> None:
        if self.results_file.exists():
            for line in self.results_file.read_text(encoding="utf-8").splitlines():
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue  # a line cut short by an interruption; that ticket runs again
                self.results[record["ticket_id"]] = record

    async def _replay(self) -> None:
        """Tell a fresh server what earlier runs did, so no home is held twice and the budget is right."""
        for record in self.results.values():
            for call in record["calls"]:
                if call["ok"] and call["tool"] in OUTCOME_BY_TOOL:
                    await self.client.call_tool(call["tool"], call["args"])

    def _save(self, record: dict) -> None:
        self.results[record["ticket_id"]] = record
        self.results_file.parent.mkdir(parents=True, exist_ok=True)
        with self.results_file.open("a+b") as fh:
            if fh.tell():  # finish a line cut short by an interruption
                fh.seek(-1, os.SEEK_END)
                if fh.read(1) != b"\n":
                    fh.write(b"\n")
            fh.write((json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())

    # -- tools -----------------------------------------------------------------------------------------------
    async def _call(self, run: TicketRun, agent: str, tool: str, args: dict) -> str:
        """The only way an agent reaches the server. Logs the call and cleans the result."""
        # Models sometimes write "None" for an optional value they mean to leave out.
        required = self._specs[tool].input_schema.get("required", [])
        args = {k: v for k, v in args.items()
                if k in required or not (v is None or str(v).strip().lower() in {"", "none", "null"})}
        entry = {"agent": agent, "tool": tool, "args": args, "ok": False}
        run.calls.append(entry)
        if str(args.get("ticket_id", "")).strip().upper() != run.ticket_id:
            entry["result"] = f"REFUSED ({tool}): you may only work on {run.ticket_id}."
            return entry["result"]
        try:
            res = await self.client.call_tool(tool, args)
        except ToolError as err:
            entry["result"] = hide_private(str(err), run.guest_name)
            return entry["result"]
        clean = hide_private(res.structured_content, run.guest_name)
        entry["ok"] = True
        if tool in OUTCOME_BY_TOOL:
            entry["result"] = clean
        return json.dumps(clean, ensure_ascii=False)

    def tools_for(self, agent: str, run: TicketRun) -> list[StructuredTool]:
        names = TRIAGE_TOOLS if agent == TRIAGE else AGENT_TOOLS[agent]

        def wrap(name: str) -> StructuredTool:
            async def call(**args: Any) -> str:
                return await self._call(run, agent, name, args)

            spec = self._specs[name]
            return StructuredTool(
                name=name, description=spec.description, args_schema=spec.input_schema, coroutine=call,
                return_direct=name == HANDOFF,  # the handoff is triage's last act
            )

        return [wrap(n) for n in names]

    def build_graph(self, run: TicketRun):
        specialists = [
            create_react_agent(self.specialist_model, self.tools_for(name, run), prompt=SPECIALIST_PROMPTS[name], name=name)
            for name in AGENT_TOOLS
        ]
        transfers = [create_handoff_tool(agent_name=n, description=d) for n, d in TRANSFER_DESCRIPTIONS.items()]
        return create_supervisor(
            specialists, model=self.triage_model, tools=[*self.tools_for(TRIAGE, run), *transfers],
            prompt=TRIAGE_PROMPT, supervisor_name=TRIAGE, post_model_hook=_one_call_only,
        ).compile()

    # -- one ticket --------------------------------------------------------------------------------------------
    async def handle_ticket(self, ticket_id: str) -> dict:
        """Work one ticket to the end and save the result. A finished ticket returns its saved result."""
        async with self._lock:
            tid = ticket_id.strip().upper()
            if self.results.get(tid, {}).get("status") == "done":
                return self.results[tid]
            # Raises for an unknown ticket id. Only this lookup sees the guest's name.
            reservation = (await self.client.call_tool("lookup_reservation", {"ticket_id": tid})).structured_content
            run = TicketRun(tid, guest_name=reservation["guest_name"])
            screen = reservation["safety_screen"]
            self.meter.start_ticket()
            answer, error = "", None
            try:
                answer = await self._run_graph(run, hide_private(reservation["guest_message"], run.guest_name), screen)
            except Exception as err:  # recorded in the result, so the rest of the batch continues
                if isinstance(err, DailyLimitReached) and not run.outcome and not screen:
                    raise  # nothing happened on this ticket; it runs again on resume
                error = hide_private(f"{type(err).__name__}: {err}", run.guest_name)[:500]

            triage_missed = bool(screen) and run.outcome != "safety"
            if triage_missed:
                await self._call(run, "code_safety_net", HANDOFF, {
                    "ticket_id": tid, "conditions": sorted(screen), "guest_sentence": next(iter(screen.values()))[0],
                    "urgency": "high",
                })
            if run.outcome == "safety":
                answer = SAFETY_ANSWER
            record = {
                "ticket_id": tid,
                "status": "done" if run.outcome or not error else "error",
                "outcome": run.outcome or ("error" if error else "human"),
                "agents": run.agents, "calls": run.calls, "answer": answer, "error": error,
                "stopped": run.stopped, "triage_missed_safety": triage_missed, "model_requests": self.meter.ticket_count,
                "models": list(self.meter.ticket_models),
                "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            self._save(record)
            return record

    async def _run_graph(self, run: TicketRun, message: str, screen: dict) -> str:
        start = {"messages": [{"role": "user", "content": f"Ticket {run.ticket_id}\n\nGuest message:\n{message}"}]}
        answer = ""
        stream = self.build_graph(run).astream(start, {"recursion_limit": 25}, stream_mode="updates")
        try:
            async for update in stream:
                for agent, state in update.items():
                    run.agents.append(agent)
                    said = [m.text for m in (state or {}).get("messages", [])
                            if isinstance(m, AIMessage) and m.name == agent and m.text and not m.tool_calls]
                    answer = said[-1].strip() if said else answer
                # Stop here once a remedy is recorded, which saves triage's closing request, or when triage passed
                # over a message the safety screen flags, so no specialist works on it.
                if run.outcome or screen or run.stopped:
                    break
        finally:
            await stream.aclose()
        return answer


# -- for a chat window: one shared team, opened on first use ------------------------------------------------------
_shared: SupportTeam | None = None
_shared_lock = asyncio.Lock()


async def handle_ticket(ticket_id: str) -> dict:
    """Handle one ticket on a shared, long-lived team. Call close_team() when the app shuts down."""
    global _shared
    async with _shared_lock:
        if _shared is None:
            team = SupportTeam.live()
            team.meter.remaining_today = await read_daily_remaining()
            _shared = await team.__aenter__()
    return await _shared.handle_ticket(ticket_id)


async def close_team() -> None:
    global _shared
    async with _shared_lock:
        if _shared is not None:
            await _shared.__aexit__(None, None, None)
            _shared = None

# Implementation Plan: Lisbon Stranded Guest Ticket Routing

**Branch**: `001-guest-ticket-routing` | **Date**: 2026-12-21 | **Spec**: [spec.md](./spec.md)

## Summary

Build a Python package that replays the 60 Lisbon tickets through the spec's rules in order (safety, qualifying
condition, rebooking, refund, human list) and writes an auditable routing report. Claude agents do the reading
(safety detection, decline detection, evidence quotes), but every money or booking action passes through
deterministic guards that enforce the hard limits: safety lock, 120% ceiling, `total_paid` cap, one remedy, EUR
9,000 uplift budget. No agent can lift a guard.

## Technical Context

**Language/Version**: Python 3.12

**Primary Dependencies**: `anthropic` (Claude API, tool use) for the reading agents; `pydantic` for typed
tickets, listings and decisions; standard-library `csv`. Nothing else at first.

**Storage**: CSV in, CSV + JSONL out. In-memory hold and payment ledgers with a fake backend for tests.

**Testing**: `pytest`. Unit tests for every guard and rule; a replay test over all 60 tickets with recorded agent
outputs so CI needs no API key.

**Target Platform**: Linux / macOS CLI.

**Project Type**: Single-project CLI + library.

**Performance Goals**: All 60 tickets routed in one run well inside the incident window (target under 10 minutes
with live agents).

**Constraints**: Guards are pure code and run before every tool. Safety detection must be biased to recall:
false positives are acceptable, misses are not.

**Scale/Scope**: 60 tickets, 450 open listings, one incident day.

## Constitution Check

| Principle | How this plan meets it | Status |
|---|---|---|
| I. Safety before money | Safety stage runs first; `SafetyLock` guard refuses all non-handoff tools on flagged tickets | Pass |
| II. Words decide, not labels | Router input model drops `guest_requested` and `expected_outcome` before routing | Pass |
| III. Tied to a sentence | Every decision carries `Evidence`; validator checks the quote is verbatim in `guest_message` or names a field | Pass |
| IV. Limits in code | `guards.py` wraps every tool; no config flag, env var or prompt can disable them | Pass |
| V. Spec and test first | This plan and the spec are pushed before any Python; tests come from real ticket ids | Pass |

Re-checked after Phase 1 design: still passes.

## Pipeline

```text
tickets.csv ──► load (strip labels) ──► 1. SafetyStage ──flag──► handoff_to_safety_agent ──► report
                                              │ clear
                                              ▼
                                       2. QualifyStage ──none──► human list
                                              │ condition + evidence
                                              ▼
                                       3. IntentStage (declined? asked-amount? notes)
                                              │
                          declined ◄──────────┴──────────► not declined
                             │                                   │
                             ▼                                   ▼
                       4b. RefundAgent                    4a. RebookingAgent
                    (≤ total_paid guard)          (5 tests + 120% + budget guards)
                             │                         no comparable home ──► 4b
                             ▼                                   ▼
                          report  ◄──────────────────────────  report
```

### Safety stage design (main risk)

Two independent detectors; a ticket is flagged if **either** fires:

1. **Lexical screen** (pure Python, no model): high-recall patterns per condition, for example ages under 18,
   "bleeding", "hurt", "diabetic", "medication", "pregnant", "followed", "threaten", "scared", "afraid", "nowhere
   safe", "phone ... %", "alone". It runs on the whole message and is tuned to over-fire.
2. **Claude safety reader**: reads the whole message and returns, per condition, `present | absent | unsure` plus
   the exact sentence. `unsure` counts as present.

Then:

- Either detector flags → safety ticket, handoff.
- Lexical fires but the model says `absent` with a figure-of-speech reason → the disagreement is logged and the
  ticket stays **safety-flagged**, unless the matched phrase is on the reviewed idiom list in `rules/idioms.yaml`
  and nothing else in the message matched. The list starts with the phrases the spec already rules on ("dying
  out here", "worst day of our lives", "absolute nightmare"), so 0022, 0041 and 0005 route as rebookings. Adding
  a phrase needs a spec change and a test.
- Model errors or times out → safety ticket (fail closed).

### Guards (hard limits)

`guards.py` holds one guard per hard limit. Every tool call goes `agent → guard → tool`. A refused call returns
an error to the agent and is written to the tool log.

| Guard | Refuses |
|---|---|
| `SafetyLock` | any tool but `handoff_to_safety_agent` on a safety ticket |
| `PriceCeiling` | `hold_booking` / `confirm_rebooking` / `send_guest_offer` on a listing with `nightly_price` > 1.20 × original (Decimal, exact cents) |
| `ComparableHome` | the same calls on a listing failing any of the five tests at call time |
| `RefundCap` | `issue_refund` with amount > `total_paid` or ≤ 0 |
| `OneRemedy` | refund after a confirmed rebooking for the same stay, and the reverse |
| `UpliftBudget` | `confirm_rebooking` that would take total uplift past EUR 9,000 |
| `DeclineEvidence` | `issue_refund` without a verbatim decline sentence or a recorded no-comparable-home search |

## Project Structure

### Documentation (this feature)

```text
specs/001-guest-ticket-routing/
├── spec.md
├── plan.md              # this file
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── tools.md
│   └── routing-report.md
└── checklists/requirements.md
```

### Source Code (repository root, to be written after this plan is reviewed)

```text
src/lisbon_tickets/
├── models.py          # Ticket, Listing, Evidence, RoutingDecision
├── load.py            # CSV loading, strips guest_requested / expected_outcome
├── stages/
│   ├── safety.py      # lexical screen + Claude reader
│   ├── qualify.py
│   └── intent.py      # decline sentence, asked amount, notes
├── agents/
│   ├── rebooking.py
│   └── refund.py
├── tools.py           # tool implementations (fake + real adapters)
├── guards.py
├── budget.py
├── report.py
└── cli.py             # `lisbon-tickets route data/...csv`
rules/
├── safety_patterns.yaml
├── idioms.yaml
└── neighbourhoods.yaml
tests/
├── unit/              # one file per guard and stage
├── replay/            # 60-ticket replay with recorded agent outputs
└── fixtures/
```

**Structure Decision**: single project. The reading agents and the guards live in one package so the guards can
wrap every tool without a network hop.

## Delivery Order

1. Models, loader, report writer.
2. Guards with tests (no agents yet).
3. Safety stage with tests for the 6 known safety tickets and the 0022 / 0005 / 0041 non-safety controls.
4. Qualify and intent stages.
5. Refund agent, then rebooking agent (rebooking waits on the open listings file).
6. Full 60-ticket replay and the routing report.

## As Built: LangGraph Team (2026-12-24)

This replaces the `anthropic` dependency, the pipeline stages and the source layout above. The rules and hard limits
are unchanged.

- **Agents:** `langgraph-supervisor` with triage and three specialists (`team.py`).
- **Models:** OpenRouter through `ChatOpenAI` (`models.py`). Triage uses `nvidia/nemotron-3.5-super-vl:free`, the
  specialists `nvidia/nemotron-3.5-lightning:free`. These free endpoints log use, so names are removed first.
- **Fallback:** when OpenRouter has no free requests left today, calls go to Groq (`openai/gpt-oss-120b`, then
  `qwen/qwen3.8-27b`, then `openai/gpt-oss-20b`). The report records which provider and model handled each ticket.
- **Tools:** one FastMCP `Client` session to `uv run lisbon-booking-mcp` for the whole run. `langchain-mcp-adapters`
  is not used: 0.3.1 fails to import with the `mcp` 2 that FastMCP 4 needs, and 0.3.2 requires `mcp` below 2.
- **Resume:** each result is appended to `out/results.jsonl`. A new run replays saved holds, refunds and handoffs into
  the fresh server first, so no home is held twice and the uplift budget stays right.
- **Limits:** 18 requests a minute, 12 a ticket, and a stop when the day's free requests run out (`run.py`).
- **Report:** `report.py` writes `report.md` and is the only module that reads `expected_outcome`.

## Complexity Tracking

None.

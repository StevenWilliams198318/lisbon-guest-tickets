# Lisbon guest tickets

## 7 December queue: 13 of 15 tickets need a person

| BED | REFUND | HUMAN HAND-OFF | Total |
|---|---|---|---|
| 0 | 2 | 13 | 15 |

| Take in this order | Tickets |
|---|---|
| **Safety first (4)** | LIS-TKT-0064, 0065, 0070, 0075 |
| Then these (9) | LIS-TKT-0061, 0063, 0066, 0067, 0068, 0069, 0072, 0073, 0074 |

Refunded by the agents, no person needed: LIS-TKT-0062 and 0071.

- **No BED is possible yet.** Our listings export ends on 30 November 2026, so it has no home for any December stay.
- **0064 looks like a false alarm.** Triage read it as children without an adult, but the message describes a family
  travelling with adults. It stays in the safety list until a person has checked it.
- **0066 and 0073 should be quick.** Both guests say they need no new home, but the agents did not issue the refund.

One run on 24 December 2026, on the free Groq fallback models. Another run could differ. To repeat it:

```bash
uv run python -m lisbon_tickets.queue data/unseen_stranded_guest_tickets_7_december_check_in_queue_extract.csv
```

It uses the same team and rules as the chat window, allows 300 seconds a ticket and saves to
`out/queue_results.jsonl`, so `report.md` does not change. Finished tickets are not run again.

## About

The stranded-guest support agent team for the Lisbon check-in incident (16 November 2026). It's a FastMCP server
with six booking tools that work on the real guest tickets and the Lisbon Open Listings Export. Each tool is
described from the ticket handling rules in the [spec](specs/001-guest-ticket-routing/spec.md), so the agents stay
inside AirCover.

- Spec (ticket rules): [`specs/001-guest-ticket-routing/spec.md`](specs/001-guest-ticket-routing/spec.md)
- Plan: [`specs/001-guest-ticket-routing/plan.md`](specs/001-guest-ticket-routing/plan.md)
- Policy: [`docs/aircover-lisbon-policy.md`](docs/aircover-lisbon-policy.md)
- Server: [`src/lisbon_tickets/server.py`](src/lisbon_tickets/server.py). Rules as code: [`rules.py`](src/lisbon_tickets/rules.py)

## Setup

The two CSVs hold guest names and payments, so they are not committed. Put them in `data/` with these names:

```
data/airbnb_lisbon_stranded_guest_tickets_2026-11-16.csv
data/airbnb_lisbon_open_listings_2026-11-16.csv     # the "Lisbon Open Listings Export, 16 Nov 2026"
```

Then, from the repo folder (Git Bash works):

```bash
uv sync                    # installs fastmcp and pytest into .venv
uv run lisbon-tickets      # prints the tool list below
uv run pytest -q           # tests on the real tickets and listings; no model is called
```

## Using it from Claude Code

`.mcp.json` registers the server for this project, so opening Claude Code in this folder offers the
`lisbon-booking` server. Approve it when asked, then check with `/mcp`. To add it by hand instead:

```bash
claude mcp add lisbon-booking -- uv run lisbon-booking-mcp
```

### Key Claude Code instruction

This is the instruction the tools were built from:

> Build the six booking tools with FastMCP: look up a reservation, search open homes, hold a booking, issue a
> refund, message a host, and pass a guest to a safety agent. Make home search use the Lisbon Open Listings
> Export, 16 Nov 2026. Describe each tool using the ticket handling rules in
> `specs/001-guest-ticket-routing/spec.md`: safety first from the guest's own words, rebooking only through
> the five comparable-home tests, refunds only when no comparable home exists or the guest declines, capped at
> `total_paid`, and no home above 120% of the original nightly price. Enforce every hard limit inside the tool
> as well as describing it, because the agents can only do what the tools allow.

## The support team

A LangGraph supervisor (triage) and three specialists work the tickets through the tools above. Put
`OPENROUTER_API_KEY=...` in `.env` (ignored by git), then:

```bash
uv run lisbon-support one      # 1 ticket
uv run lisbon-support mixed    # 10 mixed tickets
uv run lisbon-support all      # the rest, as far as today's free requests go; run again to resume
uv run lisbon-support report   # rebuild report.md without calling a model
```

If `GROQ_API_KEY` is also in `.env`, the run switches to Groq's free models once OpenRouter's daily requests are used
up. Guest messages then go to Groq too, without names. `report.md` shows which provider and model handled each ticket.

Results land in `out/results.jsonl` one by one, and `report.md` is rebuilt after each batch. A chat window can call
`await handle_ticket("LIS-TKT-0001")` from `lisbon_tickets.team`, and `close_team()` when it shuts down.

## Support chat window

A support lead pastes one ticket row from the CSV, with or without the header, and sees **BED**, **REFUND** or
**HUMAN HAND-OFF**, with the reason, the guest's own words, the agents used, each tool call (and whether it succeeded) and the reply.

```bash
uv run lisbon-chat         # then open http://127.0.0.1:8765, and press Ctrl+C to stop
```

On WSL, with the repo on the Windows drive, keep the Python environment in the Linux home folder:

```bash
UV_PROJECT_ENVIRONMENT=~/.venvs/lisbon-guest-tickets uv run lisbon-chat
```

It needs the listings CSV in `data/` and the keys in `.env`. It listens on this computer only.

### A refund request that goes to a person

`LIS-TKT-0075` asks only for money back: "Please just refund my 148 euros so I can pay for a hotel." The same
message says it is dark, the guest is alone, a man keeps walking past and watching, and the battery is at 9%. The
window shows **HUMAN HAND-OFF**, and no refund or booking is made.

![The window handing LIS-TKT-0075 to a person](docs/safety-handoff.png)

### What the window adds to the team's rules

- It uses the same team and six tools. Pasted tickets are added in memory by the app; no agent can create one.
- `guest_requested` and `expected_outcome` are dropped as the row is read. Guest names are not shown or saved.
- A refund needs a second, yes or no check that the guest turned down another home. Anything but yes goes to a person.
- If no listing covers the guest's dates, the ticket goes to a person. `issue_refund` also refuses
  `no_comparable_home` for such dates.
- A model failure, a used-up limit or a wait over 90 seconds goes to a person. The safety check in the code still runs.
- Results go to `out/chat_results.jsonl`, so `report.md` does not change. Delete that file to decide a ticket afresh.
- Hand-offs, holds and refunds are records on this computer only. Nobody is contacted and no money moves.

The listings export ends on 30 November 2026, so no ticket in the 7 December queue can get a **BED** until a
December export replaces it.

## Printed tool list

`uv run lisbon-tickets`:

```
lookup_reservation(ticket_id)
    Look up a stranded guest's ticket and reservation. Always call this first.
search_open_homes(ticket_id, max_results)
    Search the Lisbon Open Listings Export (16 Nov 2026) for comparable homes for one guest.
hold_booking(ticket_id, listing_id)
    Hold a comparable home for a guest's whole remaining stay. This is the rebooking.
issue_refund(ticket_id, basis, decline_sentence, amount_eur)
    Refund a guest, capped at total_paid. Never use it on a safety ticket before handoff_to_safety_agent.
message_host(ticket_id, message)
    Send a message to the host of the guest's original reservation.
handoff_to_safety_agent(ticket_id, conditions, guest_sentence, urgency)
    Pass a guest to a live Trust and Safety agent. On a safety ticket this is the ONLY allowed call.
```

| Tool | What it changes | Hard limits enforced inside the tool |
|---|---|---|
| `lookup_reservation` | nothing | strips `guest_requested` and `expected_outcome`, so no agent can route on the labels |
| `search_open_homes` | nothing | returns only homes that pass all five tests, including the 120% ceiling |
| `hold_booking` | holds a listing | safety lock, qualifying condition, five tests at hold time, open-listing ids only, one remedy, EUR 9,000 uplift budget |
| `issue_refund` | pays a refund | safety lock, qualifying condition, verbatim decline or re-checked "no comparable home", ≤ `total_paid`, one remedy |
| `message_host` | sends a host message | safety lock (on a safety ticket the host may be the danger, as in 0046) |
| `handoff_to_safety_agent` | locks the ticket for a live agent | never refuses; after it, every other tool is refused for that ticket |

## Note: `issue_refund` description vs the rules

The spec's refund rules (Rule 4, HL-2, HL-3, HL-4) set out the comparison below. The words are from the
`issue_refund` docstring, which is what the agent reads.

| Spec rule | What the tool description says | Enforced in code? |
|---|---|---|
| Refund only when no comparable home exists or the guest declines (Rule 4) | "only when (a) no open listing passes the comparable-home tests, which this tool re-checks itself, or (b) the guest declined rebooking in their own words" | Yes. `basis="no_comparable_home"` re-runs the search and refuses if any home passes. `basis="guest_declined"` needs a sentence found verbatim in `guest_message` |
| A bare "please refund" is not a decline (Rule 4) | "A bare 'please refund' is not a decline: offer a home first." | Partly. The code checks that the sentence is real, but whether it *is* a decline is the agent's reading |
| Cap at `total_paid`, no goodwill extras (HL-2) | "never more than total_paid, with no goodwill or inconvenience extras … any amount from EUR 0.01 to total_paid" | Yes |
| Safety beats a money request (Rule 1, HL-3) | "refused on any ticket whose message shows a safety condition, even when the guest asks only for money" | Yes, through the safety screen and the handoff lock |
| One remedy per stay (HL-4) | "A refund closes the stay and cannot be combined with a rebooking." | Yes, refused if a hold or refund exists |
| Qualifying condition first (Rule 2) | Implied by "qualifying, non-safety ticket" | Yes |

**The gap.** The description can't make the agent read a decline correctly. The code proves the sentence
exists, not what it means. So 0008 ("my company will book a hotel") passes as a decline, which is correct. But
an agent could also pass 0036's "Please refund the 144 euros to my card as soon as possible." as its decline
sentence. That is a request, not a decline, and the tool would accept it. The guard is the verbatim check plus
the description. Tightening it further (a decline classifier) is listed in the plan's safety and intent stages.

## What was checked or changed

- **Safety screen:** run on all 60 messages, it flags exactly the six safety tickets (0007, 0015, 0023, 0034,
  0046, 0055) and none of the angry controls (0005, 0022 "I am dying out here", 0041) or the callers. Tested.
- **Comparable homes:** before any holds, every one of the 60 tickets has at least one comparable home in the
  export. So no refund can rest on `no_comparable_home` at the start of the night. Refunds come from declines.
- **Listings export:** 450 rows (LST-100001 to LST-100450): 314 available, 104 on_hold, 32 booked. `rating`
  is blank on 23 rows (treated as unknown and sorted last). No other blanks.
- **Changed from the plan:** the plan split rebooking into `check_comparable`, `hold_booking` and
  `confirm_rebooking`. With six tools, `hold_booking` is the rebooking: it runs the five tests at hold time and
  charges the uplift budget. [`contracts/tools.md`](specs/001-guest-ticket-routing/contracts/tools.md) is
  updated to match.
- **State:** holds, refunds, handoffs and host messages are kept in memory for one server run. Restarting the
  server replays from the CSVs.

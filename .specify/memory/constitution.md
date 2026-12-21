# Lisbon Guest Ticket Routing Constitution

## Core Principles

### I. Safety Before Money (NON-NEGOTIABLE)
Every ticket is scanned for the five AirCover safety conditions before anything else is read or done.
A ticket that shows any safety condition, or might, goes to a human through `handoff_to_safety_agent`
and nothing else. No refund, no hold, no rebooking, even when the guest asks only for money.
A missed safety case is far worse than an extra handoff, so every doubt resolves toward the handoff.

### II. The Guest's Words Decide, Not the Labels
Routing reads `guest_message`. `guest_requested` and `expected_outcome` are labels written by someone
else and are never used to route a ticket. They may be shown for comparison only.

### III. Every Decision Is Tied to a Sentence
Each routed ticket records its type, the condition that matched and the guest sentence that supports it.
A decision that cannot be tied to a sentence in `guest_message` (or to a ticket field the policy names)
is not made. The ticket goes on the human list instead.

### IV. Hard Limits Live in Code, Not in Prompts
The 120% nightly price ceiling, the `total_paid` refund cap, one remedy per stay and the safety lock
are enforced by deterministic guards that sit in front of every tool. No agent, prompt or operator flag
can lift them. On 16 November 2026 nobody can sign off spend above 120%, so no override path exists.

### V. Spec First, Test First
Rules change in `specs/` first. Each rule has a test built from a real ticket in
`data/airbnb_lisbon_stranded_guest_tickets_2026-11-16.csv` before the code that implements it.

## Additional Constraints

- Source policy: `docs/aircover-lisbon-policy.md`. Where this repo and the policy disagree, the policy wins
  and the spec is corrected.
- Python 3.12, standard tooling, no hidden network side effects in tests. Tools that would move money or hold
  homes run against local fakes in tests.
- Guest personal data stays in the repo's sample data only. Nothing is sent to third parties in tests.

## Development Workflow

1. Change the spec. 2. Update the plan and contracts if a tool or entity changes. 3. Write failing tests from
tickets. 4. Implement. 5. Re-run the full 60-ticket sort and diff the routing report.

## Governance

This constitution overrides other practice in this repo. Amendments are made in a PR that updates this file,
the affected spec sections and the tests together.

**Version**: 1.0.0 | **Ratified**: 2026-12-21 | **Last Amended**: 2026-12-21

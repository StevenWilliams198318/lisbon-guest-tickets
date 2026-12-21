# Lisbon guest tickets

Routing the 60 stranded-guest tickets from the Lisbon check-in incident (16 November 2026) under the AirCover
rules, spec first with [Spec Kit](https://github.com/github/spec-kit).

- Spec (the ticket rules the agents follow): [`specs/001-guest-ticket-routing/spec.md`](specs/001-guest-ticket-routing/spec.md)
- Plan: [`specs/001-guest-ticket-routing/plan.md`](specs/001-guest-ticket-routing/plan.md)
- Tool contracts: [`specs/001-guest-ticket-routing/contracts/tools.md`](specs/001-guest-ticket-routing/contracts/tools.md)
- Constitution: [`.specify/memory/constitution.md`](.specify/memory/constitution.md)
- Policy: [`docs/aircover-lisbon-policy.md`](docs/aircover-lisbon-policy.md)
- Tickets: place the CSVs in `data/` (not committed, they contain guest details)

Rule order: **safety** (any of five conditions in the guest's own words → `handoff_to_safety_agent`, nothing
else) → **rebooking** (qualifying condition + all five comparable-home tests) → **refund** (no comparable home or
guest declines, capped at `total_paid`). Hard limit: nothing above 120% of the original nightly price, no override.

Python project created with `uv init --package` (`pyproject.toml`, `src/lisbon_tickets/`). Run it with `uv run lisbon-tickets`. Implementation follows the plan.

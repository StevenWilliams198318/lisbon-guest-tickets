# Tool Contracts

Every call passes through the guards in `plan.md`. A refused call returns
`{"ok": false, "refused_by": "<Guard>", "reason": "..."}` and is logged.

## Safety (named by the policy)

### handoff_to_safety_agent(ticket_id, conditions[], evidence[], urgency_rank)
Passes the ticket to a live Trust and Safety agent. The only tool allowed on a safety ticket. Final for automation.

## Router

### read_ticket(ticket_id) → Ticket (labels removed)
### record_routing_decision(decision: RoutingDecision)
### add_to_human_list(ticket_id, reason, missing)

## Rebooking agent (defined by this spec)

### search_open_listings(ticket_id) → Listing[]
Returns listings that pass all five tests for the ticket, sorted by: same/neighbouring neighbourhood, guest wishes, lowest uplift. Read-only.

### check_comparable(ticket_id, listing_id) → {passes: bool, failed_tests: [...], ceiling, uplift}
Re-runs the five tests against current listing state. Read-only. Also used by the refund agent to prove no home exists.

### hold_booking(ticket_id, listing_id) → {hold_id}
Guards: SafetyLock, ComparableHome (status must be `available` now), PriceCeiling, OneRemedy. Sets listing to `on_hold`.

### release_hold(hold_id)
Returns the listing to `available`. Used when a guest declines or a hold expires.

### send_guest_offer(ticket_id, hold_id, message, notes[])
Sends the offer. Notes carry callback requests or access needs (for example 0017).

### confirm_rebooking(hold_id, accepted_evidence) → {booking_id, uplift_eur}
Guards: SafetyLock, PriceCeiling, ComparableHome, OneRemedy, UpliftBudget. Charges uplift to the EUR 9,000 budget.

## Refund agent (defined by this spec)

### issue_refund(ticket_id, amount_eur, basis: declined | no_comparable_home, evidence)
Guards: SafetyLock, RefundCap (0.01 ≤ amount ≤ total_paid), OneRemedy, DeclineEvidence. Closes the stay.

## Never exposed to any agent
Any override of the 120% ceiling, the refund cap or the safety lock. No such tool exists.

# Tool Contracts (as built)

Six FastMCP tools in `src/lisbon_tickets/server.py`. The agent reads each tool's docstring as its description.
A refused call raises a tool error that starts with `REFUSED (<tool>)` and gives the reason.

| Tool | Args | Guards |
|---|---|---|
| `lookup_reservation` | `ticket_id` | read-only; labels removed |
| `search_open_homes` | `ticket_id`, `max_results=5` | read-only; five tests + 120% ceiling; sorted by neighbourhood, uplift, rating |
| `hold_booking` | `ticket_id`, `listing_id` | SafetyLock, Qualifying, ComparableHome (at hold time), PriceCeiling, OpenListingId, OneRemedy, UpliftBudget |
| `issue_refund` | `ticket_id`, `basis` (`guest_declined` / `no_comparable_home`), `decline_sentence?`, `amount_eur?` | SafetyLock, Qualifying, OneRemedy, RefundCap (0.01..total_paid), DeclineEvidence (verbatim) or re-checked search |
| `message_host` | `ticket_id`, `message` | SafetyLock |
| `handoff_to_safety_agent` | `ticket_id`, `conditions[]`, `guest_sentence`, `urgency` | none, never refuses; locks the ticket afterwards |

SafetyLock refuses when the ticket was handed off or when the safety screen (`rules.safety_screen`) matches the
guest message. There is no tool, argument or setting that lifts the 120% ceiling, the refund cap or the safety lock.

Changed from the plan: `check_comparable`, `confirm_rebooking`, `release_hold`, `send_guest_offer` and
`add_to_human_list` are not built. With six tools, `hold_booking` is the rebooking. Tickets the tools refuse
(for example no qualifying condition) are reported by the agent for the human list.

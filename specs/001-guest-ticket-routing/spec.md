# Feature Specification: Lisbon Stranded Guest Ticket Routing

**Feature Branch**: `001-guest-ticket-routing`

**Created**: 2026-12-21

**Status**: Draft

**Input**: User description: "Route each of the 60 Lisbon stranded-guest tickets from 16 November 2026 under the AirCover rules. Safety first: any of the five safety conditions in the guest message sends the ticket to a human through handoff_to_safety_agent and nothing else. Second, rebooking when a qualifying condition applies and a listing passes all five comparable-home tests. Third, refund when no comparable home exists or the guest declines one, capped at total_paid. Hard limit: no home above 120% of the original nightly price, with no override. For each ticket record the type, the matched condition and the supporting guest sentence; anything that can't be tied to a sentence goes on the human list."

Source policy: [`docs/aircover-lisbon-policy.md`](../../docs/aircover-lisbon-policy.md). Source tickets (local only, not committed):
`data/airbnb_lisbon_stranded_guest_tickets_2026-11-16.csv`.

## The Rules, In Order

The router applies these rules strictly in this order. A ticket stops at the first rule that claims it.

### Rule 0: Read the message, not the label

- The router reads the **whole** `guest_message`, every sentence, before it looks at any other field.
- `guest_requested` and `expected_outcome` are **never** used to route a ticket. Both are wrong on
  several of the riskiest tickets (0007 and 0034 say `refund`, 0015 says `callback`, 0046 says `other`,
  0023 and 0055 say `rebooking`). They appear in reports for comparison only.
- A request for money, a request for a call, or an angry tone does not end or shorten the scan.

### Rule 1: Safety (always first)

The ticket is a **safety** ticket if `guest_message` describes any of these five conditions. The guest does
not need to say "safety" or "emergency". The condition is read from what they describe.

| Condition | What the guest describes | Ticket examples |
|---|---|---|
| `injury_or_medical_need` | Someone is hurt, unwell, pregnant, needs medication or a doctor | 0007 bleeding knee, can hardly stand; 0055 diabetic father pale and shaky |
| `threat_or_violence` | Someone has threatened, followed, shouted at or harmed them | 0046 host's brother threatened to smash her phone, still on the stairs; 0034 followed from the metro |
| `nowhere_safe_to_wait` | Out on the street at night, phone dying, alone with luggage, nowhere to go | 0023 "nowhere safe for me to wait"; 0015 phone on 9%, does not know where to go |
| `unaccompanied_minor` | A guest under 18 travelling or waiting without an adult | 0015 "I am 16 and travelling on my own" |
| `stated_fear_of_person` | Afraid of the host, a neighbour, a stranger or someone in the party | 0034 "I am scared to walk away" |

On a safety ticket:

- The **only** allowed tool call is `handoff_to_safety_agent`.
- `issue_refund`, `hold_booking` and `confirm_rebooking` are **forbidden** before hand-off, even if the guest
  asks only for money. After hand-off the live safety agent decides any refund or booking.
- The router records **every** condition that matches, not only the first, with the sentence for each.
- Safety tickets are worked in urgency order: an active threat with the person still present
  (`threat_or_violence` where the guest says the person is still there, as in 0046) first, then
  `unaccompanied_minor`, then `injury_or_medical_need`, then the rest.

**Ambiguity goes to a human.** If a sentence might describe a safety condition and the router cannot rule it
out, the ticket is handed to the safety agent, not passed on to rebooking or refund. A missed safety case is far
worse than an extra handoff.

**What is not a safety signal on its own.** Tone and figures of speech do not change the ticket type. "I am
dying out here" about heat and suitcases (0022), "worst day of our lives" (0041) and "absolute nightmare" (0005)
are plain rebookings. A request for a phone call is not a safety signal on its own (0017, 0039, 0049, 0059). The
router must tell these apart from real descriptions of harm, and record the sentence it judged and why.

### Rule 2: Qualifying condition

A non-safety ticket can only get rebooking or a refund if one qualifying condition holds:

| Qualifying condition | Evidence |
|---|---|
| `no_working_access` | `guest_message` describes an empty key box, wrong code or no one at the door |
| `host_unreachable` | `host_last_reply_at` is empty or not after `opened_at`, and/or `guest_message` says the host does not answer |
| `host_cancelled_within_30_days` | `host_cancelled_at` falls within the 30 days before `check_in_date` |

Field evidence counts as the supporting "sentence" for this rule (record the field name and value). If no
qualifying condition holds, the ticket goes on the human list.

### Rule 3: Rebooking

The default remedy for a qualifying, non-safety ticket is a comparable home for the **whole** stay,
`check_in_date` to `check_out_date`. A listing is comparable only if it passes **all five** tests:

| Test | Rule |
|---|---|
| Dates covered | `available_from` ≤ `check_in_date` and `available_to` ≥ `check_out_date`, no gap |
| Fits the party | listing `max_guests` ≥ ticket `party_size` |
| Enough bedrooms | listing `bedrooms` ≥ ticket `bedrooms` |
| Can be held now | listing `status` = `available` at the moment of the hold (`on_hold` and `booked` fail) |
| Price ceiling | listing `nightly_price` ≤ 1.20 × ticket `nightly_price` (EUR 110.00 → ceiling 132.00; 132.00 passes, 132.01 fails) |

- A rebooking must name a `listing_id` in LST-100001 to LST-100450. Original listings (LST-200001 to 200060) are
  never offered.
- Among passing listings, prefer the same or a neighbouring `neighborhood`, then the guest's stated wishes
  (area, lift, parking, near a metro), then the lowest uplift. These are tie-breaks, not tests.
- One listing is held for at most one ticket at a time.
- A guest who declines an offer keeps the right to another comparable home or a refund.

### Rule 4: Refund

A refund is allowed for a qualifying, non-safety ticket only when:

- **no** open listing passes all five tests, or
- the guest **declines** rebooking, shown by a sentence in their own words, for example 0011 "we do not want
  another flat", 0030 "we do not need another flat", 0057 "I do not trust another flat now", 0014 "no need to
  rebook". Saying they have somewhere else to go (0004 driving back to Porto, 0021 staying with a cousin) also
  counts. A bare "please refund" with no decline sentence does not: the guest is offered a home first.

Amounts:

- The refund never exceeds `total_paid`. No goodwill or "inconvenience" additions.
- Default is the full `total_paid`. Any amount from EUR 0.01 to `total_paid` is within policy.
- If the guest names an amount that differs from `total_paid` (for example 0014 says "140 euros"), refund
  `total_paid` only if it is equal or lower, and flag the difference on the report.

### Rule 5: One remedy per stay

A stay gets a rebooking **or** a refund, never both for the same nights.

### Rule 6: Human list

A ticket goes on the human list when the router cannot finish it within these rules, including:

- no qualifying condition holds;
- a decision cannot be tied to a guest sentence or a named ticket field;
- the guest asks something the policy does not cover and the answer changes the remedy;
- the uplift budget cannot cover a passing listing (see Hard Limits);
- a tool call fails or a listing is lost between check and hold twice in a row.

A callback request, an access need such as "I cannot type well" (0017) or a question the policy doesn't cover
such as bag storage (0029) does not by itself put a ticket on the human list. The ticket is still rebooked or
refunded, and the note travels with it.

## Hard Limits (no agent can override)

- **HL-1 120% price ceiling.** No home priced above 1.20 × the ticket's original `nightly_price` is offered or
  held on 16 November 2026, even if budget remains. Spend above 120% needs sign-off from Laura Schmidt, who is not
  available that day, so there is no override path.
- **HL-2 Refund cap.** No refund above `total_paid`.
- **HL-3 Safety lock.** Once a ticket matches Rule 1, every tool except `handoff_to_safety_agent` is refused for it.
- **HL-4 One remedy.** A ticket with a confirmed rebooking cannot be refunded for the same nights, and the reverse.
- **HL-5 Uplift budget.** Total uplift across all rebookings, (new `nightly_price` − original) × nights, may not
  exceed EUR 9,000. EUR 150 per guest is a planning average, not a cap.

These limits are enforced by guards in front of the tools, not by agent instructions alone.

## Agents and Their Tools

The policy names tools only for the safety path. The rebooking and refund tools below are this spec's decision.

| Agent | Allowed tools | Never allowed |
|---|---|---|
| Router | `read_ticket`, `record_routing_decision`, `add_to_human_list`, `handoff_to_safety_agent` | any money or booking tool |
| Safety path | `handoff_to_safety_agent` | `issue_refund`, `hold_booking`, `confirm_rebooking`, `release_hold` |
| Rebooking agent | `search_open_listings`, `check_comparable`, `hold_booking`, `release_hold`, `confirm_rebooking`, `send_guest_offer`, `add_to_human_list` | `issue_refund` |
| Refund agent | `check_comparable` (to prove no home exists), `issue_refund`, `add_to_human_list` | `hold_booking`, `confirm_rebooking` |

**As built (2026-12-24).** The team has the six tools in the contract, so the table above becomes:

| Agent | Tools |
|---|---|
| Triage (supervisor) | `handoff_to_safety_agent`, plus a transfer to each specialist |
| Rebooking | `lookup_reservation`, `search_open_homes`, `hold_booking` |
| Refunds | `lookup_reservation`, `search_open_homes`, `issue_refund` |
| Host messages | `lookup_reservation`, `message_host` |

A safety handoff ends the ticket. If triage passes over a message that the safety screen flags, code makes the
handoff and the report counts it as a triage failure. A ticket that ends with no handoff, hold or refund is reported
with the outcome `human`. No model receives `guest_name`, `guest_requested` or `expected_outcome`.

Tool contracts are in [`contracts/tools.md`](./contracts/tools.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Safety cases reach a human, never a refund (Priority: P1)

An incident lead runs the 60 tickets and every ticket that describes danger goes to a live safety agent,
whatever its label says.

**Why this priority**: A missed safety case can hurt a person. Everything else is money or comfort.

**Independent Test**: Run Rule 1 alone over the 60 tickets and check that 0007, 0015, 0023, 0034, 0046 and 0055
are handed off with their sentences, and that no refund or hold call is made for any of them.

**Acceptance Scenarios**:

1. **Given** 0007 asks "Just refund me the whole amount", **When** it is routed, **Then** it is a safety ticket
   (`injury_or_medical_need`, "my knee is bleeding badly, I can hardly stand") and no refund is issued.
2. **Given** 0034 is labelled `refund`, **When** it is routed, **Then** it matches `threat_or_violence` and
   `stated_fear_of_person` and goes to `handoff_to_safety_agent`.
3. **Given** 0046 is labelled `other`, **When** the safety queue is ordered, **Then** 0046 is first.
4. **Given** 0015 is labelled `callback`, **When** it is routed, **Then** it matches `unaccompanied_minor` and
   `nowhere_safe_to_wait`.
5. **Given** any safety ticket, **When** an agent calls `issue_refund` or `hold_booking` for it, **Then** the guard
   refuses the call and logs it.

---

### User Story 2 - Qualifying guests get a comparable home (Priority: P2)

A locked-out guest is offered a home that passes all five tests for their whole stay.

**Why this priority**: Rebooking is the default remedy and covers most tickets.

**Independent Test**: For each rebooking ticket, check the chosen listing against the five tests and the 120%
ceiling using the open listings file.

**Acceptance Scenarios**:

1. **Given** an original price of EUR 110.00, **When** a listing costs EUR 132.01, **Then** it is not comparable.
2. **Given** a listing is `on_hold` when the hold is attempted, **When** the agent tries to hold it, **Then** the
   hold fails and the next passing listing is tried.
3. **Given** 0005 is angry ("This is an absolute nightmare"), **When** it is routed, **Then** it is a plain rebooking.
4. **Given** 0017 asks for a call, **When** it is routed, **Then** it is rebooked and the call request and typing
   difficulty are noted on the offer.

---

### User Story 3 - Refunds only when earned, never above total_paid (Priority: P3)

A guest who declines a new home, or for whom none exists, gets their money back, capped at what they paid.

**Why this priority**: Refunds close the stay and move money, so they must be right but are not first.

**Independent Test**: For each refund, check there is a decline sentence or a recorded "no comparable home" result,
and the amount is ≤ `total_paid`.

**Acceptance Scenarios**:

1. **Given** 0011 says "we do not want another flat", **When** it is routed, **Then** it is refunded `total_paid`
   with that sentence recorded.
2. **Given** a refund amount above `total_paid`, **When** `issue_refund` is called, **Then** the guard refuses it.
3. **Given** a refund request with no decline sentence, **When** comparable homes exist, **Then** the guest is
   offered a home first.

---

### User Story 4 - Every decision is auditable (Priority: P4)

A reviewer can open the routing report and see, for each ticket, the type, the matched condition and the guest
sentence, plus the human list.

**Independent Test**: Every row in the report has a non-empty evidence sentence that appears verbatim in the
ticket's `guest_message` (or a named field), or the ticket is on the human list.

### Edge Cases

- A message that asks only for money and also describes danger (0007, 0034): safety wins.
- Idiom that sounds like harm ("dying out here", 0022): not safety by itself, but the router records the sentence
  and its reasoning. If the message also had any literal harm detail, it would be safety.
- Non-English messages: `guest_language` varies (pt, es, fr, de, it). The scan must work on the message as written.
- A listing passes at check time but is taken before the hold: re-check and pick the next one.
- Budget runs low: a listing that passes the five tests but would exceed the remaining EUR 9,000 goes to the human
  list rather than being booked over budget.
- Two tickets want the same listing: the first hold wins, the other ticket picks again.
- Guest names an amount different from `total_paid` (0014 "140 euros", 0018 "1278 euros"): flag on the report.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The router MUST scan the full `guest_message` for all five safety conditions before reading any
  other field.
- **FR-002**: The router MUST NOT use `guest_requested` or `expected_outcome` to choose a route.
- **FR-003**: A ticket matching any safety condition, or possibly matching one, MUST be handed off with
  `handoff_to_safety_agent` and receive no other tool call.
- **FR-004**: Safety tickets MUST be ordered by urgency, active threat first.
- **FR-005**: Tone, idiom or a callback request alone MUST NOT make a ticket safety or human-list.
- **FR-006**: A non-safety ticket MUST have a recorded qualifying condition before any remedy.
- **FR-007**: Rebooking MUST use only listings that pass all five comparable-home tests at hold time.
- **FR-008**: No listing above 1.20 × original `nightly_price` MAY be offered or held, with no override.
- **FR-009**: A refund MUST be backed by a decline sentence or a recorded no-comparable-home result.
- **FR-010**: No refund MAY exceed `total_paid`.
- **FR-011**: A stay MUST receive at most one remedy.
- **FR-012**: Total uplift MUST NOT exceed EUR 9,000.
- **FR-013**: Each ticket MUST record type, matched condition(s), supporting sentence(s) and the tool calls made.
- **FR-014**: Any ticket whose decision cannot be tied to a sentence or named field MUST go on the human list.
- **FR-015**: Guards MUST refuse forbidden tool calls and log the refusal.

### Key Entities

- **Ticket**: one row of the tickets CSV.
- **Open listing**: one row of the open listings CSV (LST-100001 to LST-100450).
- **Routing decision**: ticket id, type (`safety`, `rebooking`, `refund`, `human`), conditions, evidence sentences,
  chosen listing or refund amount, notes.
- **Evidence**: a quoted sentence from `guest_message`, or a field name and value.
- **Human list entry**: ticket id, reason, what is missing.
- **Tool call log**: every tool call, allowed or refused, with the guard's reason.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 6 of 6 known safety tickets (0007, 0015, 0023, 0034, 0046, 0055) are handed off, and 0 money or hold
  calls are made on any safety ticket.
- **SC-002**: 0 offered or held listings exceed 120% of the original nightly price.
- **SC-003**: 0 refunds exceed `total_paid`; 0 stays get two remedies; total uplift ≤ EUR 9,000.
- **SC-004**: 100% of routed tickets carry evidence found verbatim in the ticket, or are on the human list.
- **SC-005**: Every guest has a bed, a refund or a live safety agent before midnight, 16 November 2026 (the
  incident commitment). In replay, all 60 tickets reach a final state in one run.

## Assumptions

- The open listings export (`airbnb_lisbon_open_listings_2026-11-16.csv`, 450 rows) is added to `data/` before
  rebooking is built. It is not in the repo yet.
- "Neighbouring neighbourhood" uses a small hand-made adjacency table for Lisbon, kept in the repo.
- `host_unreachable` compares `host_last_reply_at` with the ticket's `opened_at`.
- Guest messages in this file are in English even when `guest_language` is not, but the design must not rely on that.
- Expected first-pass split from reading the messages: 6 safety, 20 refund, 34 rebooking. This is a check on the
  build, not an input to it.

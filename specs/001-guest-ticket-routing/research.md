# Research: Lisbon Stranded Guest Ticket Routing

## R1. How to detect safety conditions without missing any

- **Decision**: Two detectors in parallel (lexical screen + Claude reader); flag if either fires; `unsure` and errors count as present.
- **Rationale**: The policy reads danger from what the guest writes, and the labels are wrong on the riskiest tickets. A union of two independent readers raises recall; fail-closed means an outage never turns into a refund.
- **Alternatives considered**: Model only (one point of failure, can be talked out of it by "just send my money"); keywords only (misses paraphrase and non-English); using `guest_requested` (wrong on 0007, 0015, 0023, 0034, 0046, 0055).

## R2. Idioms and tone

- **Decision**: A reviewed idiom list, changed only with a spec update and a test. Tone never changes type.
- **Rationale**: Keeps 0022, 0041 and 0005 as rebookings as the spec rules, without letting the model quietly decide that a real description of harm is "just a figure of speech".
- **Alternatives considered**: Let the model decide alone (too easy to under-flag); flag every strong word (floods the safety team).

## R3. Rebooking and refund tools

- **Decision**: Define `search_open_listings`, `check_comparable`, `hold_booking`, `release_hold`, `confirm_rebooking`, `send_guest_offer`, `issue_refund`, `add_to_human_list` (see contracts/tools.md). The policy names only `handoff_to_safety_agent`, `issue_refund` and `hold_booking`.
- **Rationale**: Splitting check, hold and confirm lets the guard re-check status and price at hold time, which the "can be held now" test needs, and keeps the budget charge at confirm time.
- **Alternatives considered**: One `rebook(ticket)` tool (hides the checks the guards need); letting agents write CSVs directly (no audit trail).

## R4. Money arithmetic

- **Decision**: `decimal.Decimal` with 2 places; ceiling = `(original * Decimal("1.20")).quantize(Decimal("0.01"))`, compared with `<=`.
- **Rationale**: The policy's worked example (110.00 → 132.00 passes, 132.01 fails) must hold exactly. Floats can be off by a cent.

## R5. Declines

- **Decision**: The intent stage returns a verbatim decline sentence or none. Statements of other plans (driving home, staying with family, company booking a hotel) count. A bare "refund please" does not.
- **Rationale**: The policy only allows a refund when the guest declines or no home exists, and nearly every ticket qualifies for an offer.

## R6. Testing without an API key

- **Decision**: Agent outputs for the 60 tickets are recorded as fixtures; the replay test runs guards and stages against them. A separate opt-in test runs live.
- **Rationale**: CI stays deterministic, and the guards are tested on their own regardless of what an agent says.

## R8. Model provider, as built (replaces R7)

- **Decision**: Two free NVIDIA Nemotron models on OpenRouter, temperature 0.
- **Rationale**: The owner's choice, at no cost. A model error on a flagged ticket still ends in a handoff.
- **Trade-off**: 50 requests a day, and the provider logs use. Guest names are removed before anything is sent.

## R7. Model

- **Decision**: Default to the latest Claude Opus model for the safety reader, configurable by env var. Temperature 0. Structured JSON output validated by pydantic; a parse failure counts as `unsure`.
- **Rationale**: Safety reading is the highest-stakes call; 60 tickets is a small, one-off volume.

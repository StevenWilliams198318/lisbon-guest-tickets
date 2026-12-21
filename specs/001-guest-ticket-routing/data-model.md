# Data Model

## Ticket (from tickets CSV)
`ticket_id, opened_at, reservation_id, guest_name, guest_language, original_listing_id, original_listing_title,
neighborhood, property_type, bedrooms, party_size, check_in_date, check_out_date, nightly_price (Decimal),
total_paid (Decimal), host_id, host_cancelled_at?, host_last_reply_at?, guest_message`

`guest_requested` and `expected_outcome` are loaded into a separate `Labels` record used only for the report.
Derived: `nights = check_out_date - check_in_date`, `price_ceiling = round(1.20 × nightly_price, 2)`.

## Listing (from open listings CSV)
`listing_id (LST-100001..LST-100450), neighborhood, bedrooms, max_guests, nightly_price, available_from,
available_to, status (available | on_hold | booked)`

## Evidence
`source (guest_message | field), text (verbatim sentence, or "field=value"), condition`
Validation: if `source = guest_message`, `text` must be a substring of the ticket's `guest_message`.

## RoutingDecision
`ticket_id, type (safety | rebooking | refund | human), safety_conditions[], qualifying_condition?,
evidence[], listing_id?, uplift_eur?, refund_eur?, notes[] (callback requested, access need, bag storage ...),
label_mismatch (bool), urgency_rank? (safety only)`

## HumanListEntry
`ticket_id, reason, missing (what a person must decide)`

## ToolCall
`ticket_id, agent, tool, args, result (ok | refused | error), guard?, reason?, at`

## State transitions
```
new → safety_handoff (final)
new → no_qualifying → human (final)
new → offered → held → rebooked (final)
                 └→ declined → refunded (final)
new → declined → refunded (final)
new → no_comparable → refunded (final)
any → human (final) on unresolvable error
```
A ticket never moves from `rebooked` to `refunded` or the reverse (one remedy).

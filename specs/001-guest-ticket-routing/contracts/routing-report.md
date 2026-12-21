# Routing Report Contract

`out/routing_report.csv`, one row per ticket, 60 rows:

| column | meaning |
|---|---|
| ticket_id | LIS-TKT-00NN |
| type | safety / rebooking / refund / human |
| conditions | `;`-separated safety or qualifying conditions |
| evidence | verbatim guest sentence(s), `|`-separated, or `field=value` |
| urgency_rank | safety tickets only, 1 = most urgent |
| listing_id | rebooking only |
| uplift_eur | rebooking only |
| refund_eur | refund only, ≤ total_paid |
| notes | callback, access need, asked amount differs, out-of-policy question |
| label_guest_requested | for comparison only |
| label_expected_outcome | for comparison only |
| label_mismatch | true when type ≠ expected_outcome |

`out/human_list.csv`: `ticket_id, reason, missing`.
`out/tool_calls.jsonl`: every tool call including refusals.

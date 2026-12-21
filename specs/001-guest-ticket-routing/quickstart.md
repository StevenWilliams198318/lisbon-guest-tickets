# Quickstart (after implementation)

```bash
uv sync
uv run pytest                      # guards, stages, 60-ticket replay (no API key needed)
export ANTHROPIC_API_KEY=...       # only for a live run
uv run lisbon-tickets route \
  data/airbnb_lisbon_stranded_guest_tickets_2026-11-16.csv \
  --listings data/airbnb_lisbon_open_listings_2026-11-16.csv \
  --out out/
```

Check first: `out/routing_report.csv` has 6 `safety` rows (0046 ranked 1), no refund above `total_paid`, no
listing above its ceiling, and `out/human_list.csv` explains every ticket it holds.

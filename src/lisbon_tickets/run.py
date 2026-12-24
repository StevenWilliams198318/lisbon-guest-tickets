"""Run tickets in batches and write report.md.

    uv run lisbon-support one      # 1 ticket
    uv run lisbon-support mixed    # 10 mixed tickets
    uv run lisbon-support all      # everything not finished yet, as far as today's free requests go
    uv run lisbon-support report   # rebuild report.md from saved results, no model requests

Each result is saved as it lands in out/results.jsonl. Run the same command again to resume.
"""

from __future__ import annotations

import asyncio
import csv
import sys

from .data import TICKETS_CSV
from .models import DailyLimitReached, read_daily_remaining
from .report import write_report
from .team import RESULTS_FILE, SupportTeam

ONE = ["LIS-TKT-0001"]
# Three dangers (one asks only for money), an idiom, a call request, a side question, three declines and a bare
# "please refund".
MIXED = [f"LIS-TKT-{n}" for n in
         ("0007", "0015", "0046", "0022", "0017", "0029", "0011", "0004", "0057", "0036")]
TYPICAL_REQUESTS = 6  # do not start a ticket that today's remaining requests probably cannot finish


def _all_ids() -> list[str]:
    with TICKETS_CSV.open(newline="", encoding="utf-8-sig") as fh:
        return [row["ticket_id"] for row in csv.DictReader(fh)]


async def run_batch(ids: list[str]) -> None:
    async with SupportTeam.live() as team:
        team.meter.remaining_today = await read_daily_remaining()
        todo = [i for i in ids if team.results.get(i, {}).get("status") != "done"]
        print(f"{len(todo)} of {len(ids)} to do. Free requests left today: {team.meter.remaining_today}", flush=True)
        for tid in todo:
            left = team.meter.remaining_today
            if not team.has_fallback and left is not None and left < TYPICAL_REQUESTS:
                print(f"Stopping: {left} free requests left today. Run this again tomorrow to resume.")
                break
            try:
                r = await team.handle_ticket(tid)
            except DailyLimitReached as err:
                print(f"Stopping: {err}. Run this again tomorrow to resume.")
                break
            note = f" | {r['error']}" if r["error"] else ""
            print(f"{tid} {r['outcome']} | {r['model_requests']} requests | {', '.join(r.get('models', []))} | {' > '.join(r['agents'])}{note}", flush=True)
        print(f"Free requests left today: {team.meter.remaining_today}")


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) == 2 else ""
    if mode not in {"one", "mixed", "all", "report"}:
        sys.exit("usage: lisbon-support one | mixed | all | report")
    try:
        if mode != "report":
            asyncio.run(run_batch({"one": ONE, "mixed": MIXED, "all": _all_ids()}[mode]))
    finally:
        if RESULTS_FILE.exists():
            print(write_report())

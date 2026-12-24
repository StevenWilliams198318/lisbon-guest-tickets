"""Run every row of a ticket CSV through the chat window's team, then print the counts.

    uv run python -m lisbon_tickets.queue data/unseen_stranded_guest_tickets_7_december_check_in_queue_extract.csv

Results go to out/queue_results.jsonl, so report.md and the window's own results do not change. Run it again to
resume: finished tickets are not run again, and tickets a model failed on are.
"""

from __future__ import annotations

import asyncio
import csv
import io
import sys
from pathlib import Path

from .chat import ChatTeam

QUEUE_RESULTS_FILE = Path("out/queue_results.jsonl")
SECONDS_PER_TICKET = 300  # nobody is waiting on a batch, and the free models can make it wait a minute or more
FAILED = "a model failed"


async def run_queue(team: ChatTeam, tickets_csv: Path) -> list[dict]:
    """Paste each row into the team, exactly as a lead would. Returns what the window would show for each."""
    with Path(tickets_csv).open(newline="", encoding="utf-8-sig") as fh:
        header, *rows = [row for row in csv.reader(fh) if row]
    answers = []
    async with team:
        for row in rows:
            paste = io.StringIO()
            csv.writer(paste).writerows([header, row])
            answer = await team.decide(paste.getvalue())
            answers.append(answer)
            tools = ", ".join(f"{c['tool']}{'' if c['ok'] else ' (refused)'}" for c in answer["tools"] or [])
            print(f"{answer['ticket_id']} {answer['decision']} ({answer['kind']}) | {tools} | {answer['reason']}",
                  flush=True)
    return answers


def summary(answers: list[dict]) -> str:
    def ids(*kinds: str) -> list[str]:
        return [a["ticket_id"] for a in answers if a["kind"] in kinds]

    lines = [
        f"| BED | REFUND | HUMAN HAND-OFF | Total |\n|---|---|---|---|\n"
        f"| {len(ids('bed'))} | {len(ids('refund'))} | {len(ids('safety', 'person'))} | {len(answers)} |",
        f"Safety, take these first ({len(ids('safety'))}): {', '.join(ids('safety')) or 'none'}",
        f"Also need a person ({len(ids('person'))}): {', '.join(ids('person')) or 'none'}",
        f"Refunded by the agents ({len(ids('refund'))}): {', '.join(ids('refund')) or 'none'}",
    ]
    failed = [a["ticket_id"] for a in answers if FAILED in a["reason"]]
    if failed:
        lines.append(f"NOT FINISHED, run again: {', '.join(failed)}")
    return "\n\n".join(lines)


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: python -m lisbon_tickets.queue TICKETS.csv")
    team = ChatTeam.live()
    team.results_file, team.seconds = QUEUE_RESULTS_FILE, SECONDS_PER_TICKET
    print(summary(asyncio.run(run_queue(team, Path(sys.argv[1])))))


if __name__ == "__main__":
    main()

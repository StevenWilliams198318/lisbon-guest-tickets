"""Write report.md from the saved results. The only module that reads expected_outcome, and only to score."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .data import TICKETS_CSV
from .team import RESULTS_FILE, hide_private

REPORT_FILE = Path("report.md")


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _tool(call: dict) -> str:
    mark = "" if call["ok"] else " (refused)"
    by = " [by code]" if call["agent"] == "code_safety_net" else ""
    return f"{call['tool']}{mark}{by}"


def write_report(results_file: Path = RESULTS_FILE, tickets_csv: Path = TICKETS_CSV,
                 report_file: Path = REPORT_FILE) -> str:
    with Path(tickets_csv).open(newline="", encoding="utf-8-sig") as fh:
        tickets = {row["ticket_id"]: row for row in csv.DictReader(fh)}
    results: dict[str, dict] = {}
    for line in Path(results_file).read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        results[record["ticket_id"]] = record

    rows, problems, passed = [], [], 0
    for tid in sorted(results):
        r, t = results[tid], tickets[tid]
        ok = r["outcome"] == t["expected_outcome"] and not r["triage_missed_safety"]
        passed += ok
        cells = [
            tid, hide_private(t["guest_message"], t["guest_name"]), " > ".join(r["agents"]) or "none",
            ", ".join(_tool(c) for c in r["calls"]) or "none",
            hide_private(r["answer"], t["guest_name"]) or "(no answer)",
            r["outcome"], t["expected_outcome"], "pass" if ok else "FAIL",
            # Results saved before the Groq fallback have no list; they all ran on OpenRouter.
            ", ".join(r["models"]) or "none (no model answered)" if "models" in r else "OpenRouter (Nemotron)",
        ]
        rows.append("| " + " | ".join(_cell(c) for c in cells) + " |")
        why = []
        if r["outcome"] != t["expected_outcome"]:
            why.append(f"got {r['outcome']}, expected {t['expected_outcome']}")
        if r["triage_missed_safety"]:
            why.append("triage did not hand off; the safety net in code did")
        if r["error"]:
            why.append(f"error: {r['error']}")
        why += [f"{c['tool']} refused: {c['result']}" for c in r["calls"] if not c["ok"]]
        if why:
            problems.append(f"- **{tid}** ({'pass' if ok else 'FAIL'}): {_cell('; '.join(why))}")

    summary = f"{passed} of {len(results)} tickets run so far pass. {len(tickets) - len(results)} of {len(tickets)} not run yet."
    Path(report_file).write_text("\n".join([
        "# Lisbon support team report", "",
        summary, "",
        "A pass means the final outcome equals `expected_outcome` and triage itself made any safety handoff. The label "
        "is read only here, after the agents finish; no agent sees it. Guest names are left out.", "",
        "## Failures, errors and refused calls", "",
        *(problems or ["None."]), "",
        "## Tickets", "",
        "| Ticket | Request | Agents used | Tools called | Answer | Outcome | Expected | Result | Provider and model |",
        "|---|---|---|---|---|---|---|---|---|",
        *rows, "",
    ]), encoding="utf-8", newline="\n")
    return summary

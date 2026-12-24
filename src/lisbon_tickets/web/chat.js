"use strict";

const $ = (id) => document.getElementById(id);

const WHO = {
  safety: "Safety emergency. A live safety agent must take over now.",
  person: "Needs a person.",
  refund: "The agents refunded this guest.",
  bed: "The agents held a home for this guest.",
};
const PRACTICE = {
  safety: "Practice system: this hand-off is only recorded on this computer. No real safety agent has been contacted.",
  person: "Practice system: nobody has been contacted. Pass this ticket on yourself.",
  refund: "Practice system: the refund is only recorded on this computer. No money has moved.",
  bed: "Practice system: the hold is only recorded on this computer. No real booking was made.",
};

// Guest text is only ever set as text, never as HTML.
function section(name, lines) {
  const box = $(name);
  box.replaceChildren(...lines.map((line) => {
    const p = document.createElement(name === "quotes" ? "blockquote" : "p");
    p.textContent = line;
    return p;
  }));
  document.querySelectorAll("." + name).forEach((el) => { el.hidden = lines.length === 0; });
}

function show(r) {
  $("result").className = r.kind;
  $("ticket-id").textContent = r.ticket_id
    ? r.ticket_id + (r.saved_before ? " (decided earlier, not run again)" : "") : "Ticket not read";
  $("decision").textContent = r.decision;
  $("who").textContent = WHO[r.kind];
  $("note").textContent = r.note;
  $("reason").textContent = r.reason;
  section("quotes", r.quotes);
  section("agents", r.agents.length ? [r.agents.join(" → ")] : []);
  section("tools", !r.tools ? [] : r.tools.length
    ? r.tools.map((c) => `${c.tool}: ${c.ok ? "succeeded" : "refused or failed"} (${c.by})`)
    : ["No tool was called."]);
  section("reply", r.reply ? [r.reply] : []);
  $("practice").textContent = PRACTICE[r.kind];
  $("result").hidden = false;
  $("result").focus();
}

$("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const box = $("ticket");
  $("result").hidden = true;
  $("send").disabled = true;
  $("status").className = "";
  $("status").textContent = "The agents are reading the ticket. This can take up to 90 seconds.";
  try {
    const res = await fetch("api/ticket", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: box.value }),
    });
    const body = await res.json();
    if (res.ok) {
      box.value = ""; // the pasted row holds the guest's name
      $("status").textContent = "";
      show(body);
    } else {
      $("status").className = "error";
      $("status").textContent = "No decision was made. " + body.error;
    }
  } catch {
    $("status").textContent = "";
    show({
      kind: "person", decision: "HUMAN HAND-OFF", ticket_id: null, quotes: [], agents: [], reply: "",
      note: "Check whether anything was recorded before you act.",
      reason: "Needs a person: the window lost contact with the app. Is lisbon-chat still running?",
    });
  } finally {
    $("send").disabled = false;
  }
});

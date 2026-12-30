/* Payment runs (/app/pay-run, and /app/pay-run?run=3): the bills to pay together are ticked, listed on one page for
   whoever approves, and marked done together once they are paid. The server says what can be chosen and what a run adds
   up to (pay_run.py); the sum under the ticks is only what the rows shown here say. Nothing is paid or sent from here. */

import { h, icon, plural, replace, claim, release } from "./dom.js";

const enc = encodeURIComponent;
const nav = (href, text, cls = null) => h("a", { href, class: cls, dataset: { nav: "" } }, text);
const mail = (row, text) => (row.here === false ? text : h("a", { href: `/app/mail/${enc(row.id)}`, dataset: { nav: "" } }, text));
const keyOf = (row) => `${row.id}#${row.bill}`;
const runUrl = (n) => `/app/pay-run?run=${n}`;

/** What rows add up to, a sum for each currency, counted in cents. */
export function sums(rows) {
  const by = new Map();
  for (const row of rows) {
    if (row.amount === null) continue;
    const [symbol, cents] = by.get(row.currency) || [row.symbol, 0];
    by.set(row.currency, [symbol, cents + Math.round(row.amount * 100)]);
  }
  return [...by].sort(([one], [other]) => (one < other ? -1 : 1)).map(([, [symbol, cents]]) => `${symbol}${(cents / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
}

const said = (totals, n) => `${totals.join(" + ") || "No amounts read"} in ${plural(n, "bill")}`;
const noAmount = (n) => (n ? h("p", { class: "pr-note" }, `${n} of them ${n === 1 ? "has" : "have"} no amount and ${n === 1 ? "isn't" : "aren't"} in this sum.`) : null);

/** A bill's words, the same where it is chosen and in its run. */
const words = (row, name, id = null) =>
  h(
    "div",
    { class: "pr-words" },
    h("b", { id }, name, row.invoice ? ` · ${row.invoice}` : ""),
    row.who || row.billed_to ? h("small", null, [row.who, row.billed_to && `Billed to ${row.billed_to}`].filter(Boolean).join(" · ")) : null,
    row.what.length || row.subject ? h("small", null, [...row.what, row.subject].filter(Boolean).join(" · ")) : null,
    row.saving ? h("small", { class: "pr-saving" }, row.saving) : null,
    row.ok ? h("small", null, row.ok) : null,
    row.checks.map((check) => h("small", { class: "pr-check" }, icon("alert", 12), h("span", null, h("span", { class: "sr-only" }, "Check: "), check)))
  );

const heads = (runs) =>
  h(
    "ul",
    { class: "pr-runs" },
    runs.map((run) =>
      h(
        "li",
        null,
        nav(runUrl(run.n), `Payment run ${run.n}, made ${run.made}`),
        h("small", null, [run.state_label, said(run.totals, run.count), run.left ? `${run.left} not in the sum` : ""].filter(Boolean).join(" · "))
      )
    )
  );

/** Choosing the bills of a new run, or of the open run ``data.n``. ``ticks`` (key to the amount it was ticked with) is the
    caller's, so new mail or a look at a bill doesn't lose them; ``keep`` saves it, ``save`` makes the run. */
export function chooseView(data, { ticks, keep, save }) {
  const rows = data.groups.flatMap((group) => group.bills);
  const can = rows.filter((row) => !row.cant);
  const there = new Map(can.map((row) => [keyOf(row), row]));
  const lost = [...ticks].filter(([key, label]) => !there.has(key) || there.get(key).amount_label !== label).map(([key]) => key);
  for (const key of lost) ticks.delete(key);
  if (lost.length) keep();
  const status = h("p", { class: "pr-status", role: "status" });
  const total = h("div", { class: "pr-total" });
  const button = h("button", { type: "button", class: "btn btn-primary" }, data.n ? "Save this run" : "Make the page to approve");
  const boxes = new Map();
  const picked = () => can.filter((row) => ticks.has(keyOf(row)));

  function count() {
    const now = picked();
    replace(total, h("b", null, now.length ? said(sums(now), now.length) : "No bill ticked yet"), noAmount(now.filter((row) => row.amount === null).length));
    if (now.length) release(button);
    else button.setAttribute("aria-disabled", "true");
  }
  function tick(row, on) {
    if (on) ticks.set(keyOf(row), row.amount_label);
    else ticks.delete(keyOf(row));
    boxes.get(keyOf(row)).checked = on;
  }
  function say(text) {
    status.textContent = "";
    status.textContent = text;
  }

  const day = h("input", { type: "date", value: data.due_by, id: "pr-day" });
  const byDay = h("form", { class: "pr-by" }, h("label", { for: "pr-day" }, "Due by"), day, h("button", { type: "submit", class: "btn btn-sm" }, "Tick these"), h("button", { type: "button", class: "btn btn-sm btn-quiet", onclick: clear }, "Clear all ticks"));
  byDay.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!day.value) return say("Pick a day first.");
    const due = can.filter((row) => row.due && row.due <= day.value);
    const plain = due.filter((row) => !row.look);
    const look = due.filter((row) => row.look && !ticks.has(keyOf(row))).length;
    plain.forEach((row) => tick(row, true));
    count();
    keep();
    say(`${plain.length ? `${plural(plain.length, "bill")} due by then ${plain.length === 1 ? "is" : "are"} ticked.` : "No bill due by then was ticked."}${look ? ` ${look} more ${look === 1 ? "has" : "have"} something to check first: tick ${look === 1 ? "it" : "them"} yourself.` : ""}`);
  });
  function clear() {
    const had = picked();
    had.forEach((row) => tick(row, false));
    count();
    keep();
    say(had.length ? "No bill is ticked now." : "Nothing was ticked.");
  }
  button.addEventListener("click", async () => {
    if (!picked().length || !claim(button)) return;
    if (!(await save(picked().map(({ id, bill, amount_label }) => ({ id, bill, amount_label }))))) release(button);
  });

  const line = (row, i) => {
    const id = `pr-b${i}`;
    const box = h("input", { type: "checkbox", id, checked: ticks.has(keyOf(row)), disabled: Boolean(row.cant), "aria-label": [row.vendor, row.invoice, row.which, row.amount_label || "no amount", row.due_label && `due ${row.due_label}`, row.cant].filter(Boolean).join(", ") });
    boxes.set(keyOf(row), box);
    box.addEventListener("change", () => {
      tick(row, box.checked);
      count();
      keep();
      say("");
    });
    return h(
      "li",
      { class: `pr-row${row.cant ? " cant" : ""}`, dataset: { key: keyOf(row) } },
      h("label", { class: "pr-tick" }, box),
      h("div", null, words(row.cant ? { ...row, checks: row.checks.filter((check) => !row.cant.includes(check)) } : row, mail(row, row.vendor)), row.cant ? h("small", { class: "pr-why" }, `Can't be chosen: ${row.cant}`) : null),
      h("span", { class: "pr-due" }, row.due ? `Due ${row.due_label}` : "No due date", row.due_in ? h("small", null, row.due_in) : null),
      h("span", { class: "pr-amount" }, row.amount_label || "No amount")
    );
  };
  let i = 0;
  const lists = data.groups.map((group) => h("section", { class: "card pr-group" }, h("h2", { class: "rd-h" }, `${group.label} (${group.bills.length})`), h("ul", { class: "pr-rows" }, group.bills.map((row) => line(row, (i += 1))))));
  count();
  const gone = (data.gone && !ticks.size ? data.gone : 0) || lost.length;
  return h(
    "div",
    { class: "page pay-run" },
    h(
      "div",
      { class: "page-inner" },
      h("nav", { class: "doc-nav", "aria-label": "Payment runs" }, data.n ? nav(runUrl(data.n), `← Payment run ${data.n}`, "btn btn-sm") : nav("/app/bills", "← Bills to pay", "btn btn-sm")),
      h("h1", { class: "page-title", tabindex: "-1" }, data.n ? `Payment run ${data.n}: change its bills` : "Make a payment run"),
      h("p", { class: "lede" }, `Tick the bills to pay together. You get one page to print or save for whoever approves. ${data.about}`),
      data.held ? h("p", { class: "pr-note" }, icon("fraud", 14), ` ${plural(data.held, "bill")} held as possible payment fraud ${data.held === 1 ? "isn't" : "aren't"} listed here. `, nav("/app/fraud", "Open Fraud check")) : null,
      gone ? h("p", { class: "pr-note", role: "status" }, icon("info", 14), ` ${plural(gone, "bill")} chosen before can't be ticked as ${gone === 1 ? "it was" : "they were"}: look at ${gone === 1 ? "it" : "them"} again below.`) : null,
      can.length ? byDay : null,
      status,
      rows.length ? lists : h("p", null, "No bills to pay."),
      rows.length ? h("div", { class: "pr-foot" }, total, button) : null,
      data.runs.length && !data.n ? h("section", { class: "card" }, h("h2", { class: "rd-h" }, "Payment runs"), heads(data.runs)) : null
    )
  );
}

/** One run. ``act(what, button)``: "paid", "unpaid", "aside" or "open". */
export function runView(data, { act }) {
  const doing = (what, text, cls = "btn", iconName = "") => h("button", { type: "button", class: cls, onclick: (event) => act(what, event.currentTarget) }, iconName ? icon(iconName, 14) : null, text);
  const row = (d) =>
    h(
      "li",
      { class: `pr-row${d.counted ? "" : " cant"}`, dataset: { key: keyOf(d) } },
      h("div", null, words({ ...d, checks: d.counted ? d.checks : [] }, mail(d, d.vendor)), h("small", { class: "pr-from" }, [d.address, d.received_label].filter(Boolean).join(", ")), d.why ? h("small", { class: "pr-why" }, d.why) : null),
      h("span", { class: "pr-due" }, d.due_label ? `Due ${d.due_label}` : "No due date"),
      h("span", { class: "pr-amount" }, d.amount_label || "No amount")
    );
  const list = (title, rows, cls = "") => (rows.length ? h("section", { class: `card ${cls}` }, h("h2", { class: "rd-h" }, title), h("ul", { class: "pr-rows in-run" }, rows.map(row))) : null);
  const open = data.state === "open";
  return h(
    "div",
    { class: "page pay-run" },
    h(
      "div",
      { class: "page-inner" },
      h("nav", { class: "doc-nav", "aria-label": "Payment runs" }, nav("/app/pay-run", "← All payment runs", "btn btn-sm")),
      h("p", { class: "kicker" }, `Payment run ${data.n} · ${data.state_label}`),
      h("h1", { class: "page-title", tabindex: "-1" }, data.count ? said(data.totals, data.count) : "Nothing in this run can be paid now"),
      noAmount(data.no_amount),
      h("p", { class: "lede" }, `Made ${data.made}. ${open ? "Print the page for whoever approves, pay in your bank, then mark the bills paid here. " : ""}${data.about}`),
      data.state === "aside" ? null : h("p", { class: "pr-file" }, data.use_file),
      h(
        "div",
        { class: "row-actions" },
        h("a", { class: `btn${open ? " btn-primary" : ""}`, href: `/pay-run/${data.n}`, target: "_blank", rel: "noopener" }, icon("external", 14), "Page to print or save"),
        open && data.count ? doing("paid", `Mark ${data.count === 1 ? "this bill" : `these ${data.count} bills`} paid`, "btn", "check") : null,
        data.state === "paid" ? doing("unpaid", "Undo: put its bills back to pay", "btn", "undo") : null,
        open ? nav(`${runUrl(data.n)}&change=1`, "Change its bills", "btn") : null,
        open ? doing("aside", "Set this run aside", "btn btn-quiet") : null,
        data.state === "aside" ? doing("open", "Take it up again") : null,
        h("a", { class: "btn btn-quiet", href: `/pay-run/${data.n}/list.csv`, download: true }, "Download as a spreadsheet (CSV)")
      ),
      list(data.state === "paid" ? "Marked paid" : "In the total", data.bills),
      list(data.state === "paid" ? "Not marked paid with this run" : "Not in the total: don't pay these from this run", data.out, "pr-out")
    )
  );
}

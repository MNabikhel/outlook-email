/* Payment runs (/app/pay-run, and /app/pay-run?run=3): the bills to pay together are ticked, listed on one page for
   whoever approves, and marked done together once they are paid. The server says what can be chosen and what a run adds
   up to (pay_run.py); the sum under the ticks is only what the rows shown here say. Nothing is paid or sent from here. */

import { h, icon, plural, replace, claim, release } from "./dom.js";

const enc = encodeURIComponent;
const nav = (href, text, cls = null) => h("a", { href, class: cls, dataset: { nav: "" } }, text);
const mail = (row, text) => (row.here === false ? text : h("a", { href: `/app/mail/${enc(row.id)}`, dataset: { nav: "" } }, text));
const keyOf = (row) => `${row.id}#${row.bill}`;
const runUrl = (n) => `/app/pay-run?run=${n}`;

/** What rows add up to, a sum for each currency, counted in thousandths: a dinar has a thousand fils. */
export function sums(rows) {
  const by = new Map();
  for (const row of rows) {
    if (row.amount === null) continue;
    const [first, mils] = by.get(row.currency) || [row, 0];
    by.set(row.currency, [first, mils + Math.round(row.amount * 1000)]);
  }
  return [...by]
    .sort(([one], [other]) => (one < other ? -1 : 1))
    .map(([, [{ symbol, no_cents, places }, mils]]) => {
      const shown = no_cents && mils % 1000 === 0 ? 0 : places; // yen have no cents (money.py)
      return `${symbol}${(mils / 1000).toLocaleString("en-US", { minimumFractionDigits: shown, maximumFractionDigits: shown })}`;
    });
}

const said = (totals, n) => `${totals.join(" + ") || "No amounts read"} in ${plural(n, "bill")}`;
/** What a run comes to, or that nothing of it does. */
const runSaid = (run) => (run.count ? said(run.totals, run.count) : run.state === "paid" ? "No bill was marked paid" : "Nothing in this run can be paid now");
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
    row.ok || row.no_ok ? h("small", null, row.ok || row.no_ok) : null,
    row.checks.map((check) => h("small", { class: "pr-check" }, icon("alert", 12), h("span", null, h("span", { class: "sr-only" }, "Check: "), check)))
  );

/** What its due day comes from ("Net 30 from Dec 2"): it only explains it. */
const dueNote = (row) => (row.due && row.due_note ? h("small", null, row.due_note) : null);

const heads = (runs) =>
  h(
    "ul",
    { class: "pr-runs" },
    runs.map((run) =>
      h(
        "li",
        null,
        nav(runUrl(run.n), `Payment run ${run.n}, made ${run.made}`),
        h("small", null, [run.state_label, runSaid(run), run.left ? `${run.left} not in the sum` : ""].filter(Boolean).join(" · "))
      )
    )
  );

/** Choosing the bills of a new run, or of the open run ``data.n``. ``draft`` is the caller's, so new mail or a look at a
    bill doesn't lose it: ``ticks`` (key to the amount it was ticked with, and the bill's name), ``lost`` (bills whose tick
    is gone, until they are ticked again) and the ``day`` typed. ``keep`` saves it, ``save`` makes the run, ``undoable``
    offers an Undo, ``again`` draws the page once more. */
export function chooseView(data, { draft, keep, save, undoable, again }) {
  const { ticks, lost } = draft;
  const rows = data.groups.flatMap((group) => group.bills);
  const can = rows.filter((row) => !row.cant);
  const there = new Map(can.map((row) => [keyOf(row), row]));
  for (const [key, [label, name]] of [...ticks]) {
    if (there.has(key) && there.get(key).amount_label === label) continue;
    ticks.delete(key);
    lost.set(key, name);
  }
  keep();
  const status = h("p", { class: "pr-status", role: "status" });
  const total = h("div", { class: "pr-total" });
  const button = h("button", { type: "button", class: "btn btn-primary" }, data.n ? "Save this run" : "Make the page to approve");
  const boxes = new Map();
  const picked = () => can.filter((row) => ticks.has(keyOf(row)));
  const own = data.n ? can.filter((row) => row.chosen).map(keyOf) : [];
  const unsaved = h("p", { class: "pr-note", hidden: true }, "Not saved yet. ", h("button", { type: "button", class: "btn btn-sm btn-quiet", onclick: asSaved }, "Tick the run's own bills again"));
  let saving = false;

  function count() {
    const now = picked();
    replace(total, h("b", null, now.length ? said(sums(now), now.length) : "No bill ticked yet"), noAmount(now.filter((row) => row.amount === null).length));
    unsaved.hidden = !data.n || (ticks.size === own.length && own.every((key) => ticks.has(key)));
    if (saving) return;
    if (now.length) release(button);
    else button.setAttribute("aria-disabled", "true");
  }
  function tick(row, on) {
    if (on) {
      ticks.set(keyOf(row), [row.amount_label, [row.vendor, row.invoice].filter(Boolean).join(" ")]);
      lost.delete(keyOf(row));
    } else ticks.delete(keyOf(row));
    boxes.get(keyOf(row)).checked = on;
  }
  function say(text) {
    status.textContent = "";
    status.textContent = text;
  }

  const day = h("input", { type: "date", value: draft.day || data.due_by, id: "pr-day" });
  const byDay = h("form", { class: "pr-by" }, h("label", { for: "pr-day" }, "Due by"), day, h("button", { type: "submit", class: "btn btn-sm" }, "Tick these"), h("button", { type: "button", class: "btn btn-sm btn-quiet", onclick: clear }, "Clear all ticks"));
  day.addEventListener("input", () => {
    draft.day = day.value;
    keep();
  });
  byDay.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!day.value) return say("Pick a day first.");
    const due = can.filter((row) => row.due && row.due <= day.value);
    const plain = due.filter((row) => !row.look);
    const look = due.filter((row) => row.look && !ticks.has(keyOf(row))).length;
    plain.forEach((row) => tick(row, true));
    count();
    keep();
    say(`${plain.length ? `${plural(plain.length, "bill")} due by then ${plain.length === 1 ? "is" : "are"} ticked.` : "No bill due by then was ticked."}${look ? ` ${look}${plain.length ? " more" : ""} ${look === 1 ? "has" : "have"} something to check first: tick ${look === 1 ? "it" : "them"} yourself.` : ""}`);
  });
  function clear() {
    const had = picked();
    had.forEach((row) => tick(row, false));
    count();
    keep();
    say(had.length ? "No bill is ticked now." : "Nothing was ticked.");
    if (!had.length) return;
    undoable(`${plural(had.length, "tick")} cleared.`, async () => {
      had.forEach((row) => tick(row, true));
      count();
      keep();
      again();
      return true;
    });
  }
  function asSaved() {
    can.forEach((row) => tick(row, row.chosen));
    count();
    keep();
    say("The run's own bills are ticked again.");
    boxes.get(own[0])?.focus();
  }
  button.addEventListener("click", async () => {
    if (!picked().length || !claim(button)) return;
    saving = true;
    // What is being saved is what is ticked: no tick changes until it is.
    const open = [...boxes.values()].filter((box) => !box.disabled);
    open.forEach((box) => (box.disabled = true));
    if (await save(picked().map(({ id, bill, amount_label }) => ({ id, bill, amount_label })))) return;
    saving = false;
    open.forEach((box) => (box.disabled = false));
    count();
  });

  const line = (row) => {
    // Its bill's own name, not its place in the list: the keys stay on this bill when another comes above it.
    const box = h("input", { type: "checkbox", dataset: { keep: `pr-${keyOf(row)}` }, checked: ticks.has(keyOf(row)), disabled: Boolean(row.cant), "aria-label": [row.vendor, row.invoice, row.which, row.amount_label || "no amount", row.due_label && `due ${row.due_label}`, row.cant].filter(Boolean).join(", ") });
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
      h("span", { class: "pr-due" }, row.due ? `Due ${row.due_label}` : "No due date", row.due_in ? h("small", null, row.due_in) : null, dueNote(row)),
      h("span", { class: "pr-amount" }, row.amount_label || "No amount")
    );
  };
  const lists = data.groups.map((group) => h("section", { class: "card pr-group" }, h("h2", { class: "rd-h" }, `${group.label} (${group.bills.length})`), h("ul", { class: "pr-rows" }, group.bills.map(line))));
  count();
  const gone = [...lost.values()];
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
      gone.length ? h("p", { class: "pr-note", role: "status" }, icon("info", 14), ` No longer ticked, as ${gone.length === 1 ? "it isn't as it was" : "they aren't as they were"} when you chose ${gone.length === 1 ? "it" : "them"}: ${gone.join("; ")}. Look again.`) : null,
      can.length ? byDay : null,
      status,
      rows.length ? lists : h("p", null, "No bills to pay."),
      rows.length ? h("div", { class: "pr-foot" }, h("div", null, total, unsaved), button) : null,
      data.runs.length && !data.n ? h("section", { class: "card" }, h("h2", { class: "rd-h" }, "Payment runs"), heads(data.runs)) : null
    )
  );
}

/** One run. ``act(what, button)``: "paid", "unpaid", "aside" or "open". ``settled``: whether one of these was done just now. */
export function runView(data, { act, settled }) {
  const doing = (what, text, cls = "btn", iconName = "") => h("button", { type: "button", class: cls, onclick: (event) => !stray(event) && act(what, event.currentTarget) }, iconName ? icon(iconName, 14) : null, text);
  // The page is drawn again under the pointer once a run is marked: the rest of a double-click isn't a click on Undo.
  const stray = (event) => event.detail > 1 || (event.detail === 1 && settled());
  const row = (d) =>
    h(
      "li",
      { class: `pr-row${d.counted ? "" : " cant"}`, dataset: { key: keyOf(d) } },
      h("div", null, words({ ...d, checks: d.counted ? d.checks : [] }, mail(d, d.vendor)), h("small", { class: "pr-from" }, [d.address, d.received_label].filter(Boolean).join(", ")), d.why ? h("small", { class: "pr-why" }, d.why) : null),
      h("span", { class: "pr-due" }, d.due_label ? `Due ${d.due_label}` : "No due date", dueNote(d)),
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
      h("h1", { class: "page-title", tabindex: "-1" }, runSaid(data)),
      noAmount(data.no_amount),
      h("p", { class: "lede" }, `Made ${data.made}. ${open && data.count ? "Print the page for whoever approves, pay in your bank, then mark the bills paid here. " : ""}${data.about}`),
      data.state === "aside" || !data.count ? null : h("p", { class: "pr-file" }, data.use_file),
      h(
        "div",
        { class: "row-actions" },
        h("a", { class: `btn${open && data.count ? " btn-primary" : ""}`, href: `/pay-run/${data.n}`, target: "_blank", rel: "noopener" }, icon("external", 14), "Page to print or save"),
        open && data.count ? doing("paid", `Mark ${data.count === 1 ? "this bill" : `these ${data.count} bills`} paid`, "btn", "check") : null,
        data.state === "paid" ? doing("unpaid", "Undo: put its bills back to pay", "btn", "undo") : null,
        open ? nav(`${runUrl(data.n)}&change=1`, "Change its bills", "btn") : null,
        open ? doing("aside", "Set this run aside", "btn btn-quiet") : null,
        data.state === "aside" ? doing("open", "Take it up again") : null,
        h("a", { class: "btn btn-quiet", href: `/pay-run/${data.n}/list.csv`, download: true }, "Download as a spreadsheet (CSV)")
      ),
      list(data.state === "paid" ? "Marked paid" : open ? "In the total" : "Its bills", data.bills),
      list(data.state === "paid" ? "Not marked paid with this run" : "Not in the total: don't pay these from this run", data.out, "pr-out")
    )
  );
}

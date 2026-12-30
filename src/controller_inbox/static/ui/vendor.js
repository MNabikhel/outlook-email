/* All that is known of one vendor (/app/vendor/<key>): what is owed, their bills, their last statement, who writes for
   them and what is open. The server words it (vendor_page.py), as it does for the classic page. */

import { h, icon } from "./dom.js";

const enc = encodeURIComponent;
const mailLink = (id, text, hash = "") => h("a", { href: `/app/mail/${enc(id)}${hash}`, dataset: { nav: "" } }, text);
export const vendorUrl = (key) => `/app/vendor/${enc(key)}`;
/** A vendor's name as a link to its page; the plain name when the server gave no page for it. */
export const vendorLink = (key, text) => (key ? h("a", { href: vendorUrl(key), dataset: { nav: "" }, title: "All that is known of this vendor (v)" }, text) : text);

/** ``title``: its words, or its words and what stands at the other end of the line. */
const section = (title, ...children) => h("section", { class: "rd-sec" }, h("h2", { class: "rd-h" }, title), ...children);
const andMore = (n) => (n ? h("li", { class: "muted" }, `and ${n} more`) : null);
const list = (rows, more, draw) => h("ul", { class: "plain-list" }, rows.map((row) => h("li", null, draw(row))), andMore(more));

function alertBox(alert) {
  return h(
    "div",
    { class: `rd-alert ${alert.tone === "stop" ? "danger" : "warn"}`, role: "note" },
    icon(alert.tone === "stop" ? "lock" : "alert", 18),
    h("div", null, h("b", null, alert.text), alert.why.length ? h("p", null, `${alert.why.join(". ")}.`) : null, h("p", { class: "vd-links" }, alert.mail.map((one) => h("a", { class: "rd-alert-link", href: `/app/mail/${enc(one.id)}`, dataset: { nav: "", focus: "fraud" } }, one.label))))
  );
}

function billRow(bill) {
  return h(
    "li",
    { class: `vd-bill${bill.counted ? "" : " off"}` },
    h("span", { class: "vd-due" }, h("b", { class: bill.late ? "vd-late" : null }, bill.due), bill.due_in ? h("small", null, bill.due_in) : null),
    h("span", { class: "vd-what" }, mailLink(bill.id, bill.number), bill.via ? h("small", null, bill.via) : null, bill.facts.map((fact) => h("small", { class: "vd-fact" }, fact))),
    h("span", { class: "vd-sum" }, h("b", null, bill.amount), bill.hold ? h("small", null, "on hold") : bill.counted ? null : h("small", null, "not counted"))
  );
}

function owed(v) {
  const earlier = [...v.old, ...v.earlier];
  return section(
    ["Owed now", h("a", { class: "rd-h-aside", href: "/app/bills", dataset: { nav: "" } }, "Bills to pay")],
    h("p", { class: "vd-owed" }, v.owed.line),
    v.owed.weeks.length ? h("p", null, v.owed.weeks.map((week, i) => [i ? " · " : "", h("span", { class: week.late ? "vd-late" : null }, `${week.label} `, h("b", null, week.total))])) : null,
    v.owed.more.map((line) => h("p", null, line)),
    v.two_names ? h("p", null, v.two_names) : null,
    v.apart.length ? [h("p", { class: "day-h" }, "Kept apart, and not in this sum"), list(v.apart, v.apart_more, (one) => h("a", { href: vendorUrl(one.key), dataset: { nav: "" } }, one.text))] : null,
    v.bills.length ? h("ul", { class: "vd-bills" }, v.bills.map(billRow)) : null,
    v.twice.map((one) => h("p", null, mailLink(one.id, one.text))),
    earlier.length
      ? h(
          "details",
          null,
          h("summary", null, `Earlier bills (${earlier.length}${v.earlier_more ? `, and ${v.earlier_more} before them` : ""})`),
          h("ul", { class: "vd-earlier" }, earlier.map((bill) => h("li", null, h("span", null, bill.came), " ", mailLink(bill.id, bill.number), " ", h("b", null, bill.amount), " ", h("span", { class: "muted" }, bill.state))))
        )
      : null
  );
}

/** What they billed over time: one bar a bill, from zero. The list below it says every day and amount, for whoever can't
    see the bars or read them off. */
function charged(found) {
  if (!found) return null;
  const away = "well away from the bills before it";
  return section(
    "What they charged",
    h("p", null, found.line),
    h(
      "div",
      { class: "charged", role: "img", "aria-label": "A bar for each bill, the first on the left. The list below has every day and amount.", style: { maxWidth: `${found.points.length * 40}px` } },
      h("span", { class: "charged-top" }, found.top_label),
      h("div", { class: "charged-bars" }, found.points.map((one) => h("div", { title: [one.day_label, one.number, one.amount_label].filter(Boolean).join("  ") }, h("i", { class: one.unusual ? "odd" : null, style: { height: `${(100 * one.amount) / found.top}%` } })))),
      h("div", { class: "charged-days" }, h("span", null, found.points[0].day_label), h("span", null, found.points[found.points.length - 1].day_label))
    ),
    found.points.some((one) => one.unusual) ? h("p", { class: "charged-odd" }, `Striped: ${away}.`) : null,
    found.other_currency ? h("p", { class: "muted" }, "Bills in another currency aren't drawn.") : null,
    h(
      "details",
      null,
      h("summary", null, "Each bill, with its day and amount"),
      h("ul", { class: "vd-earlier" }, [...found.points].reverse().map((one) => h("li", null, h("span", null, one.day_label), " ", mailLink(one.id, one.number || "No number"), " ", h("b", null, one.amount_label), one.unusual ? h("span", { class: "muted" }, away) : null)))
    )
  );
}

function statement(found) {
  if (!found) return section("Their last statement", h("p", { class: "muted" }, "No statement from them is in your mail."));
  return section(
    "Their last statement",
    h("p", null, `It came ${found.came}. ${found.text}`),
    found.facts.length ? list(found.facts, 0, (fact) => fact) : null,
    h("p", null, mailLink(found.id, "Open the statement"))
  );
}

function writers(v) {
  return section(
    "Who writes for them",
    v.writers.length
      ? [
          list(v.writers, v.writers_more, (one) => [h("span", null, h("b", null, one.address), one.name ? ` ${one.name}` : ""), h("small", null, one.text)]),
          h("p", { class: v.bank.tone ? "vd-fact" : null }, `Bank details: ${v.bank.text} `, v.bank.id ? mailLink(v.bank.id, "Open it") : null),
        ]
      : h("p", { class: "muted" }, "No email straight from them is here."),
    v.answers.text ? h("p", { class: "vd-fact" }, `${v.answers.text} `, mailLink(v.answers.id, "Open it")) : null
  );
}

function open(v) {
  const row = (one) => [mailLink(one.id, one.subject), h("small", null, [one.sender, one.when].filter(Boolean).join(", "))];
  return section(
    "Still open",
    v.tasks.length ? [h("p", { class: "day-h" }, "Tasks"), list(v.tasks, v.tasks_more, (task) => [mailLink(task.id, task.title), task.due ? h("small", { class: task.late ? "vd-late" : null }, task.due) : null])] : null,
    v.asked.length ? [h("p", { class: "day-h" }, "They asked, and you haven't marked it done"), list(v.asked, v.asked_more, row)] : null,
    !v.tasks.length && !v.asked.length ? h("p", { class: "muted" }, "No open task, and nothing they asked is waiting.") : null,
    v.last.length ? [h("p", { class: "day-h" }, "Last emails"), list(v.last, 0, row)] : null
  );
}

export function vendorView(v, back) {
  return h(
    "article",
    { class: "rd vendor" },
    h("div", { class: "rd-bar" }, h("button", { type: "button", class: "btn btn-quiet", onclick: back, title: "Back (Esc)" }, icon("back", 15), "Back")),
    h(
      "div",
      { class: "rd-scroll" },
      h(
        "div",
        { class: "rd-inner" },
        h(
          "header",
          { class: "rd-head" },
          h("h1", { class: "rd-subject", tabindex: "-1" }, v.heading),
          h("p", { class: "rd-from" }, v.where === v.heading ? null : h("b", null, v.where), v.where !== v.heading && v.heard ? " · " : "", v.heard),
          v.signs_as ? h("p", { class: "vd-fact" }, v.signs_as) : null,
          v.service ? h("p", { class: "vd-fact" }, v.service) : null
        ),
        v.alerts.map(alertBox),
        owed(v),
        charged(v.charged),
        statement(v.statement),
        writers(v),
        open(v),
        h("p", { class: "muted small" }, v.foot)
      )
    )
  );
}

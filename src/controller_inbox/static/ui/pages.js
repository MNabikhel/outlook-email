/* What the reading pane shows when no email is open (the day's overview, the fraud and coding summaries),
   and the daily digest. The Settings page is settings.js. */

import { h, icon, plural, stateSaid, toast } from "./dom.js";
import { meetingTime } from "./format.js";
import { vendorUrl } from "./vendor.js";
import { cautionChip, edgeClass, levelTag } from "./lists.js";

const enc = encodeURIComponent;
const mailLink = (id, text, listKey) => h("a", { href: `/app/mail/${enc(id)}${listKey ? `?in=${enc(listKey)}` : ""}`, dataset: { nav: "" } }, text);

function kpi(label, value, tone = "", href = "") {
  const inner = [h("span", null, label), h("b", { class: value ? null : "none" }, String(value))];
  return href ? h("a", { class: `kpi ${tone}`, href, dataset: { nav: "" } }, inner, icon("right", 13)) : h("div", { class: `kpi ${tone}` }, inner);
}

function card(title, ...children) {
  return h("section", { class: "card" }, title ? h("h2", { class: "rd-h" }, title) : null, ...children);
}

// Each email has the edge it has in the lists (a task, with no importance of its own, none).
function itemList(items, empty, render) {
  return items.length ? h("ul", { class: "plain-list" }, items.map((item) => h("li", { class: edgeClass(item) || null }, render(item)))) : h("p", { class: "muted" }, empty);
}

export function emptyReader(text, hints = true) {
  return h(
    "div",
    { class: "rd-empty" },
    icon("mail", 28),
    stateSaid(text),
    hints
      ? h(
          "p",
          { class: "muted small keys" },
          h("kbd", null, "j"),
          " ",
          h("kbd", null, "k"),
          " to move · ",
          h("kbd", null, "Enter"),
          " to open · ",
          h("kbd", null, "e"),
          " done · ",
          h("kbd", null, "?"),
          " all shortcuts"
        )
      : null
  );
}

/* With no mail at all, Today says how to get some in, as the classic "Get started" page does. */
export function getStarted(meta, actions) {
  const running = meta.job && meta.job.state === "running";
  if (meta.outlook_reading)
    return h(
      "div",
      { class: "page" },
      h(
        "div",
        { class: "page-inner narrow get-started" },
        h("p", { class: "kicker" }, meta.today_long),
        h("h1", { class: "page-title" }, "Your mail comes from Outlook"),
        h("p", { class: "lede" }, "CloseDesk is connected to Outlook. Your mail shows here by itself, the newest first: there is nothing to save or add."),
        h("p", null, meta.outlook_reading),
        ...notRead(meta.not_read, actions),
        h("p", { class: "muted small" }, "How the reading is set up: ", h("a", { href: "/app/settings#set-outlook", dataset: { nav: "" } }, "Settings → Sync inbox"), ".")
      )
    );
  return h(
    "div",
    { class: "page" },
    h(
      "div",
      { class: "page-inner narrow get-started" },
      h("p", { class: "kicker" }, meta.today_long),
      h("h1", { class: "page-title" }, "Get started"),
      h("p", { class: "lede" }, "No mail yet. Save emails from Outlook as files, then drop them anywhere on this page."),
      ...notRead(meta.not_read, actions),
      h(
        "ol",
        { class: "set-steps" },
        h("li", null, h("b", null, "New Outlook:"), " right-click an email and choose ", h("b", null, "Save as"), ". ", h("b", null, "Outlook on the web:"), " right-click it and choose ", h("b", null, "Download"), ". ", h("b", null, "Classic Outlook, or Outlook for Mac:"), " drag emails from the list to a folder or the desktop."),
        h("li", null, "Drop the saved files here, or click ", h("b", null, "Add mail files"), ". Each email is sorted, summarized and searchable, with or without a local model."),
        h("li", null, "Or save them straight into the drop folder, which is read by itself while CloseDesk is open: ", h("code", { class: "path" }, meta.drop_folder || "inbox/incoming"), "."),
        meta.outlook_ready ? h("li", null, "Or let CloseDesk copy your mail from Outlook, read only: ", h("a", { href: "/app/settings#set-outlook", dataset: { nav: "" } }, "Settings → Sync inbox"), ".") : null
      ),
      h(
        "div",
        { class: "row-actions" },
        h("button", { type: "button", class: "btn btn-primary", dataset: { action: "add-mail-files" } }, icon("plus", 14), "Add mail files"),
        h("button", { type: "button", class: "btn", disabled: running, onclick: actions.processMail }, icon("play", 14), running ? "Processing…" : "Process new mail"),
        h("button", { type: "button", class: "btn", "data-once": true, onclick: actions.openDropFolder }, icon("folder", 14), "Open the drop folder"),
        h("button", { type: "button", class: "btn", onclick: actions.loadSample }, "Load sample mailbox")
      ),
      h("p", { class: "muted small" }, "The sample mailbox lets you try it first; it is removed the first time you process your own mail. ", h("a", { href: "/app/settings#set-mail-in", dataset: { nav: "" } }, "More on getting mail in"), ".")
    )
  );
}

/* Mail CloseDesk knows it couldn't read (a message Outlook won't hand over, Microsoft 365 asking for a sign-in): named,
   so it can be opened where it is, until it comes in. */
function notRead(rows, actions) {
  return (rows || []).map((row) =>
    h(
      "section",
      { class: "card not-read" },
      h("h2", { class: "rd-h" }, icon("alert", 14), " ", row.title),
      h("p", null, row.text),
      row.items.length ? itemList(row.items, "", (item) => [h("b", null, item.title), h("small", null, item.text)]) : null,
      row.files_to && actions
        ? h(
            "div",
            { class: "row-actions" },
            h("button", { type: "button", class: "btn btn-sm", "data-once": true, onclick: () => actions.openFailed() }, "Open the folder"),
            h("button", { type: "button", class: "btn btn-sm btn-primary", title: "Take this off Today. The files stay in their folder.", onclick: () => actions.okFailed(row.files_to) }, "Take off Today")
          )
        : null
    )
  );
}

/* A gentle line when a downloaded model fits this computer better than the one answering. Nothing changes until
   the user clicks Load; Keep stops CloseDesk asking about this model. */
function modelTip(tip, actions) {
  if (!tip || !actions || !actions.loadModel) return null;
  return h(
    "div",
    { class: "model-tip", role: "status" },
    h("p", null, tip.message),
    h(
      "div",
      { class: "model-tip-actions" },
      h("button", { type: "button", class: "btn btn-sm btn-primary", onclick: (event) => actions.loadModel(tip, event.currentTarget) }, `Load ${tip.suggested}`),
      h("button", { type: "button", class: "btn btn-sm", onclick: (event) => actions.keepModel(tip, event.currentTarget) }, `Keep ${tip.current}`)
    )
  );
}

/* After an update: mail an older version read can be sorted again. Asked once; either answer puts it away. */
function sortOffer(offer, actions) {
  if (!offer || !actions || !actions.sortAgain) return null;
  return h(
    "div",
    { class: "sort-offer", role: "status" },
    h("p", null, offer.message, " ", h("span", { class: "muted" }, offer.detail)),
    h(
      "div",
      { class: "model-tip-actions" },
      h("button", { type: "button", class: "btn btn-sm", onclick: (event) => actions.sortAgain("yes", event.currentTarget) }, "Sort again"),
      h("button", { type: "button", class: "btn btn-sm btn-quiet", onclick: (event) => actions.sortAgain("no", event.currentTarget) }, "Not now")
    )
  );
}

/** The figures count tasks, the list's filters its emails: where the two differ (an email with two tasks, one put away),
    the figure says what it counts, so the same words never stand by two numbers. */
const tasksSaid = (words, tasks, emails) => (tasks === emails ? words : `Tasks ${words.toLowerCase()}`);

export function todayView(data, meta, actions) {
  if (!meta.counts.emails && actions) return getStarted(meta, actions);
  const k = data.kpis;
  // The line over the list says how many are left, beside this: said large here only once the day is done.
  const over = !data.today.left;
  return h(
    "div",
    { class: "page" },
    h(
      "div",
      { class: "page-inner today-overview" },
      h("h1", { class: "page-title" }, over ? data.today.lead : "Today at a glance"),
      over && data.today.rest ? h("p", { class: "lede" }, data.today.rest) : null,
      fraudCheckLink(data),
      meta.finance ? h("p", { class: "lede" }, `${plural(meta.days_to_close, "day")} to month-end`) : null,
      alertsCard(data),
      h(
        "div",
        { class: "kpis" },
        kpi("Open tasks", k.open_actions, "", "/app/tasks"),
        kpi(tasksSaid("Overdue", k.overdue_actions, data.focus.filter((row) => row.overdue).length), k.overdue_actions, k.overdue_actions ? "warn" : ""),
        kpi(tasksSaid("Due today", k.due_today, data.focus.filter((row) => row.due_today).length), k.due_today),
        kpi("Held for fraud", meta.counts.fraud_alerts, meta.counts.fraud_alerts ? "danger" : "", "/app/fraud"),
        meta.coding.review && !meta.coding.waiting ? kpi("AP to code", meta.coding.review, "", "/app/coding") : null
      ),
      ...otherNews(data, meta, actions),
      h(
        "div",
        { class: "cards2" },
        meetingsCard(data.meetings_today || []),
        data.coming_up.length ? comingUp(data.coming_up, "today") : null,
        card(
          `What came in since ${data.since_label}`,
          cameIn(data, actions),
          h("p", { class: "muted small" }, `${plural(meta.counts.emails, "email")} in all · `, h("a", { href: "/app/digest", dataset: { nav: "" } }, "the daily digest"), " is this page as a file to print or forward.")
        )
      ),
      h("p", { class: "muted small keys" }, "Work down the focus list: ", h("kbd", null, "j"), "/", h("kbd", null, "k"), " to move, ", h("kbd", null, "Enter"), " to open, ", h("kbd", null, "e"), " to mark done or review a payment warning.")
    )
  );
}

/** What is due in the next 7 days, under each day: one row for each email, and none the list beside it says already. */
function comingUp(days, listKey) {
  return card(
    "Also coming up in the next 7 days",
    days.length
      ? [
          days.map((day) => [
            h("h3", { class: "day-h" }, day.label),
            itemList(day.items, "", (item) => [cautionChip(item), mailLink(item.email_id, item.title, listKey), h("small", null, `${item.subject}${item.more ? ` · +${item.more} more` : ""}`)]),
          ]),
          h("p", { class: "muted small" }, `Besides what is in the list${listKey ? "" : " above"}.`),
        ]
      : h("p", { class: "muted" }, "Nothing else is dated in the next 7 days.")
  );
}

/** The heading over the held mail (digest.alerts_title): "verify by phone" only while all of it waits for that call. */
function alertsTitle(alerts) {
  const marked = alerts.filter((item) => item.marked_fraud).length;
  if (!marked) return "Do not process — verify by phone";
  return marked === alerts.length ? "Do not process — marked as fraud" : "Do not process";
}

/** Finished, with an email still held as possible payment fraud: where to look at it. */
export const fraudCheckLink = (data) =>
  data.today.held_off ? h("p", { class: "small" }, h("a", { class: "link-arrow", href: "/app/fraud", dataset: { nav: "" } }, "Open the fraud check", icon("right", 12))) : null;

/** One closed line on every email that came in. Opened, it lists the filed ones: "Needs me" puts one on Today, and those
    with nothing left to do are marked done together. */
export function cameIn(data, actions) {
  const n = data.today.undo;
  const line = cameLine(data.today.came_in, actions);
  const waiting = data.today.files_waiting ? h("p", { class: "files-waiting" }, data.today.files_waiting) : null;
  if (waiting && !n) return h("div", null, waiting, line);
  return n ? h("div", null, waiting, line, h("button", { type: "button", class: "btn btn-sm came-undo", onclick: (event) => actions.undoFiled(event.currentTarget) }, `Undo (${n} marked done)`)) : line;
}

function cameLine(came, actions) {
  if (!came.filed.length) return h("p", { class: "came-in" }, came.line);
  const n = came.closable.length;
  return h(
    "details",
    { class: "came-in", open: actions.cameOpen(), ontoggle: (event) => actions.cameOpen(event.currentTarget.open) },
    h("summary", { dataset: { keep: "came-in" } }, came.line, " ", h("span", { class: "look" }, "Look them over")),
    h(
      "ul",
      { class: "plain-list" },
      came.filed.map((item) =>
        h(
          "li",
          { class: edgeClass(item) || null },
          h(
            "div",
            { class: "came-words" },
            h(
              "p",
              null,
              levelTag(item),
              h("b", null, item.sender),
              [item.amount_label, item.due_label ? `Due ${item.due_label}` : "", item.tasks ? plural(item.tasks, "task") : "", item.caution ? "Check before paying" : ""]
                .filter(Boolean)
                .map((said) => h("span", { class: "came-fact" }, said))
            ),
            mailLink(item.id, item.summary || item.subject, "today")
          ),
          h("button", { type: "button", class: "btn btn-sm", title: "Put it on Today until you mark it done", "aria-label": `Needs me: ${item.subject}`, onclick: (event) => actions.needsMe(item.id, event.currentTarget) }, "Needs me")
        )
      )
    ),
    came.filed_count > came.filed.length ? h("p", { class: "muted small" }, `The first ${came.filed.length} of ${came.filed_count} filed emails. The others are in Informational and Reference.`) : null,
    n ? h("button", { type: "button", class: "btn btn-sm came-done", onclick: (event) => actions.filedDone(came.closable, event.currentTarget) }, came.kept ? `Mark the other ${n} done` : n === 1 ? "Mark it done" : `Mark all ${n} done`) : null,
    came.kept ? h("p", { class: "muted small" }, came.kept_said) : null
  );
}

const keptSaid = (n) => `${n} ${n === 1 ? "stays here: it has a task, a date or a bill, is on Today, or asks" : "stay here: they have a task, a date or a bill, are on Today, or ask"} you to check before paying.`;

/** In Informational and Reference: those with nothing left to do, marked done together, and how many stay. */
export function clearFolder(items, actions) {
  const ids = items.filter((item) => item.data.closable && !item.leaving).map((item) => item.emailId);
  if (ids.length < 2) return null;
  const kept = items.filter((item) => !item.leaving).length - ids.length;
  return h(
    "div",
    { class: "list-clear" },
    h("button", { type: "button", class: "btn btn-sm", onclick: (event) => actions.folderDone(ids, event.currentTarget, kept ? ` ${keptSaid(kept)}` : "") }, kept ? `Mark the other ${ids.length} done` : `Mark all ${ids.length} done`),
    kept ? h("p", { class: "muted small" }, keptSaid(kept)) : null
  );
}

/** Discounts for paying early that end within a week. */
function discountCard({ rows, more }) {
  if (!rows.length) return null;
  const box = card(
    "Pay early and save",
    h(
      "ul",
      { class: "plain-list" },
      rows.map((d) => h("li", null, mailLink(d.id, [d.vendor, d.invoice].filter(Boolean).join(" · "), "bills"), h("small", null, d.line)))
    ),
    more ? h("p", { class: "small" }, `${more} more on `, h("a", { href: "/app/bills", dataset: { nav: "" } }, "Bills to pay"), ".") : null,
    h("p", { class: "muted small" }, "CloseDesk can't see what has been paid. Check the bill's terms before you take anything off.")
  );
  box.classList.add("pay-early");
  return box;
}

/** The day is done: what comes next, as far as the calendar and the bills say. */
const nextCard = (data) => (data.today.next.length ? card("Next", ...data.today.next.map((said) => h("p", { class: "day-next" }, said))) : null);

/** The payment warnings, first of all on Today. */
function alertsCard(data) {
  if (!data.alerts || !data.alerts.length) return null;
  return h(
    "section",
    { class: "card card-danger" },
    h("h2", { class: "rd-h" }, icon("alert", 14), ` ${alertsTitle(data.alerts)}`),
    // Each says it is held when Settings → Appearance asks for the importance on each email, as the digest's box does.
    itemList(data.alerts, "", (item) => [levelTag(item), mailLink(item.id, item.subject, "today"), h("small", null, `${item.sender} · ${item.summary || ""}`)])
  );
}

/** Whether to sort the mail again after an update, a model that would fit better, mail that couldn't be read, discounts
    that end soon, and what comes next. */
const otherNews = (data, meta, actions) =>
  [sortOffer(meta && meta.sort_again, actions), modelTip(meta && meta.model_tip, actions), ...notRead(meta && meta.not_read, actions), discountCard(data.today.discounts), nextCard(data)].filter(Boolean);

/** The top of Today for a phone, which shows the list on its own and these above it (main.js). */
export function todayBrief(data, meta, actions) {
  return [alertsCard(data), ...otherNews(data, meta, actions), meetingsCard(data.meetings_today || [])].filter(Boolean);
}

/* Today's meetings, each opening in the calendar beside the mail about it. A doubtful invitation's (a lookalike's,
   or with a payment caution) says to check who sent it, as the calendar does: this is where people click to join. */
export function meetingsCard(meetings) {
  if (!meetings.length) return null;
  return card(
    "Today's meetings",
    h(
      "ul",
      { class: "plain-list meetings" },
      meetings.map((m) =>
        h(
          "li",
          { class: m.cancelled ? "cancelled" : "" },
          h(
            "a",
            {
              href: `/app/calendar?${new URLSearchParams({ view: "day", date: m.start.slice(0, 10), meeting: m.id })}`,
              dataset: { nav: "" },
              ...(m.caution ? { "aria-label": `${m.subject}. ${m.caution}` } : {}),
            },
            m.subject
          ),
          h("small", null, [meetingTime(m), m.location, m.cancelled ? "cancelled" : "", m.off_calendar ? "not on your Outlook calendar" : ""].filter(Boolean).join(" · ")),
          m.caution ? h("p", { class: "tag tag-due_soon cal-caution-note", "aria-hidden": "true" }, icon("alert", 13), " ", m.caution) : null
        )
      )
    ),
    // Beside the list, not in its heading: read out, the heading said "Today's meetings Calendar".
    h("p", { class: "small" }, h("a", { class: "link-arrow", href: "/app/calendar", dataset: { nav: "" } }, "Open the calendar", icon("right", 12))
    )
  );
}

/* The same two numbers as the side bar (held) and the emails' own notes (caution): mail the user cleared is neither. */
function flaggedSaid({ held, caution }, checking) {
  if (!held && !caution) return checking ? "Nothing is flagged so far." : "Nothing is flagged right now.";
  if (!held) return `${plural(caution, "email")} to double-check before paying.`;
  return `${plural(held, "email")} held right now${caution ? `, ${caution} more to double-check` : ""}.`;
}

const logged = (event) => event.charAt(0).toUpperCase() + event.slice(1).replace(/_/g, " ");

export function fraudView(data) {
  return h(
    "div",
    { class: "page" },
    h(
      "div",
      { class: "page-inner" },
      h("h1", { class: "page-title" }, flaggedSaid(data.counts, data.checking)),
      data.checking ? h("p", { class: "note" }, data.checking) : null,
      data.counts.all > data.flagged.length ? h("p", { class: "muted small" }, `The list shows the first ${data.flagged.length} of ${data.counts.all}.`) : null,
      h("p", { class: "lede" }, "Before you pay or change anything, phone the sender on a number you already have. Until you answer the fraud check of a held email, nothing on it is processed and its files stay locked."),
      h(
        "details",
        { class: "lede" },
        h("summary", null, "Why an email is held, or marked Caution"),
        h("p", null, `An email is held as possible payment fraud when its sender asks, in their own words, to change bank details or to buy gift cards and you haven't said you trust them, when such a request in a file or a quoted email comes with other warning signs, when bank details come from an address almost like the real one, or when you report it or have taught its sender's mail as a payment-instruction change. Other signs add up to a score: from ${data.caution_at}, and for any other word of changed bank details, an email gets a “double-check before paying” note that doesn't block work.`)
      ),
      h(
        "div",
        { class: "kpis" },
        kpi("Held", data.counts.held, data.counts.held ? "danger" : ""),
        kpi("Caution", data.counts.caution, data.counts.caution ? "warn" : ""),
        data.counts.cleared ? kpi("Cleared by you", data.counts.cleared) : null,
        kpi("Trusted domains", data.trusted_domains),
        kpi("Trusted senders", data.trusted_senders),
        kpi("Reported", data.reported)
      ),
      card(
        "Fraud log",
        itemList(data.log, "Nothing logged yet. Flags, level changes, and your verdicts appear here.", (row) => [
          row.email_id ? mailLink(row.email_id, row.subject || "(no subject)", "fraud") : h("b", null, row.sender_email),
          h("small", null, [logged(row.event), row.when, row.level ? `${row.level} ${row.score}` : "", row.note].filter(Boolean).join(" · ")),
        ]),
        h("p", { class: "small" }, h("a", { href: "/fraud" }, "Manage trusted and reported domains"), " · ", h("a", { href: "/fraud/log.csv", download: true }, "Download the log (CSV)"))
      )
    )
  );
}

const codesExample = () => ["One row each in the workbook, for example ", h("b", null, "Office supplies"), " and ", h("code", { class: "cost-code" }, "1100.6110.100"), ". Save it, and CloseDesk suggests a code for every AP invoice."];

const codingButtons = (first, { openCodes, check }) =>
  h(
    "div",
    { class: "row-actions" },
    h("button", { type: "button", class: `btn${first ? " btn-primary" : ""}`, "data-once": true, onclick: (event) => openCodes(event.currentTarget) }, icon("external", 14), "Open workbook"),
    h("button", { type: "button", class: "btn", "data-once": true, onclick: (event) => check(event.currentTarget) }, icon("refresh", 14), "Check invoices again")
  );

/** The same above the list, where the window has no room for the page beside it. */
export function codingBrief(data, actions) {
  const first = data.counts.waiting;
  return [first ? h("h2", { class: "card-h" }, "Add your cost codes to start.") : null, first ? h("p", { class: "small" }, ...codesExample()) : null, ...data.warnings.map((warning) => h("p", { class: "note" }, warning)), codingButtons(first, actions)].filter(Boolean);
}

/** ``openCodes`` opens the workbook in Excel, ``check`` looks for its codes on every invoice again. */
export function codingView(data, { openCodes, check }) {
  const c = data.counts;
  const first = c.waiting; // no code in the workbook yet: what to do, not what couldn't be done
  return h(
    "div",
    { class: "page" },
    h(
      "div",
      { class: "page-inner" },
      h("h1", { class: "page-title" }, first ? "Add your cost codes to start." : c.review ? `${plural(c.review, "invoice")} to review.` : "Every AP invoice is confirmed."),
      first
        ? h("p", { class: "lede" }, ...codesExample())
        : h("p", { class: "lede" }, "Codes come from your workbook: a code printed on the invoice, the one you last confirmed for the sender, or a description whose words are on it. Nothing is final until you confirm it."),
      first ? null : h("div", { class: "kpis" }, kpi("Suggested", c.suggested), kpi("No code found", c.unmatched, c.unmatched ? "warn" : ""), kpi("Confirmed", c.confirmed, "ok"), kpi("Codes in workbook", data.codebook_size)),
      data.warnings.map((warning) => h("p", { class: "note" }, warning)),
      codingButtons(first, { openCodes, check })
    )
  );
}

/** What the bills of each week add up to, each a button that narrows the list to them (``show``). */
function billWeeks(data, show) {
  if (!data.count && !data.on_hold.count) return null;
  return h(
    "div",
    { class: "bill-weeks" },
    data.groups
      // Held back and no due date are shown only when a bill is in them.
      .filter((group) => group.key !== "old" && (!["hold", "undated"].includes(group.key) || group.count))
      .map((group) =>
        h(
          "button",
          { type: "button", class: `bill-week${group.key === "overdue" && group.count ? " late" : group.key === "hold" ? " hold" : ""}`, disabled: !group.count, onclick: () => show(group.key) },
          h("span", null, group.label),
          (group.totals.length ? group.totals : ["—"]).map((total) => h("b", null, total)),
          h("small", null, plural(group.owed, "bill"))
        )
      )
  );
}

const billsTotal = (data) =>
  !data.count ? "No bills to pay." : data.count === data.uncounted ? "Nothing here is added up: each bill says why." : `${data.totals.join(" + ") || "No amounts read"} in ${plural(data.count - data.uncounted, "bill")}`;

/** What is on hold, beside the total it isn't in. */
const holdSaid = (data) => {
  const { count, totals } = data.on_hold;
  if (!count) return null;
  return h("p", { class: "bills-hold" }, `${data.count ? "Another " : ""}${totals.join(" + ") || "No amount read"} in ${plural(count, "bill")} is on hold${data.count ? " and not in this sum" : ""}.`);
};

/** The discounts for paying early that are still open. */
const discountsSaid = (data) => (data.discounts.line ? h("p", { class: "bills-discounts" }, data.discounts.line) : null);

/** "Which bill is this about?": a colleague asked to hold something, and it isn't clear which bill. ``pay`` saves the
    answer. */
function askWhich(data, pay) {
  if (!data.asks.length) return null;
  const open = data.groups.flatMap((group) => group.bills);
  const one = (ask) => {
    const hold = (id, key) => pay({ id, bill: key, state: "hold", note: ask.id });
    const others = open.filter((bill) => !ask.bills.some((offered) => offered.id === bill.id && offered.key === bill.key));
    const pick = h(
      "select",
      { class: "set-select ask-pick", "aria-label": "Another bill", onchange: () => pick.value && hold(others[pick.value].id, others[pick.value].key) },
      h("option", { value: "" }, ask.bills.length ? "Another bill…" : "Choose the bill…"),
      others.map((bill, i) => h("option", { value: String(i) }, bill.label))
    );
    return h(
      "div",
      { class: "ask-which" },
      h("p", null, ask.line, " ", h("a", { href: `/app/mail/${enc(ask.id)}?in=bills`, dataset: { nav: "", focus: "said" } }, "Open the email")),
      h(
        "div",
        { class: "row-actions" },
        ask.bills.map((bill) => h("button", { type: "button", class: "btn btn-sm", onclick: () => hold(bill.id, bill.key) }, bill.label)),
        ask.all.length
          ? h(
              "button",
              { type: "button", class: "btn btn-sm", title: ask.all.map((bill) => bill.label).join("\n"), onclick: () => hold(ask.id, "all") },
              ask.all.length === 2 ? "Both of these" : `All ${ask.all.length} of these`
            )
          : null,
        others.length ? pick : null,
        h("button", { type: "button", class: "btn btn-sm btn-quiet", onclick: () => pay({ id: ask.id, state: "not" }) }, "Not one of these bills")
      )
    );
  };
  return h(
    "section",
    { class: "card card-ask" },
    h("h2", { class: "rd-h" }, "Which bill is this about?"),
    h("p", { class: "muted small" }, "A colleague asked to hold a payment. The bill you choose is put on hold with their words."),
    data.asks.slice(0, 3).map(one),
    data.asks.length > 3 ? h("p", { class: "muted small" }, `${data.asks.length - 3} more after these.`) : null
  );
}

/** What is owed to each vendor, the biggest sum first: only bills in the total (bills.owed_to). Each opens the vendor's
    page, or the bill due first where there is none. One vendor alone is what the title says already. */
const VENDORS_SHOWN = 8;
function owedTo(data) {
  const owed = data.owed_to || [];
  if (owed.length < 2) return null;
  const rest = owed.length - VENDORS_SHOWN;
  return card(
    "Owed to each vendor",
    h(
      "ul",
      { class: "plain-list owed-to" },
      owed.slice(0, VENDORS_SHOWN).map((one) =>
        h(
          "li",
          null,
          one.key ? h("a", { href: vendorUrl(one.key), dataset: { nav: "" } }, one.name) : mailLink(one.id, one.name, "bills"),
          h("b", { class: "num" }, one.totals.length ? one.totals.map((total) => h("span", null, total)) : h("span", { class: "muted" }, "No amount read")),
          h(
            "small",
            null,
            plural(one.count, "bill"),
            one.due_label ? [" · ", h("span", { class: one.late ? "vd-late" : null }, one.late ? `overdue since ${one.due_label}` : `${one.count > 1 ? "first due" : "due"} ${one.due_label}`)] : " · no due date",
            one.unread && one.totals.length ? ` · no amount read on ${one.unread}` : ""
          ),
          one.check ? h("span", { class: "chip chip-warn" }, icon("alert", 12), "Check before paying") : null
        )
      )
    ),
    rest > 0 ? h("p", { class: "muted small" }, `${plural(rest, "more vendor")} in the list.`) : null
  );
}

/** What the total leaves out, and the bills as a spreadsheet. */
function billsNotes(data) {
  const old = data.groups.find((group) => group.key === "old");
  return [
    data.older ? h("p", { class: "small" }, data.older) : null,
    data.no_amount || data.uncounted
      ? h(
          "p",
          { class: "muted small" },
          [data.uncounted ? `${plural(data.uncounted, "more bill")} not added up: ${data.uncounted_said}.` : "", data.no_amount ? `No amount was read on ${plural(data.no_amount, "bill")}.` : ""].filter(Boolean).join(" ")
        )
      : null,
    data.count || data.on_hold.count || (old && old.count) ? h("p", { class: "small" }, h("a", { href: "/bills.csv", download: true }, "Download as a spreadsheet (CSV)")) : null,
  ];
}

/** What was marked not a bill, and the done bills of emails with another to pay, each with a way back. */
function takenOff(data, putBack) {
  if (!data.off.length) return null;
  return h(
    "details",
    { class: "card taken-off" },
    h("summary", null, `Taken off this list (${data.off.length})`),
    putBackList(data.off, putBack)
  );
}

/** Bills off the list, each with Put back. */
const putBackList = (bills, putBack) =>
    itemList(bills, "", (bill) => [
      mailLink(bill.id, bill.vendor, "bills"),
      h("small", null, [bill.mark === "done" ? "Done" : "Not a bill", bill.invoice || bill.file || bill.subject, bill.amount_label].filter(Boolean).join(" · ")),
      h("button", { type: "button", class: "btn btn-sm", "aria-label": `Put back ${bill.vendor} ${bill.invoice || bill.file || bill.subject}${bill.which ? `, ${bill.which}` : ""}`, onclick: (event) => putBack(bill, event.currentTarget) }, "Put back"),
    ]);

/** The bills marked done in the last days, the last first, to put back one marked by mistake. */
function doneLately(data, putBack) {
  if (!data.lately.bills.length) return null;
  return h(
    "details",
    { class: "card taken-off done-lately" },
    h("summary", null, `Marked done lately (${data.lately.bills.length})`),
    h("p", { class: "muted small" }, data.lately.said),
    putBackList(data.lately.bills, putBack)
  );
}

/** What the pay applications say is held back: one line, opened to a row for each contract. */
function retainageHeld(data) {
  const held = data.retainage;
  if (!held || !held.rows.length) return null;
  return h(
    "details",
    { class: "card retainage" },
    h("summary", null, held.title),
    h("p", { class: "muted small" }, held.about),
    itemList(held.rows, "", (row) => [
      mailLink(row.id, row.vendor, "bills"),
      " ",
      h("b", { class: "num" }, row.amount_label),
      h("small", null, [row.percent, row.contract, row.pay_app, row.period && `to ${row.period}`].filter(Boolean).join(" · ")),
      row.note ? h("small", null, row.note) : null,
    ])
  );
}

/** The way to choose bills to pay together, and to the runs made before (pay_run.js). */
const payRunLink = () => h("p", { class: "row-actions bills-run" }, h("a", { class: "btn btn-sm", href: "/app/pay-run", dataset: { nav: "" } }, "Make a payment run"));

/** Bills to pay above its list, in a window too narrow for the overview beside it: the total, the weeks, what the
    total leaves out and the spreadsheet, and what was taken off. */
export function billsBrief(data, { show, putBack, pay }) {
  return [data.count ? h("p", { class: "bills-total" }, billsTotal(data)) : null, holdSaid(data), discountsSaid(data), askWhich(data, pay), billWeeks(data, show), payRunLink(), ...billsNotes(data), retainageHeld(data), doneLately(data, putBack), takenOff(data, putBack)].filter(Boolean);
}

/** Bills to pay: what each week adds up to, the ones not to pay, and what is long past due. ``clearOld`` marks
    those done; ``show`` narrows the list beside it to a group; ``putBack`` puts back one that was taken off. */
export function billsView(data, { clearOld, show, putBack, pay }) {
  const old = data.groups.find((group) => group.key === "old");
  const [older, notes, csv] = billsNotes(data);
  const held = data.held.length
    ? h(
        "section",
        { class: "card card-danger" },
        h("h2", { class: "rd-h" }, icon("alert", 14), data.held.every((bill) => bill.said_fraud) ? " Do not pay" : " Do not pay — verify by phone"),
        itemList(data.held, "", (bill) => [mailLink(bill.id, bill.vendor, "bills"), h("small", null, [bill.subject, bill.amount_label].filter(Boolean).join(" · "))]),
        h("p", { class: "muted small" }, "Held as possible payment fraud, and not in the totals.")
      )
    : null;
  return h(
    "div",
    { class: "page" },
    h(
      "div",
      { class: "page-inner bills-overview" },
      h("h1", { class: "page-title" }, billsTotal(data)),
      holdSaid(data),
      billWeeks(data, show),
      payRunLink(),
      notes,
      discountsSaid(data),
      older,
      held,
      askWhich(data, pay),
      owedTo(data),
      old && old.count
        ? card(
            old.label,
            h("p", null, `${plural(old.count, "bill")}${old.totals.length ? `, ${old.totals.join(" + ")}` : ""}. Most likely paid already, so not in the totals.`),
            h(
              "div",
              { class: "row-actions" },
              h("button", { type: "button", class: "btn btn-sm", onclick: () => show("old") }, "Show them"),
              data.old_to_clear
                ? h("button", { type: "button", class: "btn btn-sm", onclick: (event) => clearOld(event.currentTarget) }, icon("check", 14), old.count === 1 ? "Mark it done" : data.old_to_clear === old.count ? `Mark all ${old.count} done` : `Mark the other ${data.old_to_clear} done`)
                : null
            ),
            data.old_to_clear < old.count ? h("p", { class: "muted small" }, `${old.count - data.old_to_clear} put away until later ${old.count - data.old_to_clear === 1 ? "stays" : "stay"} here.`) : null
          )
        : null,
      retainageHeld(data),
      doneLately(data, putBack),
      takenOff(data, putBack),
      h("p", { class: "muted small" }, "The invoices vendors sent you, by the day they are due. CloseDesk can't see what has been paid: mark a bill done once it is. What colleagues wrote about a bill is shown on it. CloseDesk reads the words; you decide."),
      csv
    )
  );
}

/* ---------- Digest ---------- */

export function digestView(data, { rebuild } = {}) {
  const p = data.payload;
  const said = (day) => (data.said || {})[day] || day;
  // The latest days are listed here; the classic page has every day with its numbers.
  const history = data.history || [];
  const past = history.length
    ? h(
        "section",
        { class: "card", id: "past-digests" },
        h("h2", { class: "rd-h" }, "Past digests"),
        h("ul", { class: "plain-list" }, history.map((day) => h("li", null, day === data.date ? h("b", null, said(day)) : h("a", { href: `/app/digest?date=${enc(day)}`, dataset: { nav: "" } }, said(day))))),
        h("p", { class: "muted small" }, h("a", { href: "/digests" }, "Every past digest"), " (classic view).")
      )
    : null;
  const nav = h(
    "div",
    { class: "doc-nav" },
    data.older ? h("a", { class: "btn btn-sm", href: `/app/digest?date=${enc(data.older)}`, dataset: { nav: "" } }, "← ", said(data.older)) : null,
    data.date && !p ? h("span", { class: "doc-date" }, said(data.date)) : null, // a digest has its day above its title
    data.newer ? h("a", { class: "btn btn-sm", href: `/app/digest?date=${enc(data.newer)}`, dataset: { nav: "" } }, said(data.newer), " →") : null,
    p ? h("span", { class: "rd-bar-gap" }) : null, // with no digest the buttons stand at the left, under its words
    data.printable ? h("a", { class: "btn btn-sm", href: data.printable, target: "_blank", rel: "noopener" }, icon("external", 14), "Page to print or save") : null,
    data.printable ? h("button", { type: "button", class: "btn btn-sm", onclick: () => window.print() }, "Print") : null,
    past ? h("a", { class: "btn btn-sm", href: "#past-digests" }, "Past digests") : null
  );
  if (!p) {
    return h("div", { class: "page" }, h("div", { class: "page-inner state-page" }, icon("digest", 28), h("h1", { class: "page-title" }, "No digest yet."), h("p", { class: "lede" }, "The digest is Today as a page to print or forward. One is saved each day CloseDesk reads new mail."), rebuild ? h("p", null, h("button", { type: "button", class: "btn btn-primary", onclick: (event) => rebuild(event.currentTarget) }, "Write today's digest")) : null, nav, past));
  }
  // An email says its importance when Settings → Appearance asks for it, as in the lists (a task has none of its own).
  const list = (items, empty, summary = false) =>
    itemList(items || [], empty, (item) => [
      levelTag(item),
      cautionChip(item),
      mailLink(item.email_id || item.id, item.title || item.subject),
      h("small", null, [item.sender || item.priority || "", item.due_label || item.due_date || item.due ? `due ${item.due_label || item.due_date || item.due}` : "", item.amount ? item.amount_label || `$${Number(item.amount).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : ""].filter(Boolean).join(" · ")),
      item.mark ? h("p", { class: "small" }, item.mark) : null,
      summary && item.summary ? h("p", { class: "muted small" }, item.summary) : null,
    ]);
  // A card that lists the first few says how many more there are, and shows them: what was open on the digest's own day
  // is only here.
  const few = (items, most, ...how) => {
    items = items || [];
    const box = list(items, ...how);
    if (items.length <= most) return [box];
    // The rest are on the page, out of sight on screen only: paper can't be clicked, so it has them all.
    const rest = [...box.children].slice(most);
    rest.forEach((row) => row.classList.add("unshown"));
    const more = h("button", { type: "button", class: "btn btn-sm", onclick: () => {
      rest.forEach((row) => row.classList.remove("unshown"));
      more.remove();
      const link = rest[0].querySelector("a");
      if (link) link.focus({ preventScroll: true });
    } }, `Show ${items.length - most} more`);
    return [box, more];
  };
  const undated = p.undated_actions || [];
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(data.markdown || "");
      toast("Copied. Paste it into an email or notes.");
    } catch (error) {
      toast("Couldn't copy. Select the text instead.", { tone: "error" });
    }
  };
  return h(
    "div",
    { class: "page" },
    h(
      "div",
      { class: "page-inner" },
      nav,
      h("p", { class: "kicker" }, `Daily digest · ${p.date_long || p.date}`),
      h("h1", { class: "page-title" }, p.headline || `Digest for ${p.date}`),
      p.window ? h("p", { class: "lede" }, `Covers mail since ${p.window.since_label}; open tasks carry over until you mark them done.`) : null,
      data.today && data.written
        ? h(
            "p",
            { class: "muted small written" },
            `${data.written}. What you have done since is still on it. `,
            rebuild ? h("button", { type: "button", class: "btn btn-sm", onclick: (event) => rebuild(event.currentTarget) }, "Rebuild today's digest") : null
          )
        : null,
      p.critical_alerts && p.critical_alerts.length ? h("section", { class: "card card-danger" }, h("h2", { class: "rd-h" }, icon("alert", 14), ` ${alertsTitle(p.critical_alerts)}`), list(p.critical_alerts, "")) : null,
      p.focus
        ? card(
            "Your focus",
            p.focus.length
              ? h("ol", { class: "plain-list ranked" }, p.focus.map((row) => h("li", { class: edgeClass(row) || null }, h("span", { class: `tag tag-${row.kind}` }, row.label), " ", levelTag(row), " ", cautionChip(row), " ", mailLink(row.email_id, row.title), h("small", null, `${row.sender}${row.more_tasks ? ` · +${row.more_tasks} more` : ""}`))))
              : h("p", { class: "muted" }, p.more && (p.more.tasks || p.more.emails) ? "Nothing new needed you." : "Nothing needed you."),
            p.more && (p.more.tasks || p.more.emails) ? h("p", { class: "muted small" }, [p.more.tasks_said, p.more.emails_said].filter(Boolean).join(" · ")) : null
          )
        : null,
      p.new_mail
        ? h(
            "div",
            { class: "cards3" },
            [["important", "Needs you"], ["informational", "Worth knowing"], ["reference", "Filed for reference"]].map(([key, label]) =>
              card(`${label} (${(p.new_mail[key] || []).length})`, ...few(p.new_mail[key], 12, "None.", key !== "reference"))
            )
          )
        : null,
      h(
        "div",
        { class: "cards2" },
        // The call about held mail is counted and not listed here: it is in the box above.
        card("Overdue", list(p.overdue_actions, (p.kpis || {}).overdue_actions ? "Only the check of held email, listed above." : "Nothing overdue.")),
        card("Due today", list(p.due_today, (p.kpis || {}).due_today ? "Only the check of held email, listed above." : "Nothing due today.")),
        comingUp(p.coming_up || []),
        p.finance || (p.invoices_to_enter || []).length || (p.cash_to_apply || []).length
          ? card("Invoices to enter", list(p.invoices_to_enter, "No new vendor invoices."), h("h2", { class: "rd-h" }, "Cash to apply"), list(p.cash_to_apply, "No remittances."), ...(p.finance ? [h("h2", { class: "rd-h" }, "Close / reconcile"), list(p.close_items, "No close items.")] : []))
          : card(`Open tasks with no due date${undated.length ? ` (${undated.length})` : ""}`, ...few(undated, 8, "None."))
      ),
      data.markdown
        ? h("details", { class: "card" }, h("summary", { class: "rd-h" }, "Text to paste into an email or notes"), h("div", { class: "row-actions" }, h("button", { type: "button", class: "btn btn-sm", onclick: copy }, icon("copy", 14), "Copy")), h("pre", { class: "md-copy" }, data.markdown))
        : null,
      past
    )
  );
}

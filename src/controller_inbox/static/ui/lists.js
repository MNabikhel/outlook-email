/* The middle pane: what each list is, where its rows come from, how a row looks, and its quick filters. */

import { h, icon, plural } from "./dom.js";
import { getJSON } from "./api.js";

const enc = encodeURIComponent;

const mailFilters = [
  { id: "all", label: "All" },
  { id: "high", label: "High+", test: (d) => d.importance === "critical" || d.importance === "high" },
  { id: "files", label: "Files", test: (d) => d.files > 0 },
  { id: "money", label: "Amounts", test: (d) => d.amount !== null && d.amount !== undefined },
  { id: "tasks", label: "Open tasks", test: (d) => d.open_tasks > 0 },
  { id: "flagged", label: "Fraud flags", test: (d) => d.locked || d.caution },
];

const focusFilters = [
  { id: "all", label: "All" },
  { id: "late", label: "Overdue", test: (d) => d.overdue },
  { id: "today", label: "Due today", test: (d) => d.due_today },
  { id: "soon", label: "This week", test: (d) => d.kind === "due_soon" || d.kind === "due_week" },
  { id: "new", label: "New", test: (d) => d.kind === "new_task" || d.kind === "decide" },
  { id: "fraud", label: "Verify", test: (d) => d.kind === "fraud" && d.label === "Verify by phone" },
];

// Letters whose mark isn't a separate accent, and the quotation marks and dashes Outlook types by itself.
const TYPED_AS = { ł: "l", ø: "o", đ: "d", ħ: "h", ı: "i", æ: "ae", œ: "oe", ß: "ss", "’": "'", "‘": "'", "ʼ": "'", "“": '"', "”": '"', "–": "-", "—": "-", "‑": "-", "⁄": "/" };

/** Text as a filter compares it: without capitals, accents or curly quotes, so "muller" finds "Müller" and "O'Brien"
    finds "O’Brien". The server's search does the same (store._fold). */
export const folded = (text) =>
  String(text).normalize("NFKD").toLowerCase().replace(/[\u0300-\u036f]+/g, "").replace(/[łøđħıæœß’‘ʼ“”–—‑⁄]/g, (letter) => TYPED_AS[letter]).replace(/\s+/g, " ");

/** What a filter box asks for: each word, and a phrase in quotation marks as one (store.search_words). */
export const typedWords = (typed) => [...folded(typed).matchAll(/"([^"]+)"|([^\s"]+)/g)].map((m) => (m[1] || m[2]).trim()).filter(Boolean);

/** The words to filter rows by (``texts``, each ``folded``). A number is looked for without the punctuation it was copied
    with ("(88231)", "88231."). One with "#" before it stays so when a row has it so ("#12"), and is looked for without
    only when none does, as the server's search does (store._words_asked). */
export const wordsFor = (typed, texts) =>
  [...folded(typed).matchAll(/"([^"]+)"|([^\s"]+)/g)]
    .map((m) => {
      const typed = (m[1] || m[2]).trim();
      if (m[1] || !/\d\D*\d/.test(typed)) return typed;
      const word = typed.replace(/^[([]{1,8}|[.,;:!?)\]]{1,8}$/g, "");
      const bare = word.replace(/^#+/, "");
      return bare === word || texts.some((text) => hasWords(text, [word])) ? word : bare;
    })
    .filter(Boolean);

const mailText = (d) => folded(`${d.subject} ${d.sender} ${d.sender_email || ""} ${d.summary || ""} ${d.why || ""} ${d.invoice || ""} ${d.amount_label || ""} ${d.due_label || ""} ${d.later || ""} ${d.category_label || ""}`);

/** What to look for when an amount is typed: "8400", "8,400", "$8400.00" and "8,400.00" each find "$8,400.00" and
    "8400". Any other word is looked for as typed (the server's search does the same: store.amount_spellings). */
function spellings(word) {
  const match = word.match(/^[$€£]?([1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{3,11})(\.\d{1,2})?$/);
  if (!match) return [word];
  const whole = match[1].replace(/,/g, "");
  const cents = /^\.0+$/.test(match[2] || "") ? "" : match[2] || "";
  return [whole + cents, whole.replace(/\B(?=(\d{3})+$)/g, ",") + cents];
}

/** Whether a row's text (``folded``) has every word typed (``typedWords``). */
export const hasWords = (text, words) => words.every((word) => spellings(word).some((spelling) => text.includes(spelling)));

/** Whether each word typed starts a word of the text (``folded``): "ridge" starts Ridgeline, and is only in the middle
    of Stonebridge. */
export const startsWords = (text, words) =>
  words.every((word) =>
    spellings(word).some((spelling) => {
      for (let at = text.indexOf(spelling); at >= 0; at = text.indexOf(spelling, at + 1)) if (!at || !/[\p{L}\p{N}]/u.test(text[at - 1])) return true;
      return false;
    })
  );

/** Over a group of bills: which it is and what it adds up to, in lines short enough for the narrowest list, so that no
    amount is cut ("+ CA$12,345,6…"): a sum that has no room in a line starts the next. */
function headed(group) {
  const lines = [""];
  [...(group.totals.length ? [`${group.label} ·`] : [group.label]), ...group.totals.map((sum, i) => (i < group.totals.length - 1 ? `${sum} +` : sum))].forEach((part) => {
    const on = lines.at(-1);
    if (on && on.length + part.length >= 30) lines.push(part);
    else lines[lines.length - 1] = on ? `${on} ${part}` : part;
  });
  return lines.join("\n");
}

const asMail = (listKey) => (d) => ({ key: d.id, emailId: d.id, kind: "mail", data: d, text: mailText(d), done: Boolean(d.done), listKey });

/** What a list key ("today", "folder:important", "search:acme", "tasks:open", ...) means. */
export function listSpec(key) {
  const [base, arg = "", extra = ""] = key.split(":");
  if (base === "folder") {
    const done = extra === "done";
    return {
      key,
      nav: `folder:${arg}`,
      url: `/app/folder/${enc(arg)}${done ? "?done=1" : ""}`,
      api: `/api/mail?folder=${enc(arg)}${done ? "&done=1" : ""}`,
      kind: "mail",
      folder: arg,
      done,
      filters: mailFilters,
      empty: done ? "Nothing marked done here yet." : "Nothing in this folder needs you. Nice.",
      items: (data) => data.items.map(asMail(key)),
      title: (data) => (data ? data.title : arg.charAt(0).toUpperCase() + arg.slice(1)) + (done ? " · done" : ""),
    };
  }
  if (base === "search" || base === "all") {
    const q = base === "search" ? key.slice("search:".length) : "";
    return {
      key,
      nav: "all",
      url: q ? `/app/all?q=${enc(q)}` : "/app/all",
      api: q ? `/api/mail?q=${enc(q)}` : "/api/mail",
      kind: "mail",
      q,
      filters: mailFilters,
      empty: q ? `No mail mentions “${q}”. Try fewer or other words.` : "No mail yet. Process new mail to fill it.",
      items: (data) => data.items.map(asMail(key)),
      title: () => (q ? "Search" : "All mail"),
    };
  }
  if (base === "tasks") {
    const status = ["open", "done", "all"].includes(arg) ? arg : "open";
    return {
      key: `tasks:${status}`,
      nav: "tasks",
      url: `/app/tasks${status === "open" ? "" : `?status=${status}`}`,
      api: `/api/tasks?status=${status}`,
      kind: "task",
      status,
      filters: [
        { id: "all", label: "All" },
        { id: "late", label: "Overdue", test: (d) => d.overdue },
        { id: "high", label: "High+", test: (d) => d.priority === "critical" || d.priority === "high" },
        { id: "dated", label: "With a date", test: (d) => Boolean(d.due) },
      ],
      empty: status === "done" ? "No finished tasks yet." : "No open tasks. Everything is done.",
      items: (data) =>
        data.items.map((d) => ({ key: d.id, emailId: d.email_id, kind: "task", data: d, text: folded(`${d.title} ${d.detail} ${d.subject} ${d.sender} ${d.due_label || ""}`), done: d.status === "done" })),
      title: () => "Tasks",
    };
  }
  if (base === "later") {
    return {
      key: "later",
      nav: "later",
      url: "/app/later",
      api: "/api/later",
      kind: "mail",
      later: true,
      filters: mailFilters,
      empty: "Nothing is put away. On an email, Later (l) puts it away until a day you pick.",
      items: (data) => data.items.map(asMail("later")),
      title: () => "Later",
    };
  }
  if (base === "fraud") {
    return {
      key: "fraud",
      nav: "fraud",
      url: "/app/fraud",
      api: "/api/fraud",
      kind: "fraud",
      filters: [
        { id: "all", label: "All" },
        { id: "high", label: "Held", test: (d) => d.level === "high" && !d.cleared },
        { id: "caution", label: "Caution", test: (d) => d.level === "caution" && !d.cleared },
        { id: "cleared", label: "Cleared", test: (d) => d.cleared },
      ],
      empty: "Nothing is flagged right now.",
      items: (data) =>
        data.flagged.map((d) => ({ key: d.id, emailId: d.id, kind: "fraud", data: d, text: folded(`${d.subject} ${d.sender} ${d.sender_email} ${d.signals.join(" ")}`) })),
      title: () => "Fraud check",
    };
  }
  if (base === "bills") {
    // ``tile``: what it adds up to is a button of its own beside the list (pages.js billWeeks).
    const due = (...groups) => (d) => groups.includes(d.group);
    return {
      key: "bills",
      nav: "bills",
      url: "/app/bills",
      api: "/api/bills",
      kind: "bill",
      filters: [
        { id: "all", label: "All" },
        { id: "overdue", label: "Overdue", test: due("overdue"), tile: true },
        { id: "this_week", label: "This week", test: due("this_week"), tile: true },
        { id: "next_week", label: "Next week", test: due("next_week"), tile: true },
        { id: "after", label: "After that", test: due("after"), tile: true },
        { id: "undated", label: "No date", test: due("undated") },
        { id: "held", label: "Do not pay", test: (d) => d.locked },
        { id: "old", label: "Older", test: due("old") },
        // Drawn only while there are some.
        { id: "hold", label: "On hold", test: due("hold"), spare: true },
        { id: "no_ok", label: "No OK yet", test: (d) => d.no_ok, spare: true },
      ],
      empty: "No bills to pay. An invoice a vendor sends you is listed here until you mark it done.",
      // Held ones first, as Today shows them: they are the ones not to pay.
      items: (data) =>
        [
          ...data.held.map((d) => ({ ...d, group: "held", heading: "Do not pay" })),
          ...data.groups.flatMap((group) => group.bills.map((d) => ({ ...d, warned: d.warned ? data.warned : "", run: (data.in_runs || {})[`${d.id}#${d.key || ""}`] || 0, heading: headed(group) }))),
        ].map((d) => ({
          key: `${d.id}#${d.key || ""}`,
          emailId: d.id,
          kind: "bill",
          data: d,
          text: folded(`${d.vendor} ${d.who} ${d.billed_to} ${d.vendor_email} ${d.subject} ${d.invoice} ${d.po} ${d.po_label || ""} ${d.pay_app || ""} ${d.file || ""} ${d.amount_label} ${d.due_label || ""} ${d.codes.join(" ")} ${d.said.map((one) => `${one.who} ${one.words}`).join(" ")} ${d.unusual ? d.unusual.line : ""}`),
        })),
      title: () => "Bills to pay",
    };
  }
  if (base === "coding") {
    const status = ["review", "suggested", "unmatched", "confirmed", "all"].includes(arg) ? arg : "review";
    return {
      key: `coding:${status}`,
      nav: "coding",
      url: `/app/coding${status === "review" ? "" : `?status=${status}`}`,
      api: `/api/coding?status=${status}`,
      kind: "coding",
      status,
      filters: [{ id: "all", label: "All" }],
      empty: status === "review" ? "Nothing waiting: every AP invoice is confirmed." : "No AP invoices here.",
      items: (data) =>
        data.items.map((d) => ({
          key: d.id,
          emailId: d.id,
          kind: "coding",
          data: d,
          text: folded(`${d.subject} ${d.sender} ${d.invoice} ${d.amount_label || ""} ${d.codes.map((c) => `${c.code} ${c.description}`).join(" ")}`),
        })),
      title: () => "AP coding",
    };
  }
  return {
    key: "today",
    nav: "today",
    url: "/app",
    api: "/api/focus",
    kind: "focus",
    filters: focusFilters,
    empty: "Nothing needs you right now.",
    items: (data) =>
      data.focus.map((d) => ({
        key: d.email_id, // one row an email: it keeps its place when its next task takes the ticked one's
        emailId: d.email_id,
        kind: "focus",
        data: d,
        text: folded(`${d.title} ${d.subject} ${d.sender} ${d.summary || ""} ${d.label} ${d.amount_label || ""}`),
      })),
    title: () => "Today",
  };
}

/** Mail lists come 200 at a time and AP coding's invoices 500 (its filter looks in the ones here); ``want`` asks for
    more of them, a page at a time. */
export const pageOf = (spec) => (spec.kind === "coding" ? 500 : spec.kind === "mail" && !spec.later ? 200 : 0);

export async function loadList(spec, signal, want = pageOf(spec), only = "") {
  if (!pageOf(spec)) return getJSON(spec.api, { signal });
  // A quick filter on a list longer than the rows sent so far (``only``): the server picks its rows from all of them.
  const sep = `${spec.api.includes("?") ? "&" : "?"}${only ? `only=${only}&` : ""}`;
  const data = await getJSON(`${spec.api}${sep}limit=${Math.min(want, 500)}`, { signal });
  const seen = new Set(data.items.map((d) => d.id));
  // The server's offset moves by the rows it sent, not the rows kept: a page of repeats mustn't ask for itself again.
  let offset = data.items.length;
  while (data.items.length < Math.min(want, data.total)) {
    const next = await getJSON(`${spec.api}${sep}limit=${Math.min(want - data.items.length, 500)}&offset=${offset}`, { signal });
    if (!next.items.length) break;
    offset += next.items.length;
    // Mail arriving or filed away between two pages shifts the rest; show each email once.
    const fresh = next.items.filter((d) => !seen.has(d.id) && seen.add(d.id));
    data.items.push(...fresh);
    data.total = next.total;
    if (!fresh.length) break;
  }
  return data;
}

/* ---------- Rows ---------- */

/** A row's quiet facts on one line ("Due Mon Oct 5 · 1 file · 2 tasks"): ``[words, class]`` each, the empty ones left out. */
const factLine = (...facts) =>
  h("span", { class: "item-facts" }, facts.filter(([words]) => words).map(([words, cls = ""], i) => h("span", { class: cls || null }, i ? ` · ${words}` : words)));
const chip = (text, cls = "", iconName = "") => h("span", { class: `chip ${cls}` }, iconName ? icon(iconName, 12) : null, text);
// Held as possible payment fraud: "Files locked" when it has files; without any, that it is held (no files to look for).
// That one isn't shown while the importance is written on each email: the row's word says "Held for fraud" (app.css).
const heldChip = (d) =>
  d.files ? chip("Files locked", "chip-danger", "lock") : chip("Held: possible fraud", "chip-danger chip-held", "alert");
/** An email with a payment caution, or a task of one: said wherever it is offered as work. */
export const cautionChip = (d) => (d.caution && !d.locked ? chip("Check before paying", "chip-warn", "alert") : null);
// The importance in words beside the colored edge, shown when Settings → Appearance asks for it (data-importance-words
// on <html>), so ticking the box needs no list drawn again. Critical and High as the task list's tags; Medium and Low
// the quiet grey tag. An email held as possible payment fraud has the held edge, not its importance's, and says so:
// its other chip may say only "Files locked".
export const levelTag = (d) =>
  d.locked
    ? h("span", { class: "tag tag-held item-level" }, "Held for fraud")
    : d.importance && d.importance_label
      ? h("span", { class: `tag tag-prio-${d.importance} item-level` }, d.importance_label)
      : null;

// The edge of an email listed in a card (the daily digest, Today's emails to verify by phone), as in the lists: a
// held one the red of danger, a Critical or High one its importance's, the others none (app.css, .plain-list).
export const edgeClass = (d) => (d.locked ? "is-locked" : d.importance === "critical" || d.importance === "high" ? `imp-${d.importance}` : "");

function mailRow(d) {
  return [
    h("div", { class: "item-row1" }, levelTag(d), h("span", { class: "item-from" }, d.sender || "(unknown sender)"), h("time", { class: "item-when", title: d.when_full }, d.when)),
    h("div", { class: "item-subj" }, d.subject),
    d.summary || d.why ? h("div", { class: "item-snip" }, d.summary || d.why) : null,
    h(
      "div",
      { class: "item-meta" },
      d.locked ? heldChip(d) : cautionChip(d),
      // The category last: it is the one cut short in a narrow list, and the line above mostly starts with it.
      // On a held or doubtful one it comes first instead, for the label takes room: it says what is being asked.
      d.locked || d.caution ? factLine([d.later && `Back ${d.later}`, "item-back"], [d.category_label, "item-kind"], [d.due && `Due ${d.due_label}`, "item-due"], [d.files && plural(d.files, "file")]) :
      factLine([d.later && `Back ${d.later}`, "item-back"], [d.due && `Due ${d.due_label}`, "item-due"], [d.files && plural(d.files, "file")], [d.open_tasks && plural(d.open_tasks, "task")], [d.category_label, "item-kind"]),
      d.amount_label ? h("span", { class: "item-amount" }, d.amount_label) : null
    ),
  ];
}

const several = (d) => Boolean(d.action_id) && d.tasks_total > 1;

/** A task whose bill is another copy (bills.copies), in one line; ``data-other`` is the other email (main.js). */
const copyLine = (copy) => h("div", { class: "bill-said copy", dataset: { other: copy.id }, title: "Open the other one" }, h("span", null, copy.words));

function focusRow(d) {
  return [
    h(
      "div",
      { class: "item-row1" },
      h("span", { class: `tag tag-${d.kind}` }, d.label),
      levelTag(d),
      d.amount_label ? h("span", { class: "item-amount" }, d.amount_label) : null
    ),
    h("div", { class: "item-subj" }, d.title),
    h("div", { class: "item-snip" }, d.sender, d.title !== d.subject ? ` · ${d.subject}` : ""),
    d.copy ? copyLine(d.copy) : null,
    several(d) || d.files || d.locked || d.caution
      ? h(
          "div",
          { class: "item-meta" },
          d.locked ? heldChip(d) : cautionChip(d),
          factLine([several(d) && `Task ${d.tasks_done + 1} of ${d.tasks_total}`], [d.files && plural(d.files, "file")])
        )
      : null,
  ];
}

function taskRow(d) {
  return [
    h(
      "div",
      { class: "item-row1" },
      h("span", { class: `tag tag-prio-${d.priority}` }, d.priority_label),
      d.due ? h("span", { class: `item-when${d.overdue ? " late" : ""}` }, d.due_label) : null
    ),
    h("div", { class: "item-subj" }, d.title),
    h("div", { class: "item-snip" }, `${d.sender} · ${d.subject}`),
    d.copy ? copyLine(d.copy) : null,
    d.locked || d.caution ? h("div", { class: "item-meta" }, d.locked ? chip("Held: possible fraud", "chip-danger", "alert") : cautionChip(d)) : null,
  ];
}

// A Caution row says its importance when asked, as the other lists do; a held one doesn't say "Held for fraud"
// beside "Held".
function fraudRow(d) {
  return [
    h(
      "div",
      { class: "item-row1" },
      h("span", { class: `tag ${d.level === "high" && !d.cleared ? "tag-fraud" : "tag-due_soon"}` }, d.level !== "high" ? "Caution" : d.cleared ? "Cleared" : "Held"),
      d.level === "high" && d.locked ? null : levelTag(d),
      d.cleared && d.level !== "high" ? h("span", { class: "chip" }, "you cleared it") : null,
      d.said_fraud ? h("span", { class: "chip" }, "you said it is fraud") : null,
      h("span", { class: "item-when" }, `score ${d.score} · ${d.when}`)
    ),
    h("div", { class: "item-subj" }, d.subject),
    h("div", { class: "item-snip" }, (d.sender_email || "").toLowerCase() || d.sender),
    d.signals.length ? h("div", { class: "item-snip faint" }, d.signals.join(" · ")) : null,
  ];
}

const CODING_STATE = { confirmed: "Confirmed", suggested: "Suggested", unmatched: "No code found", waiting: "Waiting for your codes" };

function codingRow(d) {
  // With no code to show, who sent it stands on the sum's line.
  const said = !d.locked && !d.codes.length && d.status === "waiting";
  return [
    h(
      "div",
      { class: "item-row1" },
      h("span", { class: `tag tag-coding-${d.status}` }, CODING_STATE[d.status] || d.status),
      levelTag(d),
      h("span", { class: "item-when" }, d.when)
    ),
    h("div", { class: "item-subj" }, d.subject),
    said ? null : h("div", { class: "item-snip" }, d.sender, d.invoice ? ` · ${d.invoice}` : ""),
    d.copy ? copyLine(d.copy) : null,
    h(
      "div",
      { class: "item-meta" },
      // Held as possible payment fraud, said in words as on the mail lists: its held edge is nearly the red of a
      // Critical one's, and a confirmed code beside it read as ready to enter.
      d.locked ? heldChip(d) : null,
      said ? factLine([d.sender], [d.invoice]) : null,
      d.codes.length ? d.codes.map((c) => h("code", { class: "cost-code", title: c.description }, c.code)) : d.status === "waiting" ? null : h("span", { class: "item-facts" }, "No code"),
      d.amount_label ? h("span", { class: "item-amount" }, d.amount_label) : null
    ),
  ];
}

/** What a colleague wrote about paying a bill, in one line; ``data-said`` is the email it opens (main.js). */
const saidLine = (one) =>
  h(
    "div",
    { class: `bill-said ${one.kind}`, dataset: one.email_id ? { said: one.email_id } : null, title: one.email_id ? "Open the email at this sentence" : null },
    one.kind === "hold" ? icon("hold", 13) : one.kind === "ok" ? icon("ok", 13) : null,
    h("span", null, one.line)
  );

/** What comes off for paying early, with the bill's own words. */
const discountLine = (one) =>
  h("div", { class: "bill-discount" }, h("b", null, one.line), h("small", null, `${one.how}. The bill says: “${one.quote}”`));

/** An amount well away from what the vendor billed before (usual.py): a note, so it looks like the rest of the row. The
    bills it goes by are in its title here, and listed with links on the email. */
const usualLine = (one) =>
  h("div", { class: "bill-usual", title: [...one.earlier.map((bill) => [bill.day_label, bill.number, bill.amount_label].filter(Boolean).join("  ")), one.more ? `and ${one.more} more` : ""].filter(Boolean).join("\n") }, one.line);

function billRow(d) {
  const late = d.due && (d.group === "overdue" || d.group === "old");
  return [
    h(
      "div",
      { class: "item-row1" },
      d.locked
        ? h("span", { class: "tag tag-fraud" }, "Do not pay")
        : h("span", { class: `tag${late ? " tag-overdue" : d.group === "this_week" ? " tag-due_week" : ""}`, title: d.due_note || null }, d.due ? `Due ${d.due_label}` : "No due date"),
      levelTag(d),
      d.due && !d.locked ? h("span", { class: "item-when" }, d.due_in) : null,
      d.amount_label ? h("span", { class: `item-amount${d.counted ? "" : " uncounted"}` }, d.amount_label) : null
    ),
    h("div", { class: "item-subj" }, d.vendor),
    h("div", { class: "item-snip" }, [d.pay_app, d.invoice, d.po_label, d.file || d.subject, d.who].filter(Boolean).join(" · ")),
    d.billed_to ? h("div", { class: "item-snip" }, `Billed to ${d.billed_to}`) : null,
    [d.hold, d.ok, d.wrote, d.credit && { ...d.credit, kind: "credit" }].filter(Boolean).map(saidLine),
    d.discount ? discountLine(d.discount) : null,
    d.unusual ? usualLine(d.unusual) : null,
    d.locked || d.unchecked || d.note || d.check || d.retainage_label || d.warned || d.caution || d.later || d.due_note || d.codes.length || d.run
      ? h(
          "div",
          { class: "item-meta" },
          d.locked ? heldChip(d) : null,
          d.unchecked && !d.locked ? chip(d.unchecked, "chip-warn", "alert") : null,
          d.run ? chip(`In payment run ${d.run}`) : null,
          d.warned ? chip(d.warned, "chip-danger", "fraud") : null,
          d.check ? chip(d.check, "chip-warn", "alert") : null,
          d.note ? chip(d.note, "chip-warn", "info") : null,
          d.retainage_label ? chip(d.retainage_label) : null,
          cautionChip(d),
          d.later ? chip(`Back ${d.later}`, "chip-later", "later") : null,
          d.due_note ? chip(d.due_note) : null,
          d.codes.map((code) => h("code", { class: "cost-code" }, code)),
          d.codes_status === "suggested" ? h("span", { class: "item-cat" }, "suggested") : null
        )
      : null,
  ];
}

/** Under Today's list: the open tasks and the emails in Important that aren't on it, each a click away. */
export function alsoWaiting(more) {
  if (!more || !(more.tasks || more.emails)) return null;
  return h(
    "div",
    { class: "list-more" },
    more.tasks ? h("a", { href: "/app/tasks", dataset: { nav: "" } }, more.tasks_said) : null,
    more.tasks && more.emails ? h("span", { "aria-hidden": "true" }, "·") : null,
    more.emails ? h("a", { href: "/app/folder/important", dataset: { nav: "" } }, more.emails_said) : null
  );
}

const ROWS = { mail: mailRow, bill: billRow, focus: focusRow, task: taskRow, fraud: fraudRow, coding: codingRow };

/** Whether you said this email is fraud (actions.marked_fraud): nothing on it waits to be verified. */
export const markedFraud = (d) => (d.flags || []).includes("fraud_confirmed") && !d.flags.includes("user_trained");

/** An email held as possible payment fraud that nobody has answered yet ("This is fraud" keeps it held, and it can be
    marked done). */
export const toReview = (d) => Boolean(d.locked && !d.done && !(d.flags || []).includes("fraud_confirmed"));

// A quick action on a payment warning should open it for review. Undo remains available.
export function needsReview(item) {
  if (item.kind === "mail") return toReview(item.data);
  if (item.kind === "bill") return item.data.locked && !item.done;
  return item.kind === "focus" && !item.data.said_fraud && (item.data.locked || item.data.kind === "fraud");
}

function doneLabel(item, spec) {
  if (item.kind === "task") return item.done ? "Reopen task" : "Mark task done";
  if (item.kind === "focus") return item.data.action_id ? "Mark task done" : "Mark email done";
  if (spec.later) return "Bring back now";
  if (item.kind === "bill") return "Mark done";
  if (item.kind === "mail") return spec.done || item.done ? "Put back in the list" : "Mark done";
  return "";
}

/** The edge of a row. On most lists it says how important the email is. On Bills to pay it says what the bill needs: red
    for one overdue, amber for one due this week, none for one there is time for or that isn't added up. */
const rowEdge = (item) => {
  const d = item.data;
  if (item.kind === "bill") return !d.counted ? "" : d.group === "overdue" ? " edge-late" : d.group === "this_week" ? " edge-soon" : "";
  const importance = d.importance || d.priority || "";
  return importance ? ` imp-${importance}` : "";
};

/** The id of a row's element, for the list to point at the chosen one. */
export const rowId = (key) => `row-${key}`.replace(/[^\w-]/g, "_");

export function rowEl(item, spec, { selected, open, onDone, onNotBill }) {
  const d = item.data;
  const href = `/app/mail/${enc(item.emailId)}?in=${enc(spec.key)}`;
  const review = needsReview(item);
  const label = review ? "Review warning" : doneLabel(item, spec);
  const undoing = label === "Put back in the list" || label === "Reopen task" || label === "Bring back now";
  const button = (label, shows, kind, act) =>
    h(
      "button",
      {
        type: "button",
        class: kind,
        // Tab stops at the chosen row's buttons only (e does the same), not at every row's on its way to the email.
        tabindex: selected ? "0" : "-1",
        title: act === onDone ? `${label} (e)` : label,
        "aria-label": [label, d.title || (item.kind === "bill" && (d.pay_app || d.invoice)) || d.subject, d.sender || d.vendor, d.which].filter(Boolean).join(", "),
        onclick: (event) => {
          event.preventDefault();
          event.stopPropagation();
          // The second click of a double-click: the first has done it, and the next row may stand here by now.
          if (event.detail > 1) return;
          act(item);
        },
      },
      shows
    );
  const li = h(
    "li",
    {
      class: `item kind-${item.kind}${rowEdge(item)}${item.kind === "bill" ? ` in-${d.group}` : ""}${d.locked || d.level === "high" ? " is-locked" : ""}${item.done ? " is-done" : ""}${selected ? " is-sel" : ""}${open ? " is-open" : ""}`,
      id: rowId(item.key),
      // ``heading``: a bill's group and what it adds up to, drawn over the first row of the group (app.css).
      dataset: d.heading ? { key: item.key, heading: d.heading } : { key: item.key },
      style: d.heading?.includes("\n") ? `--head-lines: ${d.heading.split("\n").length}` : null,
      role: "option",
      "aria-selected": selected ? "true" : "false",
    },
    item.kind === "focus" ? h("span", { class: "item-rank", "aria-hidden": "true" }, String(d.rank || "")) : null,
    h("a", { class: "item-main", href, dataset: { nav: "", key: item.key }, tabindex: "-1" }, ROWS[item.kind](d)),
    label ? button(label, icon(review ? "fraud" : undoing ? "undo" : "check", 16), `item-done${review ? " review" : undoing ? " undo" : ""}${item.ticked ? " ticked" : ""}`, onDone) : null,
    item.kind === "bill" && !review ? button("Not a bill", "Not a bill", "item-off", onNotBill) : null
  );
  return li;
}

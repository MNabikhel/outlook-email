/* The reading pane: one email (header, why it was flagged, what was read from it, tasks, files, coding,
   fraud check), and an attachment's Page, Tables and Text views. */

import { h, icon, replace, toast, plural, isTyping, keepTabIn, reducedMotion, saveFrom, stateSaid, askFirst, claim, release, taken, $ } from "./dom.js";
import { getJSON, getBlob, postJSON, mailPath, filePath, inSentence } from "./api.js";
import { previewPane, thumb } from "./preview.js";
import { keep, keepThisOne, saw, kept } from "./kept.js";
import { markedFraud, toReview } from "./lists.js";
import { findInParts, piecesFound } from "./find.js";
import { vendorLink } from "./vendor.js";

const enc = encodeURIComponent;

const section = (title, attrs, ...children) =>
  h("section", { class: `rd-sec ${attrs.class || ""}`, id: attrs.id || null }, title ? h("h2", { class: "rd-h" }, title, attrs.aside || null) : null, ...children);

function btn(label, attrs = {}, iconName = "") {
  const { class: cls = "", ...rest } = attrs;
  return h("button", { type: "button", ...rest, class: `btn ${cls}` }, iconName ? icon(iconName, 15) : null, h("span", null, label));
}

/** A click handler that leaves out the second click of a double-click: the first has done it, and what is under the
    mouse by then is another email's button, or the one that undoes it. */
const once = (act) => (event) => (event.detail > 1 ? undefined : act(event));

/* The bar stays at the top of the reading pane, over what scrolls under it: the keyboard reaching something there
   (Shift+Tab, going back up) scrolls it out from under. Not while the mouse is pressing it. */
document.addEventListener("focusin", (event) => {
  const at = event.target;
  const pane = at.closest?.(".reader-pane");
  const bar = pane?.querySelector(".rd-bar");
  if (!bar || bar.contains(at) || !at.matches(":focus-visible") || at.matches(":active")) return;
  const under = bar.getBoundingClientRect().bottom + 6 - at.getBoundingClientRect().top;
  if (under > 6) pane.scrollTop -= under;
});

/* ---------- Header and toolbar ---------- */

/** "4 of 12" and its arrows: where the open email stands in the list beside it. Drawn again as the list loads or
    changes; nothing to say for an email that isn't in it (opened from a search, a link, a meeting). */
export function showPosition(box, ctx) {
  const pos = ctx.position();
  const gone = pos.index < 0 && pos.next >= 0; // its row has gone from the list, and the arrows go on from there
  const known = pos.total > 0 && (pos.index >= 0 || gone);
  box.hidden = !known;
  if (!known) return;
  box.querySelector(".rd-pos-text").textContent = gone ? `${pos.total} more` : `${pos.index + 1} of ${pos.total}`;
  const [up, down] = box.querySelectorAll("button");
  up.disabled = (gone ? pos.next : pos.index) <= 0;
  down.disabled = gone ? pos.next >= pos.total : pos.index >= pos.total - 1;
}

// Where Done was clicked last: Undo done, or the next email's Done, then stands there, and a second click on the same spot
// is meant for neither.
let doneAt = null;
const again = (event) =>
  Boolean(doneAt && event.detail && performance.now() - doneAt.when < 900 && Math.abs(event.clientX - doneAt.x) < 8 && Math.abs(event.clientY - doneAt.y) < 8);

function doneClicked(d, ctx, event) {
  if (again(event)) return;
  doneAt = d.done ? null : { when: performance.now(), x: event.clientX, y: event.clientY };
  ctx.emailDone(d, !d.done);
}

function toolbar(d, ctx) {
  const place = h(
    "span",
    { class: "rd-pos" },
    h("button", { type: "button", class: "icon-btn", title: "Previous (k)", "aria-label": "Previous email", onclick: () => ctx.step(-1) }, icon("up")),
    h("span", { class: "rd-pos-text" }),
    h("button", { type: "button", class: "icon-btn", title: "Next (j)", "aria-label": "Next email", onclick: () => ctx.step(1) }, icon("down"))
  );
  showPosition(place, ctx);
  // Held as possible payment fraud: its warning first, as on its row. Done once it is answered (Not fraud, or This is fraud).
  const doneBtn = toReview(d)
    ? btn("Review warning", { class: "btn-danger-quiet", title: "Go to the fraud check (e)", dataset: { keep: "done" }, onclick: () => ctx.review() }, "fraud")
    : btn(
        d.done ? "Undo done" : "Done",
        { class: d.done ? "btn-quiet" : "btn-primary", title: d.done ? "Put it back in its list (e)" : "Mark done (e)", dataset: { keep: "done" }, onclick: once((event) => doneClicked(d, ctx, event)) },
        d.done ? "undo" : "check"
      );
  return h(
    "div",
    { class: "rd-bar" },
    d.folder ? doneBtn : null,
    d.locked
      ? null
      : d.later
        ? btn("Bring back", { class: "btn-quiet", title: `Put away until ${d.later}: bring it back now`, onclick: taken(() => ctx.later(d, "")) }, "undo")
        : btn("Later", { class: "btn-quiet", title: "Put it away until a day you pick (l)", "aria-haspopup": "dialog", onclick: taken(() => ctx.later(d)) }, "later"),
    btn("Ask", { class: "btn-quiet", title: "Ask CloseDesk about this email", onclick: () => ctx.askHere("What does this email need from me?", d.id) }, "chat"),
    btn("Draft reply", { class: "btn-quiet", title: "Write a reply to copy (r)", onclick: (event) => draftReply(d, event.currentTarget.closest(".rd")) }, "pen"),
    // Held as possible fraud, or with a held email's files in it: it doesn't open in a mail app, where its links and
    // files would work.
    d.original_locked ? null : btn("Open in Outlook", { class: "btn-quiet rd-outlook", title: d.has_original ? "Open the original file with your mail app" : "Opens a copy of this email in your mail app", "data-once": true, onclick: taken(() => openOriginal(d)) }, "mail"),
    d.original_locked || d.original_downloads === false ? null : h("a", { class: "btn btn-quiet", href: `${mailPath(d.id)}/original`, download: true, title: d.has_original ? "Download original" : "Download .eml" }, icon("download", 15), h("span", { class: "hide-narrow" }, "Download")),
    h("span", { class: "rd-bar-gap" }),
    place
  );
}

function header(d, ctx) {
  const differentReply = d.reply_to && d.reply_to.toLowerCase() !== (d.sender_email || "").toLowerCase();
  return h(
    "header",
    { class: "rd-head" },
    h(
      "div",
      { class: "rd-tags" },
      h("span", { class: `pill imp-${d.importance}`, title: `Priority ${d.score} of 100. Why: further down.` }, d.importance_label),
      h("span", { class: "rd-tag" }, d.category_label),
      d.folder ? h("span", { class: "rd-tag" }, d.folder.charAt(0).toUpperCase() + d.folder.slice(1)) : null,
      d.done ? h("span", { class: "rd-tag ok" }, icon("check", 12), "Done") : null,
      d.later ? h("button", { type: "button", class: "rd-tag", title: "Pick another day (l)", "aria-haspopup": "dialog", dataset: { keep: "back" }, onclick: () => ctx.later(d) }, icon("later", 12), `Back ${d.later}`) : null,
      d.model_status === "bionic" ? h("span", { class: "rd-tag" }, "Read by local model") : d.model_status === "corrected" ? h("span", { class: "rd-tag" }, d.corrected_by_you ? "Corrected by you" : "Filed as you taught") : null
    ),
    h("h1", { class: "rd-subject" }, d.subject),
    h(
      "p",
      { class: "rd-from" },
      h("b", null, vendorLink(d.vendor_links.sender, d.sender_name || (d.sender_email || "").toLowerCase())),
      // In lower case, as addresses are compared: a capital I in "acmesteeI-billing.com" looks like an l.
      d.sender_name && d.sender_email ? h("span", { class: "muted" }, ` <${d.sender_email.toLowerCase()}>`) : null,
      h("span", { class: "muted" }, ` · ${d.when_full}`),
      d.to.length ? h("span", { class: "muted", title: d.to.join("\n") }, ` · to ${d.to[0]}${d.to.length > 1 ? `, +${d.to.length - 1}` : ""}`) : null
    ),
    d.in_short ? h("p", { class: "rd-short" }, d.in_short) : null,
    differentReply ? h("p", { class: "rd-replyto" }, icon("alert", 13), " Replies go to ", h("b", null, d.reply_to)) : null
  );
}

function alertBox(d) {
  if (d.locked && markedFraud(d)) {
    return h(
      "div",
      { class: "rd-alert danger", role: "note" },
      icon("lock", 18),
      h(
        "div",
        null,
        h("b", null, "You marked this email as fraud. Don't pay or reply."),
        h("p", null, "If something was paid already, call your bank right away.", d.files ? " Its files stay locked." : ""),
        kept(d.id, "reply") ? h("p", null, "The reply you were writing is put away. It comes back when you mark the email Not fraud.") : null,
        h("a", { href: "#rd-fraud", class: "rd-alert-link" }, "See the fraud check")
      )
    );
  }
  if (d.locked) {
    return h(
      "div",
      { class: "rd-alert danger", role: "note" },
      icon("lock", 18),
      h(
        "div",
        null,
        h("b", null, "Possible payment fraud. Verify by phone before anything else."),
        h("p", null, "Use a number you already have. Don't pay, and don't reply with account details.", d.files ? " Its files stay locked until you have checked by phone and pressed Not fraud in the fraud check below." : ""),
        kept(d.id, "reply") ? h("p", null, "The reply you were writing is put away. It comes back when you mark the email Not fraud.") : null,
        h("a", { href: "#rd-fraud", class: "rd-alert-link" }, "See the fraud check")
      )
    );
  }
  if (d.caution) {
    return h(
      "div",
      { class: "rd-alert warn", role: "note" },
      icon("alert", 18),
      h("div", null, h("b", null, "Worth a second look before any money moves."), h("p", null, "It doesn't block work. ", h("a", { href: "#rd-fraud" }, "See why")))
    );
  }
  return null;
}

/** Forget the notes, with Undo in the message. The button goes with them: the keys go to the subject, then back. */
async function clearNotes(d, ctx) {
  const keys = (where) => {
    const to = document.querySelector(`.rd[data-email="${CSS.escape(d.id)}"] ${where}`);
    // Only keys that have nowhere of their own: nowhere, in the message, or where Clear notes left them.
    if (!to || (document.activeElement && document.activeElement !== document.body && !document.activeElement.matches(".toast *, .rd-subject"))) return;
    if (!to.matches("button")) to.tabIndex = -1;
    to.focus({ preventScroll: true });
  };
  try {
    const result = await postJSON(`/api/mail/${enc(d.id)}/findings/clear`);
    toast(result.message, { action: "Undo", ms: 10000, onAction: async () => {
      try {
        toast((await postJSON(`/api/mail/${enc(d.id)}/findings/restore`, { undo: result.undo })).message, { tone: "ok" });
        await ctx.reload();
        keys(".rd-clear-notes");
      } catch (error) {
        toast(error.message, { tone: "error" });
      }
    } });
    await ctx.reload();
    keys(".rd-subject");
  } catch (error) {
    toast(error.message, { tone: "error" });
  }
}

/** The other email with this one's invoice number, what differs, and the two answers (same_bill.py). */
function copyBox(d, ctx) {
  const c = d.copy;
  if (!c) return null;
  const say = async (answer, button) => {
    // Busy, not switched off: switching it off would drop the keyboard off the page.
    if (button.getAttribute("aria-disabled") === "true") return;
    button.setAttribute("aria-disabled", "true");
    try {
      const result = await postJSON(`/api/mail/${enc(d.id)}/copy`, { answer });
      // The question goes once answered: the keys go to the heading, never to another button (a second Enter).
      const heading = button.contains(document.activeElement) && button.closest(".rd")?.querySelector(".rd-subject");
      if (heading) {
        heading.tabIndex = -1;
        heading.focus({ preventScroll: true });
      }
      // Closing this copy marks this email done, so it can be taken back. Closing the others can't be, from here.
      const undo = async () => {
        try {
          const back = await postJSON(`/api/mail/${enc(d.id)}/done`, { done: false });
          toast(back.message || "Back in its list.", { tone: "ok" });
          ctx.reload(true);
        } catch (error) {
          toast(error.message, { tone: "error", ms: 8000 });
        }
      };
      toast(result.message, answer === "same" || answer === "other" ? { tone: "ok", ms: 8000, action: "Undo", onAction: undo } : { tone: "ok", ms: 7000 });
      ctx.reload(true);
    } catch (error) {
      button.removeAttribute("aria-disabled");
      toast(error.message, { tone: "error", ms: 8000 });
    }
  };
  return h(
    "section",
    { class: "rd-alert plain same-bill" },
    icon("copy", 18),
    h(
      "div",
      null,
      c.others.map((other) =>
        h(
          "p",
          null,
          h("b", null, "Same number as ", h("a", { href: `/app/mail/${enc(other.id)}`, dataset: { nav: "" } }, `${other.sender}'s email of ${other.when}`), "."),
          other.same_file ? " Same file, sent twice." : "",
          other.done ? " You marked that one done." : "",
          other.differs ? [" ", h("mark", { class: "not-same" }, `${other.differs}.`)] : other.same_file ? "" : " Same amount."
        )
      ),
      c.more ? h("p", null, `${plural(c.more, "more email")} with this number.`) : null,
      c.closed
        ? h("p", { class: "muted" }, "You closed this one as another copy.")
        : h(
            "div",
            { class: "row-actions" },
            c.bills > 1
              ? h("a", { class: "btn btn-sm", href: "/app/bills", dataset: { nav: "" } }, "Mark it in Bills to pay")
              : c.which || c.paid_differs
                ? null
                : btn("Same bill: close this copy", { class: "btn-sm btn-primary", onclick: (event) => say("same", event.currentTarget) }),
            // With another amount, which of the two is to be paid is for the user to say.
            c.which ? btn(`Same bill: keep this one, close the ${c.others.length + c.more > 1 ? "others" : "other"}`, { class: "btn-sm btn-primary", onclick: (event) => say("this", event.currentTarget) }) : null,
            (c.which || c.paid_differs) && c.bills <= 1 ? btn(c.which ? "Same bill: keep the other, close this one" : "Same bill: the amount you marked done holds, close this one", { class: "btn-sm", onclick: (event) => say("other", event.currentTarget) }) : null,
            btn("Different bills", { class: "btn-sm", onclick: (event) => say("different", event.currentTarget) }),
            c.paid_differs && c.bills <= 1 ? h("p", { class: "muted" }, "If this amount holds instead, leave this one open: it stays in Bills to pay.") : null
          )
    )
  );
}

/* ---------- What was read from it ---------- */

// Which row of "What was read from it" a taught field (teach.py) belongs to.
const TAUGHT_ROW = { invoice_number: "Invoice", po_number: "PO", total: "Total", due_date: "Due", invoice_date: "Invoice date", vendor: "Vendor" };

/** What is known about the invoices an email asks to be paid for: the server's words, as the classic page has them. */
function knownBox(d) {
  const box = d.known;
  if (!box) return null;
  const mail = (id, words) => (id && id !== d.id ? h("a", { href: `/app/mail/${encodeURIComponent(id)}` }, words) : words);
  return section(
    "What you know",
    { class: "rd-known" },
    box.careful ? h("p", { class: "known-warn" }, icon("alert", 14), h("span", null, box.careful)) : null,
    box.head ? h("p", null, box.head) : null,
    box.lines.length
      ? h(
          "ul",
          null,
          box.lines.map((line) =>
            h(
              "li",
              { class: `known-${line.state}` },
              h("b", null, mail(line.id, line.number)),
              `${line.amount ? `, ${line.amount}` : ""}: `,
              h("span", null, `${line.text}.`),
              line.notes.map((note) =>
                h("p", { class: "known-note" }, note.who ? [`${note.who} wrote ${note.when}: “`, mail(note.id, note.words), "”"] : mail(note.id, note.words))
              )
            )
          )
        )
      : null,
    box.more ? h("p", null, box.more) : null,
    h("p", { class: "muted small" }, box.foot)
  );
}

/** The figures beside the one to pay: the first four, and the rest a click away. */
const figures = (list) =>
  list.length > 4 ? [list.slice(0, 4).join(", "), " ", h("details", { class: "more-figures" }, h("summary", null, `+${list.length - 4}`), list.slice(4).join(", "))] : list.join(", ");

function facts(d, ctx) {
  const f = d.fields;
  const coding = d.coding;
  const taught = f.taught || {};
  const shown = (key, rest, say = (v) => v) =>
    (taught[key] ? [say(taught[key].shown), ...rest.filter((v) => v !== taught[key].shown && v !== taught[key].value).map(say)] : rest.map(say)).join(", ");
  const rows = [
    ["Invoice", shown("invoice_number", f.invoices)],
    ["PO", shown("po_number", f.pos)],
    taught.total ? ["Total", taught.total.shown] : null,
    taught.total ? null : [f.to_pay ? "To pay" : "Amount", f.amount],
    [f.amount || taught.total ? "Also on it" : "Amounts on it", figures(f.also)],
    ["Invoice date", taught.invoice_date ? taught.invoice_date.shown : ""],
    ["Due", shown("due_date", f.due_dates, (day) => f.due_labels[day] || day) || (d.due_label && [d.due_label, f.due_note ? ` (${f.due_note})` : ""])],
    ["Vendor", shown("vendor", f.vendors) && vendorLink(d.vendor_links.vendor, shown("vendor", f.vendors))],
    ["Account", f.accounts.join(", ")],
    ["Cost code", coding && coding.codes.length ? coding.codes.map((c) => c.code).join(", ") : ""],
  ].filter((row) => row && row[1]);
  const mark = (label) => {
    const key = Object.keys(TAUGHT_ROW).find((k) => TAUGHT_ROW[k] === label && taught[k]);
    if (!key) return null;
    const entry = taught[key];
    const tip = entry.by === "you" ? "You showed this on the file's page." : `Read after “${entry.label}”, as you showed on an earlier file from this sender.`;
    return h("span", { class: `chip ${entry.by === "you" ? "chip-ok" : "faint"} taught-chip`, title: tip }, entry.by === "you" ? "taught" : "learnt");
  };
  if (f.bank_details) rows.push(["Bank details", "Mentioned in the email"]);
  const reasons = d.reasons.length
    ? h("ul", { class: "rd-why" }, d.reasons.map((reason) => h("li", null, reason)))
    : h("p", { class: "muted" }, "No particular reason: filed by its category.");
  const lesson = d.lesson ? h("div", { class: "rd-lesson" }, h("p", { class: "muted small" }, d.lesson.said), btn("Stop filing mail this way", { class: "btn-sm btn-quiet", onclick: taken(() => forgetLesson(d, ctx)) })) : null;
  const flags = (d.flags || []).filter((flag) => !["needs_model", "asks_you", "act_by", "for_information", "pay_hold", "answers_you", "receipts", "call_first", "user_trained", "worth_a_look", "call_this_number", "release_fee", "own_reply_outside", "favour_asked"].includes(flag));
  return h(
    "div",
    { class: "rd-grid2" },
    section(d.locked || d.caution ? "Why it was flagged" : "Why it is here", {}, reasons, h("p", { class: "muted small" }, `Priority ${d.score} of 100`), lesson, flags.length ? h("div", { class: "rd-flags" }, flags.map((flag) => h("span", { class: `flag flag-${flag}` }, flag === "payment_caution" ? "Check before paying" : flag.replace(/_/g, " ")))) : null),
    rows.length
      ? section(
          "What was read from it",
          {},
          h("dl", { class: "rd-facts" }, rows.map(([label, value]) => [h("dt", null, label), h("dd", { class: ["To pay", "Amount", "Total", "Also on it", "Amounts on it"].includes(label) ? "num" : "" }, value, " ", mark(label))]))
        )
      : null
  );
}

function tasks(d, ctx) {
  if (!d.tasks.length) return null;
  const open = d.tasks.filter((task) => task.status !== "done").length;
  return section(
    "Tasks",
    { aside: h("span", { class: "rd-h-aside" }, open ? `${open} open` : "all done") },
    h(
      "ul",
      { class: "rd-tasks" },
      d.tasks.map((task) => {
        const done = task.status === "done";
        return h(
          "li",
          { class: done ? "is-done" : "" },
          h(
            "button",
            {
              type: "button",
              class: "task-check",
              role: "checkbox",
              "aria-checked": done ? "true" : "false",
              "aria-label": done ? `Reopen: ${task.title}` : `Mark done: ${task.title}`,
              title: done ? "Reopen" : "Mark done",
              dataset: { keep: `task ${task.id}` },
              onclick: once(() => ctx.taskStatus(task, done ? "open" : "done", d)),
            },
            icon("check", 13)
          ),
          h(
            "div",
            null,
            h("b", null, task.title),
            h("small", { class: task.overdue ? "late" : "" }, `${task.priority_label}${task.due_label ? ` · ${task.due_label}` : ""}`),
            task.detail && task.detail !== task.title ? h("p", null, task.detail) : null,
            task.copy ? h("p", { class: "bill-said copy" }, h("a", { href: ctx.mailUrl(task.copy.id), dataset: { nav: "" } }, task.copy.words)) : null
          )
        );
      })
    )
  );
}

/* ---------- A vendor's statement beside the invoices in the mail (statements.py) ---------- */

const STATEMENT_ROWS = 12;

function statementCheck(d, ctx) {
  const s = d.statement;
  if (!s) return null;
  const aside = h("span", { class: `rd-h-aside chip ${{ ok: "chip-ok", warn: "chip-warn" }[s.tone] || "faint"}` }, s.badge);
  const file = d.attachments.find((f) => f.n === s.file_n);
  if (s.why) {
    return section(
      "Statement check",
      { id: "rd-statement", aside },
      h("p", { class: "stmt-note" }, s.why, file && file.tables ? [" ", h("a", { href: ctx.fileUrl(file.n, "tables"), dataset: { nav: "" } }, "See what was read from it")] : null)
    );
  }
  const have = async (number, on) => {
    if (!on) toKept(`stmt ${number}`); // the message's Undo goes with it: the keys go back to the invoice
    try {
      const result = await postJSON(`/api/mail/${enc(d.id)}/statement`, { number, have: on });
      toast(result.message, on ? { tone: "ok", action: "Undo", ms: 8000, onAction: () => have(number, false) } : { tone: "ok" });
      await ctx.reload(true);
    } catch (error) {
      toast(error.message, { tone: "error" });
    }
  };
  const url = (row) => (row.file_n ? `/app/mail/${enc(row.email_id)}/file/${row.file_n}?tab=preview` : `/app/mail/${enc(row.email_id)}`);
  const line = (row, words) => {
    const cells = [
      h("b", { class: "stmt-no" }, row.number),
      h("span", { class: "stmt-day" }, row.date_label || ""),
      h("span", { class: "stmt-sum num" }, row.amount_label),
      h("span", { class: `stmt-said${row.ends ? " is-open" : ""}` }, words),
    ];
    return row.email_id ? h("a", { class: "stmt-line", href: url(row), dataset: { nav: "" } }, cells, icon("right", 14)) : h("div", { class: "stmt-line" }, cells);
  };
  const rows = s.rows.map((row, at) =>
    h(
      "li",
      { class: at >= STATEMENT_ROWS ? "unshown" : null },
      line(row, row.text),
      row.can_have ? btn("We have it", { class: "btn-sm stmt-have", dataset: { keep: `stmt ${row.number}` }, "aria-label": `We have it: ${row.number}`, title: "It came another way: on paper, through a portal, to a colleague", onclick: taken(() => have(row.number, true)) }) : null,
      row.have ? btn("Undo", { class: "btn-sm btn-quiet stmt-have", dataset: { keep: `stmt ${row.number}` }, "aria-label": `Undo: we have ${row.number}`, onclick: taken(() => have(row.number, false)) }) : null
    )
  );
  const all = rows.length > STATEMENT_ROWS
    ? btn(`Show all ${rows.length}`, { class: "btn-sm btn-quiet", onclick: (event) => {
        rows.forEach((row) => row.classList.remove("unshown"));
        event.currentTarget.remove();
      } })
    : null;
  return section(
    "Statement check",
    { id: "rd-statement", aside },
    h("p", { class: "stmt-note" }, s.head, s.since ? h("span", { class: "muted" }, ` Checked against the mail here since ${s.since}.`) : null),
    h("ul", { class: "stmt" }, rows),
    all,
    s.also.length ? h("p", { class: "stmt-note muted" }, `Also on it: ${s.also.join("; ")}`) : null,
    s.not_on_it.length
      ? [
          h("h3", { class: "stmt-h" }, "In Bills to pay but not on this statement"),
          h("ul", { class: "stmt" }, s.not_on_it.map((bill) => h("li", null, line({ ...bill, date_label: "" }, bill.due_label ? `due ${bill.due_label}` : "no due date")))),
          h("p", { class: "stmt-note muted" }, `${s.more_not_on_it ? `And ${s.more_not_on_it} more in Bills to pay. ` : ""}Paid already, or left off by the vendor. Mark it done if it is paid.`),
        ]
      : null,
    s.ask_label ? h("div", { class: "row-actions" }, btn(s.ask_label, { class: "btn-primary btn-sm", onclick: (event) => askVendor(d, event.currentTarget.closest(".rd")) }, "pen")) : null,
    s.unread ? h("p", { class: "stmt-note" }, `${plural(s.unread, "file")} from this vendor couldn't be read: an invoice may be in ${s.unread === 1 ? "it" : "one of them"}.`) : null,
    s.missing ? h("p", { class: "stmt-note muted" }, "“Not in your mail” can still mean it came on paper, through a portal or to a colleague.") : null
  );
}

// The files whose pages can be pictures of text (agent.file_kind); any other without text is no scan.
const PICTURED = /^(pdf|picture|heic|heif|webp)$/i;
const SEARCH_STATE = { waiting: "Not in search by meaning yet", changed: "Changed since it was added" };

/** What can be done with a file: to look at it and to download it in sight, the rest under More. */
function fileActions(d, file, base, ctx) {
  const link = (words, sign, attrs) => h("a", { class: "btn btn-sm", ...attrs }, icon(sign, 14), words);
  const looks = [
    file.show ? link("Preview", "eye", { href: ctx.fileUrl(file.n, "preview"), dataset: { nav: "" }, title: "The file as it came" }) : null,
    file.tables ? link("Tables", "table", { href: ctx.fileUrl(file.n, "tables"), dataset: { nav: "" } }) : null,
    file.preview ? link("Page", "pen", { href: ctx.fileUrl(file.n, "page"), dataset: { nav: "" }, title: "The page with where each piece of text was read: fix a reading or teach a field here" }) : null,
    file.has_text ? link("Text", "text", { href: ctx.fileUrl(file.n, "text"), dataset: { nav: "" } }) : null,
  ].filter(Boolean);
  if (looks.length) looks[0].classList.add("btn-primary");
  const more = [
    ...looks.slice(1),
    file.view ? link("Open", "external", { href: `${base}/view`, target: "_blank", rel: "noopener" }) : null,
    file.has_text
      ? h("button", { type: "button", class: "btn btn-sm", onclick: () => ctx.ask(`Summarize the attachment "${file.name}": what it is, the key figures, and anything I need to act on.`, d.id) }, "Summarize")
      : null,
  ].filter(Boolean);
  const name = `more-${file.n}`;
  return h(
    "div",
    { class: "file-actions" },
    looks[0],
    file.download ? link("Download", "download", { href: `${base}/download`, download: true }) : null,
    file.blocked_type ? h("span", { class: "muted small", title: file.why_blocked }, "Opens from Outlook") : null,
    more.length
      ? h(
          "details",
          { class: "file-more", open: kept(d.id, name) ? true : null, ontoggle: (event) => keep(d.id, name, event.currentTarget.open || null) },
          h("summary", { class: "btn btn-sm", "aria-label": `More for ${file.name}` }, "More"),
          h("div", { class: "file-more-list" }, more)
        )
      : null
  );
}

function attachments(d, ctx) {
  if (!d.attachments.length) {
    if (d.files) return section("Attachments", {}, h("p", { class: "muted" }, "Its files couldn't be listed here: open the email in Outlook to see them."));
    return (d.flags || []).includes("missing_attachment")
      ? section("Attachments", {}, h("p", { class: "muted" }, "No attachments, though the sender said there was one."))
      : null;
  }
  const cards = d.attachments.map((file) => {
    const base = filePath(d.id, file.n);
    const tables = file.tables || 0;
    // Held as possible fraud: every file of a held email, and those of one that another email passes on.
    const locked = file.locked;
    return h(
      "div",
      { class: `file${locked ? " locked" : ""}${!locked && file.show ? " has-thumb" : ""}` },
      locked ? null : thumb(d.id, file, ctx.fileUrl(file.n, "preview")),
      h(
        "div",
        { class: "file-top" },
        h("span", { class: "file-ic" }, icon(locked ? "lock" : tables ? "table" : "file", 16)),
        h("div", { class: "file-name" }, h("b", { title: file.name }, file.name), h("small", null, `${file.kind} · ${file.size} · ${file.type_label}${file.confidence ? ` ${file.confidence}%` : ""}`))
      ),
      h(
        "div",
        { class: "file-tags" },
        file.invoice ? h("span", { class: "chip" }, file.invoice) : null,
        file.amount_label ? h("span", { class: "chip chip-num" }, file.amount_label) : null,
        tables ? h("span", { class: "chip" }, plural(tables, "table")) : null,
        file.zip ? h("span", { class: "chip faint" }, `Came in ${file.zip}`) : null,
        SEARCH_STATE[file.search] ? h("span", { class: "chip faint" }, SEARCH_STATE[file.search]) : null
      ),
      locked
        ? h("p", { class: "file-locked" }, file.unchecked ? file.unchecked : d.locked && markedFraud(d) ? "Locked: you marked this email as fraud. Not shown, downloaded or read by Ask CloseDesk." : d.locked ? "Locked: possible payment fraud. Not shown, downloaded or read by Ask CloseDesk until you have checked by phone and pressed Not fraud." : "Locked: from an email held as possible payment fraud. Not shown, downloaded or read by Ask CloseDesk until you have checked by phone and pressed Not fraud on that email (or on this one, once that email is no longer in your mail).")
        : file.clip
          ? h("p", { class: "file-clip" }, file.clip)
          : h("p", { class: "file-clip muted" }, PICTURED.test(file.kind) ? "No readable text (a scan or a picture)." : "No readable text."),
      file.left_out ? h("p", { class: "small" }, file.left_out) : null,
      locked ? null : fileActions(d, file, base, ctx)
    );
  });
  return section("Attachments", { aside: h("span", { class: "rd-h-aside" }, plural(d.attachments.length, "file")) }, h("div", { class: "files" }, cards));
}

/* ---------- AP coding ---------- */

const CODING_STATE = { confirmed: "Confirmed", suggested: "Suggested · check and confirm", unmatched: "No code found", waiting: "Waiting for your codes" };

function coding(d, ctx) {
  const c = d.coding;
  if (!c) return null;
  const state = c.waiting && c.status === "unmatched" ? "waiting" : c.status;
  const save = async (body) => {
    try {
      const result = await postJSON(`/api/mail/${enc(d.id)}/coding`, body);
      toast(result.message, { tone: "ok" });
      // Confirming the suggested code leaves codes ticked in the list as they are: they weren't saved.
      if (body.codes) keep(d.id, "codes", null);
      const held = document.activeElement?.closest?.("#rd-coding");
      await ctx.reload(true);
      // The button pressed is gone with the answer: the keys stay at the codes, not at the top of the email.
      const card = held && document.getElementById("rd-coding");
      if (card && !card.contains(document.activeElement) && (document.activeElement === document.body || document.activeElement.matches(".rd-subject"))) {
        card.tabIndex = -1;
        card.focus();
      }
    } catch (error) {
      toast(error.message, { tone: "error" });
      if (error.status === 400) ctx.reload(true); // shown as it is now
    }
  };
  let picker = null;
  if (c.codebook_size) {
    const left = kept(d.id, "codes") || {};
    const filter = h("input", { type: "search", placeholder: "Filter by code or description", "aria-label": "Filter cost codes", autocomplete: "off" });
    const options = c.choices.map((pick) =>
      h(
        "label",
        { class: `code-pick${pick.likely ? " likely" : ""}`, dataset: { text: `${pick.code} ${pick.description}`.toLowerCase() } },
        h("input", { type: "checkbox", value: pick.code, checked: (left.picked ? left.picked.includes(pick.code) : pick.checked) ? true : null }),
        h("code", { class: "cost-code" }, pick.code),
        h("span", null, pick.description),
        pick.likely ? h("small", null, "possible") : null
      )
    );
    const none = h("p", { class: "muted small", hidden: true }, "No code matches that filter.");
    filter.addEventListener("input", () => {
      const words = filter.value.toLowerCase().split(/\s+/).filter(Boolean);
      let shown = 0;
      options.forEach((label) => {
        const match = words.every((word) => label.dataset.text.includes(word));
        label.hidden = !match;
        shown += match ? 1 : 0;
      });
      none.hidden = shown > 0;
    });
    const picked = () => options.map((label) => $("input", label)).filter((box) => box.checked).map((box) => box.value);
    // The codes ticked here, until they are saved: null while none was touched.
    let ticked = left.picked || null;
    const note = () => keep(d.id, "codes", picker.open || ticked ? { open: picker.open, picked: ticked } : null);
    picker = h(
      "details",
      { class: "code-revise", open: left.open ? true : null, ontoggle: note, onchange: (event) => {
        if (event.target.type !== "checkbox") return;
        ticked = picked();
        note();
      } },
      h("summary", null, c.codes.length ? "Revise" : "Choose a code"),
      filter,
      h("div", { class: "code-list" }, options),
      none,
      h("p", { class: "muted small" }, "Tick more than one when the invoice is split across codes."),
      btn("Save and confirm", { class: "btn-primary btn-sm", onclick: taken(() => save({ codes: picked() })) })
    );
  }
  return section(
    "AP coding",
    { id: "rd-coding", class: `coding coding-${c.status}`, aside: h("span", { class: `tag tag-coding-${state}` }, CODING_STATE[state] + (c.status === "confirmed" && c.decided_label ? ` · ${c.decided_label}` : "")) },
    c.codes.length
      ? h(
          "ul",
          { class: "codes" },
          c.codes.map((item) =>
            h(
              "li",
              null,
              h("code", { class: "cost-code" }, item.code),
              h("div", null, h("b", null, item.description || "No description in the workbook"), h("small", null, `${item.source || ""}${item.where ? ` · ${item.where}` : ""}`), item.evidence ? h("q", null, item.evidence) : null)
            )
          )
        )
      : h("p", { class: "muted" }, c.codebook_size ? `None of your ${c.codebook_size} cost codes is written on this invoice, ${c.others && c.others.length ? "and none is chosen for you. The possible ones are below." : "and no description matches what was bought."}` : c.warnings.length ? c.warnings.join(" ") : ["Your cost code workbook is empty. Fill it in from ", h("a", { href: "/app/coding", dataset: { nav: "" } }, "AP coding"), ", and this invoice is checked against it."]),
    c.others && c.others.length && c.status !== "confirmed" ? h("p", { class: "small" }, "Also possible: ", c.others.map((item, i) => [i ? ", " : "", h("code", { class: "cost-code" }, item.code), ` ${item.description || ""}`, item.named ? ` (${item.source})` : ""])) : null,
    c.unlisted && c.unlisted.length ? h("p", { class: "note" }, "The invoice gives ", c.unlisted.join(", "), c.unlisted.length > 1 ? ", which aren't in the workbook." : ", which isn't in the workbook.") : null,
    (c.status === "confirmed" || !c.codes.length) && !picker ? null : h(
      "div",
      { class: "row-actions" },
      c.status !== "confirmed" && c.codes.length ? btn(c.codes.length > 1 ? "Confirm codes" : "Confirm code", { class: "btn-primary btn-sm", onclick: taken(() => save({ shown: c.codes.map((item) => item.code) })) }, "check") : null,
      picker
    )
  );
}

/* ---------- Paying this bill: what colleagues wrote about it, and a hold or an OK set here ---------- */

const saidRow = (one, ctx) =>
  h(
    "li",
    { class: `bill-said ${one.kind}` },
    one.kind === "hold" ? icon("hold", 15) : one.kind === "ok" ? icon("ok", 15) : null,
    h("span", null, one.line, one.email_id ? [" ", h("a", { href: ctx.mailUrl(one.email_id), dataset: { nav: "", focus: "said" } }, "Open the email")] : null)
  );

/** Give the keys to a control of the email by its data-keep, which the one drawn in its place has too. */
export function toKept(name) {
  const control = document.querySelector(`#reader [data-keep="${CSS.escape(name)}"]`);
  if (control) control.focus({ preventScroll: true });
}

/** What is said of an amount well away from the vendor's usual one (usual.py), with the bills it goes by. */
const usualNote = (one) =>
  h(
    "div",
    { class: "pay-usual" },
    h("h3", { class: "pay-earlier" }, "Not what they usually charge"),
    h("p", null, one.line),
    h(
      "ul",
      null,
      one.earlier.map((bill) => h("li", null, h("span", null, bill.day_label), h("a", { href: `/app/mail/${enc(bill.id)}`, dataset: { nav: "" } }, bill.number || "No number"), h("span", null, bill.amount_label))),
      one.more ? h("li", null, `and ${one.more} more`) : null
    )
  );

/** One bill of the email. What is typed and not saved is kept (kept.js), and the form it is in stays open. */
function payingBill(d, bill, ctx) {
  const name = `pay:${bill.key}`;
  const left = kept(d.id, name) || {};
  const of = bill.invoice ? ` for ${bill.invoice}` : "";
  const field = (key, label, attrs) => {
    const input = h("input", { type: "text", "aria-label": `${label}${of}`, ...attrs, oninput: () => note() });
    input.value = left[key] || attrs.value || "";
    return { key, input, row: h("label", { class: "pay-field" }, h("span", null, label), input) };
  };
  const form = (state, save, fields, more = null) => {
    const el = h(
      "form",
      { class: "pay-form", hidden: left.open !== state ? true : null, dataset: { state }, onsubmit: async (event) => {
        event.preventDefault();
        const button = $("button[type=submit]", el);
        button.disabled = true;
        const mark = { id: d.id, bill: bill.key, state };
        for (const { key, input } of fields) mark[key] = input.value;
        const was = kept(d.id, name);
        keep(d.id, name, null); // before the email is drawn again
        const from = document.activeElement;
        openers.find((one) => one.dataset.state === state).focus(); // the form goes: the keys stay in the card
        if (!(await ctx.pay(mark))) {
          keep(d.id, name, was);
          button.disabled = false;
          if (el.contains(from)) from.focus();
        }
      }, onkeydown: (event) => {
        if (event.key !== "Escape") return;
        event.preventDefault();
        event.stopPropagation(); // the form closes, not the email
        close();
      } },
      fields.map((one) => one.row),
      more,
      h("div", { class: "row-actions" }, h("button", { type: "submit", class: "btn btn-sm btn-primary" }, save), btn("Cancel", { class: "btn-sm btn-quiet", onclick: () => close() }))
    );
    return { state, el, fields };
  };
  const forms = [
    bill.hold
      ? form("lifted", "Lift the hold", [field("reason", "Why? (a few words, if you like)", { maxlength: "200" })])
      : form("hold", "Put on hold", [field("reason", "Why? (a few words)", { maxlength: "200" })]),
    form(
      "ok",
      "Save",
      [
        field("who", "Who said OK?", { maxlength: "80", required: true }),
        field("day", "When", { type: "date", max: d.board_day, value: d.board_day, required: true }),
        field("reason", "How, or anything to remember", { maxlength: "200", placeholder: "e.g. by phone" }),
      ],
      bill.hold ? h("p", { class: "small" }, "This also takes it off hold.") : null
    ),
  ];
  let open = left.open || "";
  function note() {
    const shown = forms.find((one) => one.state === open);
    keep(d.id, name, shown ? { open, ...Object.fromEntries(shown.fields.map(({ key, input }) => [key, input.value])) } : null);
  }
  const openers = [];
  function show(state) {
    open = open === state ? "" : state;
    for (const one of forms) one.el.hidden = one.state !== open;
    for (const button of openers) button.setAttribute("aria-expanded", String(button.dataset.state === open));
    note();
    const shown = forms.find((one) => one.state === open);
    if (shown) $("input", shown.el).focus();
  }
  function close() {
    const button = openers.find((one) => one.dataset.state === open);
    show("");
    if (button) button.focus();
  }
  const opener = (label, state) => {
    const button = btn(label, { class: "btn-sm", "aria-expanded": String(open === state), dataset: { state, keep: `pay ${bill.key} ${state === "ok" ? "ok" : "hold"}` }, onclick: () => show(state) });
    openers.push(button);
    return button;
  };
  const now = [bill.hold, bill.ok, bill.wrote].filter(Boolean);
  const standing = new Set(now.map((one) => one.line));
  const earlier = bill.said.filter((one) => !standing.has(one.line)).reverse();
  return [
    bill.in_run ? h("p", null, h("a", { href: `/app/pay-run?run=${bill.in_run}`, dataset: { nav: "" } }, `In payment run ${bill.in_run}, not paid yet`)) : null,
    bill.discount ? h("p", { class: "bill-discount" }, h("b", null, bill.discount.line), h("small", null, `${bill.discount.how}. The bill says: “${bill.discount.quote}”`)) : null,
    now.length || bill.credit
      ? h("ul", { class: "pay-said" }, now.map((one) => saidRow(one, ctx)), bill.credit ? saidRow({ ...bill.credit, kind: "credit" }, ctx) : null)
      : null,
    bill.unusual ? usualNote(bill.unusual) : null,
    bill.said.length ? null : h("p", { class: "muted" }, "No one has written about paying this bill in the mail CloseDesk has read."),
    earlier.length ? [h("h3", { class: "pay-earlier" }, "Also written"), h("ul", { class: "pay-said earlier" }, earlier.map((one) => saidRow(one, ctx)))] : null,
    h(
      "div",
      { class: "row-actions" },
      bill.hold ? opener("Lift the hold", "lifted") : opener("Put on hold", "hold"),
      opener("Note an OK", "ok"),
      h("a", { class: "btn btn-sm", href: bill.ask, title: "Opens a draft in your mail app. You choose whom it goes to." }, "Ask for an OK"),
      bill.undo ? btn("Undo", { class: "btn-sm btn-quiet", title: "Take back what you set last", onclick: taken(() => {
        toKept(`pay ${bill.key} hold`); // Undo may be gone once it is done
        return ctx.pay({ ...bill.undo, state: "undo" });
      }) }, "undo") : null
    ),
    forms.map((one) => one.el),
  ];
}

function payingCard(d, ctx) {
  if (!d.paying.length) return null;
  const many = d.paying.length > 1;
  return section(
    "Paying this bill",
    { id: "rd-paying", class: "paying" },
    d.paying.map((bill) =>
      many
        ? h("details", { class: "pay-bill", open: d.paying.length < 4 || bill.said.length || kept(d.id, `pay:${bill.key}`) ? true : null }, h("summary", null, h("b", null, bill.invoice || bill.file || "Bill"), bill.amount_label ? ` · ${bill.amount_label}` : "", bill.hold ? " · on hold" : ""), payingBill(d, bill, ctx))
        : payingBill(d, bill, ctx)
    ),
    h("p", { class: "muted small" }, "Read from emails sent by your own company. CloseDesk doesn't approve or pay anything.")
  );
}

/** The message, with the sentences marked that were read as an OK or a hold. */
function withSaid(body, said) {
  const out = [];
  let at = 0;
  for (const words of said) {
    const start = body.indexOf(words, at);
    if (start < 0) continue;
    out.push(body.slice(at, start), h("mark", { id: out.length ? null : "said" }, words));
    at = start + words.length;
  }
  return [...out, body.slice(at)];
}

/** The message: of a long one the first lines, until Show all. One that says OK or hold shows whole, to see where. */
function message(d) {
  const body = d.body.trim();
  const box = h("div", { class: "rd-body" }, body ? withSaid(body, d.said) : "(no text)");
  const short = d.long && !d.said.length;
  const button = short ? h("button", { type: "button", class: "btn btn-sm rd-body-more", onclick: () => set(box.classList.contains("cut")) }) : null;
  const set = (all) => {
    keep(d.id, "message", all || null);
    box.classList.toggle("cut", !all);
    button.textContent = all ? "Show less" : "Show all";
    button.setAttribute("aria-expanded", all ? "true" : "false");
  };
  if (short) set(Boolean(kept(d.id, "message")));
  return section("Message", { class: "rd-body-sec" }, box, button);
}

/* ---------- Fraud check ---------- */

const RELEASE_WORDS = "This email will no longer be held, and its files will open. Press OK only if you have checked by phone, on a number you already had.";
const OTHERS_WORDS = "Held mail from there may be let go, and its files will open. Press OK only if you have checked by phone, on a number you already had.";

function fraudPanel(d, ctx) {
  const f = d.fraud;
  const level = f.level || "none";
  const note = h("input", { type: "text", maxlength: "300", placeholder: "Note for the log (optional), e.g. called Dana at the number on file", "aria-label": "Note for the fraud log" });
  const left = kept(d.id, "fraud") || {};
  note.value = left.note || "";
  let answering = false;
  const verdict = async (choice) => {
    // On a held email these answers can let it go and open its files: asked first.
    // Trusting a sender or domain can also let other held mail go, from an email that isn't held itself.
    const others = Boolean(f.others_held?.[choice.split(":")[1]]);
    const releases = choice.startsWith("safe") && (d.locked || f.held || others);
    if (releases) {
      const asked = choice === "safe:email" ? "Not fraud?" : choice === "safe:sender" ? `Trust ${d.sender_email.toLowerCase()}?` : `Trust @${f.sender_domain}?`;
      const words = d.locked || f.held ? `${RELEASE_WORDS}${others ? " Other held mail from there may be let go too." : ""}` : OTHERS_WORDS;
      if (!(await askFirst(`${asked} ${words}`))) return;
    }
    // One answer at a time: another one, pressed while this is on its way, would go in the fraud log beside it.
    if (answering) return;
    answering = true;
    try {
      const result = await postJSON(`/api/mail/${enc(d.id)}/fraud`, { choice, note: note.value, release: releases });
      toast(result.message, { tone: "ok", ms: 6000 });
      keep(d.id, "fraud", null);
      // The keys leave the answers for the heading: a second Enter mustn't answer again, or release anything else.
      const heading = panel.contains(document.activeElement) && panel.closest(".rd")?.querySelector(".rd-subject");
      if (heading) {
        heading.tabIndex = -1;
        heading.focus({ preventScroll: true });
      }
      await ctx.reload(true);
    } catch (error) {
      toast(error.message, { tone: "error", ms: 6000 });
      await ctx.reload(true); // held since this page was loaded: shown as it is now
    } finally {
      answering = false;
    }
  };
  const choices = [];
  // Offered whenever the email is held, also when what you taught about its sender holds it and the check found nothing.
  if (f.verdict !== "safe" && (level !== "none" || f.verdict === "fraud" || f.held)) choices.push(btn("Not fraud", { class: "btn-sm", onclick: taken(() => verdict("safe:email")) }));
  if (f.can_trust_sender) choices.push(btn(`Trust ${d.sender_email.toLowerCase()}`, { class: "btn-sm btn-quiet", onclick: taken(() => verdict("safe:sender")) }));
  if (f.can_trust_domain) choices.push(btn(`Trust @${f.sender_domain}`, { class: "btn-sm btn-quiet", onclick: taken(() => verdict("safe:domain")) }));
  if (f.verdict !== "fraud") choices.push(btn("This is fraud", { class: "btn-sm btn-danger", onclick: taken(() => verdict("fraud:email")) }));
  if (d.sender_email) choices.push(btn("Report this sender", { class: "btn-sm btn-danger-quiet", onclick: taken(() => verdict("fraud:sender")) }));
  const unread = (d.flags || []).includes("not_read"); // encrypted: only its subject and sender could be looked at
  const label = level === "high" ? "Possible payment fraud" : f.held ? "Held as possible payment fraud" : level === "caution" ? "Double-check before paying" : f.verdict === "safe" ? "Marked not fraud" : unread ? "Not checked: it couldn't be read" : f.not_checked ? f.not_checked_short : "Nothing suspicious";
  const waits = Boolean(f.not_checked) && level === "none" && !f.held; // nothing is known of it yet: no score, and not in green
  const tone = level === "high" || f.held ? "high" : level;
  const body = [
    f.not_checked ? h("p", { class: "note" }, f.not_checked) : null,
    f.held_reason ? h("p", { class: "note" }, `${f.held_reason} Its files are locked and the model doesn't read it until you mark it Not fraud. To stop holding this sender's mail for it, take that correction back (Stop filing mail this way) or trust the sender.`) : null,
    f.verdict === "safe" ? h("p", { class: "note" }, "You marked this email as not fraud.") : f.verdict === "fraud" ? h("p", { class: "note" }, "You reported this email as fraud.") : null,
    f.signals && f.signals.length
      ? h(
          "ul",
          { class: "signals" },
          f.signals.map((s) => h("li", null, h("b", { class: `pts ${s.points < 0 ? "minus" : "plus"}` }, `${s.points > 0 ? "+" : ""}${s.points}`), h("span", null, s.label, s.detail ? h("small", null, s.detail) : null)))
        )
      : null,
    h("div", { class: "verdict" }, note, h("div", { class: "row-actions" }, choices)),
    h("p", { class: "muted small" }, "Every answer goes to the fraud log and changes how much these signals count next time. A request to change bank details always gets at least a caution, even from someone you trust."),
  ];
  const head = h("span", { class: `tag ${tone === "high" ? "tag-fraud" : tone === "caution" || unread || waits ? "tag-due_soon" : "tag-ok"}` }, waits ? label : `${label} · score ${f.score}`);
  const panel =
    tone === "none"
      ? h("details", { class: "rd-sec rd-fold", id: "rd-fraud", open: left.open ? true : null }, h("summary", { class: "rd-h" }, "Fraud check", h("span", { class: "rd-h-aside" }, head)), ...body)
      : section("Fraud check", { id: "rd-fraud", class: `fraud-${tone}`, aside: head }, ...body);
  const jot = () => keep(d.id, "fraud", panel.open || note.value ? { open: Boolean(panel.open), note: note.value } : null);
  panel.addEventListener("toggle", jot);
  note.addEventListener("input", jot);
  return panel;
}

/* ---------- Related mail: the conversation, and mail sharing an invoice, a PO or a file ---------- */

function relatedRow(r) {
  const mark = r.locked
    ? h("span", { class: "tag tag-fraud", title: "Held as possible payment fraud: its files are not linked or opened" }, "Held: possible fraud")
    : r.caution
      ? h("span", { class: "tag tag-due_soon", title: "This email asks about payment details: check it by phone before acting on it" }, "Caution: payment details")
      : r.new_domain
      ? h("span", { class: "tag tag-due_soon", title: "The first message in this conversation from this sender's domain. A reply from a lookalike domain is how payment-change fraud often starts." }, `New in this conversation: ${(r.sender_email || "").split("@")[1] || r.sender}`)
      : null;
  const line = h(
    "span",
    { class: "rel-main" },
    // The sender's domain beside the name, always: a lookalike ("northwnd.com") shows at a glance.
    h("span", { class: "rel-top" }, h("span", { class: "trunc" }, h("b", null, r.sender), h("span", { class: "muted small" }, ` · ${r.domain}`)), h("span", { class: "muted small rel-when", title: r.when_full }, r.when)),
    h("span", { class: "rel-subject trunc" }, r.subject),
    r.first_line ? h("span", { class: "muted small rel-first" }, r.first_line) : null,
    r.file_names.length ? h("span", { class: "muted small rel-files" }, icon("clip", 12), h("span", null, r.file_names.join(", "))) : null,
    r.model_why ? h("span", { class: "small rel-why", title: "The local model's guess, from the two emails' text: check it" }, icon("chat", 12), h("span", null, `The model's guess: “${r.model_why}”`)) : null,
    mark
  );
  return h(
    "li",
    { class: `rel-row${r.here ? " here" : ""}` },
    r.here ? h("div", { class: "rel-link", "aria-current": "true" }, line) : h("a", { class: "rel-link", href: `/app/mail/${enc(r.id)}`, dataset: { nav: "" } }, line)
  );
}

function lookButton(d, ctx) {
  const button = h("button", { type: "button", class: "btn btn-sm btn-quiet", title: "Have the local model weigh the few emails most likely about the same matter" }, icon("search", 14), "Look for more");
  button.addEventListener("click", async () => {
    if (!claim(button)) return;
    button.lastChild.textContent = "Looking…";
    try {
      const reply = await postJSON(`/api/mail/${enc(d.id)}/related/look`);
      d.related = reply.related;
      toast(reply.message, { tone: "ok" });
      // The model can take a while: put its result in only if this email is still the one on screen.
      const old = document.querySelector(`.rd[data-email="${CSS.escape(d.id)}"] #rd-related`);
      const fresh = related(d, ctx);
      if (old && fresh) {
        const keys = old.contains(document.activeElement);
        old.replaceWith(fresh);
        // The keys were on the button: they go to the one drawn in its place.
        if (keys) $(".rd-h-aside button, a", fresh)?.focus({ preventScroll: true });
      } else release(button);
    } catch (error) {
      toast(error.message, { tone: "error" });
      release(button);
      button.lastChild.textContent = "Look for more";
    }
  });
  return button;
}

const THREAD_ROWS = 6;

/** The conversation's emails: of a long one, those nearest the open email and any with a warning, with a button for
    the rest. */
function threadList(thread) {
  const list = h("ol", { class: "rel-list rel-thread" });
  const all = () => replace(list, thread.map(relatedRow));
  if (thread.length <= THREAD_ROWS + 1) {
    all();
    return list;
  }
  const at = Math.max(0, thread.findIndex((r) => r.here));
  const from = Math.max(0, Math.min(at - 2, thread.length - THREAD_ROWS + 1));
  const kept = (r, i) => (i >= from && i < from + THREAD_ROWS - 1) || r.here || r.locked || r.caution || r.new_domain;
  const more = h("button", { type: "button", class: "btn btn-sm", onclick: () => {
    all();
    row.remove();
    const link = list.querySelector("a");
    if (link) link.focus({ preventScroll: true });
  } }, `Show all ${thread.length}`);
  const row = h("p", { class: "rel-more" }, more);
  replace(list, thread.filter(kept).map(relatedRow));
  return h("div", null, list, row);
}

function related(d, ctx) {
  const rel = d.related || { thread: [], groups: [] };
  if (!rel.thread.length && !rel.groups.length) {
    // Nothing links it yet: the model can still look, when one is running.
    return rel.can_look ? section("Related", { id: "rd-related", aside: h("span", { class: "rd-h-aside" }, lookButton(d, ctx)) }, h("p", { class: "muted small" }, "Nothing in this email ties it to others: no conversation, invoice, PO or file in common.")) : null;
  }
  const shown = rel.thread.length ? rel.thread.length - 1 : 0;
  // A long conversation lists only the emails around this one: the count is the whole conversation's.
  const count = Math.max(shown, rel.thread_size ? rel.thread_size - 1 : 0);
  const conversation = count ? plural(count, "other email") + " in this conversation" + (count > shown ? ` (the ${shown} around this one shown)` : "") : "";
  const others = rel.groups.reduce((n, g) => n + g.emails.length, 0);
  const aside = h(
    "span",
    { class: "rd-h-aside" },
    h("span", { class: "muted small" }, [conversation, others ? plural(others, "related email") : ""].filter(Boolean).join(" · ")),
    rel.can_look ? lookButton(d, ctx) : null,
    h("a", { class: "btn btn-sm btn-quiet", href: `/app/trace/${enc(d.id)}`, dataset: { nav: "" }, title: "Every email linked to this one, two links out, and what changed in their files" }, icon("route", 14), "Whole matter")
  );
  return section(
    "Related",
    { id: "rd-related", aside },
    rel.thread.length ? h("div", { class: "rel-block" }, h("h3", { class: "rel-h" }, "This conversation, oldest first"), threadList(rel.thread)) : null,
    ...rel.groups.map((g) => h("div", { class: "rel-block" }, h("h3", { class: "rel-h" }, g.label), h("ul", { class: "rel-list" }, g.emails.map(relatedRow))))
  );
}

/* ---------- Notes, correction, body ---------- */

function findings(d, ctx) {
  if (!d.findings.length) return null;
  return section(
    "Notes from Ask CloseDesk",
    { aside: h("button", { type: "button", class: "btn btn-sm btn-quiet rd-clear-notes", onclick: taken(() => clearNotes(d, ctx)) }, "Clear notes") },
    h("ul", { class: "rd-notes" }, d.findings.map((row) => h("li", null, row.text, row.question || row.when ? h("small", null, `${row.question ? `While answering “${row.question}”` : ""}${row.when ? ` · ${row.when}` : ""}`) : null)))
  );
}

/** Take back the correction of another email that this one is filed by. */
async function forgetLesson(d, ctx) {
  const release = Boolean(d.lesson.frees);
  if (!(await askFirst(release ? "Stop filing mail this way? Held mail filed this way may be let go, and its files will open. Press OK only if you have checked by phone, on a number you already had." : "Stop filing mail this way? Mail it filed is filed again as it reads."))) return;
  try {
    toast((await postJSON(`/api/lessons/${enc(d.lesson.id)}/forget`, { release })).message, { tone: "ok", ms: 8000 });
    await ctx.reload(true);
  } catch (error) {
    toast(error.message, { tone: "error" });
  }
}

function correction(d, ctx) {
  const missing = h("p", { class: "set-status error", role: "alert" });
  const select = h("select", { "aria-label": "Correct category" }, ctx.categories().map((c) => h("option", { value: c.value, selected: c.value === d.category ? true : null }, c.label)));
  const reason = h("textarea", { rows: "2", minlength: "3", required: true, placeholder: "Why was this wrong? For example: Friday files from this vendor are remittances, not invoices.", "aria-label": "Why was this wrong?" });
  const left = kept(d.id, "correction") || {};
  if (left.category) select.value = left.category;
  reason.value = left.reason || "";
  const note = () => {
    const category = select.value === d.category ? "" : select.value;
    keep(d.id, "correction", fold.open || category || reason.value ? { open: fold.open, category, reason: reason.value } : null);
  };
  // On a held email another category is a "Not fraud" too, so the form says so, and the button as well.
  const clears = () => Boolean(d.locked) && select.value !== "payment_instruction_change";
  const button = btn("Save and learn", { class: "btn-sm btn-primary", onclick: once(taken(() => save())) });
  const saying = () => {
    button.lastChild.textContent = clears() ? "Not fraud: save and learn" : "Save and learn";
  };
  select.addEventListener("change", saying);
  saying();
  const save = async () => {
    if (reason.value.trim().length < 3) {
      reason.focus();
      // Said under the box (a message at the foot of the window lies over the button), and there until the next
      // press: gone while typing, it would move the button from under the pointer.
      missing.textContent = "";
      missing.textContent = select.value === d.category ? "Write a few words first: why mail like this is filed here." : "Write a few words first: why mail like this belongs there.";
      return;
    }
    if (clears() && !(await askFirst(`Not fraud? ${RELEASE_WORDS}`))) return;
    try {
      toast((await postJSON(`/api/mail/${enc(d.id)}/category`, { category: select.value, reason: reason.value, release: clears() })).message, { tone: "ok", ms: 6000 });
      keep(d.id, "correction", null);
      await ctx.reload(true);
    } catch (error) {
      toast(error.message, { tone: "error" });
      reason.focus(); // the keys leave the button: the page drawn again may have another category chosen
      ctx.reload(true); // held since this page was loaded: it is shown as it is now, and what was typed is kept
    }
  };
  const fold = h(
    "details",
    { class: "rd-sec rd-fold", open: left.open ? true : null, ontoggle: note, oninput: note },
    h("summary", { class: "rd-h" }, "Wrong category?", h("span", { class: "rd-h-aside" }, d.category_label)),
    h("p", { class: "muted small" }, "Say what this email is, and why. Mail like it from this sender is filed the same way from now on."),
    d.locked
      ? h("p", { class: "note" }, markedFraud(d) ? "You marked this email as fraud. Saving another category also marks it Not fraud: it is no longer held, and its files open." : "This email is held as possible payment fraud. Saving another category also marks it Not fraud: it is no longer held, and its files open. Verify it by phone first.")
      : null,
    h("div", { class: "correct-form" }, select, reason, missing, button)
  );
  return fold;
}

/* ---------- Actions that talk to the server ---------- */

export async function openOriginal(d) {
  try {
    const data = await postJSON(`${mailPath(d.id)}/open`);
    toast(data.message || "Opening…");
    if (!data.ok && data.download) saveFrom(`${mailPath(d.id)}/original`);
  } catch (error) {
    // The server answered with a refusal (it carries a status): say so. No answer at all: download the copy.
    if (error.status) return toast(error.message, { tone: "error" });
    saveFrom(`${mailPath(d.id)}/original`);
  }
}

/* ---------- A reply being written ---------- */

// The reply box of each email. It is the same box all along: it goes from the page while a file or another
// email is shown, and comes back with the email, also when the model was still writing.
const replies = new Map();
// A mail link longer than this doesn't open in every mail app (assistant.draft_reply cuts at the same length).
const MAIL_CHARS = 1500;

/** The name the email's reply is kept under. Held as possible fraud, an email has a box of its own, with the advice for
    such mail: a reply written before that is put away, and comes back when the email is marked safe. */
const replyName = (d) => (d.locked || (!kept(d.id, "reply") && kept(d.id, "held-reply")) ? "held-reply" : "reply");

/** The email's reply box, or null when it has none. ``open``: make one. */
function replyBox(d, { open = false } = {}) {
  const name = replyName(d);
  const key = `${name}:${d.id}`;
  let box = replies.get(key);
  if (!box) {
    const left = kept(d.id, name);
    if (!left && !open) return null;
    box = newReply(d.id, name, left || {}, d.subject);
    replies.set(key, box);
  }
  box.hold(d.locked);
  return box;
}

// How a closed reply is brought back: the message's Undo, and in the workspace z as well, like Done (main.js).
// ``swapped``: closed by an Undo that brought another one back.
let offerUndo = (said, act) => toast(said, { action: "Undo", ms: 10000, onAction: act });
export const undoWith = (offer) => (offerUndo = offer);

function newReply(id, name, left, subject) {
  const key = `${name}:${id}`;
  const text = h("textarea", { class: "draft-text", rows: "8", "aria-label": "Reply draft" });
  const askFor = h("input", { type: "text", maxlength: "300", placeholder: "Optional: what should it say? (e.g. yes, Friday)", "aria-label": "What the reply should say" });
  const note = h("span", { class: "draft-note muted small", "aria-live": "polite" });
  const redo = btn("Write it again", { class: "btn-sm", onclick: () => box.write() });
  // The address and subject for the mail app; the link always carries the words in the box, not the first draft's.
  let mail = left.mail || "";
  let locked = false;
  let writing = false;
  let typed = Boolean(left.typed); // words of yours: kept when CloseDesk is closed too (kept.js)
  saw(id, name, left);
  // Said when the reply was written somewhere else meanwhile: what is here stays in this tab until it is chosen.
  const apart = h("p", { class: "note draft-apart", role: "status", hidden: !left.apart }, "This reply was changed somewhere else, in another tab say. What you type here is kept in this tab only. ",
    h("button", { type: "button", class: "btn btn-sm", onclick: () => {
      typed = true;
      apart.hidden = !keepThisOne(id, name, now());
    } }, "Keep this one instead"));
  const mailto = h("a", { class: "btn btn-sm", hidden: true, onclick: () => {
    if ([...text.value].length > MAIL_CHARS) toast(`A mail app gets only the first ${MAIL_CHARS.toLocaleString("en-US")} characters of a reply this long. Use Copy for all of it.`, { ms: 9000 });
  } }, "Open in mail app");

  const link = () => {
    mailto.hidden = !mail || locked;
    const words = [...text.value].slice(0, MAIL_CHARS).join("").replace(/\r?\n/g, "\r\n");
    if (mail) mailto.setAttribute("href", `${mail}&body=${encodeURIComponent(words)}`);
  };
  const now = () => ({ text: text.value, ask: askFor.value, note: note.textContent, mail, safety: box.classList.contains("safety"), typed });
  const changed = () => {
    link();
    apart.hidden = !keep(id, name, now());
  };
  const typing = () => {
    typed = true;
    changed();
  };
  // Back where it belongs, when its email is the one shown. Held as possible fraud since, that has a box of its own.
  const place = () => {
    const head = document.querySelector(`.rd[data-email="${CSS.escape(id)}"]${name === "reply" ? ":not([data-locked])" : ""} .rd-head`);
    if (head) head.after(box);
  };
  const close = (swapped = false) => {
    replies.delete(key);
    keep(id, name, null);
    // The keys, when they were in the box, go back to the button that opens one.
    const view = box.contains(document.activeElement) ? box.closest(".rd") : null;
    box.remove();
    const start = view && [...view.querySelectorAll("button")].find((one) => one.textContent.trim() === "Draft reply");
    if (start) start.focus({ preventScroll: true });
    if (!text.value.trim()) return;
    offerUndo("Reply draft closed.", () => {
      // Another one started since goes the same way, with its own Undo.
      if (replies.has(key)) replies.get(key).shut(true);
      replies.set(key, box);
      changed();
      place();
    }, subject, swapped);
  };

  const box = h(
    "section",
    { class: `draft${left.safety ? " safety" : ""}` },
    h("div", { class: "draft-head" }, h("b", null, "Reply draft"), note, h("button", { type: "button", class: "icon-btn", "aria-label": "Close the draft", onclick: () => close() }, icon("x", 14))),
    apart,
    text,
    h(
      "div",
      { class: "draft-row" },
      askFor,
      redo,
      btn("Copy", { class: "btn-sm btn-primary", onclick: async () => {
        try {
          await navigator.clipboard.writeText(text.value);
        } catch (error) {
          text.select();
          document.execCommand("copy");
        }
        toast("Draft copied. Paste it into your reply.");
      } }, "copy"),
      mailto
    )
  );
  box.shut = close;
  // Held as possible fraud: no way into a mail app, as for the email itself.
  box.hold = (held) => {
    locked = Boolean(held);
    link();
  };
  // ``about``: "statement" for the request to the vendor (statements.ask) in place of a reply to the email.
  box.write = async ({ about = "" } = {}) => {
    if (writing) return;
    const before = { text: text.value, note: note.textContent, mail, safety: box.classList.contains("safety") };
    writing = true;
    // Write it again is switched off while it writes, which would drop the keys: they go into the box.
    if (document.activeElement === redo) text.focus({ preventScroll: true });
    // What is there stays until the new draft has come, and can't be typed over by it meanwhile.
    text.readOnly = redo.disabled = true;
    text.placeholder = "Writing a draft…";
    note.textContent = before.text ? "Writing a new draft…" : "";
    try {
      const data = await postJSON(`${mailPath(id)}/draft`, { instructions: askFor.value, about });
      if (replies.get(key) !== box) {
        note.textContent = before.note; // closed meanwhile: what was in it can still be brought back
        return;
      }
      text.value = data.text || before.text;
      if (!before.text) text.setSelectionRange(0, 0); // typing goes on from its top, not after your name
      note.textContent = [data.mode === "model" ? "Written by your local model. Check it before sending." : "", data.note].filter(Boolean).join(" ");
      mail = data.mailto && /^mailto:/i.test(data.mailto) ? data.mailto.split("&body=")[0] : "";
      box.classList.toggle("safety", data.mode === "safety");
      changed();
      if (before.text.trim() && before.text !== text.value) {
        toast("The new draft replaced your reply.", { action: "Undo", ms: 12000, onAction: () => {
          text.value = before.text;
          note.textContent = before.note;
          mail = before.mail;
          box.classList.toggle("safety", before.safety);
          if (replies.get(key) === box) changed();
        } });
      }
    } catch (error) {
      note.textContent = `Couldn't write a draft: ${error.message}`;
    } finally {
      writing = false;
      text.readOnly = redo.disabled = false;
      text.placeholder = "";
    }
  };
  text.value = left.text || "";
  askFor.value = left.ask || "";
  note.textContent = left.note || "";
  text.addEventListener("input", typing);
  askFor.addEventListener("input", typing);
  return box;
}

/** ``typed``: what was typed before the email had opened (main.js, onceOpen). It goes in once the draft is there, with
    what is typed until then. */
export function draftReply(d, root, typed = null) {
  const box = replyBox(d, { open: true });
  if (!box.isConnected) $(".rd-head", root).after(box);
  const text = $(".draft-text", box);
  // A reply is there already: back to it, as it was left. Write it again asks for another.
  const there = text.value.trim();
  // The keys are in the box either way: left on the button, what is typed next would be the list's keys (e is Done).
  text.focus({ preventScroll: true });
  const written = there ? null : box.write();
  if (typed !== null) {
    const ahead = (event) => {
      if (text.readOnly && event.key.length === 1 && !event.metaKey && !event.ctrlKey && !event.altKey) typed += event.key;
    };
    text.addEventListener("keydown", ahead);
    Promise.resolve(written).then(() => {
      text.removeEventListener("keydown", ahead);
      if (!typed || !box.isConnected) return;
      text.setRangeText(typed, text.selectionStart, text.selectionEnd, "end");
      text.dispatchEvent(new Event("input"));
    });
  }
  // Clear of the button bar, which stays over the top of the pane.
  box.style.scrollMarginTop = `${($(".rd-bar", root)?.offsetHeight || 0) + 8}px`;
  box.scrollIntoView({ block: "nearest", behavior: reducedMotion() ? "auto" : "smooth" });
}

/** The request for what the statement check didn't find, in the reply box; one being written comes back with Undo. */
function askVendor(d, root) {
  const box = replyBox(d, { open: true });
  if (!box.isConnected) $(".rd-head", root).after(box);
  $(".draft-text", box).focus({ preventScroll: true });
  box.write({ about: "statement" });
  // The button is left far below the draft: the keyboard goes with what it asked for.
  $(".draft-text", box).focus({ preventScroll: true });
  box.scrollIntoView({ block: "center" });
}

/* ---------- A pay application ---------- */

// Its lines as the form was read, each a click from its place on the page, and what re-adding them and last month's
// pay app say (payapp.py): the server writes the words, so the classic page says the same.
const CHECK_LOOK = { wrong: ["chip-warn", "alert"], look: ["", "info"], ok: ["chip-ok", "check"], none: ["faint", "info"] };

function payApp(d, ctx) {
  return (d.pay_apps || []).map((app) => {
    const file = d.attachments.find((one) => one.n === app.file) || {};
    const tab = file.preview && app.page ? "page" : file.tables && !app.page ? "tables" : "text";
    // The page and the line it is opened for: pageView scrolls to its box and marks it, once.
    const go = (key) => () => {
      if (tab !== "page") return;
      keep(d.id, `page-${app.file}`, app.page > 1 ? app.page : null);
      keep(d.id, `box-${app.file}`, key);
    };
    const link = (key, words, attrs) => h("a", { href: ctx.fileUrl(app.file, tab), dataset: { nav: "" }, onclick: go(key), ...attrs }, words);
    return section(
      app.title,
      { class: "pay-app", aside: app.period ? h("span", { class: "rd-h-aside" }, app.period) : null },
      app.several ? h("p", { class: "muted small" }, app.name) : null,
      app.said ? h("p", { class: "pay-said" }, app.said) : null,
      app.trouble ? h("p", { class: "note" }, app.trouble) : null,
      app.lines.length
        ? h(
            "table",
            { class: "pay-lines" },
            h(
              "tbody",
              null,
              app.lines.map((line) =>
                h("tr", { class: line.key === "due" ? "is-due" : null }, h("td", { class: "pay-no" }, line.line), h("th", { scope: "row" }, line.label), h("td", { class: "num" }, link(line.key, line.value, { title: "Show where it is on the page" })))
              )
            )
          )
        : null,
      app.checks.length
        ? h(
            "ul",
            { class: "pay-checks" },
            app.checks.map((check) => {
              const [look, sign] = CHECK_LOOK[check.level];
              const at = check.email_id ? check.text.indexOf(check.named) : -1;
              const words = at < 0 ? check.text : [check.text.slice(0, at), h("a", { href: `/app/mail/${encodeURIComponent(check.email_id)}`, dataset: { nav: "" } }, check.named), check.text.slice(at + check.named.length)];
              return h("li", { class: `is-${check.level}` }, h("span", { class: `chip ${look}`, "aria-hidden": "true" }, icon(sign, 12)), h("span", null, words, check.note ? h("small", null, check.note) : null));
            })
          )
        : null,
      app.notes.map((note) => h("p", { class: "muted small" }, note)),
      app.trouble ? h("p", null, link(null, "Open the page", { class: "btn btn-sm" })) : null
    );
  });
}

/* ---------- The email ---------- */

export function emailView(d, ctx) {
  const wrote = d.paying.some((bill) => bill.unusual || bill.said.length || bill.hold || bill.ok || bill.wrote || bill.credit);
  // A warning of the fraud check is a box with the rest to act on; one that found nothing is background.
  const check = fraudPanel(d, ctx);
  const warns = !check.matches("details");
  return h(
    "article",
    { class: "rd", dataset: d.locked ? { email: d.id, locked: "" } : { email: d.id } },
    toolbar(d, ctx),
    h(
      "div",
      { class: "rd-scroll" },
      h(
        "div",
        { class: "rd-inner" },
        header(d, ctx),
        // Something of it couldn't be worked out again: said over what is shown all the same (open_email.py).
        d.page_note ? h("p", { class: "note" }, d.page_note) : null,
        replyBox(d),
        alertBox(d),
        copyBox(d, ctx),
        d.summary ? h("p", { class: "rd-summary" }, d.summary) : null,
        payApp(d, ctx),
        knownBox(d),
        // A hold, an OK, a credit or an unusual amount is seen before the bill is worked on; with none, the card only offers to add one.
        wrote ? payingCard(d, ctx) : null,
        tasks(d, ctx),
        message(d),
        statementCheck(d, ctx),
        attachments(d, ctx),
        coding(d, ctx),
        wrote ? null : payingCard(d, ctx),
        warns ? check : null,
        findings(d, ctx),
        // Where it all comes from: lighter than what is to be read and done above it.
        h("div", { class: "rd-back" }, facts(d, ctx), related(d, ctx), warns ? null : check, correction(d, ctx))
      )
    )
  );
}

/* ---------- An attachment: Tables and Text ---------- */

function checkBadge({ check, partial }) {
  if (check.mismatched.length) {
    const n = check.mismatched.length;
    return h("span", { class: "badge warn", title: check.mismatched.join("\n") }, icon("alert", 13), `${n === 1 ? "1 total doesn't" : `${n} totals don't`} add up as read`);
  }
  if (partial) return h("span", { class: "badge warn" }, icon("alert", 13), "Only part was read");
  if (check.matched) return h("span", { class: "badge ok" }, icon("ok", 13), `Totals check out (${check.matched})`);
  return h("span", { class: "badge" }, "No printed totals to check");
}

function grid(table) {
  const numeric = table.kinds.map((kind) => kind === "figure");
  const pages = new Set(table.rows.map((row) => row.page).filter(Boolean));
  const head = h("thead", null, h("tr", null, table.labels.map((label, i) => h("th", { scope: "col", class: numeric[i] ? "num" : "" }, label))));
  const body = h("tbody");
  let group = null;
  let page = null;
  for (const row of table.rows) {
    if (pages.size > 1 && row.page && row.page !== page) {
      page = row.page;
      body.append(h("tr", { class: "page-row" }, h("td", { colspan: String(table.labels.length) }, page)));
    }
    if (row.group && row.group !== group) {
      body.append(h("tr", { class: "group-row" }, h("td", { colspan: String(table.labels.length) }, row.group)));
    }
    group = row.group;
    body.append(
      h(
        "tr",
        { class: row.total ? "total" : "" },
        row.cells.map((cell, i) =>
          h(
            i === 0 ? "th" : "td",
            {
              scope: i === 0 ? "row" : null,
              class: `${numeric[i] ? "num" : ""}${row.flags && row.flags[i] ? " off" : ""}`,
              title: [row.refs[i], row.flags && row.flags[i]].filter(Boolean).join(" · ") || null,
            },
            cell
          )
        )
      )
    );
  }
  return h("div", { class: "grid-wrap", tabindex: "0", role: "region", "aria-label": `Table ${table.n}` }, h("table", { class: "grid" }, head, body));
}

/** What of a table too long to read to its end is missing, or "". */
function missingRows(table) {
  if (!table.partial) return "";
  if (!table.unread) return "This file is too long to read whole, and reading it stopped in this table: it has more rows than these. Open the original file to see them all.";
  return `${table.unread.toLocaleString("en-US")} more ${table.unread === 1 ? "row of this table was" : "rows of this table were"} not read. Open the original file to see them all.`;
}

function tableCard(table) {
  const missing = missingRows(table);
  const body = table.rows.filter((row) => !row.total).length;
  const totals = table.rows.length - body;
  return h(
    "section",
    { class: "tbl" },
    h(
      "div",
      { class: "tbl-head" },
      h("div", null, h("b", null, `Table ${table.n}`), h("small", null, [table.where, `${missing ? "first " : ""}${plural(body, "row")}`, totals ? plural(totals, "total") : "", plural(table.labels.length, "column")].filter(Boolean).join(" · "))),
      checkBadge(table)
    ),
    missing ? h("div", { class: "tbl-warn" }, h("p", null, missing)) : null,
    table.check.mismatched.length
      ? h(
          "div",
          { class: "tbl-warn" },
          h("p", null, "These printed totals don't match the rows above them as CloseDesk read them, so a figure may be in the wrong row or column. Check them against the original."),
          h("ul", null, table.check.mismatched.map((message) => h("li", null, message)))
        )
      : null,
    grid(table),
    table.truncated ? h("p", { class: "muted small" }, `${table.truncated} more rows aren't shown.`) : null,
    missing ? h("p", { class: "muted small" }, missing) : null
  );
}

function highlight(text, pattern) {
  return piecesFound(text, pattern).map(([piece, hit]) => (hit ? h("mark", null, piece) : piece));
}

/* ---------- Pages read two ways (OCR and the vision model) ---------- */

function marked(text, marks) {
  const wanted = [...new Set(marks || [])].filter(Boolean).sort((a, b) => b.length - a.length);
  if (!wanted.length) return [text];
  const pattern = new RegExp(`(?<![\\w.,])(${wanted.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})(?![\\w]|[.,]\\d)`, "g");
  return text.split(pattern).map((piece, i) => (i % 2 ? h("mark", null, piece) : piece));
}

function modelReading(blocks, marks) {
  return blocks.map((block) =>
    block.kind === "table"
      ? h(
          "div",
          { class: "vision-table-wrap" },
          h(
            "table",
            { class: "vision-table" },
            h("thead", null, h("tr", null, block.header.map((cell) => h("th", null, marked(cell, marks))))),
            h("tbody", null, block.rows.map((row) => h("tr", null, row.map((cell) => h("td", null, marked(cell, marks))))))
          )
        )
      : h("p", null, marked(block.text, marks))
  );
}

function visionBox(data, ctx, { brief = false } = {}) {
  const vision = data.vision || {};
  const offer = vision.offer;
  const readings = vision.readings || [];
  if (!offer || !(offer.pages.length || readings.length || (offer.reason && !data.parts.length))) return null;
  const { email, file } = data;
  const status = h("span", { class: "muted small", "aria-live": "polite" });
  const start = (again) => async (event) => {
    const button = event.currentTarget;
    if (!claim(button)) return;
    status.textContent = "Starting…";
    const result = await ctx.visionRead(email.id, file.n, again);
    status.textContent = result ? result.message : "";
    if (!result || !result.started) release(button);
  };
  let body;
  if (ctx.visionReading(email.id, file.n)) {
    body = [h("p", null, "The vision model is reading this file now. Its reading shows here when it's done; the bar at the top can stop it.")];
  } else if (offer.available && offer.pages.length) {
    const now = offer.pages.slice(0, offer.at_once);
    const which = `${now.length === 1 ? "page" : "pages"} ${now.join(", ")}`;
    body = [
      h("p", null, `${offer.text} The model looks at ${which} itself, and its reading is compared with the first one figure by figure.`),
      h("div", { class: "vision-go" }, btn("Read with the vision model", { class: "btn-sm btn-primary", onclick: start(false) }, "eye"), status),
    ];
  } else if (offer.reason) {
    body = [h("p", { class: "muted" }, offer.reason)];
  } else {
    body = [
      h("p", { class: "muted" }, `Every page that needed it has been read both ways${brief ? "" : " (below)"}.`),
      offer.available ? h("div", { class: "vision-go" }, btn("Read them again", { class: "btn-sm btn-quiet", onclick: start(true) }, "refresh"), status) : null,
    ];
  }
  const pages = readings.map((r) => {
    const c = r.comparison;
    const shown = c.choice === "model" ? "the vision model's" : `${r.first_name}'s`;
    return h(
      "article",
      { class: "vision-page", id: `vision-p${r.page}` },
      h(
        "h3",
        null,
        `Page ${r.page} · ${c.confirmed} of ${c.figures} figures read the same`,
        c.differ.length ? ` · ${c.differ.length} read differently` : "",
        ` · shown: ${shown} reading`,
        r.seconds ? ` · read in ${r.seconds}s` : ""
      ),
      h(
        "div",
        { class: "vision-columns" },
        h("div", null, h("h4", null, r.first_name), h("pre", { class: "vision-first" }, marked(r.first_text, r.marks_first))),
        h("div", null, h("h4", null, r.model ? `Vision model (${r.model})` : "Vision model"), h("div", { class: "vision-reading" }, modelReading(r.model_blocks, r.marks_model)))
      )
    );
  });
  return h(
    "section",
    { class: "vision-box" },
    h("h2", { class: "rd-h" }, icon("eye", 15), "Read with the vision model too"),
    body,
    // On the Page tab the two readings are on the page itself; the full side by side stays on the other tabs.
    readings.length && brief
      ? h("p", { class: "muted small" }, "Point at a box on the page to see both readings there, or ", h("a", { href: ctx.fileUrl(data.file.n, "text"), dataset: { nav: "", replace: "" } }, "see them side by side"), ".")
      : readings.length
      ? h(
          "div",
          { class: "vision-pages" },
          h("p", { class: "muted small" }, "Figures both readings have are confirmed. A ", h("mark", null, "marked"), " figure was read differently, or by one of them only: check it against the original. Ask CloseDesk reads each page as shown here."),
          pages
        )
      : null
  );
}

/* ---------- An attachment's page, with where each piece of text was read marked on it ---------- */

// One hover card for every page view, kept on <body> so the reading pane's scrolling and animation can't clip it.
let tip = null;
let pageUrl = "";
// A card opened to fix a box stays open while the pointer moves to it, until it is saved, cancelled or left.
let pinned = false;

let anchor = null; // the box the tip is for

function hideTip(force = false, { refocus = false } = {}) {
  if (!tip || (pinned && force !== true)) return;
  // A fix form closed from the keyboard (Esc, Cancel) gives the focus back to its box, so Tab goes on from there.
  const back = refocus && pinned && tip.contains(document.activeElement) && anchor && anchor.isConnected ? anchor : null;
  pinned = false;
  tip.hidden = true;
  tip.classList.remove("pinned");
  if (back) back.focus({ preventScroll: true });
}

/** The card closed whatever it shows: the reading pane is about to show something else, and its box goes. */
export function closeTip() {
  hideTip(true);
}

function showTip(box, children, { pin = false } = {}) {
  if (!tip) {
    tip = h("div", { class: "pv-tip", role: "tooltip", id: "pv-tip", hidden: true });
    document.body.append(tip);
    // A tip, or an open fix form, moves with its box on a scroll and closes once the box is out of sight: pointing
    // at a box or clicking it can scroll it into view, and that scroll can arrive after the tip opened.
    document.addEventListener("scroll", (event) => !tip.contains(event.target) && follow(), true);
    window.addEventListener("resize", () => hideTip(true));
    document.addEventListener("pointerdown", (event) => pinned && !tip.contains(event.target) && hideTip(true), true);
    document.addEventListener(
      "keydown",
      (event) => {
        if (event.key === "Escape" && pinned) {
          event.preventDefault();
          event.stopImmediatePropagation();
          hideTip(true, { refocus: true });
        }
        // The open fix form is a dialog over the page: Tab goes round its fields and buttons until it closes.
        if (event.key === "Tab" && pinned && !tip.hidden && keepTabIn(tip, event)) event.stopImmediatePropagation();
      },
      true
    );
  }
  if (pinned && !pin) return;
  pinned = pin;
  anchor = box;
  tip.classList.toggle("pinned", pin);
  tip.setAttribute("role", pin ? "dialog" : "tooltip");
  replace(tip, children);
  tip.hidden = false;
  place(box);
}

function follow() {
  const at = anchor && anchor.isConnected ? anchor.getBoundingClientRect() : null;
  if (!at || at.bottom < 0 || at.top > window.innerHeight || at.right < 0 || at.left > window.innerWidth) return hideTip(true);
  place(anchor);
}

function place(box) {
  // Below the box when it fits, else above it; never past the edges of the window.
  const at = box.getBoundingClientRect();
  const { offsetWidth: w, offsetHeight: tall } = tip;
  const gap = 8;
  const left = Math.min(Math.max(gap, at.left + at.width / 2 - w / 2), window.innerWidth - w - gap);
  let top = at.bottom + gap;
  if (top + tall > window.innerHeight - gap) top = at.top - tall - gap;
  tip.style.left = `${Math.max(gap, left)}px`;
  tip.style.top = `${Math.max(gap, Math.min(top, window.innerHeight - tall - gap))}px`;
}

const sure = (value) => `${Math.round(value * 100)}% sure`;
// Below this, how sure the vision model says it was makes a box worth checking even where OCR read the same.
const MODEL_SURE = 0.9;
const modelUnsure = (model) => Boolean(model) && model.sure !== null && model.sure !== undefined && model.sure < MODEL_SURE;

/** "ok" (green), "check" (amber) or "differs" (red), as the legend above the page explains. */
function tone(region, source) {
  if (region.fixed) return "fixed";
  const model = region.model;
  if (model && model.agrees === false) return "differs";
  if (source === "text") return "ok";
  if (modelUnsure(model)) return "check";
  if (model && model.agrees === true) return "ok";
  if (region.confidence !== null && region.confidence < 0.8) return "check";
  return model ? "check" : "ok";
}

function tipFor(region, view) {
  const lines = [];
  if (region.fixed) {
    lines.push(
      h("div", { class: "pv-tip-row" }, h("b", null, region.fixed.by === "you" ? "You fixed this" : "Fixed from what you taught it"), h("span", { class: "pv-tip-tag fixed" }, "fixed")),
      h("p", { class: "pv-tip-text" }, region.text),
      h("p", { class: "pv-tip-text muted" }, region.fixed.by === "you" ? `It was read as “${region.fixed.was}”.` : `Read as “${region.fixed.was}”, which you fixed on an earlier file from this sender.`)
    );
    return lines;
  }
  if (view.source === "text") {
    lines.push(h("div", { class: "pv-tip-row" }, h("b", null, "From the file's own text"), h("span", { class: "pv-tip-tag ok" }, "exact")));
  } else {
    const low = region.confidence !== null && region.confidence < 0.8;
    lines.push(h("div", { class: "pv-tip-row" }, h("b", null, "OCR read"), region.confidence === null ? null : h("span", { class: `pv-tip-tag ${low ? "check" : "ok"}` }, sure(region.confidence))));
  }
  lines.push(h("p", { class: "pv-tip-text" }, region.text));
  const model = region.model;
  if (model) {
    const [shade, words] =
      model.agrees === true ? ["ok", "agrees"] : model.agrees === false ? ["differs", "differs"] : model.text ? ["check", "close, not the same"] : ["check", "not in its reading"];
    const told = model.sure === null || model.sure === undefined ? null : h("span", { class: `pv-tip-tag ${modelUnsure(model) ? "check" : "ok"}` }, sure(model.sure));
    lines.push(
      h("div", { class: "pv-tip-row pv-tip-model" }, h("b", null, `${view.model_name} read`), told, h("span", { class: `pv-tip-tag ${shade}` }, words)),
      model.text ? h("p", { class: "pv-tip-text" }, model.text) : h("p", { class: "pv-tip-text muted" }, "Nothing it read matches this.")
    );
  }
  return lines;
}

// How big the page is drawn: the width of the pane, or its printed size (the page is drawn at 150 dots an inch, a
// screen shows 96) and half as big again. Remembered on this computer.
const ZOOMS = [
  ["fit", "Fit width"],
  ["100", "100%"],
  ["150", "150%"],
];
const ZOOM_KEY = "closedesk-page-zoom";

function savedZoom() {
  try {
    const value = localStorage.getItem(ZOOM_KEY);
    return ZOOMS.some(([key]) => key === value) ? value : "fit";
  } catch {
    return "fit";
  }
}

function saveZoom(value) {
  try {
    if (value === "fit") localStorage.removeItem(ZOOM_KEY);
    else localStorage.setItem(ZOOM_KEY, value);
  } catch {
    /* Private windows can refuse storage; the zoom then lasts until the page is left. */
  }
}

// Esc stops drawing a table, then closes a table opened over the page, before it leaves the file; one listener for
// every page view.
let closeOpenTable = null;
let stopOpenDrawing = null;
window.addEventListener(
  "keydown",
  (event) => {
    if (event.key !== "Escape" || isTyping(event.target, { text: true })) return;
    if (stopOpenDrawing && stopOpenDrawing()) {
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }
    if (!closeOpenTable) return;
    if (closeOpenTable()) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  },
  true
);

/** Calls back once the window has stopped scrolling (a box just scrolled to), so its card isn't closed by it. */
function settled(callback) {
  let timer = setTimeout(done, 90);
  function moved() {
    clearTimeout(timer);
    timer = setTimeout(done, 90);
  }
  function done() {
    document.removeEventListener("scroll", moved, true);
    callback();
  }
  document.addEventListener("scroll", moved, true);
}

// The box last flashed, so only one flashes at a time.
let flashed = null;

function flash(el) {
  if (flashed && flashed !== el) flashed.classList.remove("pv-flash");
  flashed = el;
  el.classList.remove("pv-flash");
  void el.offsetWidth; // start the animation again when it is already running
  el.classList.add("pv-flash");
  setTimeout(() => el.classList.remove("pv-flash"), 1800);
}

/** Boxes in reading order: line by line down the page, left to right along a line. */
function readingOrder(regions, indices) {
  const middle = (r) => r.y + r.h / 2;
  const sorted = [...indices].sort((a, b) => middle(regions[a]) - middle(regions[b]));
  const lines = [];
  for (const index of sorted) {
    const line = lines[lines.length - 1];
    const first = line && regions[line[0]];
    if (first && Math.abs(middle(first) - middle(regions[index])) <= 0.6 * Math.max(first.h, regions[index].h)) line.push(index);
    else lines.push([index]);
  }
  return lines.flatMap((line) => line.sort((a, b) => regions[a].x - regions[b].x));
}

/** How tall the file's bar is, which stays at the top of the reading pane. */
function barHeight() {
  const bar = document.querySelector(".file-view .rd-bar");
  return bar ? bar.offsetHeight : 0;
}

function pageView(data, ctx) {
  const { email, file } = data;
  const api = `/api/mail/${encodeURIComponent(email.id)}/files/${file.n}/pages`;
  const sheet = h("div", { class: "pv-sheet loading" });
  const frame = h("div", { class: "pv-frame" }, sheet);
  const where = h("span", { class: "pv-where", "aria-live": "polite" });
  const prev = h("button", { type: "button", class: "icon-btn pv-prev", title: "Previous page", "aria-label": "Previous page", disabled: true }, icon("right", 15));
  const next = h("button", { type: "button", class: "icon-btn", title: "Next page", "aria-label": "Next page", disabled: true }, icon("right", 15));
  const about = h("p", { class: "pv-about" });
  const legend = h("div", { class: "pv-legend" });
  const keys = h("div", { class: "pv-keys", hidden: true });
  const tools = h("div", { class: "pv-tools", hidden: true });
  const panel = h("section", { class: "pv-panel", hidden: true, "aria-live": "polite" });
  // The page it was left on: another tab, the email or a reload in between doesn't lose the place.
  let page = kept(email.id, `page-${file.n}`) || 1;
  let pages = 0;
  let token = 0;
  let zoom = savedZoom();
  let view = null;

  const key = (shade, words) => h("span", { class: "pv-key" }, h("i", { class: `pv-swatch ${shade}` }), words);

  // Fixes: saved, then the page is shown again with them.
  async function send(body) {
    const at = page;
    try {
      const reply = await postJSON(`${api}/${at}/fixes`, body);
      ctx.fileChanged(email.id, file.n, body.kind === "field" || body.kind === "text");
      hideTip(true);
      toast(reply.message, { action: "Undo", onAction: () => undo(reply.id, at, false), ms: 8000 });
      if (at === page) await show(at);
    } catch (error) {
      toast(error.message, { tone: "error" });
    }
  }

  // ``again``: a fix from before is taken away (not the one just made), so this can be undone too.
  async function undo(id, at = page, again = true) {
    try {
      const reply = await postJSON(`${api}/${at}/fixes/${enc(id)}/undo`);
      ctx.fileChanged(email.id, file.n, true);
      hideTip(true);
      toast(reply.message, again && reply.undo ? { action: "Undo", ms: 10000, onAction: () => restore(reply.undo, at) } : {});
      if (at === page) await show(at);
    } catch (error) {
      toast(error.message, { tone: "error" });
    }
  }

  async function restore(token, at) {
    try {
      const reply = await postJSON(`${api}/${at}/fixes/restore`, { undo: token });
      ctx.fileChanged(email.id, file.n, true);
      hideTip(true);
      toast(reply.message, { tone: "ok" });
      if (at === page) await show(at);
    } catch (error) {
      toast(error.message, { tone: "error" });
    }
  }

  // Marking a table CloseDesk missed, or teaching a field: drag a box round it on the page.
  let drawing = false;
  let rubber = null;
  let from = null;
  let teaching = ""; // the field being taught, or "" while marking a table
  const markLabel = h("span", null, "Mark a table");
  const markTable = h(
    "button",
    { type: "button", class: "btn btn-sm pv-mark", "aria-pressed": "false", title: "Drag a box round a table CloseDesk didn't outline" },
    icon("table", 14),
    markLabel
  );
  markTable.addEventListener("click", () => (drawing && !teaching ? stopDrawing() : startDrawing("")));
  const teachPick = h(
    "select",
    { class: "set-select pv-teach-pick", "aria-label": "Teach a field: which field" },
    h("option", { value: "" }, "Teach a field…"),
    TEACHABLE.map(([value, label]) => h("option", { value }, label))
  );
  teachPick.addEventListener("change", () => {
    if (teachPick.value) startDrawing(teachPick.value);
    else stopDrawing();
  });

  function startDrawing(field) {
    stopDrawing();
    drawing = true;
    teaching = field;
    hideTip(true);
    sheet.classList.add("drawing");
    if (field) {
      teachPick.value = field;
      markLabel.textContent = "Mark a table";
      toast(`Drag a box round the ${teachPick.selectedOptions[0].textContent.toLowerCase()} on the page (Esc to stop).`, { ms: 5000 });
    } else {
      markTable.setAttribute("aria-pressed", "true");
      markLabel.textContent = "Drag across the table (Esc to stop)";
    }
    stopOpenDrawing = () => (drawing ? (stopDrawing(), true) : false);
  }

  function stopDrawing() {
    drawing = false;
    teaching = "";
    from = null;
    if (rubber) rubber.remove();
    rubber = null;
    sheet.classList.remove("drawing");
    markTable.setAttribute("aria-pressed", "false");
    markLabel.textContent = "Mark a table";
    teachPick.value = "";
  }

  const spot = (event) => {
    const rect = sheet.getBoundingClientRect();
    const clamp = (value) => Math.min(Math.max(value, 0), 1);
    return { x: clamp((event.clientX - rect.left) / rect.width), y: clamp((event.clientY - rect.top) / rect.height) };
  };
  const boxFrom = (a, b) => ({ x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y) });
  sheet.addEventListener("pointerdown", (event) => {
    if (!drawing || event.button !== 0) return;
    event.preventDefault();
    from = spot(event);
    rubber = h("div", { class: "pv-rubber" });
    sheet.append(rubber);
    sheet.setPointerCapture(event.pointerId);
  });
  sheet.addEventListener("pointermove", (event) => {
    if (!drawing || !from || !rubber) return;
    const box = boxFrom(from, spot(event));
    Object.assign(rubber.style, { left: `${box.x * 100}%`, top: `${box.y * 100}%`, width: `${box.w * 100}%`, height: `${box.h * 100}%` });
  });
  sheet.addEventListener("pointerup", (event) => {
    if (!drawing || !from) return;
    const box = boxFrom(from, spot(event));
    const field = teaching;
    stopDrawing();
    if (field) {
      if (box.w < 0.005 || box.h < 0.004) return toast("Drag a box round the value to teach it.");
      return send({ kind: "field", field, box });
    }
    if (box.w < 0.02 || box.h < 0.01) return toast("Drag across the whole table to mark it.");
    send({ kind: "table", box });
  });

  const zoomButtons = ZOOMS.map(([value, words]) =>
    h("button", { type: "button", class: `seg${value === zoom ? " on" : ""}`, "aria-pressed": String(value === zoom), dataset: { zoom: value }, onclick: () => setZoom(value) }, words)
  );
  const zooms = h("div", { class: "segs small pv-zoom", role: "group", "aria-label": "Page size" }, zoomButtons);

  function sizeSheet() {
    if (!view) return;
    sheet.style.width = zoom === "fit" ? "" : `${Math.round((view.width * 96) / 150 * (Number(zoom) / 100))}px`;
    frame.classList.toggle("zoomed", zoom !== "fit");
  }

  function setZoom(value) {
    zoom = value;
    saveZoom(value);
    hideTip(true);
    for (const button of zoomButtons) {
      const on = button.dataset.zoom === value;
      button.classList.toggle("on", on);
      button.setAttribute("aria-pressed", String(on));
    }
    sizeSheet();
  }

  async function show(number) {
    const mine = ++token;
    hideTip(true);
    closeTable();
    stopDrawing();
    page = number;
    keep(email.id, `page-${file.n}`, page > 1 ? page : null);
    where.textContent = pages ? `Page ${page} of ${pages}` : `Page ${page}`;
    prev.disabled = next.disabled = true;
    sheet.classList.add("loading");
    let picture;
    let got;
    try {
      [got, picture] = await Promise.all([getJSON(`${api}/${page}/regions`), getBlob(`${api}/${page}.png`)]);
    } catch (error) {
      if (mine !== token) return;
      sheet.classList.remove("loading");
      replace(sheet, h("p", { class: "pv-fail muted" }, inSentence(error, (why) => `Couldn't show this page (${why}).`)));
      keys.hidden = tools.hidden = true;
      prev.disabled = page <= 1;
      next.disabled = !pages || page >= pages;
      return;
    }
    if (mine !== token || !sheet.isConnected) return;
    view = got;
    pages = view.pages;
    where.textContent = `Page ${page} of ${pages}`;
    prev.disabled = page <= 1;
    next.disabled = page >= pages;
    if (pageUrl) URL.revokeObjectURL(pageUrl);
    pageUrl = URL.createObjectURL(picture);
    draw(view);
  }

  function draw(view) {
    const reading = Boolean(view.model_name);
    const counts = { ok: 0, check: 0, differs: 0, fixed: 0 };
    const shades = view.regions.map((region) => tone(region, view.source));
    for (const shade of shades) counts[shade] += 1;
    // The cells of the open table that each box was read into, to point at them from the page.
    const cellsOf = new Map();
    const boxes = view.regions.map((region, index) => {
      const box = h("div", {
        class: `pv-box ${shades[index]}`,
        tabindex: "0",
        role: "button",
        "aria-label": region.text,
        "aria-describedby": "pv-tip",
        dataset: { region: String(index) },
        style: { left: `${region.x * 100}%`, top: `${region.y * 100}%`, width: `${region.w * 100}%`, height: `${region.h * 100}%` },
      });
      const open = () => showTip(box, [...tipFor(region, view), h("p", { class: "pv-tip-hint muted" }, "Click to fix it if it's wrong.")]);
      const mark = (on) => (cellsOf.get(index) || []).forEach((cell) => cell.classList.toggle("pv-hl", on));
      box.addEventListener("pointerenter", () => (open(), mark(true)));
      box.addEventListener("focus", open);
      box.addEventListener("click", () => edit(index));
      box.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          edit(index);
        }
      });
      box.addEventListener("pointerleave", () => (hideTip(), mark(false)));
      box.addEventListener("blur", hideTip);
      return box;
    });

    // Fixing a box: what the page says there, typed over what was read.
    function edit(index) {
      const region = view.regions[index];
      const box = boxes[index];
      if (!region || !box) return;
      const input = h("input", { type: "text", class: "pv-fix-input", value: region.text, maxlength: "500", "aria-label": "What the page says here" });
      const save = h("button", { type: "submit", class: "btn btn-sm btn-primary" }, "Save fix");
      const cancel = h("button", { type: "button", class: "btn btn-sm", onclick: () => hideTip(true, { refocus: true }) }, "Cancel");
      let extra = null;
      if (region.fixed && region.fixed.by === "you") {
        extra = h("button", { type: "button", class: "btn btn-sm btn-quiet", onclick: () => undo(region.fixed.id) }, "Undo my fix");
      } else if (region.fixed) {
        // A word learnt from another file that is right as it was read here.
        extra = h("button", { type: "button", class: "btn btn-sm btn-quiet", onclick: () => send({ kind: "text", region: index, now: region.fixed.was }) }, "It was right here");
      }
      const form = h(
        "form",
        { class: "pv-fix" },
        h("label", { class: "pv-fix-h" }, "What does the page say here?", input),
        h("div", { class: "pv-fix-btns" }, save, cancel, extra),
        h("p", { class: "pv-fix-note muted" }, view.source === "ocr" ? "The file's text gets your fix. A word or name fixed here is put right on the Page tab of this sender's later scans too; a figure, or words with another number in them, on this file only." : "The file's text gets your fix. It is for this file only.")
      );
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        if (input.value.trim() === region.text.trim()) return hideTip(true, { refocus: true });
        send({ kind: "text", region: index, now: input.value });
      });
      hideTip(true);
      showTip(box, [...tipFor(region, view), form], { pin: true });
      input.focus();
      input.select();
    }

    function reveal(index, { card = false } = {}) {
      const box = boxes[index];
      if (!box) return;
      hideTip();
      box.scrollIntoView({ block: "center", inline: "center" });
      flash(box);
      if (card) settled(() => box.isConnected && showTip(box, tipFor(view.regions[index], view)));
    }

    // The tables on the page: an outline each, under the boxes so the boxes can still be pointed at.
    const outlines = (view.tables || []).filter((table) => table.box).map((table) => {
      const outline = h(
        "div",
        {
          class: "pv-tbl",
          role: "button",
          tabindex: "0",
          "aria-label": `${table.label}: show this table`,
          title: `${table.label}: click to show it as a table`,
          dataset: { table: table.id },
          style: { left: `${table.box.x * 100}%`, top: `${table.box.y * 100}%`, width: `${table.box.w * 100}%`, height: `${table.box.h * 100}%` },
        },
        h("span", { class: "pv-tbl-tag" }, table.label)
      );
      outline.addEventListener("click", () => toggleTable(table));
      outline.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          toggleTable(table);
        }
      });
      return outline;
    });

    sizeSheet();
    sheet.style.aspectRatio = `${view.width} / ${view.height}`;
    sheet.classList.remove("loading");
    const img = h("img", { alt: `Page ${page} of ${file.name}`, draggable: "false" });
    img.src = pageUrl; // a blob: address made just above, which h() only takes for links to this server
    // Fields taught on this page: a labelled box where each was shown, with a way to take it back.
    const taught = (view.taught || []).map((t) => {
      const mark = h(
        "div",
        {
          class: "pv-taught",
          tabindex: "0",
          role: "button",
          "aria-label": `${t.label}: ${t.value}, taught by you`,
          style: { left: `${t.box.x * 100}%`, top: `${t.box.y * 100}%`, width: `${t.box.w * 100}%`, height: `${t.box.h * 100}%` },
        },
        h("span", { class: "pv-taught-tag" }, icon("check", 11), `${t.label}: ${t.value}`)
      );
      // Pinned, so the pointer can go on to "Take it back" (a tip that only shows on hover lets clicks through).
      const open = () =>
        showTip(
          mark,
          [
            h("p", null, h("b", null, `${t.label}: ${t.value}`)),
            h("p", { class: "muted small" }, t.printed ? `Taught by you. This sender's next files are read after “${t.printed}”.` : "Taught by you, for this file only (no label printed beside it)."),
            h("button", { type: "button", class: "btn btn-sm btn-quiet", onclick: () => undo(t.id) }, "Take it back"),
          ],
          { pin: true }
        );
      mark.addEventListener("click", open);
      mark.addEventListener("focus", open);
      return mark;
    });
    replace(sheet, img, outlines, boxes, taught);

    // A table shown as a grid above the page: pointing at a cell marks its box, and the other way round.
    let openId = "";
    const chips = (view.tables || []).map((table) =>
      h("button", { type: "button", class: "pv-chip", "aria-pressed": "false", dataset: { table: table.id }, onclick: () => toggleTable(table) }, icon("table", 13), table.label)
    );

    function toggleTable(table) {
      if (openId === table.id) closeTable();
      else openTable(table);
    }

    function openTable(table) {
      closeTable();
      openId = table.id;
      for (const chip of chips) chip.setAttribute("aria-pressed", String(chip.dataset.table === table.id));
      for (const outline of outlines) outline.classList.toggle("on", outline.dataset.table === table.id);
      const cell = (tag, text, region, attrs = {}) => {
        const el = h(tag, { ...attrs, class: `${attrs.class || ""}${region === null || region === undefined ? " pv-nobox" : ""}`.trim() || null }, text);
        if (region !== null && region !== undefined) {
          el.dataset.region = String(region);
          if (!cellsOf.has(region)) cellsOf.set(region, []);
          cellsOf.get(region).push(el);
          const box = boxes[region];
          el.addEventListener("pointerenter", () => box && box.classList.add("pv-hl"));
          el.addEventListener("pointerleave", () => box && box.classList.remove("pv-hl"));
          el.addEventListener("click", () => reveal(region));
          el.title = "Click to find it on the page";
        }
        return el;
      };
      const numeric = table.columns.map((_c, i) => {
        const filled = table.rows.map((row) => (row[i] ? row[i].text : "")).filter(Boolean);
        return filled.length > 0 && filled.every((text) => /^[-(]?\s*[$€£]?\s*[\d.,]+\)?%?$/.test(text.trim()));
      });
      const headed = table.columns.some(Boolean);
      const grid = h(
        "table",
        { class: "grid pv-grid" },
        headed
          ? h("thead", null, h("tr", null, table.columns.map((label, i) => cell("th", label, (table.column_regions || [])[i], { scope: "col", class: numeric[i] ? "num" : "" }))))
          : null,
        h(
          "tbody",
          null,
          table.rows.map((row) => h("tr", null, row.map((item, i) => cell("td", item.text, item.region, { class: numeric[i] ? "num" : "" }))))
        )
      );
      const found = table.rows.flat().filter((item) => item.text && item.region !== null).length;
      const filled = table.rows.flat().filter((item) => item.text).length;
      replace(
        panel,
        h(
          "div",
          { class: "pv-panel-head" },
          h("div", null, h("b", null, table.label), h("small", null, `${plural(table.rows.length, "row")} · ${found} of ${plural(filled, "cell")} found on the page · point at a cell to see where it was read`)),
          h(
            "div",
            { class: "pv-panel-acts" },
            table.fixed && table.fixed.by === "you"
              ? h("button", { type: "button", class: "btn btn-sm btn-quiet", onclick: () => undo(table.fixed.id) }, "Remove my table")
              : table.box
                ? h("button", { type: "button", class: "btn btn-sm btn-quiet", title: "Stop outlining this here and on this sender's later pages", onclick: () => send({ kind: "not_table", box: table.box }) }, "Not a table")
                : null,
            h("button", { type: "button", class: "icon-btn", title: "Close (Esc)", "aria-label": "Close the table", onclick: closeTable }, icon("x", 15))
          )
        ),
        h("div", { class: "grid-wrap" }, grid)
      );
      panel.hidden = false;
      const stuck = barHeight() + (tools.hidden ? 0 : tools.offsetHeight);
      panel.style.top = `${stuck}px`;
      closeOpenTable = () => (sheet.isConnected && openId ? (closeTable(), true) : false);
      // Bring the table on the page into view below the grid.
      const outline = outlines.find((o) => o.dataset.table === table.id);
      const scroller = sheet.closest(".reader-pane");
      if (outline && scroller) {
        // Where the page shows from once the grid is kept at the top of the pane.
        const cover = scroller.getBoundingClientRect().top + stuck + panel.offsetHeight + 32; // room for its label
        const at = outline.getBoundingClientRect();
        if (at.top < cover || at.top > window.innerHeight - 80) scroller.scrollBy({ top: at.top - cover });
      }
    }

    closeTable = () => {
      if (!openId) return;
      openId = "";
      cellsOf.clear();
      for (const chip of chips) chip.setAttribute("aria-pressed", "false");
      for (const outline of outlines) outline.classList.remove("on");
      for (const box of boxes) box.classList.remove("pv-hl");
      panel.hidden = true;
      replace(panel);
    };

    // What to check: the amber and red boxes, in reading order.
    const toCheck = readingOrder(
      view.regions,
      shades.flatMap((shade, index) => (shade === "check" || shade === "differs" ? [index] : []))
    );
    let at = -1;
    const count = h("span", { class: "pv-count-check", "aria-live": "polite" }, toCheck.length ? `${plural(toCheck.length, "box", "boxes")} to check` : "");
    const step = h(
      "button",
      { type: "button", class: "btn btn-sm pv-next", disabled: !toCheck.length, title: toCheck.length ? "Go to the next amber or red box" : null },
      icon(toCheck.length ? "down" : "check", 14),
      h("span", null, toCheck.length ? "Next to check" : "Nothing to check")
    );
    step.addEventListener("click", () => {
      if (!toCheck.length) return;
      at = (at + 1) % toCheck.length;
      count.textContent = `${at + 1} of ${toCheck.length} to check`;
      reveal(toCheck[at], { card: true });
    });
    const only = h("input", { type: "checkbox", class: "pv-only-input" });
    only.addEventListener("change", () => {
      hideTip();
      sheet.classList.toggle("only-check", only.checked);
    });
    sheet.classList.remove("only-check");
    replace(
      tools,
      h("div", { class: "pv-check" }, step, count, view.regions.length ? h("label", { class: "pv-only" }, only, "Only show what needs checking") : null, teachPick, markTable),
      chips.length ? h("div", { class: "pv-chips" }, h("span", { class: "pv-chips-h" }, `${chips.length === 1 ? "Table" : "Tables"} on this page`), chips) : null,
      ...(view.hidden_tables || []).map((table) =>
        h("div", { class: "pv-chips pv-left-out" }, h("span", { class: "pv-chips-h" }, "A table is hidden here: you said one like it isn't a table on another file."), btn("Show it", { class: "btn-sm btn-quiet", onclick: () => send({ kind: "table", box: table.box }) }))
      )
    );
    tools.hidden = !view.regions.length && !(view.hidden_tables || []).length;
    // Kept in view under the file's own bar, so "Next to check" stays at hand while the page scrolls.
    tools.style.top = `${barHeight()}px`;

    // Key details, each pointing at the box it was read from.
    const fields = view.fields || [];
    replace(
      keys,
      h("h2", { class: "pv-keys-h" }, "Key details"),
      h(
        "div",
        { class: "pv-keys-list" },
        fields.map((field) => {
          const shade = field.region === null ? "" : shades[field.region];
          const said = { ok: view.source === "text" ? "exact" : "readings agree", check: "check it", differs: "read differently" }[shade] || "";
          return h(
            "button",
            {
              type: "button",
              class: "pv-field",
              dataset: { label: field.label },
              title: `Show where it is on the page${said ? ` (${said})` : ""}`,
              onclick: () => reveal(field.region),
            },
            h("span", { class: "pv-field-label" }, field.label),
            h("span", { class: "pv-field-value" }, h("i", { class: `pv-dot ${shade}`, "aria-label": said || null, role: said ? "img" : null }), h("span", { class: "pv-field-text", title: field.value }, field.value), field.taught ? h("span", { class: "chip chip-ok taught-chip", title: "You showed this on the page." }, "taught") : null)
          );
        })
      )
    );
    keys.hidden = !fields.length;
    // Opened from a figure of the email's pay app card: its box, once.
    const wanted = kept(email.id, `box-${file.n}`);
    if (wanted) {
      keep(email.id, `box-${file.n}`, null);
      const line = fields.find((field) => field.key === wanted);
      if (line && line.region !== null) reveal(line.region);
    }

    const told = [];
    if (view.source === "text") told.push("Read from the file's own text (exact): each box is exactly what the file says.");
    else if (view.regions.length) told.push("This page is a scan. OCR read it on this computer, and each box says how sure it was.");
    if (view.reason) told.push(view.reason);
    if (reading) told.push(`${view.model_name} read this page too, and each box shows what it read there.`);
    else if (view.source === "ocr") told.push("The vision model hasn't read this page.");
    if (view.regions.length) told.push("Point at a box, or tab to it, to see what was read.");
    if (outlines.length) told.push(`Dashed outlines are tables: click one to see it as a table.`);
    if (view.regions.length) told.push("Click a box to fix what was read, or mark a table CloseDesk missed.");
    replace(about, told.join(" "));
    replace(
      legend,
      view.regions.length
        ? [
            key("ok", view.source === "text" ? (reading ? "Exact, and the vision model agrees" : "Exact") : reading ? "Both readings agree" : "Read clearly (80% sure or more)"),
            view.source === "ocr" || counts.check
              ? key(
                  "check",
                  reading
                    ? `Check it: OCR less sure, ${view.regions.some((r) => r.model && r.model.sure != null) ? "the vision model under 90% sure, " : ""}or not clearly in the vision model's reading`
                    : "Check it: OCR under 80% sure"
                )
              : null,
            reading ? key("differs", "The vision model read a different figure") : null,
            counts.fixed ? key("fixed", "Fixed by you, or from what you fixed before") : null,
            h("span", { class: "pv-count muted" }, `${plural(view.regions.length, "box", "boxes")}${counts.differs ? ` · ${counts.differs} differ` : ""}${counts.check ? ` · ${counts.check} to check` : ""}`),
          ]
        : null
    );
  }

  let closeTable = () => {};

  prev.addEventListener("click", () => page > 1 && show(page - 1));
  next.addEventListener("click", () => page < pages && show(page + 1));
  show(page);
  return h(
    "div",
    { class: "pv" },
    h("div", { class: "pv-bar" }, h("div", { class: "pv-nav" }, prev, where, next), zooms, legend),
    about,
    keys,
    tools,
    panel,
    frame
  );
}

// What can be taught on a page (teach.py FIELDS), in the order the picker lists them.
const TEACHABLE = [
  ["invoice_number", "Invoice number"],
  ["total", "Total"],
  ["due_date", "Due date"],
  ["invoice_date", "Invoice date"],
  ["po_number", "PO number"],
  ["vendor", "Vendor"],
];

export function fileView(data, tab, ctx) {
  const { email, file } = data;
  const base = filePath(email.id, file.n);
  hideTip();
  // A file opens on its preview, as it came; without one, on its page, its tables, or its text.
  if (tab === "preview" && !file.show) tab = "";
  if (!tab || (tab === "page" && !file.preview)) tab = file.show ? "preview" : file.preview ? "page" : "tables";
  if (tab !== "page" && tab !== "preview") tab = tab === "text" || !data.tables.length ? "text" : "tables";
  const tabs = h(
    "div",
    { class: "tabs", role: "tablist" },
    file.show ? h("a", { class: `tab${tab === "preview" ? " on" : ""}`, role: "tab", "aria-selected": String(tab === "preview"), href: ctx.fileUrl(file.n, "preview"), dataset: { nav: "", replace: "" } }, icon("file", 14), "Preview") : null,
    file.preview ? h("a", { class: `tab${tab === "page" ? " on" : ""}`, role: "tab", "aria-selected": String(tab === "page"), href: ctx.fileUrl(file.n, "page"), dataset: { nav: "", replace: "" } }, icon("eye", 14), "Page") : null,
    data.tables.length ? h("a", { class: `tab${tab === "tables" ? " on" : ""}`, role: "tab", "aria-selected": String(tab === "tables"), href: ctx.fileUrl(file.n, "tables"), dataset: { nav: "", replace: "" } }, icon("table", 14), `Tables (${data.tables.length})`) : null,
    h("a", { class: `tab${tab === "text" ? " on" : ""}`, role: "tab", "aria-selected": String(tab === "text"), href: ctx.fileUrl(file.n, "text"), dataset: { nav: "", replace: "" } }, icon("text", 14), `Text (${data.parts.length})`)
  );
  let content;
  if (tab === "preview") {
    content = previewPane(data, ctx);
  } else if (tab === "page") {
    content = pageView(data, ctx);
  } else if (tab === "tables") {
    const off = data.tables.filter((t) => t.check.mismatched.length).length;
    const ok = data.tables.reduce((n, t) => n + t.check.matched, 0);
    const cut = data.tables.filter((t) => t.partial).length;
    content = h(
      "div",
      { class: "tbls" },
      h(
        "p",
        { class: "tbls-sum" },
        `CloseDesk found ${plural(data.tables.length, "table")} in this file. `,
        off
          ? h("b", { class: "warn-text" }, `${plural(off, "table")} ha${off === 1 ? "s" : "ve"} totals that don't add up as read.`)
          : ok
            ? h("span", { class: "ok-text" }, "Every printed total it could check adds up.")
            : cut
              ? null
              : "None has printed totals to check against.",
        cut ? h("b", { class: "warn-text" }, ` Only part of ${cut === 1 ? "1 table" : `${cut} tables`} was read, so check the totals in the original.`) : " Figures are shown exactly as read."
      ),
      data.tables.map(tableCard),
      data.more_tables ? h("p", { class: "muted small" }, `${plural(data.more_tables, "more table")} not shown.`) : null
    );
  } else {
    const find = h("input", { type: "search", placeholder: "Find in this file", "aria-label": "Find in this file" });
    const parts = h("div", { class: "parts" });
    const count = h("span", { class: "muted small", role: "status" });
    const note = h("p", { class: "muted small find-note", hidden: true });
    const draw = () => {
      const typed = find.value.trim();
      const found = typed.length > 1 ? findInParts(data.parts, typed) : null;
      const shown = found ? found.hits.map((i) => data.parts[i]) : data.parts;
      count.textContent = found ? `${plural(shown.length, "section")} of ${data.parts.length}` : "";
      note.textContent = !found
        ? ""
        : [
            found.whole || !shown.length ? "" : "None has it as you typed it; these have all its words.",
            data.in_part ? "This file wasn't read to its end, so look in the original too." : "",
          ].join(" ").trim();
      note.hidden = !note.textContent;
      replace(
        parts,
        shown.length
          ? shown.map((part) => h("section", { class: "part" }, part.label ? h("h3", null, part.label) : null, h("pre", null, found ? highlight(part.text, found.pattern) : part.text)))
          : h("p", { class: "muted" }, data.parts.length ? "No section has that." : file.unreadable || (PICTURED.test(file.kind) ? "No readable text in this file. It is probably a scan or a picture." : "No readable text in this file."))
      );
    };
    let timer = 0;
    find.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(draw, 120);
    });
    draw();
    content = h("div", { class: "text-view" }, h("div", { class: "find" }, icon("search", 14), find, count), note, parts);
  }
  // As Esc and the arrow at the top do: to the email where it was being read. With Ctrl or Shift, the browser's own.
  const back = (event) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    ctx.closeEmail();
  };
  return h(
    "article",
    { class: "rd file-view" },
    h(
      "div",
      { class: "rd-bar" },
      h("a", { class: "btn btn-quiet", href: ctx.emailUrl(), dataset: { nav: "" }, title: "Back to the email (Esc)", onclick: back }, icon("back", 15), h("span", { class: "trunc" }, email.subject)),
      h("span", { class: "rd-bar-gap" }),
      file.view ? h("a", { class: "btn btn-quiet", href: `${base}/view`, target: "_blank", rel: "noopener" }, icon("external", 15), "Original") : null,
      file.download ? h("a", { class: "btn btn-quiet", href: `${base}/download`, download: true }, icon("download", 15), "Download") : null,
      btn("Ask about this file", { class: "btn-quiet", onclick: () => ctx.prefill(`About "${file.name}": `, email.id) }, "chat")
    ),
    h(
      "div",
      { class: "rd-scroll" },
      h(
        "div",
        { class: "rd-inner wide" },
        h("header", { class: "rd-head" }, h("div", { class: "rd-tags" }, h("span", { class: "rd-tag" }, file.kind), h("span", { class: "rd-tag" }, file.size), h("span", { class: "rd-tag" }, file.type_label)), h("h1", { class: "rd-subject" }, file.name), h("p", { class: "rd-from muted" }, `From ${email.sender} · `, h("a", { href: ctx.emailUrl(), dataset: { nav: "" }, onclick: back }, email.subject))),
        visionBox(data, ctx, { brief: tab === "page" }),
        tabs,
        content
      )
    )
  );
}

/** A message in place of what couldn't be shown, with Try again when trying again can help, or another way on. */
export function errorView(message, retry, onward = null) {
  return h("div", { class: "rd-empty" }, icon("alert", 28), stateSaid(message), retry ? btn("Try again", { class: "btn-sm", onclick: retry }, "refresh") : onward);
}


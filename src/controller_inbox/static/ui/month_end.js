/* The Month-end page (/app/month-end?month=2026-11): which monthly bills aren't here yet, what came later for the month,
   and what is still open, each with a tick and a note of your own. The classic page is templates/month_end.html. */

import { h, icon, plural, replace, claim, release, toast } from "./dom.js";

const enc = encodeURIComponent;
const mail = (id, text, title) => h("a", { href: `/app/mail/${enc(id)}`, dataset: { nav: "" }, title: title || null }, text);

/** Links in a sentence, with ", " between them. */
const inLine = (links) => links.flatMap((link, n) => (n ? [", ", ...link] : link));

/** Whether a note being written has words of its own that aren't saved. */
export const unsaved = ({ words, was }) => words.trim() !== "" && words !== was;

/** ``save(change)`` keeps a tick or a note on the server and gives back what the row has now; ``say`` tells what went wrong. */
export function monthEndView(data, { save, say, notes, open }) {
  const month = (to, words) => h("a", { class: "btn btn-sm", href: `/app/month-end?month=${enc(to)}`, dataset: { nav: "" } }, words);
  const said = h("p", { class: "sr-only", role: "status" });
  const done = h("span", { class: "month-done" });
  const count = (ticked, all) => replace(done, h("b", null, `${ticked} of ${all}`), " ticked");
  count(data.ticked, data.count);

  function row(d) {
    const box = h("input", { type: "checkbox", checked: d.ticked, "aria-label": `Tick: ${d.said}` });
    const changed = h("small", { class: "month-changed" }, d.changed);
    changed.hidden = !d.changed;
    const note = h("p", { class: "month-note" }, d.note);
    const noteButton = h("button", { type: "button", class: "btn btn-sm btn-quiet", "aria-label": "" });
    const written = notes.get(d.item);
    const el = h(
      "li",
      { class: "month-row", dataset: { item: d.item } },
      h("span", { class: "month-tick" }, box),
      h(
        "div",
        { class: "month-words" },
        h("b", null, d.email_id ? mail(d.email_id, d.vendor) : d.vendor),
        d.facts ? h("small", { class: "month-facts" }, d.facts) : null,
        d.why ? h("small", { class: "month-why" }, d.why) : null,
        d.stands ? h("small", { class: "month-why" }, d.stands) : null,
        d.earlier.length ? h("small", null, `${d.earlier_said}: `, inLine(d.earlier.map((one) => [mail(one.email_id, one.label, `Came ${one.day}`), one.label === one.day ? "" : ` (${one.day})`]))) : null,
        d.held_names ? h("small", { class: "month-why" }, `${d.held_names}. `, h("a", { href: "/app/fraud", dataset: { nav: "" } }, "Open Fraud check")) : null,
        changed,
        note
      ),
      d.amount ? h("span", { class: "month-amount" }, d.amount) : null,
      noteButton
    );
    const show = () => {
      el.classList.toggle("ticked", d.ticked);
      changed.textContent = d.changed;
      changed.hidden = !d.changed;
      note.textContent = d.note;
      note.hidden = !d.note;
      noteButton.textContent = d.note ? "Change note" : "Add note";
      noteButton.setAttribute("aria-label", `${noteButton.textContent}: ${d.said}`);
    };
    const keep = async (change, words) => {
      const now = await save({ month: data.month, item: d.item, ...change });
      Object.assign(d, { ticked: now.ticked, note: now.note, changed: now.changed });
      box.checked = d.ticked;
      count(now.done, now.count);
      show();
      said.textContent = "";
      said.textContent = words;
    };
    // Ticks of one row go one after the other, so the last is the one that stays.
    let before = Promise.resolve();
    box.addEventListener("change", () => {
      const ticked = box.checked;
      el.classList.toggle("ticked", ticked);
      before = before
        .then(() => keep({ ticked, amount: d.amount }, ticked ? "Ticked." : "The tick is off."))
        .catch((error) => {
          box.checked = d.ticked;
          show();
          say(error);
        });
    });
    // ``was`` is the note the writing started from: the server refuses to write over one changed since, unseen.
    const write = ({ words, was }, focus = true) => {
      // Told that it was changed, or nothing typed yet: it goes on from the note there is now.
      if (was === null) was = d.note;
      else if (words === was) words = was = d.note;
      const area = h("textarea", { rows: 2, maxlength: 1000, "aria-label": `Note: ${d.said}` });
      area.value = words;
      const saveButton = h("button", { type: "submit", class: "btn btn-sm btn-primary" }, "Save note");
      const close = () => {
        notes.delete(d.item);
        form.remove();
        noteButton.hidden = false;
        noteButton.focus({ preventScroll: true });
      };
      const form = h("form", { class: "month-noting" }, area, h("div", { class: "row-actions" }, saveButton, h("button", { type: "button", class: "btn btn-sm", onclick: close }, "Cancel")));
      area.addEventListener("input", () => notes.set(d.item, { words: area.value, was }));
      form.addEventListener("keydown", (event) => {
        // Esc with words of your own only leaves the field (main.js, as in a reply draft): Cancel throws them away.
        if (event.key === "Escape" && area.value === d.note) {
          event.preventDefault();
          event.stopPropagation();
          close();
        } else if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
          event.preventDefault();
          form.requestSubmit();
        }
      });
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (!claim(saveButton)) return;
        try {
          await keep({ note: area.value, was }, "Note saved.");
          close();
        } catch (error) {
          release(saveButton);
          // Refused: the page is drawn again with what is there now, and saving once more puts this in its place.
          if (error.status === 400) notes.set(d.item, { words: area.value, was: null });
          say(error);
        }
      });
      noteButton.hidden = true;
      el.append(form);
      if (focus) area.focus();
    };
    noteButton.addEventListener("click", () => write({ words: d.note, was: d.note }));
    show();
    if (written !== undefined) write(written, false);
    return el;
  }

  const rows = (list) => h("ul", { class: "month-rows" }, list.map(row));
  const fold = (section, one) => {
    const key = `${section.key}:${one.key}`;
    const written = one.rows.some((d) => notes.has(d.item));
    return h(
      "details",
      { open: written || (open.has(key) ? open.get(key) : one.open), ontoggle: (event) => open.set(key, event.currentTarget.open) },
      h("summary", null, `${one.title} (${one.rows.length})`),
      one.about ? h("p", { class: "muted small" }, one.about) : null,
      rows(one.rows)
    );
  };
  // One with nothing in it is a line on the page, not a box: what there is to work through stands out.
  const nothing = (one) => !one.count && !one.rows.length && !one.folds.length && !one.unread.length && !one.to_pay;
  const section = (one) =>
    nothing(one) ? h("section", { class: "month-section month-nothing", id: `month-${one.key}` }, h("h2", { class: "rd-h" }, `${one.title} (0)`), h("p", null, [one.empty, one.about].filter(Boolean).join(" "))) :
    h(
      "section",
      { class: "card month-section", id: `month-${one.key}` },
      h("h2", { class: "rd-h" }, `${one.title} (${one.count})`),
      one.about ? h("p", { class: "muted small" }, one.about) : null,
      one.to_pay ? h("p", { class: "muted small" }, `${one.to_pay} `, h("a", { href: "/app/bills", dataset: { nav: "" } }, "Bills to pay")) : null,
      one.rows.length ? rows(one.rows) : one.empty && !one.count ? h("p", null, one.empty) : null,
      one.unread.length ? h("p", { class: "muted small" }, "One of these bills may be in a file CloseDesk couldn't read: ", inLine(one.unread.map((file) => [mail(file.email_id, file.label), ` (${file.day})`])), ".") : null,
      one.folds.map((each) => fold(one, each))
    );

  // A note that wasn't saved, of a row that has since gone from the page: its words stay here to copy.
  const there = new Set(data.sections.flatMap((one) => [one, ...one.folds]).flatMap((one) => one.rows.map((d) => d.item)));
  const lost = [...notes].filter(([item, note]) => !there.has(item) && unsaved(note)).map(([item, note]) => {
    const away = () => {
      // Where it stood, for Undo: the page may have been drawn again by then, and draws it from ``notes``.
      const after = el.nextSibling;
      const in_ = el.parentNode;
      notes.delete(item);
      el.remove();
      toast("Note thrown away.", { action: "Undo", ms: 10000, onAction: () => {
        if (!notes.has(item)) notes.set(item, note);
        if (in_?.isConnected) {
          in_.insertBefore(el, after?.parentNode === in_ ? after : null);
          button.focus({ preventScroll: true });
        }
      } });
    };
    const button = h("button", { type: "button", class: "btn btn-sm", onclick: away }, "Throw it away");
    const el = h(
      "div",
      { class: "month-held month-lost" },
      h("p", null, icon("info", 14), " This note wasn't saved: its row isn't on the page any more."),
      h("p", { class: "month-note" }, note.words),
      button
    );
    return el;
  });

  return h(
    "div",
    { class: "page month-end" },
    h(
      "div",
      { class: "page-inner" },
      h("nav", { class: "doc-nav", "aria-label": "Another month" }, month(data.before, `← ${data.before_label}`), data.after ? month(data.after, `${data.after_label} →`) : null),
      h("h1", { class: "page-title", tabindex: "-1" }, `Month-end: ${data.label}`),
      h(
        "p",
        { class: "lede" },
        `From mail up to ${data.read_to}. CloseDesk sees your mail, not your books. A tick is your own note: it changes nothing in Bills to pay or Outlook.`
      ),
      data.count ? h("div", { class: "month-top" }, done, h("a", { class: "btn btn-sm", href: `/month-end.csv?month=${enc(data.month)}`, download: true }, icon("download", 14), "Download as a spreadsheet (CSV)")) : null,
      data.finance === false ? h("p", { class: "muted small" }, "To see the days left to month-end on every page, choose Finance & accounting in ", h("a", { href: "/app/settings#set-profile", dataset: { nav: "" } }, "Settings → Kind of inbox"), ".") : null,
      data.held ? h("p", { class: "month-held" }, icon("fraud", 14), ` ${plural(data.held, "email")} ${data.held === 1 ? "is" : "are"} held as possible payment fraud and left out. `, h("a", { href: "/app/fraud", dataset: { nav: "" } }, "Open Fraud check")) : null,
      data.notes.map((words) => h("p", { class: "month-held" }, icon("info", 14), ` ${words}`)),
      said,
      lost,
      data.sections.map(section)
    )
  );
}

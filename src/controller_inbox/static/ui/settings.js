/* The Settings page: how the workspace looks, and everything the classic Setup page sets (the profile, the time
   zone, the local model and its context, reading scans, search by meaning, the drop folder, the sample mailbox).
   Each change goes to the same server code as the classic form; the page is then drawn again from what the
   server says now, with a line under the change saying what happened. */

import { $, $$, h, icon, keysAfterReload, plural, replace, saveFrom, skeletonReader, taken, toast, confirmAfterKeys, askFirst } from "./dom.js";
import { clockTime } from "./format.js";
import { getJSON, inSentence, postJSON, unanswered } from "./api.js";
import { modelLine } from "./model_line.js";

const SHORTCUTS = [
  ["j / k", "Next / previous in the list"],
  ["Enter or o", "Open the selected email"],
  ["e", "Mark done (Undo in the message that appears) or review a payment warning"],
  ["l", "Put an email away until a day you pick; it comes back to Today by itself"],
  ["/", "Search"],
  ["Ctrl K or ⌘ K", "Jump to a folder or email, or ask a question"],
  ["c", "Show or hide Ask CloseDesk"],
  ["u or Esc", "Back to the list"],
  ["[", "Collapse the side bar"],
  ["g then t, i, n, r, a, k, l, m, f, c, b, e, d, s", "Go to Today, Important, Informational, Reference, All mail, Tasks, Later, Calendar, Fraud, AP coding, Bills, Month-end, Digest, Settings"],
  ["?", "All shortcuts"],
];

// The page's groups, each with its sections in the order they are shown and named in the side list. The last group is
// folded away: what most people never need. A link to a section in it opens it.
const GROUPS = [
  ["mail", "Your mail", [["outlook", "Sync inbox"], ["mail-in", "Getting mail in"], ["teaching", "Teaching it"], ["cost-codes", "AP cost codes"], ["profile", "Kind of inbox"]]],
  ["calendar", "Your calendar", [["calendar", "Calendar"]]],
  ["model", "The local AI model", [["model", "Model and status"]]],
  ["look", "How it looks", [["appearance", "Appearance"], ["timezone", "Time zone"]]],
  ["safety", "Safety", [["backups", "Backups"], ["about", "Version and check"]]],
  ["more", "More settings", [["schedule", "Every morning"], ["search", "Search by meaning"], ["vision", "Reading scans"], ["context", "Context length"], ["sample", "Sample mailbox"], ["keys", "Keyboard"], ["classic", "Classic view"]]],
];
const FOLDED = "more";

const STATE_LABELS = { on: "Ready", fallback: "Older method", off: "Off" };
// The section a change's message shows in, when it isn't the change's own name.
const SECTION_OF = { graph: "outlook", "step-back": "context", "outlook-more": "outlook", "sort-again": "outlook", colors: "appearance", "text-size": "appearance", "table-finder": "vision" };
// Sections whose changes are never held back by a redraw: a box there saves as it is ticked, and Advanced under Sync
// inbox keeps what was chosen in ``draft``.
const ALWAYS_DRAWN = new Set(["appearance", "outlook"]);
// The model section's two forms, each kept as it is while something in it isn't saved; the rest is drawn again.
const MODEL_FORMS = { chat: "#set-chat-model", wait: "#set-model-wait" };
const b = (text) => h("b", null, text);
const code = (text) => h("code", null, text);

/** The date and time now in ``zone``, as the time zone preview shows it. */
function zoneNow(zone) {
  const parts = {};
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: zone, weekday: "short", month: "short", day: "numeric", year: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })
      .formatToParts(new Date())
      .forEach((part) => (parts[part.type] = part.value));
  } catch (error) {
    return "";
  }
  return `${parts.weekday} ${parts.month} ${parts.day}, ${parts.year}, ${clockTime(`2000-01-01T${parts.hour}:${parts.minute}`)}`;
}

/**
 * ctx: appearance() → { theme, railCollapsed, colors, importanceWords, textSize } as the page shows them now, setTheme(value),
 * toggleRail(), processMail(), job() → the job now, show(node, { keepScroll }) puts the page in the reading pane,
 * isShown() says it is still there, and changed(reply) is told about a change the rest of the workspace should pick up
 * (a new time zone, profile or colors).
 */
export function createSettings(ctx) {
  let data = null;
  let flash = null; // { id, tone, text }: the line under the last change
  let token = 0;
  let wasRunning = false;
  let askingOutlook = false; // how far the reading of Outlook is, asked now
  let lastFinished = ""; // when the last run ended, as the page last saw it
  let observer = null;
  let root = null; // the page drawn now
  let chosen = ""; // the section ("set-about") last gone to: in the side list, by a link, or the address's
  const dirty = new Set(); // sections (or MODEL_FORMS) changed here and not saved yet: drawing again leaves them as they are
  let draft = null; // what is chosen under Sync inbox → Advanced and not saved yet, as it is sent when it is
  let checks = null; // what "Check the set-up" found last
  let refocus = ""; // the button whose change is being saved, when the keyboard was on it (it is off while it saves)
  // What a button that takes a while is doing (a model loading), by its line's id, wherever the user has gone since:
  // { text, body }. The page drawn again, or opened again, still shows it under way.
  const underWay = new Map();
  // A box that saves as it is ticked, by its id, while its save is on its way: drawn as it was ticked. The answer to
  // the other Colors box's save draws the page again from the colors in use, which this one hasn't changed yet.
  const asked = new Map();
  let live = null; // how the model stands (model_line.js): one line for as long as CloseDesk is open, put into each drawing
  let modelTries = 0; // how often the settings were read again because they and that line disagreed

  /** Ask the server for the settings and draw the page from them. ``after``: the change just saved (its id), whose
      line says so if they can't be read. */
  async function load({ recheck = false, keepScroll = false, after = "" } = {}) {
    const mine = ++token;
    try {
      const fresh = await getJSON(`/api/settings${recheck ? "?recheck=1" : ""}`);
      if (mine !== token || !ctx.isShown()) return;
      // "Type the code ...": typed, or run out, whoever asked first (the page itself, or what is connected changing).
      const codeOver = data && data.graph_sign_in.state === "waiting" && fresh.graph_sign_in.state !== "waiting";
      if (codeOver && after !== "graph" && flash && flash.id === "graph") flash = null;
      data = fresh;
      ctx.stood(fresh.standing); // the side bar and the lines on top say what this page says, now
      draw({ keepScroll });
    } catch (error) {
      if (mine !== token || !ctx.isShown()) return;
      if (data) {
        const again = inSentence(error, (why) => `Couldn't read the settings again (${why}).`);
        // After a change, said under it: after what saving it said, or instead of nothing when it couldn't be saved
        // (that is what matters, and it says why).
        if (!after || !flash || flash.id !== after) flash = { id: "model", tone: "error", text: again };
        else if (flash.tone === "ok") flash = { id: after, tone: "error", text: `${flash.text} ${again}` };
        draw({ keepScroll: true });
      } else {
        ctx.show(errorPage(error.message), {});
      }
    }
  }

  function open() {
    flash = null;
    dirty.clear();
    draft = null;
    checks = null;
    refocus = "";
    root = null;
    askingOutlook = false;
    wasRunning = ctx.job().state === "running";
    lastFinished = ctx.job().finished_at || "";
    if (data) {
      draw({ keepScroll: false });
      if (data.model.mode !== "off") live.line.start();
    } else ctx.show(skeletonReader(), {});
    load({ keepScroll: Boolean(data) });
  }

  function errorPage(message) {
    return h(
      "div",
      { class: "page" },
      h("div", { class: "page-inner narrow" }, h("h1", { class: "page-title" }, "The settings didn't load."), h("p", { class: "lede" }, message), h("p", null, h("button", { type: "button", class: "btn", onclick: () => open() }, icon("refresh", 14), "Try again")))
    );
  }

  /** Draw the page; when it is already showing, only its sections nobody is in the middle of changing. */
  function draw({ keepScroll = true } = {}) {
    if (!data) return;
    const active = document.activeElement;
    const focused = active && active.id && root && root.contains(active) ? active.id : unplaced() ? refocus : "";
    if (!root || !root.isConnected) {
      root = page();
      ctx.show(root, { keepScroll });
      // Opened at a section (/app/settings#set-outlook, from a link elsewhere): shown there. The page is drawn after
      // it loads, too late for the browser to go there by itself.
      const target = !keepScroll && location.hash.startsWith("#set-") ? root.querySelector(location.hash) : null;
      if (target) {
        unfold(target);
        requestAnimationFrame(() => target.scrollIntoView({ block: "start" }));
      }
    } else {
      stand();
      for (const [id, build] of Object.entries(BUILDERS)) {
        const old = $(`#set-${id}`, root);
        if (!old) continue;
        if (dirty.has(id)) continue;
        const fresh = build();
        // A part opened here (Advanced) stays open when the section is drawn again after a change.
        for (const part of $$("details[id]", old)) {
          const again = part.open ? $(`#${CSS.escape(part.id)}`, fresh) : null;
          if (again) again.open = true;
        }
        const lists = [old, fresh].map((sec) => $(".set-folders", sec));
        const scrolled = lists[0] && lists[1] ? lists[0].scrollTop : 0;
        for (const [name, form] of Object.entries(id === "model" ? MODEL_FORMS : {})) {
          if (!dirty.has(name)) continue;
          const kept = $(form, old);
          const slot = $(form, fresh);
          // A wait typed for a model that no longer answers isn't the next one's.
          if (kept && slot && kept.dataset.model === slot.dataset.model) slot.replaceWith(kept);
          else dirty.delete(name);
        }
        // The lines saying what happened stay the same elements, with new words: a screen reader reads out a change
        // to one it knows, and often not a new one.
        for (const line of $$("[data-status]", fresh)) {
          const was = $(`[data-status="${CSS.escape(line.dataset.status)}"]`, old);
          if (was) line.replaceWith(sayIn(was, line));
        }
        old.replaceWith(fresh);
        if (scrolled) lists[1].scrollTop = scrolled;
        if (observer) {
          observer.unobserve(old);
          observer.observe(fresh);
        }
      }
    }
    // A section left as it was still says what happened to its own change (an error keeps it unsaved).
    const line = flash && root ? $(`[data-status="${flash.id}"]`, root) : null;
    if (line && dirty.has(SECTION_OF[flash.id] || flash.id)) sayIn(line, status(flash.id));
    if (data.model.mode !== "off" && !live.line.running()) live.line.start(); // asked once the page is drawn, never waited for
    if (focused && unplaced()) focusOn(focused);
  }

  /** Whether the keyboard is nowhere on the page: what it was on was drawn again, or switched off while it saved. */
  function unplaced() {
    const active = document.activeElement;
    return !active || active === document.body;
  }

  /** The keyboard back on the control ``id``; one that is gone (Automatic, once the wait is) leaves it on its
      section's title. */
  function focusOn(id) {
    const found = document.getElementById(id);
    const control = found && !found.closest("[hidden]") ? found : null;
    const sec = Object.keys(BUILDERS).find((name) => id === `set-${name}` || id.startsWith(`set-${name}-`));
    const to = control || (sec && document.getElementById(`set-${sec}-title`));
    if (to) to.focus({ preventScroll: true });
  }

  /** Show the section ``id`` ("set-about") of the page as it is. False when the page isn't drawn. */
  function goTo(id) {
    const sec = root && root.isConnected ? root.querySelector(`#${CSS.escape(id)}`) : null;
    if (sec) {
      chosen = id;
      unfold(sec);
      sec.scrollIntoView({ block: "start" });
    }
    return Boolean(sec);
  }

  /** What is folded away around ``part``, and ``part`` itself, opened. */
  function unfold(part) {
    for (let fold = part.closest("details"); fold; fold = fold.parentElement.closest("details")) fold.open = true;
  }

  /** ``line`` (a status line on the page) saying what ``fresh`` (one just built) says. Words it says already are left
      alone, or a screen reader would read the last "Saved" out again each time the page is drawn (a theme click, a
      run starting or ending); a save empties its line first, so saving the same again is read out. */
  function sayIn(line, fresh) {
    if (line.className === fresh.className && line.textContent === fresh.textContent) return line;
    line.className = fresh.className;
    line.replaceChildren(...fresh.childNodes);
    return line;
  }

  /** Send a change; draw the page again from what the server says now, with what happened under ``id``. */
  async function save(id, path, body, button, { busyText = "Saving…", after = null, settled = null } = {}) {
    // A box that saves as it is ticked isn't disabled while it does: that would send the keyboard's focus to the page
    // itself (the next Tab going back to the top, a screen reader losing its place). It says it is busy instead, and
    // ignores another tick until this one is saved (busyBox); drawn again, it gets the focus back by its id.
    const box = button && button.type === "checkbox" ? button : null;
    if (button && !box && button.getAttribute("aria-disabled") === "true") return; // pressed again while it waits
    const label = button && !box ? button.textContent : "";
    if (button && !box && button.id && document.activeElement === button) refocus = button.id;
    if (box) box.setAttribute("aria-busy", "true");
    else if (button) {
      button.setAttribute("aria-disabled", "true");
      button.textContent = busyText;
    }
    const line = root ? $(`[data-status="${id}"]`, root) : null;
    if (line) {
      line.className = "set-status";
      line.textContent = "";
    }
    const slow = busyText !== "Saving…";
    if (slow) underWay.set(id, { text: busyText, body });
    let unanswered = false;
    try {
      const reply = await postJSON(path, body);
      dirty.delete(SECTION_OF[id] || id);
      flash = { id, tone: "ok", text: reply.message || "Saved." };
      if (after) after(reply);
      ctx.changed(reply);
    } catch (error) {
      flash = { id, tone: "error", text: error.message };
      unanswered = error.status === 0;
    }
    underWay.delete(id);
    if (settled) settled();
    if (!ctx.isShown()) {
      // The user went elsewhere meanwhile: how a model's loading ended is told there, and what couldn't be saved.
      if (slow || flash.tone === "error") toast(flash.text, { tone: flash.tone, ms: 9000 });
      return;
    }
    if (box) {
      box.removeAttribute("aria-busy");
      // And the box as the page shows it now, when it was drawn again meanwhile.
      const shown = box.id && root ? $(`#${CSS.escape(box.id)}`, root) : null;
      if (shown) shown.removeAttribute("aria-busy");
    } else if (button) {
      button.removeAttribute("aria-disabled");
      button.textContent = label;
    }
    // CloseDesk didn't answer: asking it for the settings again would only fail too. Drawn again from what the page
    // has, which nothing changed, with the line under this change saying so.
    if (unanswered) draw({ keepScroll: true });
    else await load({ keepScroll: true, after: id });
    if (button && refocus === button.id) refocus = "";
  }

  /** A change that isn't sent, and why, under it. */
  function refuse(id, text) {
    const line = root ? $(`[data-status="${id}"]`, root) : null;
    if (line) line.replaceChildren(); // pressed again, the same words are read out again
    flash = { id, tone: "error", text };
    draw();
  }

  /** A box that saves the moment it is ticked (see save): a tick while the last one is still being saved is ignored.
      ``saveIt(box)`` saves it; until that is answered, the box is drawn as it was ticked (``asked``), and busy. */
  function busyBox({ id, checked, saveIt }) {
    const waiting = asked.has(id);
    return h("input", {
      type: "checkbox",
      id,
      checked: waiting ? asked.get(id) : checked,
      "aria-busy": waiting ? "true" : null,
      onclick: (event) => event.currentTarget.getAttribute("aria-busy") === "true" && event.preventDefault(),
      onchange: (event) => {
        const box = event.currentTarget;
        asked.set(id, box.checked);
        saveIt(box, () => asked.delete(id));
      },
    });
  }

  /* ---------- Pieces ---------- */

  function section(id, title, iconName, desc, ...body) {
    return h(
      "section",
      { class: "card set-sec", id: `set-${id}`, "aria-labelledby": `set-${id}-title` },
      h("header", { class: "set-sec-head" }, h("h3", { class: "set-title", id: `set-${id}-title`, tabindex: "-1" }, icon(iconName, 16), title), desc ? h("p", { class: "set-desc" }, desc) : null),
      ...body
    );
  }

  function status(id) {
    const said = flash && flash.id === id ? flash : null;
    return h("p", { class: `set-status${said ? ` ${said.tone}` : ""}`, role: "status", "aria-live": "polite", dataset: { status: id } }, said ? [icon(said.tone === "ok" ? "check" : "alert", 14), h("span", null, said.text)] : null);
  }

  function actions(id, ...buttons) {
    return h("div", { class: "set-actions" }, ...buttons, status(id));
  }

  const field = (label, forId, control, help = null) =>
    h("div", { class: "set-field" }, h("label", { class: "set-label", for: forId }, label), control, help ? h("p", { class: "set-help" }, help) : null);

  function choices(name, options, current, { stack = false, label = "" } = {}) {
    return h(
      "div",
      { class: `set-choices${stack ? " stack" : ""}`, role: "radiogroup", "aria-label": label || null },
      options.map((option) =>
        h(
          "label",
          { class: `set-choice${option.value === current ? " on" : ""}` },
          h("input", {
            type: "radio",
            // Named, so the keys go back to it when the section is drawn again (Enter on it saves).
            id: `set-${name}-${option.value}`,
            name,
            value: option.value,
            checked: option.value === current,
            onchange: (event) => $$(".set-choice", event.target.closest(".set-choices")).forEach((el) => el.classList.toggle("on", $("input", el).checked)),
          }),
          h("span", { class: "set-choice-text" }, h("b", null, option.title), option.desc ? h("span", null, option.desc) : null)
        )
      )
    );
  }

  const picked = (form, name) => {
    const input = $(`input[name="${name}"]:checked`, form);
    return input ? input.value : "";
  };

  const pill = (state, text = STATE_LABELS[state] || state) => h("span", { class: `model-state ${state}` }, text);

  function facts(rows) {
    return h("dl", { class: "set-facts" }, rows.filter(Boolean).map(([term, value]) => [h("dt", null, term), h("dd", null, value)]));
  }

  function pathRow(label, path) {
    return [label, h("span", { class: "set-path" }, code(path))];
  }

  /* ---------- Sections ---------- */

  function appearance() {
    const { theme, railCollapsed, colors, importanceWords, textSize } = ctx.appearance();
    const size = (value, label) =>
      h("button", { type: "button", id: `set-appearance-text-${value}`, class: `seg${textSize === value ? " on" : ""}`, "aria-pressed": String(textSize === value), onclick: (event) => save("text-size", "/api/settings/text-size", { size: value }, event.currentTarget) }, label);
    const segment = (value, label) => h("button", { type: "button", id: `set-appearance-${value}`, class: `seg${theme === value ? " on" : ""}`, "aria-pressed": String(theme === value), onclick: () => ctx.setTheme(value) }, label);
    // Saved on the server the moment a box is ticked, like the calendar's box; the page changes colour at once. Each
    // box shows what the page shows now, which a settings answer still on its way when the page was left can't undo,
    // or, while its own save is on its way, what it was ticked to (busyBox).
    const colorBlind = busyBox({
      id: "set-colors",
      checked: colors === "color-blind",
      saveIt: (box, settled) => save("colors", "/api/settings/colors", { colors: box.checked ? "color-blind" : "standard" }, box, { settled }),
    });
    const words = busyBox({
      id: "set-importance-words",
      checked: importanceWords,
      saveIt: (box, settled) => save("colors", "/api/settings/colors", { importance_words: box.checked }, box, { settled }),
    });
    return section(
      "appearance",
      "Appearance",
      "sun",
      "The text size and the two boxes under Colors are saved for CloseDesk on this computer, and the classic pages follow them too. The theme and side bar are saved in this browser only.",
      h("div", { class: "set-row" }, h("span", { class: "set-row-label" }, "Text size"), h("div", { class: "segs", role: "group", "aria-label": "Text size" }, size("normal", "Normal"), size("large", "Large"), size("larger", "Larger")), status("text-size")),
      h("div", { class: "set-row" }, h("span", { class: "set-row-label" }, "Theme"), h("div", { class: "segs", role: "group", "aria-label": "Theme" }, segment("system", "Match the computer"), segment("light", "Light"), segment("dark", "Dark"))),
      h("div", { class: "set-row" }, h("span", { class: "set-row-label" }, "Side bar"), h("button", { type: "button", id: "set-appearance-rail", class: "btn btn-sm", onclick: ctx.toggleRail }, icon("sidebar", 14), railCollapsed ? "Show labels" : "Collapse to icons")),
      h(
        "div",
        { class: "set-row set-row-stack" },
        h("span", { class: "set-row-label" }, "Colors"),
        h(
          "label",
          { class: "set-check" },
          colorBlind,
          h("span", { class: "set-check-text" }, b("Colors for color blindness"), h("span", null, "Uses colors that people with color blindness can tell apart: Critical and fraud turn crimson, done turns blue-green, and High and warnings stay amber."))
        ),
        h(
          "label",
          { class: "set-check" },
          words,
          h("span", { class: "set-check-text" }, b("Show Critical, High, Medium or Low on each email"), h("span", null, "Writes it on each email in the lists and the daily digest (not its printable page), or Held for fraud on one held as possible fraud. Without it, only Critical, High and held emails are marked, by a colored edge, and a held one still says so. (On Bills to pay the edge says how near the due day is.) With a Windows contrast theme (high contrast) on, that edge is the same for all three: tick this to tell them apart."))
        ),
        status("colors")
      )
    );
  }

  function profile() {
    const options = data.profile.choices.map((choice) => {
      const [title, desc] = choice.label.split(" — ");
      return { value: choice.value, title, desc: desc ? desc.charAt(0).toUpperCase() + desc.slice(1) : "" };
    });
    let form;
    const submit = (event) => {
      event.preventDefault();
      save("profile", "/api/settings/profile", { profile: picked(form, "profile") }, $("button[type=submit]", form));
    };
    form = h(
      "form",
      { class: "set-form", onsubmit: submit },
      choices("profile", options, data.profile.current, { label: "What kind of inbox is this?" }),
      actions("profile", h("button", { type: "submit", id: "set-profile-save", class: "btn btn-primary btn-sm", "aria-label": "Save inbox kind" }, "Save"))
    );
    return section(
      "profile",
      "What kind of inbox is this?",
      "important",
      "General works for anyone: replies, approvals, meetings, deadlines, and notifications. Finance adds the month-end countdown and close sections. Invoices and payment warnings are caught either way.",
      form
    );
  }

  function timezone() {
    const tz = data.timezone;
    const select = h(
      "select",
      { id: "set-tz", class: "set-select", name: "zone" },
      tz.options.map((row) => h("option", { value: row.value, selected: row.value === tz.choice }, row.label))
    );
    const preview = h("p", { class: "set-help set-preview", "aria-live": "polite" });
    const showZone = () => {
      const row = tz.options.find((option) => option.value === select.value);
      if (!row) return;
      const name = row.label.replace(/^This computer: /, "").replace(/^\([^)]*\)\s*/, "");
      const now = row.value === tz.choice ? tz.now_local : zoneNow(row.zone);
      replace(preview, "Time there now: ", b(now), ` · ${name} is ${row.now} right now${row.daylight ? " (daylight saving time)" : ""}.`);
    };
    select.addEventListener("change", showZone);
    replace(preview, "Time there now: ", b(tz.now_local), ` · ${tz.zone_name} is ${tz.offset} right now${tz.daylight ? " (daylight saving time)" : ""}.`);
    const form = h(
      "form",
      {
        class: "set-form",
        onsubmit: (event) => {
          event.preventDefault();
          save("timezone", "/api/settings/timezone", { zone: select.value }, $("button[type=submit]", event.currentTarget));
        },
      },
      field("Time zone", "set-tz", select, preview),
      actions("timezone", h("button", { type: "submit", id: "set-timezone-save", class: "btn btn-primary btn-sm", "aria-label": "Save time zone" }, "Save"))
    );
    return section(
      "timezone",
      "Time zone",
      "history",
      "Times follow this computer unless you pick another zone. The list matches Windows and Outlook: each zone shows its standard offset, and daylight saving time is applied for you. Mail stays stored in UTC, and a change here updates “today”, due dates, and every clock on screen.",
      form
    );
  }

  /** The line saying how the model stands, with its button. The same element in every drawing of the page, so what is
      under way in it goes on. */
  function modelBox() {
    if (!live) {
      const box = h(
        "div",
        { class: "set-banner model-live off", id: "set-model-live" },
        h("span", { class: "dot", "aria-hidden": "true" }),
        h(
          "div",
          null,
          h("p", { class: "model-said", id: "set-model-said", role: "status", "aria-live": "polite", tabindex: "-1", dataset: { modelSaid: "" } }, "No local model is running."),
          h(
            "div",
            { class: "set-progress", dataset: { modelProgress: "" }, hidden: true },
            h("div", { class: "job-bar", role: "progressbar", "aria-label": "Downloading the model", "aria-valuemin": "0", "aria-valuemax": "100" }, h("span")),
            h("span", { "aria-hidden": "true", dataset: { modelPercent: "" } })
          ),
          h("button", { type: "button", class: "btn btn-primary btn-sm", id: "set-model-do", dataset: { modelDo: "" }, hidden: true }),
          h("p", { class: "set-status error", role: "alert", dataset: { modelWrong: "" } }),
          h("p", { class: "model-without" }, "Sorting, summaries, tasks, the digest, search, and ", b("Ask CloseDesk"), " all work without one."),
          h("p", { class: "muted small", dataset: { modelTried: "" } })
        )
      );
      live = { box, line: modelLine(box, { shown: () => ctx.isShown() && Boolean(root && root.isConnected), changed: modelChanged }) };
    }
    const tried = $("[data-model-tried]", live.box);
    tried.textContent = data.model.error ? `Tried ${data.model.base_url}: ${data.model.error}` : "";
    return live.box;
  }

  /** Whether the settings already say all that the line would: a model that answers, or one turned off. */
  function modelSaidAbove() {
    const m = data.model;
    const view = live && live.line.view();
    return m.mode === "off" || (m.active && (!view || view.state === "ready" || view.state === "elsewhere"));
  }

  /** The line said how the model stands now. When the settings on the page say otherwise (it has just got ready, or
      gone), they are read again, so the list of models fills in: a few times at most, while the two disagree. */
  function modelChanged(view, before) {
    $("#set-model-do", live.box).classList.toggle("btn-primary", !view.action || view.action.id !== "stop_download");
    ctx.modelStands(view); // the side bar and the line on top say the same, as of the same look
    stand();
    if (!before || before.state !== view.state) modelTries = 0;
    if ((view.state === "ready") === data.model.active || ["off", "elsewhere"].includes(view.state) || modelTries >= 3) return;
    modelTries += 1;
    load({ recheck: view.state !== "ready", keepScroll: true });
  }

  /** The two choices about LM Studio, saved as they are ticked, and what to do when its window doesn't open. */
  function modelOpening() {
    const lm = data.lm_studio;
    if (!lm || !lm.shown) return null;
    const choice = (name, title, help) =>
      h(
        "label",
        { class: "set-check" },
        busyBox({
          id: `set-model-${name}`,
          checked: lm[name],
          saveIt: (box, settled) => save("lm-studio", "/api/settings/lm-studio", { [name]: box.checked }, box, { settled }),
        }),
        h("span", { class: "set-check-text" }, b(title), h("span", null, help))
      );
    return h(
      "div",
      { class: "set-block", id: "set-model-opening" },
      choice("auto", "Open LM Studio when CloseDesk opens", "CloseDesk opens it, starts its server and loads the model, and opens it again once if it stops during the day. It stays open when you close CloseDesk."),
      choice("window", "Show LM Studio's window", "Without its window it is out of the way, but only the Task Manager (Activity Monitor on a Mac) can close it."),
      status("lm-studio"),
      h(
        "details",
        { class: "set-more", id: "set-model-no-window" },
        h("summary", null, "LM Studio runs, but its window doesn't open"),
        h("p", null, "It was started hidden. On Windows press Ctrl+Shift+Esc, choose LM Studio and press End task, then press Start LM Studio here. On a Mac, quit it in Activity Monitor, then press Start LM Studio here.")
      )
    );
  }

  function modelSection() {
    const m = data.model;
    const recheck = h(
      "button",
      {
        type: "button",
        id: "set-model-recheck",
        class: "btn btn-sm",
        onclick: async (event) => {
          const button = event.currentTarget;
          if (document.activeElement === button) refocus = button.id;
          button.disabled = true;
          button.lastChild.textContent = "Checking…";
          flash = null;
          await load({ recheck: true, keepScroll: true });
          if (data.model.mode !== "off") live.line.start();
          if (ctx.isShown() && !flash) {
            flash = { id: "model", tone: "ok", text: "Checked again just now." };
            draw();
          }
          refocus = "";
        },
      },
      icon("refresh", 14),
      h("span", null, "Check again")
    );
    const box = modelBox();
    const banner = modelSaidAbove() ? h("div", { class: `set-banner ${m.active ? "on" : "off"}` }, h("span", { class: "dot", "aria-hidden": "true" }), h("div", null, h("p", null, m.describe))) : box;
    const table = h(
      "div",
      { class: "set-models", role: "table", "aria-label": "Models CloseDesk uses" },
      h("div", { class: "set-models-row head", role: "row" }, h("span", { role: "columnheader" }, "Job"), h("span", { role: "columnheader" }, "Model"), h("span", { role: "columnheader" }, "Status")),
      data.models.map((row) =>
        h(
          "div",
          { class: "set-models-row", role: "row" },
          h("span", { class: "set-models-job", role: "rowheader" }, row.role),
          h("span", { class: "set-models-name", role: "cell" }, row.model ? b(row.model) : h("span", { class: "muted" }, "none")),
          h("span", { class: "set-models-status", role: "cell" }, pill(row.state), " ", row.status, row.note ? h("small", { class: "muted" }, row.note) : null)
        )
      )
    );
    return section(
      "model",
      "Model and status",
      "chat",
      `An optional AI model${m.elsewhere ? "" : " on this computer"}, through LM Studio, reads the text CloseDesk takes from each email, writes summaries and tasks, and answers in Ask CloseDesk. ` +
        (m.elsewhere ? `It is set to run at ${m.elsewhere}, which is not this computer: the text of your mail is sent there.` : "Nothing leaves this computer."),
      h("div", { class: "set-banner-row" }, banner, recheck),
      status("model"),
      modelOpening(),
      h("h4", { class: "set-sub" }, "Models CloseDesk uses"),
      table,
      h("p", { class: "set-help" }, "Whether the model reads scanned papers is chosen in ", h("a", { href: "#set-vision" }, "Reading scans"), "."),
      m.loaded.length ? h("p", { class: "set-help" }, `Loaded in ${m.server} now: ${m.loaded.join(", ")}`) : null,
      chatModel(),
      modelWait(),
      h(
        "details",
        { class: "set-more" },
        h("summary", null, "How CloseDesk uses the model"),
        h("p", null, "CloseDesk first reads the text, amounts and dates itself and files the email. The model is then given that text, never the files, and writes the category, folder, a one-line summary, and tasks. The most important mail is read first."),
        h("p", null, "In ", b("Ask CloseDesk"), ", the model reads the text pulled from attachments (PDF pages, workbook cells and formulas, Word drafts with tracked changes, slides) and can open other emails and their files to answer. It notes what it finds and checks its answer against those notes. Files on an email flagged as possible fraud are never given to it."),
        h("p", null, "Guard rails that hold even with a small model:"),
        h(
          "ul",
          { class: "set-bullets" },
          h("li", null, "A payment-instruction change stays in Important with “verify by phone”, whatever the model says."),
          h("li", null, "A summary that quotes a dollar amount not in the email is replaced by the script summary."),
          h("li", null, "A due date the model made up is dropped. A task due this week keeps the email in Important."),
          h("li", null, "If the server stops answering, the run stops asking and the mail stays filed from the draft.")
        ),
        h("p", { class: "set-help" }, "Mode: ", b(m.mode), ` (${m.configured_url}). `, m.mode === "auto" ? "A model is used whenever LM Studio's server is running; with it stopped, CloseDesk files the mail without one." : "")
      )
    );
  }

  /* A model that fits this computer better than the one answering: loaded only when the user clicks Load; Keep
     stops CloseDesk asking about this one. */
  function modelTip(tip) {
    if (!tip) return null;
    return h(
      "div",
      { class: "set-help set-warn model-tip", id: "set-model-tip", role: "status" },
      h("p", null, tip.message),
      h(
        "div",
        { class: "set-inline" },
        h(
          "button",
          {
            type: "button",
            id: "set-model-load-tip",
            class: "btn btn-primary btn-sm",
            disabled: underWay.has("chat"),
            onclick: (event) => save("chat", "/api/settings/chat-model", { model: tip.suggested }, event.currentTarget, { busyText: "Loading in LM Studio…" }),
          },
          `Load ${tip.suggested}`
        ),
        h("button", { type: "button", id: "set-model-keep", class: "btn btn-sm", onclick: (event) => save("chat", "/api/settings/chat-model/keep", { model: tip.current }, event.currentTarget) }, `Keep ${tip.current}`)
      )
    );
  }

  function chatModel() {
    const chat = data.chat;
    if (!chat) return null;
    if (chat.pinned) {
      return h(
        "div",
        { class: "set-block", id: "set-chat-model" },
        h("h4", { class: "set-sub" }, "Model that answers your questions"),
        h("p", { class: "set-help" }, "The model that answers (", b(chat.env_model), ") is fixed in CloseDesk's settings file, ", code(".env"), " in its folder. Delete the line naming it there to choose it here.")
      );
    }
    const loading = underWay.get("chat");
    const current = loading ? loading.body.model : chat.current;
    const select = h(
      "select",
      { id: "set-chat", class: "set-select", name: "model", required: true },
      chat.current ? null : h("option", { value: "" }, "Choose a model"),
      chat.models.map((item) =>
        h("option", { value: item.key, selected: item.key === current }, `${item.key}${item.loaded ? " (loaded)" : ""}${item.too_big ? " (likely too big for this computer)" : ""}`)
      )
    );
    // A model too big for this computer's memory is still offered; choosing it says why it will likely fail.
    const tooBig = (key) => (chat.models.find((item) => item.key === key) || {}).too_big || "";
    const warning = h("p", { class: "set-help set-warn", id: "set-chat-too-big", role: "status", hidden: !tooBig(current) }, tooBig(current));
    select.addEventListener("change", () => {
      warning.textContent = tooBig(select.value);
      warning.hidden = !warning.textContent;
    });
    const min = chat.min_context_tokens;
    return h(
      "form",
      {
        class: "set-form set-block",
        id: "set-chat-model",
        onsubmit: (event) => {
          event.preventDefault();
          if (!select.value) return select.focus();
          save("chat", "/api/settings/chat-model", { model: select.value }, $("button[type=submit]", event.currentTarget), { busyText: "Loading in LM Studio…" });
        },
      },
      h("h4", { class: "set-sub" }, "Model that answers your questions"),
      modelTip(chat.tip),
      h("div", { class: "set-inline" }, select, h("button", { type: "submit", id: "set-model-load", class: "btn btn-primary btn-sm", disabled: Boolean(loading) }, loading ? loading.text : "Load and use")),
      warning,
      h(
        "p",
        { class: "set-help" },
        `CloseDesk has LM Studio load it${min ? ` with a context of up to ${min.toLocaleString("en-US")} tokens (less for a model too big for that on this computer, or the most it supports)` : ""} and unload the other chat model, so the two don't share the memory. The page reader and the search model are left as they are. Loading can take a minute or two. Not while an answer is being written: stop it or let it finish first.`
      ),
      h("div", { class: "set-actions" }, status("chat"))
    );
  }

  /* What CloseDesk chose for the model answering: the context it asks LM Studio for and how long Ask CloseDesk
     waits for it ("set automatically", or the user's own), with a way to set the wait in minutes or go back. */
  function modelWait() {
    const fit = data.fit;
    if (!fit) return null;
    const minutes = h("input", { type: "number", id: "set-wait-minutes", class: "set-input set-minutes", min: "2", max: "120", step: "1", inputmode: "numeric", value: String(fit.minutes), "aria-describedby": "set-wait-help" });
    return h(
      "form",
      {
        class: "set-form set-block",
        id: "set-model-wait",
        dataset: { model: fit.model },
        novalidate: true,
        onsubmit: (event) => {
          event.preventDefault();
          save("wait", "/api/settings/model-wait", { model: fit.model, minutes: minutes.value.trim() }, $("button[type=submit]", event.currentTarget));
        },
      },
      h("h4", { class: "set-sub" }, "Context and wait"),
      h("p", { class: "set-fit", id: "set-fit-line" }, fit.line),
      h("div", { class: "set-inline" }, h("label", { class: "set-label", for: "set-wait-minutes" }, "Wait up to"), minutes, h("span", null, "minutes"), h("button", { type: "submit", id: "set-model-wait-save", class: "btn btn-primary btn-sm", "aria-label": "Save the wait" }, "Save"),
        fit.yours ? h("button", { type: "button", id: "set-model-wait-auto", class: "btn btn-sm", onclick: (event) => save("wait", "/api/settings/model-wait", { model: fit.model, minutes: null }, event.currentTarget) }, "Automatic") : null),
      h("p", { class: "set-help", id: "set-wait-help" }, "How long CloseDesk waits for this model: for Ask CloseDesk to read a question and its files before it writes a word, and between words while it reads new mail. A file's summary or a related-mail check is written whole before anything comes back, so it waits at least this long, and longer when the model needs it. CloseDesk works the wait out from how fast the model has been on this computer, or from its size; a wait you set is kept for this model."),
      h("div", { class: "set-actions" }, status("wait"))
    );
  }

  /* The model ran out of memory with the context CloseDesk gave it: loaded again with the smaller one offered only
     when this is pressed, as the chat's "Reload and ask again" does. */
  function stepBack(offer) {
    return actions(
      "step-back",
      h(
        "button",
        {
          type: "button",
          class: "btn btn-primary btn-sm",
          id: "set-step-back",
          disabled: underWay.has("step-back"),
          onclick: (event) => save("step-back", "/api/settings/step-back", { model: offer.model, size: offer.size }, event.currentTarget, { busyText: "Reloading…" }),
        },
        `Reload with ${Number(offer.size).toLocaleString("en-US")}`
      )
    );
  }

  function context() {
    const c = data.context;
    const steps = c.steps;
    const label = h("b", null, steps[c.step].label);
    const capacity = h("p", { id: "set-context-capacity", class: `set-capacity ${steps[c.step].tier}`, "aria-live": "polite" }, steps[c.step].text);
    const slider = h("input", {
      type: "range",
      id: "set-context-slider",
      class: "set-range",
      min: "0",
      max: String(steps.length - 1),
      step: "1",
      value: String(c.step),
      "aria-describedby": "set-context-capacity",
      "aria-valuetext": steps[c.step].label,
    });
    const showStep = () => {
      const step = steps[Number(slider.value)] || steps[0];
      label.textContent = step.label;
      capacity.textContent = step.text;
      capacity.className = `set-capacity ${step.tier}`;
      slider.setAttribute("aria-valuetext", step.label);
      slider.style.setProperty("--fill", `${(100 * Number(slider.value)) / (steps.length - 1)}%`);
    };
    slider.addEventListener("input", showStep);
    slider.style.setProperty("--fill", `${(100 * c.step) / (steps.length - 1)}%`);
    const w = c.window;
    const form = h(
      "form",
      {
        class: "set-form",
        onsubmit: (event) => {
          event.preventDefault();
          save("context", "/api/settings/context", { step: Number(slider.value) }, $("button[type=submit]", event.currentTarget));
        },
      },
      h("label", { class: "set-label", for: "set-context-slider" }, "Minimum context for Ask CloseDesk: ", label),
      slider,
      h("div", { class: "set-ticks", "aria-hidden": "true" }, steps.map((step) => h("span", null, step.tokens ? `${step.tokens / 1024}k` : "Off"))),
      capacity,
      actions("context", h("button", { type: "submit", id: "set-context-save", class: "btn btn-primary btn-sm", "aria-label": "Save context length" }, "Save")),
      h("p", { class: "set-help" }, "A model loaded in LM Studio with less is reloaded with this on the next question, and one CloseDesk loaded with more is reloaded with it now. A model too big for that is loaded with the most this computer fits. Other servers: set the context length there.")
    );
    return section(
      "context",
      "Context length",
      "text",
      "How much of an attachment the model can read at once when you ask about it. More reads whole files but needs more memory.",
      w.shown ? h("p", { class: `set-window ${w.tone}` }, "Context window now: ", b(w.label), ". ", w.advice) : null,
      // Once reloaded, what the reload did stays where the button was.
      w.shown && w.step_back ? stepBack(w.step_back) : flash && flash.id === "step-back" ? status("step-back") : null,
      form
    );
  }

  function visionSection() {
    const v = data.vision;
    let state;
    if (!v.reachable) state = ["No local model is running, so scans are read with OCR only. Start it under ", h("a", { href: "#set-model" }, "Local model"), " to read them with a model as well."];
    else if (v.missing) state = ["The model chosen to read pages, ", b(v.missing), ", isn't in LM Studio now or can't look at pictures, so scans are read with OCR only. Choose another one below, or Automatic."];
    else if (v.sees && v.mode === "off") state = ["Off: scans are read with OCR only. When it's on, pages are read by ", b(v.reader), ` (${v.reader_label}) as well, side by side with OCR.`];
    else if (v.sees) {
      state = [
        "Pages are read by ",
        b(v.reader),
        ` (${v.reader_label}). `,
        v.by_default
          ? "Scanned PDFs and pictures are read by it and by OCR; its reading is the one the chat and the table lookup use, and the file's page shows where OCR read differently. "
          : "Scanned PDFs and pictures are read by OCR and by the model side by side: figures both read the same way are confirmed, and the file's page shows where they differ. ",
        v.speed || "The first page read shows how long one takes on this computer; a laptop without a graphics card can take a few minutes.",
      ];
    } else if (v.unused) {
      state = [v.unused];
    } else {
      state = ["No model in LM Studio can look at pictures, so scans are read with OCR only. Download ", b("OvisOCR2"), " in LM Studio (a small model made for reading document pages: the most accurate and fastest we measured), or load one that can see (Qwen3.5 9B, Gemma 3), to read them both ways."];
    }
    const minutes = v.minutes_per_run;
    const modes = [
      {
        value: "auto",
        title: "Automatic",
        desc: v.by_default
          ? `Scans are read with the document reader, and its reading is the one the chat uses. Process new mail and the overnight run read waiting scans (${minutes} minutes at most each); a question about a scan not read yet waits for it when that takes under 10 minutes, and a longer read is offered with its time.`
          : `The overnight run reads waiting scans (${minutes} minutes at most). Process new mail and a question only read pages this computer reads in under a minute; a longer read is offered with its time.`,
      },
      { value: "ask", title: "Only when I ask", desc: "Nothing is read until you click Read with the vision model, after seeing how long it will take." },
      { value: "off", title: "Off", desc: "OCR only." },
    ];
    const select = v.choices.length
      ? h(
          "select",
          { id: "set-vision-model", class: "set-select", name: "model" },
          h("option", { value: "auto", selected: v.chosen === "auto" }, `Automatic: a document reader when there is one${v.chosen === "auto" && v.reader ? ` (now ${v.reader})` : ""}`),
          v.choices.map((choice) => h("option", { value: choice, selected: v.chosen === choice }, `${choice}${choice === v.missing ? " (can't read pages now)" : ""}`))
        )
      : null;
    let form;
    form = h(
      "form",
      {
        class: "set-form",
        onsubmit: (event) => {
          event.preventDefault();
          const body = { mode: picked(form, "vision-mode") };
          if (select) body.model = select.value;
          save("vision", "/api/settings/vision", body, $("button[type=submit]", form));
        },
      },
      h("div", { class: "set-label" }, "Read scans with the model"),
      choices("vision-mode", modes, v.mode, { stack: true, label: "Read scans with the model" }),
      select ? field("Model that reads pages", "set-vision-model", select) : null,
      actions("vision", h("button", { type: "submit", id: "set-vision-save", class: "btn btn-primary btn-sm", "aria-label": "Save reading scans" }, "Save"), v.pages_read ? h("span", { class: "set-help" }, `${plural(v.pages_read, "page")} read both ways so far.`) : null)
    );
    return section(
      "vision",
      "Reading scans",
      "eye",
      "Scanned PDFs and pictures are read with OCR on this computer, and with a model that can look at pages when there is one.",
      h("div", { class: `set-banner ${v.sees && v.mode !== "off" && !v.missing ? "on" : "off"}` }, h("span", { class: "dot", "aria-hidden": "true" }), h("div", null, h("p", null, state))),
      v.renderer ? null : h("p", { class: "note" }, "The page renderer isn't installed. Open CloseDesk again (double-click it) to add it."),
      data.ocr_engine
        ? h("p", { class: "set-help" }, icon("ok", 14), " Scanned PDFs and pictures are read with ", b(data.ocr_engine), " on this computer.")
        : h("p", { class: "note" }, data.ocr_missing),
      form,
      tableFinder(data.table_finder)
    );
  }

  /** The optional file that finds tables on a scan from the page's picture: what it is, how big and from where, and
      the one button that downloads it. */
  function tableFinder(finder) {
    const set = (on, busyText) => (event) => save("table-finder", "/api/settings/table-finder", { on }, event.currentTarget, { busyText });
    return h(
      "div",
      { class: "set-form", id: "set-table-finder" },
      h("div", { class: "set-label" }, "Finding tables on scans"),
      finder.here
        ? h("p", { class: "set-help" }, "On: the table finder is on this computer. It looks at the picture of a scanned page and marks its tables on the ", b("Page"), " tab, also when their columns don't line up. It works without the internet.")
        : h(
            "p",
            { class: "set-help" },
            "Off: a table on a scan is found only where its text lines up in columns. The table finder is an extra file that also finds the others, from the picture of the page. It is not part of CloseDesk: it is ",
            b(`one download of ${finder.size} from ${finder.site}`),
            ", a download site in China, made only when you click here. None of your mail is sent; the site sees this computer's internet address, as any website does. Afterwards it works without the internet."
          ),
      finder.here
        ? actions("table-finder", h("button", { type: "button", class: "btn btn-quiet btn-sm", onclick: set(false, "Removing…") }, "Remove it from this computer"))
        : finder.can_run
          ? actions("table-finder", h("button", { type: "button", class: "btn btn-sm", onclick: set(true, "Downloading…") }, `Download it (${finder.size} from ${finder.site})`))
          : h("p", { class: "note" }, "It needs the scan reader (OCR), which isn't installed. Open CloseDesk again (double-click it) to add it.")
    );
  }

  function search() {
    const s = data.search;
    const job = ctx.job();
    if (!s.model) {
      return section(
        "search",
        "Search by meaning",
        "search",
        "",
        h("div", { class: "set-banner off" }, h("span", { class: "dot", "aria-hidden": "true" }), h("div", null, h("p", null, "Off: search matches words only. Load an embedding model in LM Studio (it ships ", b("nomic-embed-text"), "), then come back here to index your mail."))),
        status("search")
      );
    }
    let action;
    if (job.state === "running") {
      const indexing = job.stage === "indexing";
      action = h(
        "div",
        { class: "set-progress", id: "set-index-progress" },
        h("span", { class: "set-progress-label" }, indexing ? `Indexing${job.total ? ` · ${job.done} of ${job.total}` : ""}` : "Processing mail"),
        h("span", { class: "job-bar" }, h("span", { class: job.total ? "" : "indeterminate", style: { width: job.total ? `${Math.round((100 * job.done) / job.total)}%` : "30%" } }))
      );
    } else if (s.waiting) {
      action = actions(
        "search",
        h("button", { type: "button", id: "set-search-index", class: "btn btn-primary btn-sm", onclick: (event) => save("search", "/api/settings/index", {}, event.currentTarget, { busyText: "Starting…", after: () => (wasRunning = true) }) }, "Index all mail now"),
        h("span", { class: "set-help" }, `${plural(s.waiting, "email")} waiting. The overnight run also does this.`)
      );
    } else {
      action = h("p", { class: "set-indexed" }, icon("ok", 15), "Everything is indexed");
    }
    return section(
      "search",
      "Search by meaning",
      "search",
      ["Ask CloseDesk finds mail and file sections that say the same thing in other words, using ", b(s.model), "."],
      h(
        "div",
        { class: "set-stats" },
        h("div", null, h("span", null, "Emails"), h("b", null, `${s.emails_done}`, h("small", null, ` of ${s.emails}`))),
        h("div", null, h("span", null, "File sections"), h("b", null, `${s.sections_done}`, h("small", null, ` of ${s.sections}`))),
        h("div", null, h("span", null, "Last indexed"), h("b", { class: "set-stat-text" }, s.indexed_label || "never"))
      ),
      action,
      job.state === "running" ? status("search") : null
    );
  }

  function mailIn() {
    const f = data.folders;
    const running = ctx.job().state === "running";
    return section(
      "mail-in",
      "Getting mail in",
      "mail",
      "No Outlook add-in or IT approval needed: save emails as files and drop them on this page.",
      h(
        "ol",
        { class: "set-steps" },
        h("li", null, b("New Outlook:"), " right-click the email and choose ", b("Save as"), ". One email at a time; it becomes an ", code(".eml"), " or ", code(".msg"), " file."),
        h("li", null, b("Outlook on the web:"), " right-click the email and choose ", b("Download"), ". It is saved in your Downloads folder."),
        h("li", null, b("Outlook for Mac:"), " drag emails from the list to a folder in Finder, or to the desktop."),
        h("li", null, b("Classic Outlook (Windows):"), " select yesterday's mail (click the first, Shift+click the last) and drag it to a folder in File Explorer, or straight onto this page in Chrome or Edge."),
        h("li", null, b("An email someone sent you as a file"), " (", code(".msg"), " or ", code(".eml"), ") is ready as it is."),
        h("li", null, "Then drop the files anywhere on this page, or click ", b("Add mail files"), ". Files saved into the ", code("incoming"), " folder are read by themselves while CloseDesk is open.")
      ),
      h("p", null, h("a", { id: "set-setup", href: "/app/setup", dataset: { nav: "" } }, "Open the first set-up"), ": your mail, your calendar and the local AI model, one step at a time. It goes on where you left it."),
      h("p", { class: "set-help" }, "A zip of saved emails and a calendar file (.ics) work too. Adding the same email twice is fine: it is filed once. CloseDesk knows only the files you give it: new mail, and what you read or delete in Outlook, doesn't follow by itself."),
      data.outlook.available ? h("p", { class: "set-help" }, "Using classic Outlook on this computer? ", h("a", { href: "#set-outlook" }, "Sync inbox"), " connects it once and copies your mail in by itself, read only.") : null,
      h("div", { class: "set-actions" }, h("button", { type: "button", class: "btn btn-primary btn-sm", dataset: { action: "add-mail-files" } }, icon("plus", 13), "Add mail files"), h("button", { type: "button", id: "set-process-mail", class: "btn btn-sm", "aria-disabled": running ? "true" : null, onclick: running ? null : taken(() => ctx.processMail()) }, icon("play", 13), running ? "Processing…" : "Process new mail"), h("button", { type: "button", class: "btn btn-sm", "data-once": true, onclick: taken(() => ctx.openDropFolder()) }, icon("folder", 13), "Open the drop folder")),
      h("details", { class: "set-more", id: "set-mail-in-more" }, h("summary", null, "Where the folders are"), facts([
        pathRow("Drop folder", f.incoming),
        pathRow("Read files move to", f.processed),
        pathRow("Attachments unpacked to", f.extracted),
        pathRow("Couldn't be read", f.failed),
        pathRow("Attachments saved apart", `${f.attachments}/<same name as the message>/`),
      ]), h("p", { class: "set-help" }, "An email or file that can't be read is moved to “Couldn't be read”, with a note saying why, and Today names it."))
    );
  }

  function schedule() {
    const r = data.runs;
    return section(
      "schedule",
      "Running it every morning",
      "today",
      "",
      h("p", null, "Open ", b("CloseDesk"), " with its shortcut: on the Desktop or in the Start menu (Windows), in Applications or the Dock (Mac). Double-clicking ", code("CloseDesk.bat"), " or ", code("CloseDesk.command"), " in CloseDesk's folder works too. It reads the drop folder, lets the model read, writes today's digest, and opens this dashboard."),
      h("p", { class: "set-help" }, "To have it done by itself before you start: see \u201cRun it before you wake up\u201d in the setup guide (", code("docs/SETUP.md"), " in the CloseDesk folder)."),
      facts([
        ["Last run", r.last_run || "never"],
        ["Drop folder last read", r.last_folder || "never"],
      ])
    );
  }

  function costCodes() {
    const c = data.cost_codes;
    const open = async (event) => {
      const button = event.currentTarget;
      // Busy, not switched off: switching it off would drop the keyboard off the page.
      if (button.getAttribute("aria-disabled") === "true") return;
      button.setAttribute("aria-disabled", "true");
      const keys = document.activeElement === button;
      try {
        const reply = await postJSON("/coding/open");
        flash = { id: "cost-codes", tone: reply.ok ? "ok" : "error", text: reply.message };
      } catch (error) {
        flash = { id: "cost-codes", tone: "error", text: `${inSentence(error, (why) => `Couldn't open the workbook from here (${why}).`)} It is at ${c.workbook}.` };
      }
      button.removeAttribute("aria-disabled");
      if (!ctx.isShown()) return;
      draw();
      // The page is drawn again: the keys go to the same button.
      if (keys) [...root.querySelectorAll("button")].find((one) => one.textContent === button.textContent)?.focus({ preventScroll: true });
    };
    return section(
      "cost-codes",
      "AP cost codes",
      "coding",
      "",
      h("p", null, "Keep your JDE cost codes in the workbook below: one row each, with ", b("Description"), " and ", b("Cost Code"), " (for example ", code("1100.6110.100"), "). Every AP invoice is checked against it, and the email page shows the code with ", b("Confirm"), " and ", b("Revise"), "."),
      facts([pathRow("Workbook", c.workbook), ["To review", `${c.counts.review || 0} · confirmed ${c.counts.confirmed || 0}`]]),
      actions("cost-codes", h("button", { type: "button", class: "btn btn-sm", "data-once": true, onclick: open }, icon("external", 14), "Open workbook"), h("a", { class: "btn btn-sm btn-quiet", href: "/app/coding", dataset: { nav: "" } }, "Go to AP coding", icon("right", 14)))
    );
  }

  function teaching() {
    return section(
      "teaching",
      "Teaching it",
      "pen",
      "",
      h("p", null, "When an email is filed wrongly, open it, choose ", b("Wrong category?"), " at its foot, and say in a few words why. Mail like it from that sender is filed the same way from then on, and the local model never changes what you corrected."),
      facts([["Corrections saved", String(data.corrections)], pathRow("Kept in", data.corrections_file)]),
      h("p", { class: "set-help" }, "A saved correction cannot clear a payment-instruction warning on a new message."),
      ...(data.lessons || []).map((row) =>
        h(
          "div",
          { class: "src-card", dataset: { lesson: row.id } },
          h("p", null, b(row.category_label), ` because you corrected “${row.subject}” from ${row.sender || "an unknown sender"}`),
          h("p", { class: "set-help" }, [row.when, row.reason].filter(Boolean).join(" · ")),
          h("div", null, h("button", { type: "button", class: "btn btn-sm btn-quiet", onclick: async (event) => {
            const button = event.currentTarget;
            if (!(await askFirst(row.frees ? "Stop filing mail this way? Held mail filed this way may be let go, and its files will open. Press OK only if you have checked by phone, on a number you already had." : "Stop filing mail this way? Mail it filed is filed again as it reads."))) return;
            save("teaching", `/api/lessons/${encodeURIComponent(row.id)}/forget`, { release: Boolean(row.frees) }, button, { busyText: "Removing…" });
          } }, "Remove"))
        )
      ),
      actions("teaching"),
      h("p", null, "For fraud flags, use the ", b("Fraud check"), " on the email: “Not fraud”, trust the sender or their whole domain, or report it. See what is flagged on the ", h("a", { href: "/app/fraud", dataset: { nav: "" } }, "Fraud check page"), ". To trust a whole domain (your own company's, for example), trust it from the Fraud check of any email from it.")
    );
  }

  const NOT_READY = { new_outlook_only: "Only the new Outlook is here", blocked: "Blocked on this computer", failed: "Not ready" };

  // Which of Outlook's folders are copied, in words: the folders inside the Inbox come with it unless that is turned off.
  function copiedFolders() {
    const o = data.outlook;
    return `${o.folders.length ? "the folders you picked" : "the Inbox"}${o.subfolders ? " and the folders inside " + (o.folders.length ? "them" : "it") : ""}`;
  }

  /** The mail stored by an older version, read again as this one reads mail (after an update). */
  function sortAgain() {
    const again = data.sort_again;
    if (!again || !again.message) return null;
    const running = ctx.job().state === "running";
    return h(
      "div",
      { class: "src-card", id: "set-sort-again" },
      h("div", { class: "src-head" }, icon("refresh", 16), b("Sort my mail again"), again.left ? null : h("span", { class: "tag tag-ok" }, "Up to date")),
      h("p", { class: "set-help" }, again.message),
      again.left
        ? h("p", { class: "set-help" }, "Reads the mail you have again, the way this version of CloseDesk reads new mail. What you did stays: done, Later, the categories you chose, ticked tasks, and what you said about fraud. No file is opened and nothing leaves this computer. A copy of your mail is made first.")
        : null,
      again.left
        ? actions("sort-again", h("button", { type: "button", id: "set-outlook-sort-again", class: "btn btn-sm", "aria-disabled": running ? "true" : null, onclick: (event) => running || save("sort-again", "/api/sort-again", { answer: "yes" }, event.currentTarget, { busyText: "Starting…" }) }, icon("refresh", 14), again.button))
        : null
    );
  }

  let signingIn = 0; // the timer that asks whether the code was typed at Microsoft
  function followSignIn() {
    clearTimeout(signingIn);
    signingIn = setTimeout(async () => {
      if (!ctx.isShown() || !data || data.graph_sign_in.state !== "waiting") return;
      try {
        const now = await getJSON("/api/settings/graph-sign-in");
        if (now.state !== "waiting") return load({ keepScroll: true });
      } catch (error) {
        /* CloseDesk isn't answering: asked again */
      }
      followSignIn();
    }, 3000);
  }

  function microsoft365() {
    const now = data.graph_sign_in;
    const waiting = now.state === "waiting";
    if (waiting) followSignIn();
    return h(
      "div",
      { class: `src-card${data.graph_note || waiting ? "" : " on"}` },
      h("div", { class: "src-head" }, icon("mail", 16), b("Microsoft 365"), h("span", { class: `tag${data.graph_note || waiting ? "" : " tag-ok"}` }, data.graph_note || waiting ? "Not read" : "Set up")),
      h("p", { class: "set-help" }, `Microsoft 365 sign-in is set up on this computer and only reads your mail. Last read ${data.runs.last_sync || "never"}.${data.graph_note && !waiting ? ` ${data.graph_note}` : ""}`),
      waiting ? h("p", null, "Open ", h("a", { href: now.url, target: "_blank", rel: "noopener" }, now.url), ", type this code, and sign in with your work account:") : null,
      waiting ? h("p", { class: "sign-in-code" }, now.code) : null,
      waiting ? h("p", { class: "set-help" }, "Only type a code you asked for here yourself. This page says when you are signed in.") : now.said ? h("p", { class: "set-help", role: "status" }, now.said) : null,
      now.can
        ? actions("graph", h("button", { type: "button", id: "set-graph-sign-in", class: `btn btn-sm${data.graph_note && !waiting ? " btn-primary" : ""}`, onclick: (event) => save("graph", "/api/settings/graph-sign-in", {}, event.currentTarget, { busyText: "Asking Microsoft…" }) }, waiting ? "Get a new code" : "Sign in to Microsoft 365"))
        : null
    );
  }

  function outlook() {
    const o = data.outlook;
    // Signing in to Microsoft 365 needs an app IT registers; nobody is asked to type commands for it. Once it is set up,
    // it has a card of its own, in sight.
    const set = data.graph_configured;
    const microsoft = set ? microsoft365() : null;
    const graph = set ? null : h("p", { class: "set-help" }, "Microsoft 365 sign-in (for new Outlook or Outlook on the web) isn't set up on this computer: it needs an app your IT team registers for CloseDesk, and it would only read your mail. Ask IT if you need it. The drop folder works without it.");
    const dropFolder = h(
      "div",
      { class: "src-card" },
      h("div", { class: "src-head" }, icon("folder", 16), b("Drop folder"), h("span", { class: "tag tag-ok" }, "Always on")),
      h("p", { class: "set-help" }, "Save or drag messages into the drop folder and CloseDesk reads them. ", h("a", { href: "#set-mail-in" }, "How"), ".")
    );
    if (!o.available) {
      return section(
        "outlook",
        "Sync inbox",
        "external",
        "Where your mail comes from. The drop folder always works; classic Outlook on Windows can also be connected.",
        dropFolder,
        h(
          "div",
          { class: "src-card" },
          h("div", { class: "src-head" }, icon("mail", 16), b("Classic Outlook"), h("span", { class: "tag" }, NOT_READY[o.setup.state] || "Not on this computer")),
          h("p", { class: "set-help" }, o.why)
        ),
        microsoft,
        sortAgain(),
        graph ? h("details", { class: "set-more", id: "set-outlook-more" }, h("summary", null, "Advanced"), graph) : null
      );
    }
    if (!o.consent) {
      return section(
        "outlook",
        "Sync inbox",
        "external",
        "Where your mail comes from. The drop folder always works; connect classic Outlook to have your mail, and your calendar if you like, come in by itself.",
        dropFolder,
        h(
          "div",
          { class: "src-card" },
          h("div", { class: "src-head" }, icon("mail", 16), b("Classic Outlook"), h("span", { class: "tag" }, "Not connected")),
          h("p", { class: "set-help" }, "Copies your mail and its attachments from classic Outlook on this computer, and keeps them up to date. It only reads: nothing in Outlook is changed."),
          h("p", { class: "set-help" }, o.setup.said),
          actions("outlook", h("button", { type: "button", id: "set-outlook-connect", class: "btn btn-primary btn-sm", onclick: (event) => askToConnect(event.currentTarget) }, icon("external", 14), "Connect to Outlook"))
        ),
        microsoft,
        sortAgain(),
        graph ? h("details", { class: "set-more", id: "set-outlook-more" }, h("summary", null, "Advanced"), graph) : null
      );
    }
    const now = ctx.job();
    const running = now.state === "running";
    const syncing = running && now.about && now.about.kind === "outlook";
    // Outlook closed is no fault: it is said as that, with since when, and goes on by itself.
    const closed = o.setup.state === "closed";
    // Advanced's own changes say what happened beside its buttons; the card's, on the card.
    const check = (event) => save("outlook-more", "/api/settings/outlook/check", {}, event.currentTarget, { busyText: "Checking…" });
    const folders = o.folder_list.filter((f) => !f.trash);
    const shown = draft || o;
    // Chosen before the folders were listed, the draft holds none: those saved, then.
    const mine = (draft && draft.folders) || (o.folders.length ? o.folders : null);
    const chosen = (f) => (mine ? mine.includes(f.path) : f.inbox);
    const auto = h("input", { type: "checkbox", id: "set-outlook-auto", checked: shown.auto });
    const interval = h("select", { id: "set-outlook-interval", class: "set-select" }, o.intervals.map((m) => h("option", { value: m, selected: m === shown.interval }, `Every ${m} minutes`)));
    const days = h("select", { id: "set-outlook-days", class: "set-select" }, o.day_choices.map((d) => h("option", { value: d, selected: d === shown.days }, d === 365 ? "The last year" : `The last ${d} days`)));
    // A subfolder of a ticked folder is copied with it while subfolders are included: shown ticked and fixed.
    const follow = () => {
      const boxes = $$("input[name=outlook-folder]", form);
      const ticked = boxes.filter((box) => box.checked && !box.disabled).map((box) => box.value);
      for (const box of boxes) {
        const under = subfolders.checked && ticked.some((path) => box.value.startsWith(`${path}/`));
        if (under) box.checked = true;
        else if (box.disabled) box.checked = false;
        box.disabled = under;
      }
    };
    const subfolders = h("input", { type: "checkbox", id: "set-outlook-sub", checked: shown.subfolders, onchange: () => follow() });
    const choice = () => ({
      auto: auto.checked,
      interval: Number(interval.value),
      days: Number(days.value),
      folders: folders.length ? $$("input[name=outlook-folder]:checked:not(:disabled)", form).map((input) => input.value) : null,
      subfolders: subfolders.checked,
    });
    let form;
    form = h(
      "form",
      {
        class: "set-form",
        onchange: () => (draft = choice()),
        onsubmit: (event) => {
          event.preventDefault();
          const sent = choice();
          // None picked means the Inbox to a sync: said, not saved as if nothing would be copied.
          if (sent.folders && !sent.folders.length) return refuse("outlook-more", "Pick at least one folder to copy.");
          draft = sent;
          save("outlook-more", "/api/settings/outlook", { ...sent, folders: sent.folders || o.folders }, $("button[type=submit]", form), {
            after: () => {
              if (draft === sent) draft = null; // else changed again while it was saved
            },
          });
        },
      },
      h("label", { class: "set-check" }, auto, h("span", { class: "set-check-text" }, b("Sync automatically"), h("span", null, "When CloseDesk starts, then on the schedule below while it's open. Off: only when you click Sync now."))),
      h("div", { class: "set-inline" }, field("How often", "set-outlook-interval", interval), field("Copy mail received in", "set-outlook-days", days)),
      h("div", { class: "set-label" }, "Folders to copy"),
      folders.length
        ? h(
            "div",
            { class: "set-folders", role: "group", "aria-label": "Folders to copy" },
            folders.map((f, i) =>
              h(
                "label",
                { class: "set-check", style: { paddingLeft: `${10 + Math.min(4, Math.max(0, f.depth - 1)) * 18}px` } },
                h("input", { type: "checkbox", id: `set-outlook-folder-${i}`, name: "outlook-folder", value: f.path, checked: chosen(f), onchange: () => follow() }),
                h("span", { class: "set-check-text" }, f.path.split("/").pop(), f.path.includes("/") || f.away ? h("span", null, f.path, f.away ? " · not open in Outlook just now" : null) : null)
              )
            )
          )
        : h("p", { class: "set-help" }, "Click ", b("Check Outlook"), ` to list your folders. Until then CloseDesk copies ${copiedFolders()}.`),
      h("label", { class: "set-check" }, subfolders, h("span", { class: "set-check-text" }, "Include the subfolders of the folders picked")),
      actions(
        "outlook-more",
        h("button", { type: "submit", id: "set-outlook-more-save", class: "btn btn-primary btn-sm", "aria-label": "Save Outlook choices" }, "Save"),
        h("button", { type: "button", id: "set-outlook-check", class: "btn btn-sm", onclick: check }, icon("refresh", 14), folders.length ? "Check Outlook again" : "Check Outlook")
      )
    );
    follow();
    const calendar = busyBox({
      id: "set-outlook-calendar",
      checked: o.calendar,
      saveIt: (box, settled) => save("outlook", "/api/settings/outlook/calendar", { on: box.checked }, box, { settled }),
    });
    // The calendars of the other mailboxes open in Outlook, each its own yes.
    const shared = o.shared.map((row, i) =>
      h(
        "label",
        { class: "set-check set-shared-calendar" },
        busyBox({
          id: `set-outlook-shared-${i}`,
          checked: row.on,
          saveIt: (box, settled) => save("outlook", "/api/settings/outlook/calendar", { of: row.name, on: box.checked }, box, { settled }),
        }),
        h("span", { class: "set-check-text" }, b(`Read the calendar of ${row.name}`), h("span", null, row.on && row.error ? row.error : "Its meetings are shown as that calendar's, not as yours."))
      )
    );
    const disconnect = async (event) => {
      const button = event.currentTarget;
      if (!(await confirmAfterKeys("Stop reading Outlook? The mail CloseDesk copied stays here. Meetings read from your Outlook calendar are removed from CloseDesk's calendar (not from Outlook). Connecting again asks again."))) return;
      save("outlook", "/api/settings/outlook/disconnect", {}, button, { busyText: "Disconnecting…", after: () => (draft = null) });
    };
    return section(
      "outlook",
      "Sync inbox",
      "external",
      "Where your mail comes from. The drop folder always works; classic Outlook is connected.",
      dropFolder,
      h(
        "div",
        { class: "src-card on" },
        h("div", { class: "src-head" }, icon("mail", 16), b("Classic Outlook"), h("span", { class: "tag tag-ok" }, "Connected")),
        h(
          "div",
          { class: `set-banner ${closed ? "off" : o.last_error ? "error" : o.auto ? "on" : "off"}`, id: "set-outlook-banner" },
          h("span", { class: "dot", "aria-hidden": "true" }),
          h(
            "div",
            null,
            h("p", null, o.auto ? `Automatic: syncs when CloseDesk starts, then every ${o.interval} minutes while CloseDesk and Outlook are both open.` : "Manual: syncs when you click Sync now."),
            o.now && (closed || !o.last_error) ? h("p", { id: "set-outlook-now" }, o.now) : null,
            o.last_error && !closed ? h("p", { class: "set-banner-error" }, icon("alert", 14), h("span", null, `Last sync didn't work (${o.last_error_at}): ${o.last_error}`)) : null,
            h("p", { class: "set-help" }, o.last_sync ? `${o.last_error ? "Last sync that worked" : "Last sync"} ${o.last_sync}: ${o.last_result}.` : o.last_error ? "No sync has worked yet." : "Not synced yet.")
          )
        ),
        h("p", { class: "set-help" }, icon("ok", 14), " Read only: CloseDesk copies each email and its attachments into its own folder. Nothing in Outlook is moved, marked read, flagged, changed, deleted or sent."),
        facts([
          ["Outlook", o.account || "Not checked yet"],
          ["Copied so far", h("span", { id: "set-outlook-copied" }, plural(o.copied, "email"))],
          ["Connected", o.consented_label || "Before this version asked"],
        ]),
        h("label", { class: "set-check" }, calendar, h("span", { class: "set-check-text" }, b("Read my calendar too"), h("span", null, o.calendar ? (o.calendar_last ? `Meetings read ${o.calendar_last}. The two weeks ahead are read with every sync, the rest once an hour. Meeting notes aren't read.` : "Read with the next sync. Meeting notes aren't read.") : "Shows your meetings in CloseDesk's calendar, beside the mail about them. Only read; their notes aren't read."))),
        ...shared,
        actions(
          "outlook",
          h("button", { type: "button", id: "set-outlook-sync", class: "btn btn-primary btn-sm", disabled: running, onclick: taken(() => ctx.syncOutlook()) }, icon("refresh", 13), syncing ? "Syncing…" : "Sync now"),
          h("button", { type: "button", id: "set-outlook-disconnect", class: "btn btn-sm btn-quiet", onclick: disconnect }, "Disconnect")
        )
      ),
      microsoft,
      sortAgain(),
      h(
        "details",
        { class: "set-more", id: "set-outlook-more" },
        h("summary", null, "Advanced: folders, schedule, how far back"),
        h(
          "p",
          { class: "set-help" },
          "Each sync copies new mail, follows what changed in Outlook (read, flagged, moved), and removes CloseDesk's copy of mail you deleted in Outlook. Mail moved to a folder that isn't copied stays here. Your corrections and the fraud log are kept either way."
        ),
        form,
        graph
      )
    );
  }

  // The prompt before CloseDesk first reads Outlook: what it will do, that it only reads, and the calendar as its
  // own choice. Nothing is read until Connect.
  function askToConnect(opener) {
    const calendar = h("input", { type: "checkbox", id: "consent-calendar" }); // its own yes: never ticked for them
    const dialog = h(
      "dialog",
      { class: "consent", "aria-labelledby": "consent-title" },
      h("h2", { id: "consent-title" }, "Connect CloseDesk to Outlook?"),
      h("p", null, `CloseDesk will copy your mail and its attachments from classic Outlook on this computer (${copiedFolders()}, mail received in ${data.outlook.days === 365 ? "the last year" : `the last ${data.outlook.days} days`}), and keep them up to date while CloseDesk is open.`),
      h(
        "ul",
        { class: "consent-list" },
        h("li", null, icon("ok", 14), h("span", null, b("It only reads."), " Nothing in Outlook is changed, moved, marked read, flagged, deleted or sent.")),
        h("li", null, icon("ok", 14), h("span", null, "Everything stays on this computer.")),
        h("li", null, icon("info", 14), h("span", null, "Mail you delete in Outlook is removed from CloseDesk too; mail you move to a folder that isn't copied stays.")),
        h("li", null, icon("info", 14), h("span", null, "Outlook may ask whether to allow access: choose ", b("Allow"), "."))
      ),
      h("label", { class: "set-check" }, calendar, h("span", { class: "set-check-text" }, b("Read my calendar too"), h("span", null, "Meetings only (when, where, who), not their notes."))),
      h(
        "div",
        { class: "consent-actions" },
        h("button", { type: "button", class: "btn btn-sm", value: "cancel", onclick: () => dialog.close("cancel") }, "Cancel"),
        h("button", { type: "button", class: "btn btn-primary btn-sm", value: "connect", onclick: () => dialog.close("connect") }, "Connect")
      )
    );
    dialog.addEventListener("close", () => {
      const yes = dialog.returnValue === "connect";
      dialog.remove();
      if (yes) {
        save("outlook", "/api/settings/outlook/connect", { agreed: true, calendar: calendar.checked }, opener, {
          busyText: "Connecting…",
          after: (reply) => {
            // The run may be over already, or seen to end before this answer came: the next look takes the words away.
            if (reply.job) flash.untilDone = true;
          },
        });
      }
      else opener.focus();
    });
    document.body.append(dialog);
    dialog.showModal();
    // Cancel has the keys, as "Not now" does on the update question: Enter pressed twice on "Connect to Outlook"
    // mustn't agree to it.
    $("button[value=cancel]", dialog).focus();
  }

  function sample() {
    const s = data.sample;
    const load = (event) =>
      save("sample", "/api/settings/sample", {}, event.currentTarget, {
        busyText: "Loading…",
        // The whole mailbox changed: start the workspace again on Today, as the classic page goes to its dashboard.
        after: () => {
          keysAfterReload();
          setTimeout(() => location.assign("/app"), 600);
        },
      });
    return section(
      "sample",
      "Sample mailbox",
      "all",
      "",
      facts([["Mail now", `${plural(s.emails, "email")}${s.is_sample ? " (the sample mailbox)" : ""}`]]),
      s.can_load
        ? [
            h("p", null, "Load the built-in sample to see the dashboard before your own mail is in the folder. The first time you process your own mail, the sample is removed."),
            actions("sample", h("button", { type: "button", id: "set-sample-load", class: "btn btn-sm", onclick: load }, "Load sample mailbox")),
          ]
        : [
            h("p", { class: "set-help" }, "Your own mail is loaded, so the sample is switched off here: loading it would erase your mail."),
            status("sample"),
          ]
    );
  }

  function backups() {
    const kept = data.backups;
    if (!kept) return null; // CloseDesk was updated and not started again yet: the one running knows nothing of these
    // The zip is made first, so that what stops it is said here; then it is downloaded.
    const now = (event) => save("backups", "/api/backup", {}, event.currentTarget, { busyText: "Making the copy…", after: (reply) => saveFrom(reply.download) });
    return section(
      "backups",
      "Backups",
      "copy",
      "Once a day CloseDesk copies its database: your mail as filed, tasks, corrections and settings. If the database is ever damaged, CloseDesk says so and asks whether to put the newest copy back.",
      facts([["Last daily copy", kept.last || "none yet: the first is made once your own mail is in"], pathRow("Copies", kept.folder), ["Kept", `the newest ${kept.keep}, one a day`]]),
      // (Not twice: a backup that just failed says why beside its button.)
      kept.problem && !(flash && flash.id === "backups" && flash.tone === "error") ? h("p", { class: "set-status error" }, icon("alert", 14), h("span", null, kept.problem)) : null,
      h("p", { class: "set-help" }, "Mail held as possible payment fraud stays held in a copy. An email or conversation deleted since stays in the copies made before, until newer ones replace them."),
      h("p", null, b("Back up now"), " downloads one zip to keep somewhere else: the database, your settings file (", code(".env"), ", with any keys in it) and your AP cost codes. It holds your mail, so keep it where you would keep your mail. The emails and attachments as files are not in it. To keep those too, copy this folder to the same place, in File Explorer or Finder:"),
      h("p", null, h("span", { class: "set-path" }, code(data.folders.inbox))),
      actions("backups", h("button", { type: "button", id: "set-backups-now", class: "btn btn-sm", onclick: now }, icon("download", 14), "Back up now"))
    );
  }

  function about() {
    const a = data.about || {};
    // What it found stays when the page is drawn again (another change saved, a sync that ends).
    const list = h(
      "ul",
      { class: "set-checks", "aria-live": "polite" },
      (checks || []).map((item) =>
        // A note has the info sign and a problem the warning sign, so they differ by more than their colour.
        h("li", { class: `set-check is-${item.state}` }, icon(item.state === "ok" ? "check" : item.state === "note" ? "info" : "alert", 14), h("span", null, item.text, item.todo ? h("span", { class: "set-help" }, ` ${item.todo}`) : null))
      )
    );
    // The check the launcher runs on every start, asked for here: what is in order, and what to do about what isn't.
    const check = async (event) => {
      const button = event.currentTarget;
      if (document.activeElement === button) refocus = button.id;
      button.disabled = true;
      let found;
      try {
        found = (await getJSON("/api/settings/check")).checks;
      } catch (error) {
        found = [{ state: "problem", text: error.message }];
      }
      button.disabled = false;
      if (!ctx.isShown()) return;
      checks = found;
      draw();
      refocus = "";
    };
    return section(
      "about",
      "Version and check",
      "help",
      "",
      facts([["Version", a.version], ["Python", a.python], pathRow("Folder", a.folder)]),
      updateNotice(),
      h("p", { class: "set-help" }, "Every start checks the set-up and puts right what isn't; the same check runs here."),
      actions("about", h("button", { type: "button", id: "set-about-check", class: "btn btn-sm", onclick: check }, "Check the set-up")),
      list,
      shortcutOffer(a.shortcut)
    );
  }

  /** The CloseDesk shortcut (Windows: Desktop and Start menu; macOS: Applications), made again when asked: deleted,
      or CloseDesk's folder moved. Not on Linux. */
  function shortcutOffer(offer) {
    if (!offer || !offer.offered) return null;
    const add = (event) => save("shortcut", "/api/settings/shortcut", {}, event.currentTarget, { busyText: "Adding…" });
    return [
      h("p", { class: "set-help" }, offer.help),
      actions("shortcut", h("button", { type: "button", id: "set-about-shortcut", class: "btn btn-sm", onclick: add }, offer.label)),
    ];
  }

  /** Whether a newer CloseDesk is ready, with its Update button when a launcher started this one (it starts the
      new one), else how to update by hand; and what the daily check for one does. */
  function updateNotice() {
    const u = data.update || {};
    // Work the person asked for holds the update back (mail being processed, an answer, a backup), and ``waits`` says
    // which; what CloseDesk reads by itself doesn't.
    const busy = Boolean(u.waits);
    const update = async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      const line = $('[data-status="update"]', root);
      try {
        // The version this page shows: refused when CloseDesk was updated since (in another tab).
        const reply = await postJSON("/api/update", { commit: u.commit });
        ctx.updating(reply);
      } catch (error) {
        // Nothing answered: CloseDesk has stopped for an update another tab or window asked for. Said, and this page
        // loads again once CloseDesk is back.
        if (unanswered(error)) return ctx.updating({ message: u.elsewhere, commit: u.commit, run: "", whose: u.whose, other: u.other_here });
        button.disabled = false;
        if (line) replace(line, icon("alert", 14), h("span", null, error.message));
        if (line) line.className = "set-status error";
      }
    };
    const waits = busy ? h("span", { id: "set-update-waits" }, u.waits) : null;
    if (waits) offerOnceDone(waits);
    return h(
      "div",
      { class: "set-update", id: "set-update" },
      u.newer
        ? [
            h("div", { class: "set-banner on" }, h("span", { class: "dot", "aria-hidden": "true" }), h("div", null, h("p", null, h("b", null, u.message)))),
            u.launcher
              ? [
                  actions("update", h("button", { type: "button", class: "btn btn-sm btn-primary", onclick: update, disabled: busy }, "Update")),
                  h("p", { class: "set-help" }, "CloseDesk closes, fetches the newest version, and opens again by itself in a minute or two. Your mail and settings are kept. ", waits),
                ]
              : h("p", { class: "set-help" }, u.by_hand),
          ]
        : u.developer
          ? null
          : [u.current ? h("p", null, u.current) : null, h("p", { class: "set-help" }, u.later)],
      h("p", { class: "set-help" }, u.note)
    );
  }

  /** Update is offered again once what holds it back is done, on this page as it is: the page is drawn again after a
      mail run, not after an answer or a backup. */
  async function offerOnceDone(waits) {
    for (;;) {
      await new Promise((done) => setTimeout(done, 2000));
      if (!waits.isConnected) return;
      let found;
      try {
        found = await getJSON("/api/update/question");
      } catch (error) {
        continue; // tried again
      }
      if (!waits.isConnected) return;
      waits.textContent = found.busy ? found.busy_message : found.done_message;
      if (found.busy) continue;
      const button = $("#set-update .btn-primary", root);
      if (button) button.disabled = false;
      return;
    }
  }

  function keys() {
    return section("keys", "Keyboard", "help", "", h("dl", { class: "keys-list" }, SHORTCUTS.map(([combo, what]) => [h("dt", null, h("kbd", null, combo)), h("dd", null, what)])));
  }

  function classic() {
    return section("classic", "Classic view", "classic", "", h("p", null, "Every page of the classic dashboard still works, and links back here. ", h("a", { href: ctx.classicUrl() }, "Open the classic view"), "."));
  }

  /** The calendar: whether it is read, and the button that changes that. It comes with the mail from Outlook, and is a
      yes of its own (the box in Outlook's card is the same one). */
  function calendarSection() {
    // From the same answer as the button under it, so that the two never say different things.
    const line = (data.standing || []).find((one) => one.id === "calendar");
    const o = data.outlook;
    const set = (on, busyText) => (event) => save("calendar", "/api/settings/outlook/calendar", { on }, event.currentTarget, { busyText });
    let button = null;
    if (o.available && !o.consent) button = h("button", { type: "button", id: "set-calendar-connect", class: "btn btn-sm", onclick: connectOutlook }, "Connect to Outlook");
    else if (o.consent && !o.calendar) button = h("button", { type: "button", id: "set-calendar-on", class: "btn btn-primary btn-sm", onclick: set(true, "Connecting…") }, "Read my calendar too");
    else if (o.consent) button = h("button", { type: "button", id: "set-calendar-off", class: "btn btn-sm btn-quiet", onclick: set(false, "Stopping…") }, "Stop reading my calendar");
    return section(
      "calendar",
      "Calendar",
      "calendar",
      "Your meetings beside the mail about them. CloseDesk only reads them: when, where and who, not their notes.",
      line ? h("p", null, line.said) : null,
      actions("calendar", button, h("a", { class: "btn btn-sm btn-quiet", href: "/app/calendar", dataset: { nav: "" } }, "Open the calendar", icon("right", 14)))
    );
  }

  /** To Outlook's part of the page, where Connect asks first. */
  function connectOutlook() {
    goTo("set-outlook");
    const connect = $("#set-outlook-connect", root);
    if (connect) connect.click();
  }

  /* ---------- How things stand ---------- */

  /** The mail, the calendar, the model and the backups, a line each, with the one button a line needs. */
  function standingLines() {
    const kept = data.backups;
    const newer = data.update && data.update.newer;
    const lines = [...(ctx.standing() || data.standing || [])];
    if (newer) lines.push({ id: "about", label: "CloseDesk", state: "off", said: "A newer version is ready.", action: { id: "show", label: "Update…" } });
    if (kept) {
      lines.push(
        kept.problem
          ? { id: "backups", label: "Backups", state: "trouble", said: kept.problem, action: { id: "show", label: "Show me" } }
          : { id: "backups", label: "Backups", state: kept.last ? "on" : "off", said: kept.last ? `Last copy ${kept.last}. One is made every day.` : "The first copy is made once your own mail is in." }
      );
    }
    return lines;
  }

  const DOES = {
    connect: () => connectOutlook(),
    sync: () => ctx.syncOutlook(),
    "sign-in": () => signIn(),
    add: () => ctx.openSetting("mail-in"),
    model: () => pressModel(),
  };
  /** The model's button on top is the one beside its own line, pressed there, where what comes of it is said. */
  function pressModel() {
    const button = $("#set-model-do", live.box);
    const label = $("#set-standing-model", root)?.textContent;
    ctx.openSetting("model");
    if (root.contains(button) && !button.hidden && button.textContent === label) button.click();
  }
  /** To Microsoft 365's card, asking for a code there; one asked for already stays as it is. */
  function signIn() {
    goTo("set-outlook");
    const button = $("#set-graph-sign-in", root);
    if (button && data.graph_sign_in.state !== "waiting") button.click();
  }

  const GOES = { mail: "outlook" }; // the section a line is about, when it isn't the line's own name
  const SAYS = { on: "Fine", busy: "Under way", off: "Off", trouble: "Needs a look" };

  function standingCard() {
    return h(
      "section",
      { class: "card set-standing", id: "set-standing", "aria-label": "How things stand" },
      standingLines().map((line) =>
        h(
          "div",
          { class: `set-stand ${line.state}`, dataset: { stand: line.id } },
          h("span", { class: "set-stand-mark", role: "img", "aria-label": SAYS[line.state] }, line.state === "off" ? h("span", { class: "dot" }) : icon({ on: "ok", busy: "refresh", trouble: "alert" }[line.state], 16)),
          h("b", null, line.label),
          h("span", { class: "set-stand-said" }, line.said),
          line.action
            ? h("button", { type: "button", id: `set-standing-${line.id}`, class: "btn btn-sm", onclick: () => (DOES[line.action.id] || (() => ctx.openSetting(GOES[line.id] || line.id)))() }, line.action.label)
            : null
        )
      )
    );
  }

  /** Whether ``lines`` say more than how far a reading of Outlook is, which moves along in place (``outlookNow``). */
  function changedLines(lines) {
    const still = (rows) => JSON.stringify((rows || []).map((line) => (line.state === "busy" ? [line.id, line.state] : line)));
    return still(lines) !== still(data.standing);
  }

  /** The lines at the top as they stand now, on the page as it is. ``lines``: what the server says of them now; when
      that isn't what this page was drawn from (changed in another window), the page is asked for again. */
  function stand(lines = null) {
    const old = root && root.isConnected ? $("#set-standing", root) : null;
    if (!old || !data) return;
    if (lines && changedLines(lines)) load({ keepScroll: true });
    else if (lines) data.standing = lines;
    const fresh = standingCard();
    if (fresh.isEqualNode(old)) return;
    const focused = old.contains(document.activeElement) ? document.activeElement.id : "";
    old.replaceWith(fresh);
    if (focused) (document.getElementById(focused) || $("#set-outlook-title", root))?.focus({ preventScroll: true });
  }

  /* ---------- The page ---------- */

  function nav() {
    const link = (id, label) => h("a", { href: `#set-${id}`, class: "set-nav-link", dataset: { section: id } }, label);
    return h(
      "nav",
      { class: "set-nav", "aria-label": "Settings sections" },
      GROUPS.map(([key, name, items]) =>
        key === FOLDED
          ? h("div", { class: "set-nav-group" }, link(key, name), h("div", { class: "set-nav-folded", hidden: true }, items.map(([id, label]) => link(id, label))))
          : h("div", { class: "set-nav-group" }, h("span", { class: "set-nav-heading" }, name), items.map(([id, label]) => link(id, label)))
      )
    );
  }

  function page() {
    const group = ([key, name, items]) => {
      const body = items.map(([id]) => BUILDERS[id]());
      if (key !== FOLDED) return h("div", { class: "set-group", role: "group", "aria-labelledby": `set-group-${key}` }, h("h2", { class: "set-group-title", id: `set-group-${key}` }, name), body);
      return h(
        "details",
        {
          class: "set-group set-fold",
          id: `set-${key}`,
          ontoggle: (event) => {
            const folded = $(".set-nav-folded", node);
            if (folded) folded.hidden = !event.currentTarget.open;
          },
        },
        h("summary", null, h("h2", { class: "set-group-title" }, name), h("span", { class: "set-help" }, "Rarely needed: starting by itself, search by meaning, reading scans, context length, the sample mailbox, the keyboard and the classic view.")),
        body
      );
    };
    const main = h("div", { class: "set-main" }, standingCard(), GROUPS.map(group));
    const node = h(
      "div",
      { class: "page settings" },
      h("div", { class: "page-inner set-layout" }, h("header", { class: "set-head" }, h("h1", { class: "page-title" }, "Settings")), nav(), main)
    );
    // A control changed and not saved yet keeps its section as it is when the page is drawn again.
    const touched = (event) => {
      const sec = event.target.closest(".set-sec");
      const form = Object.keys(MODEL_FORMS).find((name) => event.target.closest(MODEL_FORMS[name]));
      if (event.target.closest("#set-model-opening")) return; // saved as it is ticked
      if (form) dirty.add(form);
      else if (sec && !ALWAYS_DRAWN.has(sec.id.slice(4))) dirty.add(sec.id.slice(4));
    };
    node.addEventListener("input", touched);
    node.addEventListener("change", touched);
    watchSections(node);
    return node;
  }

  const BUILDERS = {
    outlook,
    "mail-in": mailIn,
    teaching,
    "cost-codes": costCodes,
    profile,
    calendar: calendarSection,
    model: modelSection,
    appearance,
    timezone,
    backups,
    about,
    schedule,
    search,
    vision: visionSection,
    context,
    sample,
    keys,
    classic,
  };

  // The side list marks the section being read: the last one whose top is above a line a third of the way down
  // (marking the topmost one showing marked the one before it, scrolled nearly past).
  function watchSections(node) {
    if (observer) observer.disconnect();
    const links = new Map($$(".set-nav-link", node).map((link) => [`set-${link.dataset.section}`, link]));
    const mark = (id) => {
      for (const [key, link] of links) {
        link.classList.toggle("on", key === id);
        if (key !== id || !link.offsetParent) continue;
        // The side list scrolls by itself in a low window: the section being read stays in it.
        const list = $(".set-nav", node).getBoundingClientRect();
        const at = link.getBoundingClientRect();
        if (at.bottom > list.bottom) $(".set-nav", node).scrollTop += at.bottom - list.bottom + 12;
        else if (at.top < list.top) $(".set-nav", node).scrollTop -= list.top - at.top + 12;
      }
    };
    chosen = location.hash.slice(1);
    $(".set-nav", node).addEventListener("click", (event) => {
      const link = event.target.closest(".set-nav-link");
      if (link) mark((chosen = `set-${link.dataset.section}`));
    });
    const reading = () => {
      const line = window.innerHeight / 3;
      let id = "";
      const shown = $$(".set-sec", node).filter((sec) => sec.getClientRects().length); // not those folded away
      for (const sec of shown) if (sec.getBoundingClientRect().top <= line) id = sec.id;
      // The one just chosen is marked while it is where the page brought it: at the top, though a short card there has
      // the next one above the line too; or lower, near the end of the page, which can't bring it up to that line.
      const at = shown.find((sec) => sec.id === chosen)?.getBoundingClientRect();
      if (at && at.top >= 0 && at.top <= line) return chosen;
      if (at && node.getBoundingClientRect().bottom <= window.innerHeight + 60 && at.top < window.innerHeight * 0.8 && at.bottom > 0) return chosen;
      return id || ($(".set-sec", node) || { id: "" }).id;
    };
    if (links.has(location.hash.slice(1))) mark(location.hash.slice(1)); // opened at a section (#set-outlook)
    if (!("IntersectionObserver" in window)) return;
    observer = new IntersectionObserver(() => mark(reading()), { rootMargin: "-10% 0px -55% 0px", threshold: [0, 0.25, 0.5, 0.75, 1] });
    requestAnimationFrame(() => $$(".set-sec", node).forEach((sec) => observer.observe(sec)));
  }

  /** The job changed (polled by the workspace): move the index progress along in place, and read the page again
      when a job starts or ends (the Process and Index buttons, the counts). */
  function job(now) {
    if (!data || !ctx.isShown()) return;
    const running = now.state === "running";
    // A run that ended (a sync that didn't work ends before the page sees it running): the cards say what it did.
    const ended = !running && (now.finished_at || "") !== lastFinished;
    if (!running) lastFinished = now.finished_at || "";
    if (running !== wasRunning || ended || (!running && flash && flash.untilDone)) {
      wasRunning = running;
      // "Copying your mail now" is said until the copy is done.
      if (!running && flash && flash.untilDone) flash = null;
      // "Indexing started" is said until it ends, and an index that stopped says so here.
      if (!running && flash && flash.id === "search") flash = null;
      if (!running && now.state === "error" && now.about && now.about.kind === "index") flash = { id: "search", tone: "error", text: `Indexing stopped: ${now.error}` };
      return load({ keepScroll: true });
    }
    if (running && now.stage === "outlook" && $("#set-outlook-now")) outlookNow();
    const bar = running ? $("#set-index-progress") : null;
    if (!bar) return;
    $(".set-progress-label", bar).textContent = now.stage === "indexing" ? `Indexing${now.total ? ` · ${now.done} of ${now.total}` : ""}` : "Processing mail";
    const fill = $(".job-bar > span", bar);
    fill.className = now.total ? "" : "indeterminate";
    fill.style.width = now.total ? `${Math.round((100 * now.done) / now.total)}%` : "30%";
  }

  /** While Outlook is read (the first time, for many minutes): how far it is, moved along in place. */
  async function outlookNow() {
    if (askingOutlook) return;
    askingOutlook = true;
    try {
      const state = await getJSON("/api/setup/outlook");
      const line = $("#set-outlook-now");
      if (!data || !line || state.state !== "reading") return;
      data.outlook = { ...data.outlook, setup: state, now: state.said, copied: state.mail.read };
      line.textContent = state.said;
      $("#set-outlook-copied").textContent = plural(state.mail.read, "email");
    } catch {
      // the next look says it
    } finally {
      askingOutlook = false;
    }
  }

  return { open, goTo, redraw: () => draw(), stand, job };
}

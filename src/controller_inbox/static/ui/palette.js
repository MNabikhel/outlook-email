/* Ctrl/Cmd+K: jump to a view, find an email, run a command, or ask Ask CloseDesk. And the ? help sheet. */

import { h, icon, keepTabIn, replace } from "./dom.js";
import { getJSON } from "./api.js";
import { folded, hasWords, startsWords, typedWords } from "./lists.js";
import { FINDABLE } from "./settings_names.js";

const SHORTCUTS = [
  ["Moving", [["j", "Next in the list"], ["k", "Previous in the list"], ["Enter", "Open the selected email"], ["PageDown", "Scroll the open email"], ["PageUp", "Scroll it back"], ["u", "Back to the list"], ["Esc", "Close what's open"]]],
  ["Acting", [["e", "Mark done or review a payment warning"], ["l", "Put away until later"], ["r", "Draft a reply"], ["f", "Open its first file"], ["v", "All about the vendor"], ["z", "Undo the last one, then the one before"], ["c", "Show or hide Ask CloseDesk"], ["/", "Search"], ["Ctrl K", "Jump, find or ask"]]],
  ["Going", [["g t", "Today"], ["g m", "Calendar"], ["g i", "Important"], ["g n", "Informational"], ["g r", "Reference"], ["g a", "All mail"], ["g k", "Tasks"], ["g l", "Later"], ["g f", "Fraud check"], ["g c", "AP coding"], ["g b", "Bills to pay"], ["g e", "Month-end"], ["g d", "Digest"], ["g s", "Settings"]]],
  ["Calendar", [["d w m", "Day, week or month"], ["t", "Back to today"], ["← →", "Earlier or later"]]],
  ["Layout", [["[", "Collapse the side bar"], ["?", "This sheet"]]],
];

export function createOverlays({ overlay, commands, about, localMail, ask, openMail, openVendor, openSetting }) {
  let mode = "";
  let returnFocus = null;

  function show(panel, name) {
    returnFocus = document.activeElement;
    mode = name;
    replace(overlay, panel);
    overlay.hidden = false;
    overlay.onclick = (event) => {
      if (event.target === overlay) hide();
    };
  }

  function hide() {
    if (overlay.hidden) return false;
    overlay.hidden = true;
    replace(overlay);
    mode = "";
    if (returnFocus && document.contains(returnFocus)) returnFocus.focus({ preventScroll: true });
    return true;
  }

  /* ---------- Palette ---------- */

  function palette(initial = "") {
    const input = h("input", { type: "text", placeholder: "Find an email, a page or a setting, or ask a question", "aria-label": "Search or jump", autocomplete: "off", spellcheck: "false" });
    const list = h("ul", { class: "pal-list", role: "listbox", id: "pal-list" });
    input.setAttribute("aria-controls", "pal-list");
    const panel = h(
      "div",
      { class: "palette", role: "dialog", "aria-modal": "true", "aria-label": "Search or jump" },
      h("div", { class: "pal-input" }, icon("search", 16), input, h("kbd", null, "Esc")),
      list,
      h("div", { class: "pal-foot" }, h("span", null, h("kbd", null, "↑"), h("kbd", null, "↓"), " move"), h("span", null, h("kbd", null, "Enter"), " choose"), h("span", null, h("kbd", null, "Ctrl Enter"), " ask CloseDesk"))
    );
    let results = [];
    let index = 0;
    let remote = [];
    let vendors = []; // those the words typed name
    let remoteFor = ""; // the words they were found for
    let timer = 0;
    let controller = null;

    const matches = (text, words) => words.every((word) => text.includes(word));

    function compute() {
      const q = input.value.trim();
      const words = typedWords(q);
      const out = [];
      const asked = (cmd) => !words.length || matches(folded(`${cmd.label} ${cmd.keywords || ""}`), words);
      // The email that is open comes first: what can be done with it.
      const own = about().filter(asked);
      if (own.length) out.push({ group: "This email" }, ...own);
      const cmds = commands().filter(asked);
      if (cmds.length) out.push({ group: "Go to and do" }, ...cmds.slice(0, words.length ? 6 : 12));
      // A setting by its name or by what people call it; without words typed, Settings itself is on the list above.
      const settings = words.length ? FINDABLE.filter(([, label, others]) => matches(folded(`${label} ${others} settings`), words)) : [];
      const named = settings.map(([id, label]) => ({ label, hint: "Settings", icon: "settings", run: () => openSetting(id) }));
      if (named.length) out.push({ group: "Settings" }, ...named.slice(0, 5));
      const seen = new Set();
      const mail = [];
      const later = []; // the words typed are only in the middle of others
      // What was found for the words typed a moment ago stays only while it still matches what is typed now.
      const found = remoteFor === q ? remote : remote.filter((item) => hasWords(folded(`${item.subject} ${item.sender}`), words));
      for (const item of [...localMail(words), ...found]) {
        if (seen.has(item.id)) continue;
        seen.add(item.id);
        const from = [item.sender, item.amount_label, item.when].filter(Boolean).join(" · ");
        const starts = startsWords(folded(`${item.subject} ${item.sender} ${item.sender_email || ""}`), words);
        (starts ? mail : later).push({ label: item.subject, hint: from, icon: item.locked ? "lock" : "mail", run: () => openMail(item.id) });
      }
      mail.push(...later);
      // Always with where their mail is from: anyone can use a vendor's name.
      const known = vendors.filter((one) => hasWords(folded(`${one.name} ${one.key}`), words));
      if (words.length && known.length) out.push({ group: "Vendors" }, ...known.map((one) => ({ label: one.name, hint: one.where === one.name ? "" : one.where, icon: "bills", run: () => openVendor(one.key) })));
      if (words.length && mail.length) out.push({ group: "Emails" }, ...mail.slice(0, 8));
      if (q) out.push({ group: "Ask CloseDesk" }, { label: `Ask: ${q}`, icon: "chat", hint: "Ctrl Enter", run: () => ask(q), ask: true });
      results = out;
      const choices = results.filter((r) => !r.group);
      index = Math.min(index, Math.max(0, choices.length - 1));
      draw();
    }

    function draw() {
      let n = -1;
      replace(
        list,
        results.length
          ? results.map((r) => {
              if (r.group) return h("li", { class: "pal-group", role: "presentation" }, r.group);
              n += 1;
              const mine = n;
              return h(
                "li",
                {
                  class: `pal-item${mine === index ? " on" : ""}`,
                  role: "option",
                  id: `pal-${mine}`,
                  "aria-selected": String(mine === index),
                  onmousemove: () => {
                    if (index !== mine) {
                      index = mine;
                      draw();
                    }
                  },
                  onclick: () => choose(mine),
                },
                icon(r.icon || "right", 15),
                h("span", { class: "pal-label" }, r.label),
                r.hint ? h("span", { class: "pal-hint" }, r.hint) : null,
                r.keys ? h("span", { class: "pal-keys" }, r.keys.split(" ").map((key, i) => [i ? " " : "", h("kbd", null, key)])) : null
              );
            })
          : h("li", { class: "pal-empty" }, "Nothing matches. Press Enter to ask CloseDesk.")
      );
      input.setAttribute("aria-activedescendant", `pal-${index}`);
      const on = list.querySelector(".pal-item.on");
      if (on) on.scrollIntoView({ block: "nearest" });
    }

    function choose(i) {
      const choices = results.filter((r) => !r.group);
      const picked = choices[i];
      const q = input.value.trim();
      hide();
      if (picked) picked.run();
      else if (q) ask(q);
    }

    async function search(q) {
      clearTimeout(timer);
      if (controller) controller.abort();
      controller = new AbortController();
      try {
        const asked = { signal: controller.signal };
        const [data, named] = await Promise.all([getJSON(`/api/mail?q=${encodeURIComponent(q)}&order=starts&limit=8`, asked), getJSON(`/api/vendors?q=${encodeURIComponent(q)}`, asked).catch(() => ({ items: [] }))]);
        if (input.value.trim() !== q) return;
        vendors = named.items;
        remote = data.items;
        remoteFor = q;
        compute();
      } catch (error) {
        /* typing on, or the search failed: local matches stay */
      }
    }

    input.addEventListener("input", () => {
      index = 0;
      clearTimeout(timer);
      const q = input.value.trim();
      if (q.length < 2) {
        if (controller) controller.abort();
        remote = [];
        vendors = [];
        remoteFor = "";
      }
      compute();
      if (q.length >= 2) timer = setTimeout(() => search(q), 180);
    });

    /** Enter: what is chosen. Pressed before the mail has been searched, with only "Ask" to choose, it waits for the
        search: a name typed quickly opens its email, as it does typed slowly. */
    async function enter() {
      const picked = results.filter((r) => !r.group)[index];
      const q = input.value.trim();
      if ((!picked || picked.ask) && index === 0 && q.length >= 2 && remoteFor !== q) {
        await search(q);
        if (!input.isConnected || input.value.trim() !== q) return;
      }
      choose(index);
    }
    input.addEventListener("keydown", (event) => {
      // The palette owns these keys while it is open; the page's own shortcuts never see them.
      event.stopPropagation();
      const count = results.filter((r) => !r.group).length;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        hide();
      } else if (event.key === "ArrowDown") {
        event.preventDefault();
        index = count ? (index + 1) % count : 0;
        draw();
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        index = count ? (index - 1 + count) % count : 0;
        draw();
      } else if (event.key === "Enter") {
        event.preventDefault();
        if (event.ctrlKey || event.metaKey) {
          const q = input.value.trim();
          hide();
          if (q) ask(q);
        } else enter();
      } else if (event.key === "Escape") {
        event.preventDefault();
        hide();
      } else if (event.key === "Tab") {
        event.preventDefault();
      }
    });
    show(panel, "palette");
    input.value = initial;
    compute();
    input.focus();
  }

  /* ---------- Help ---------- */

  function help() {
    const closeBtn = h("button", { type: "button", class: "icon-btn", "aria-label": "Close", onclick: () => hide() }, icon("x"));
    const panel = h(
      "div",
      { class: "help", role: "dialog", "aria-modal": "true", "aria-label": "Keyboard shortcuts" },
      h("div", { class: "help-head" }, h("h2", null, "Keyboard shortcuts"), closeBtn),
      h(
        "div",
        // Scrolls in a short window: reached with Tab, so that the arrow keys and Page Down can.
        { class: "help-cols", tabindex: "0", role: "group", "aria-label": "The shortcuts" },
        SHORTCUTS.map(([title, rows]) =>
          h("section", null, h("h3", null, title), h("dl", null, rows.map(([keys, what]) => [h("dt", null, keys.split(" ").map((key) => h("kbd", null, key))), h("dd", null, what)])))
        )
      )
    );
    panel.addEventListener("keydown", (event) => {
      event.stopPropagation();
      if (event.key === "Tab") keepTabIn(panel, event);
      if (event.key === "Escape" || event.key === "?") {
        event.preventDefault();
        hide();
      }
    });
    show(panel, "help");
    closeBtn.focus();
  }

  /* ---------- Later ---------- */

  /** The days an email can be put away until (``data``, from the server); ``pick`` is given the one chosen, and calls
      ``saved`` once it is saved. Until then the dialog stays, so a day that couldn't be saved is still there. */
  function later(data, pick) {
    let saving = false;
    const choose = async (until) => {
      if (saving) return;
      saving = true;
      day.value = until;
      await pick(until, () => panel.isConnected && hide());
      saving = false;
    };
    const day = h("input", { type: "date", min: data.first, max: data.last, required: true, "aria-label": "Another day" });
    const buttons = data.choices.map((choice, i) =>
      h("button", { type: "button", class: "later-choice", onclick: () => choose(choice.until) }, h("kbd", null, String(i + 1)), h("span", null, choice.label), h("small", null, choice.day))
    );
    const panel = h(
      "div",
      { class: "help later-panel", role: "dialog", "aria-modal": "true", "aria-label": "Put away until" },
      h("div", { class: "help-head" }, h("div", null, h("h2", null, "Put away until"), h("p", { class: "later-subject" }, data.subject)), h("button", { type: "button", class: "icon-btn", "aria-label": "Close", onclick: () => hide() }, icon("x"))),
      h("div", { class: "later-choices" }, buttons),
      h(
        "form",
        { class: "later-day", onsubmit: (event) => { event.preventDefault(); if (day.value) choose(day.value); } },
        day,
        h("button", { type: "submit", class: "btn btn-sm" }, "Put away until that day")
      ),
      h("p", { class: "later-help" }, "It leaves Today and its folder until then, and is back on Today by itself that morning.")
    );
    panel.addEventListener("keydown", (event) => {
      event.stopPropagation();
      if (event.key === "Escape") {
        event.preventDefault();
        return hide();
      }
      if (event.key === "Tab") return keepTabIn(panel, event);
      if (event.target === day) return;
      const at = buttons.indexOf(document.activeElement);
      const step = { ArrowDown: 1, j: 1, ArrowUp: -1, k: -1 }[event.key];
      if (step) {
        event.preventDefault();
        buttons[(Math.max(at, step > 0 ? -1 : 0) + step + buttons.length) % buttons.length].focus();
      } else if (data.choices[Number(event.key) - 1]) {
        event.preventDefault();
        choose(data.choices[Number(event.key) - 1].until);
      }
    });
    show(panel, "later");
    buttons[0].focus();
  }

  return { palette, help, later, hide, mode: () => mode, isOpen: () => !overlay.hidden };
}

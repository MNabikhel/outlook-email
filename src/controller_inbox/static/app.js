(() => {
  "use strict";

  const JSON_HEADERS = { "Content-Type": "application/json", "X-CloseDesk": "1" };
  const MAIL_PATH = /^\/inbox\/([^/?#]+)$/;
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  const escapeHtml = (text) =>
    String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  /* One line at the bottom of the page, gone after ``ms``. With ``undo`` it has a button that takes back what it says,
     and one to put it away: it stays while the pointer or the keyboard is on it. With ``show`` that button is Show. */
  function toast(message, ms = 3500, undo = null, show = null) {
    const box = $("#toast");
    if (!box) return;
    const go = () => (box.hidden = true);
    const wait = (time) => {
      clearTimeout(toast.timer);
      toast.timer = setTimeout(go, time);
    };
    const said = document.createElement("span");
    said.textContent = said.title = message;
    box.replaceChildren(said);
    const acts = undo || show;
    if (acts) {
      const button = (words, label, act) => {
        const el = document.createElement("button");
        el.type = "button";
        el.textContent = words;
        if (label) el.setAttribute("aria-label", label);
        el.addEventListener("click", () => (go(), act()));
        return el;
      };
      // z presses it too (below), and it says so.
      const taken = button(undo ? "Undo " : "Show", "", acts);
      if (undo) {
        const key = document.createElement("kbd");
        key.textContent = "z";
        key.setAttribute("aria-hidden", "true");
        taken.setAttribute("aria-keyshortcuts", "z");
        taken.append(key);
      }
      box.append(taken, button("×", "Dismiss", () => {}));
    }
    box.onpointerenter = box.onfocusin = acts && (() => clearTimeout(toast.timer));
    box.onpointerleave = box.onfocusout = acts && (() => wait(3000));
    box.hidden = false;
    wait(ms);
  }

  /* Times on screen use the zone chosen in Setup, not the browser's. */
  const displayZone = document.body.dataset.tz || undefined;

  function zoneParts(when, zone = displayZone) {
    const parts = {};
    new Intl.DateTimeFormat("en-US", {
      timeZone: zone,
      weekday: "short",
      month: "short",
      day: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    })
      .formatToParts(when)
      .forEach((part) => (parts[part.type] = part.value));
    return parts;
  }

  function zoneDay(when, zone = displayZone) {
    const p = zoneParts(when, zone);
    return Date.UTC(Number(p.year), new Date(`${p.month} 1, 2000`).getMonth(), Number(p.day));
  }

  const isTyping = (target) => shared().isTyping(target);

  // What a button says when CloseDesk doesn't answer at all, instead of the browser's own words ("Failed to fetch").
  const NOT_ANSWERING = "CloseDesk isn't answering. If it has closed, double-click CloseDesk to start it again.";

  /* ---------- The notice, and the place on the page ---------- */

  const shell = $(".shell");
  const main = $(".main");

  /* What an action did ("Category corrected…") is said once: the notice's name goes from the address, so a reload, Back
     or the next action doesn't say it again. */
  const SAID = ["notice", "closed", "bills", "call", "last", "take", "which"];
  const address = new URLSearchParams(location.search);
  const noticed = address.get("notice");
  const closed = Number(address.get("closed")) || 0; // tasks done with their email
  const billsOff = Number(address.get("bills")) || 0; // and its bills, off Bills to pay
  const callLeft = address.get("call") === "1"; // the call to make before paying is still open
  // What ticking a task did when it was its email's last (static/ui/main.js says the same).
  const LAST = {
    email: "It was the last task, so the email is done too",
    bill: "Its bill stays in Bills to pay until you mark it done there",
    held: "The email is still held as possible payment fraud",
  }[address.get("last")] || "";
  if (SAID.some((name) => address.has(name))) {
    const query = location.search.slice(1).split("&").filter((part) => !SAID.includes(part.split("=")[0])).join("&");
    history.replaceState(history.state, "", location.pathname + (query ? `?${query}` : "") + location.hash);
  }
  const forgetNotice = () => {
    const said = document.body.dataset.said;
    if (said) $$(".notice").forEach((el) => el.textContent.trim() === said && el.remove());
  };

  /* A form sent from the middle of a long list (Done, Later, a category or cost code from the preview) comes back to the
     same place in it, with the groups that were open still open. A form's address also names the row to come back to,
     which is as near as it gets without this script. */
  const PLACE_KEY = "closedesk-place";
  const PLACES_KEY = "closedesk-places";
  const here = () => location.pathname + location.search;
  const arrived = performance.getEntriesByType("navigation")[0] || {};
  const placeNow = () => ({ at: here(), main: main.scrollTop, page: window.scrollY, open: $$("details[id][open]", main).map((part) => part.id) });

  function goTo(place, lower = 0) {
    for (const id of place.open || []) {
      const part = document.getElementById(id);
      if (part) part.open = true;
    }
    main.scrollTop = place.main && place.main + lower;
    window.scrollTo(0, place.page && place.page + lower);
  }

  // Where the pointer sent the form: the page it comes back to leaves the second click of a double-click alone (base.html).
  let pointer = {};
  document.addEventListener("click", (event) => (pointer = event.detail ? { x: event.clientX, y: event.clientY } : {}), true);

  // One row of Bills to pay: the notice its page says without this script, and what is said here instead, with an Undo.
  const BILL_SAID = { done: "bill-done", not_bill: "bill-off", "": "bill-back" };

  /* What Done marked (or Undo and Reopen put back), as its row names it, and the address that takes a Done back. */
  function doneBy(form, action, button) {
    const [, item, how] = action.pathname.match(/^(\/(?:inbox|actions|bills)\/[^/]+)\/(done|complete|reopen|mark|later)$/) || [];
    const row = form.closest("tr, li");
    const named = row ? $(".subj, .focus-top a, strong", row) : $("h2", form.closest(".preview, .detail") || main);
    const what = form.dataset.what || named?.textContent.trim();
    // "Close this copy" and "keep the other" mark this email done: taken back as Done is. Not the answer that closes the
    // other emails, which this Undo wouldn't open again.
    const copy = action.pathname.match(/^(\/inbox\/[^/]+)\/copy$/);
    if (copy && what) return ["same", "other"].includes(button?.value) ? { what, copy: true, undo: `${copy[1]}/done?undo=1` } : null;
    if (!item || !what) return null;
    if (how === "mark") {
      const mark = (button?.name === "mark" ? button : form.elements.mark)?.value || "";
      return { what, mark, undo: mark && `${item}/mark`, bill: form.elements.bill.value };
    }
    if (how === "later") {
      const day = button?.querySelector("small")?.textContent.trim() || form.elements.until?.value || "";
      return { what, later: true, day, undo: `${item}/later`, undone: Boolean(form.elements.undo) };
    }
    const back = how === "reopen" || action.searchParams.has("undo");
    return { what, undo: back ? "" : how === "done" ? `${item}/done?undo=1` : `${item}/reopen` };
  }

  /* Sent from the keys (Enter, or a screen reader's press), the page it comes back to gives them on: to the same button
     of the next row, or back to the row an Undo restored. After a fraud answer, to what is said about it, never to
     another button: a second Enter would release another held email. */
  const ROW_ACTION = /^\/(?:inbox|actions|bills)\/([^/]+)\/(done|complete|reopen|mark|later)$/;
  const actionOf = (form) => new URL(form.getAttribute("action") || "", location.href).pathname;
  const sameButtons = (kind, mark, inRow) =>
    $$(kind === "later" ? "details.later > summary" : "form button", main).filter((button) => {
      const form = kind === "later" ? $("form", button.parentElement) : button.closest("form");
      const [, , how] = actionOf(form).match(ROW_ACTION) || [];
      const shut = button.closest("[hidden], details:not([open]) > :not(summary)"); // out of sight
      if (!how || shut || Boolean(button.closest("tr, li")) !== inRow) return false;
      return (how === "complete" ? "done" : how) === kind && (kind !== "mark" || button.value === mark);
    });

  /* The same form on the page that comes back: where it goes, and the hidden values that say which row it is (not
     the note it started from, which a save changes). */
  const formSaid = (form) => [actionOf(form), ...$$("input[type='hidden']", form).filter((field) => !["next", "was"].includes(field.name)).map((field) => `${field.name}=${field.value}`)].join(" ");
  const buttonsOf = (form) => $$("button, input[type='submit']", form);

  function keysAfter(form, action, button) {
    // A form that takes something away names where the keys go: to its Undo, and from that back to where it was.
    if (form.dataset.keys) return { to: form.dataset.keys };
    if (/\/fraud(\/|$)|\/correct$/.test(action.pathname)) return { say: true };
    // Buttons that change the whole page (the sample, new mail, today's digest, the cost codes): to what it says, else its heading.
    // Loading the sample comes back on the dashboard, also when it was pressed in Settings.
    if (/^\/(demo\/reload|process|digest\/rebuild|coding\/check)$/.test(action.pathname)) return { say: true, anywhere: true };
    const [, item, how] = action.pathname.match(ROW_ACTION) || [];
    // Any other form (a setting, a month-end tick or note): back to what sent it. Paying and statement rows see to
    // their own (KEYS_AT).
    if (!item) return action.pathname === "/bills/pay" || /\/statement$/.test(action.pathname) || form.hidden ? null : { same: formSaid(form), at: buttonsOf(form).indexOf(button) };
    if (form.hidden) return { item }; // an Undo from the message
    const later = button?.closest("details.later");
    const tableRow = button?.closest("tbody tr[data-email]");
    // Put back and Bring back now take their own button away. The row's other buttons would act on a second Enter, so
    // the keys go to a row's link: the restored bill's, or in Later the next email's.
    if (how === "mark" && button?.value === "" && tableRow) return { restored: form.elements.bill.value, item };
    if (how === "later" && !later && tableRow && !form.elements.until) return { back: item, at: $$("tbody tr[data-email]", main).indexOf(tableRow) };
    const kind = later ? "later" : how === "complete" ? "done" : how;
    const control = later ? $("summary", later) : button;
    const mark = button?.value;
    const inRow = Boolean(control?.closest("tr, li"));
    const row = (action.searchParams.get("next") || "").split("#")[1];
    return { kind, mark, inRow, row, at: sameButtons(kind, mark, inRow).indexOf(control) };
  }

  function giveKeys({ say, same, item, row, kind, mark, inRow, at, restored, back, to: named }) {
    let to = null;
    if (named) to = $(named, main);
    else if (restored !== undefined) {
      const form = $$("tbody form", main).find((one) => actionOf(one).includes(`/${item}/`) && one.elements.bill?.value === restored);
      const there = form?.closest("tr");
      for (let part = there?.closest("details"); part; part = part.parentElement.closest("details")) part.open = true;
      to = there && $("a.subj", there);
    } else if (back) {
      const rows = $$("tbody tr[data-email]", main);
      const there = rows.find((one) => one.dataset.email === back) || rows[Math.min(at, rows.length - 1)];
      to = there && $("a.subj", there);
    } else if (same) {
      const form = $$("form", main).find((one) => !one.hidden && formSaid(one) === same);
      to = form && buttonsOf(form)[Math.max(0, at)];
      // In a part that is shut again (a note): its heading.
      const shut = to?.closest("details:not([open])");
      if (shut) to = $("summary", shut);
      // What happened is read with it.
      const notice = $(".main > .notice");
      if (to && notice) {
        notice.id ||= "what-happened";
        to.setAttribute("aria-describedby", notice.id);
      }
    } else if (say) to = $("#fraud .notice", main) || $(".main > .notice") || $("#fraud h3", main);
    else if (item) {
      const form = $$("form", main).find((one) => !one.hidden && actionOf(one).includes(`/${item}/`));
      const later = form?.closest("details.later");
      to = form && (later ? $("summary", later) : $("button", form));
    } else {
      const list = sameButtons(kind, mark, inRow);
      const beside = row && document.getElementById(row);
      const there = beside && (list.find((button) => beside.contains(button)) || $("button, a.review-warning", beside));
      to = there || (at >= 0 && list[Math.min(at, list.length - 1)]);
    }
    to = to || $("h1", main);
    if (!to.matches("button, a, summary")) to.tabIndex = -1;
    to.focus();
  }

  // A key held down on a button presses it once, not again on each row that takes its place.
  document.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.repeat && event.target.closest?.("button, summary")) event.preventDefault();
  }, true);

  $(".skip")?.addEventListener("click", (event) => {
    event.preventDefault(); // no "#main" left in the address
    main.focus();
  });

  function keepPlace(event) {
    const form = event.target;
    if (event.defaultPrevented || !main || form.getAttribute("method") !== "post") return;
    const action = new URL(form.getAttribute("action") || "", location.href);
    try {
      sessionStorage.setItem(PLACE_KEY, JSON.stringify({ ...placeNow(), ...pointer, done: doneBy(form, action, event.submitter), keys: "x" in pointer ? null : keysAfter(form, action, event.submitter) }));
    } catch (error) {
      return; // no storage here: the row in the form's address does
    }
    const [back, row] = (action.searchParams.get("next") || "").split("#");
    if (!row || back !== here()) return;
    action.searchParams.set("next", back);
    form.setAttribute("action", action.pathname + action.search);
  }

  /* "Put away until Mon Sep 28: <subject>", or brought back, with an Undo that makes it as it was. */
  function sayLater({ what, day, undo }) {
    const typed = /^\d{4}-\d{2}-\d{2}$/.test(day); // another day, from the calendar
    const until = typed ? new Date(`${day}T12:00`).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", ...(day.slice(0, 4) !== (document.body.dataset.day || "").slice(0, 4) && { year: "numeric" }) }).replace(",", "") : day;
    const said = noticed === "later-back" ? `It is back: ${what}` : `Put away until ${until}${noticed === "later-past-due" ? ", which is after it is due" : ""}: ${what}`;
    toast(said, 8000, () => sendUndo(undo, what, [["undo", noticed === "later-back" ? "back" : "away"], ["next", here()]]));
  }

  /* The form an Undo sends. */
  function sendUndo(address, what, fields = []) {
    const form = document.createElement("form");
    form.method = "post";
    form.action = address;
    for (const [name, value] of fields) {
      const field = document.createElement("input");
      Object.assign(field, { type: "hidden", name, value });
      form.append(field);
    }
    form.dataset.what = what;
    form.hidden = true;
    document.body.append(form);
    form.requestSubmit();
  }

  /* "Marked done: <subject>", with Undo for a few seconds: a slip on the wrong row is put back from where it was made. */
  function sayDone({ what, undo, mark, bill }) {
    if (!undo) return toast(`Put back: ${what}`);
    const tasks = closed ? `, with its ${closed === 1 ? "open task" : `${closed} open tasks`}` : "";
    const off = billsOff ? `Its ${billsOff === 1 ? "bill is" : `${billsOff} bills are`} off Bills to pay too` : "";
    // A task that ends in "?" or "!" needs no full stop before what follows (static/ui/main.js: stop).
    const said = [`Marked done${tasks}: ${what}`, callLeft && "The call to make before paying stays in Tasks", LAST, off].filter(Boolean).reduce((all, next) => `${all}${/[.?!…]$/.test(all) ? "" : "."} ${next}`);
    toast(mark === "not_bill" ? `Taken off, not a bill: ${what}` : said, 8000, () =>
      sendUndo(`${undo}${undo.includes("?") ? "&" : "?"}next=${encodeURIComponent(here())}`, what, mark ? [["bill", bill], ["mark", ""]] : [])
    );
  }

  function backToPlace() {
    let place = null;
    try {
      place = JSON.parse(sessionStorage.getItem(PLACE_KEY));
      sessionStorage.removeItem(PLACE_KEY); // for the page after the form only
    } catch (error) {
      return;
    }
    if (!place || !main) return;
    // Once the page is up and has gone to what its address names.
    if (place.keys && arrived.redirectCount && (place.keys.anywhere || place.at.split("?")[0] === location.pathname)) window.addEventListener("load", () => setTimeout(() => giveKeys(place.keys)));
    // Only on the page the form's answer sent the browser to: a form CloseDesk never got did nothing.
    const aBill = Boolean(place.done) && place.done.mark !== undefined && noticed === BILL_SAID[place.done.mark];
    // Put away, or back; not what an Undo made of it, nor a day that was refused.
    const putAway = Boolean(place.done?.later) && !place.done.undone && ["later-away", "later-past-due", "later-back"].includes(noticed);
    if (putAway && arrived.redirectCount) sayLater(place.done);
    else if (place.done && !place.done.later && !place.done.copy && arrived.redirectCount && (!noticed || aBill)) sayDone(place.done);
    const closedCopy = Boolean(place.done?.copy) && noticed === "copy-closed" && arrived.redirectCount;
    if (closedCopy) toast(document.body.dataset.said, 8000, () => sendUndo(`${place.done.undo}&next=${encodeURIComponent(here())}`, place.done.what));
    if (aBill || putAway || closedCopy) forgetNotice(); // said once, with its name
    // An address that points at a part of this page goes there: what happened is said in it.
    if (place.at !== here() || document.getElementById(decodeURIComponent(location.hash.slice(1)))) return;
    const said = noticed && !aBill && !putAway && !closedCopy && document.body.dataset.said;
    const notice = said && $$(".main > .notice").find((el) => el.textContent.trim() === said);
    // The notice at the top of the page pushes the rest down by its own height.
    let after = notice?.nextElementSibling;
    if (after?.matches(".take-back")) after = after.nextElementSibling;
    goTo(place, notice ? after.offsetTop - notice.offsetTop : 0);
    // Out of sight: said where it can be seen, with the Undo the page offers beside it.
    const back = $(".take-back", main);
    if (said && !(notice && notice.getBoundingClientRect().top >= 0)) toast(said, Math.max(back ? 8000 : 6000, said.length * 60), back && (() => back.requestSubmit($("button", back))));
  }
  backToPlace();

  /* Month-end: what is typed in a note and not saved stays when the page is loaded again (a tick, another row's note,
     the new day's link, a save that was refused). */
  const NOTES_KEY = "closedesk-month-notes";
  const noteForms = $$(".month-noting form");
  const fieldOf = (form, name) => form.elements.namedItem(name);
  const asKept = (text) => text.replace(/\r/g, "").trim();
  const typedNotes = () => noteForms.filter((form) => $("textarea", form).value !== $("textarea", form).defaultValue);
  const month = $(".month-nav")?.dataset.month;
  if (month) {
    let sent = null;
    let kept = {};
    try {
      kept = JSON.parse(sessionStorage.getItem(NOTES_KEY)) || {};
    } catch (error) {
      /* no storage here */
    }
    for (const form of noteForms) {
      const note = kept[month]?.[fieldOf(form, "item").value];
      const area = $("textarea", form);
      if (!note || asKept(note.words) === asKept(area.value)) continue;
      area.value = note.words;
      // Not sent yet: it is still written over the note it started from. Sent and come back: the note there now is seen.
      if (!note.sent) fieldOf(form, "was").value = note.was;
      for (let fold = form.closest("details"); fold; fold = fold.parentElement.closest("details")) fold.open = true;
    }
    // A note whose row has gone from the page: its words are shown, to copy or throw away.
    const on = new Set(noteForms.map((form) => fieldOf(form, "item").value));
    for (const [item, note] of Object.entries(kept[month] || {})) {
      if (on.has(item)) continue;
      const lost = document.createElement("p");
      lost.className = "notice";
      lost.id = "month-lost";
      lost.textContent = `This note wasn't saved, as its row isn't on the page any more: ${note.words} `;
      const away = document.createElement("button");
      Object.assign(away, { type: "button", className: "tiny ghost", textContent: "Throw it away" });
      away.addEventListener("click", () => {
        delete kept[month][item];
        lost.remove();
        toast("Note thrown away.", 10000, () => {
          kept[month][item] = note;
          $(".main .top").after(lost);
          away.focus({ preventScroll: true });
        });
      });
      lost.append(away);
      $(".main .top").after(lost);
    }
    document.addEventListener("submit", (event) => (sent = event.target));
    window.addEventListener("pagehide", () => {
      const now = Object.fromEntries(typedNotes().map((form) => [fieldOf(form, "item").value, { words: $("textarea", form).value, was: fieldOf(form, "was").value, sent: form === sent }]));
      // A note whose row isn't on this page is kept until it is thrown away.
      for (const [item, note] of Object.entries(kept[month] || {})) if (!on.has(item)) now[item] = note;
      try {
        sessionStorage.setItem(NOTES_KEY, JSON.stringify({ ...kept, [month]: now }));
      } catch (error) {
        /* no storage here */
      }
    });
  }

  /* Back (from an email's full page, say) and Reload come back to where the page was left. The browser does that by
     itself only where the window scrolls; on a wide one the list scrolls inside it. */
  const keptPlaces = () => {
    try {
      return JSON.parse(sessionStorage.getItem(PLACES_KEY)) || [];
    } catch (error) {
      return [];
    }
  };
  if (main) {
    const left = ["back_forward", "reload"].includes(arrived.type) && keptPlaces().find((place) => place.at === here());
    if (left) goTo(left);
    window.addEventListener("pagehide", () => {
      try {
        sessionStorage.setItem(PLACES_KEY, JSON.stringify([placeNow(), ...keptPlaces().filter((place) => place.at !== here())].slice(0, 40)));
      } catch (error) {
        /* no storage here: Back starts at the top */
      }
    });
  }

  /* Whether the page is being used: an email's preview or the chat is open, an answer is being written, or something is
     typed or chosen and not sent. It isn't loaded again by itself then (_job.html, settings.html). */
  function changed(field) {
    if (field.disabled || ["hidden", "submit", "button", "reset"].includes(field.type)) return false;
    if (field.type === "checkbox" || field.type === "radio") return field.checked !== field.defaultChecked;
    if (field.type === "file") return field.files.length > 0;
    if (field.tagName !== "SELECT") return field.value !== field.defaultValue;
    const options = Array.from(field.options);
    return field.selectedIndex !== Math.max(0, options.findIndex((option) => option.defaultSelected));
  }

  function inUse() {
    if (busy || (drawer && !drawer.hidden) || (chat && !chat.hidden)) return true;
    if ($("details.later[open], dialog[open]") || isTyping(document.activeElement)) return true;
    return $$("input, select, textarea").some(changed);
  }
  window.CloseDeskPage = { inUse };

  /* ---------- Email preview panel ---------- */

  const drawer = $("#drawer");
  const drawerBody = $("#drawer .drawer-body");
  const backdrop = $("#drawer-backdrop");
  let openId = null;
  let returnFocus = null;

  function mailIdFromLink(link) {
    if (!link || link.target === "_blank" || link.hasAttribute("download") || link.hasAttribute("data-full")) return null;
    if (link.closest(".drawer-bar")) return null;
    const url = new URL(link.getAttribute("href") || "", location.href);
    if (url.origin !== location.origin) return null;
    if (url.hash && url.pathname === location.pathname) return null; // a part of this page ("Wrong?")
    const match = url.pathname.match(MAIL_PATH);
    return match ? decodeURIComponent(match[1]) : null;
  }

  function markOpen(id) {
    $$(".is-open").forEach((el) => el.classList.remove("is-open"));
    if (!id) return;
    $$("[data-email]").forEach((el) => {
      if (el.dataset.email === id) el.classList.add("is-open");
    });
  }

  async function openPreview(id, trigger) {
    if (!drawer) {
      location.href = "/inbox/" + encodeURIComponent(id);
      return;
    }
    if (!drawer.contains(trigger)) returnFocus = trigger || document.activeElement;
    openId = id;
    if (chat && !chat.hidden) fitStarters();
    drawer.hidden = false;
    // Keep Ask beside the email it will use. The preview covers the page header.
    $(".drawer-close", drawer).before(chatToggle);
    backdrop.hidden = false;
    // The page behind is out of reach of the keyboard too, as it is of the mouse; the chat beside the preview isn't.
    if (shell) shell.inert = true;
    if (!chat?.contains(document.activeElement)) $(".drawer-close", drawer).focus({ preventScroll: true });
    document.body.classList.add("drawer-open");
    $(".drawer-full", drawer).href = "/inbox/" + encodeURIComponent(id);
    drawerBody.innerHTML = '<p class="muted">Opening…</p>';
    markOpen(id);
    let html = null;
    try {
      const response = await fetch(`/inbox/${encodeURIComponent(id)}/preview?next=${encodeURIComponent(here())}`);
      html = await response.text();
    } catch (error) {
      if (openId === id) drawerBody.innerHTML = `<p class="warn-box" role="status">${NOT_ANSWERING}</p>`;
      return;
    }
    if (openId !== id) return;
    try {
      drawerBody.innerHTML = html;
      bringBackReplies(drawerBody);
      bringBackCorrection(drawerBody);
      sayRelease(drawerBody);
      drawerBody.scrollTop = 0;
      $(".drawer-close", drawer).focus({ preventScroll: true });
    } catch (error) {
      location.href = "/inbox/" + encodeURIComponent(id);
    }
  }

  function closePreview() {
    if (!drawer || drawer.hidden) return false;
    drawer.hidden = true;
    $(".top-tools").append(chatToggle);
    backdrop.hidden = true;
    if (shell) shell.inert = false;
    document.body.classList.remove("drawer-open");
    openId = null;
    if (chat && !chat.hidden) fitStarters();
    markOpen(null);
    if (returnFocus && document.contains(returnFocus)) returnFocus.focus({ preventScroll: true });
    return true;
  }

  /* "Wrong category?" typed in the preview and not saved: it stays when the preview is closed, and when the save fails.
     The workspace keeps it in the same place (ui/kept.js). */
  const CORRECTING_KEY = "closedesk-correcting";
  const CORRECT_PATH = /^\/inbox\/([^/]+)\/correct$/;
  const correctionOf = (form) => `correction:${decodeURIComponent((form.getAttribute("action") || "").match(CORRECT_PATH)[1])}`;
  const correcting = (root) => $$("form[action$='/correct']", root).filter((form) => CORRECT_PATH.test(form.getAttribute("action")));

  function keepCorrection(event) {
    const form = event.target.closest?.("form[action$='/correct']");
    if (!form || !CORRECT_PATH.test(form.getAttribute("action"))) return;
    const { category, reason } = form.elements;
    const chosen = category.options[category.selectedIndex].defaultSelected ? "" : category.value;
    const notes = keptNotes();
    if (chosen || reason.value) notes.set(correctionOf(form), { open: true, category: chosen, reason: reason.value });
    else notes.delete(correctionOf(form));
    try {
      sessionStorage.setItem(KEPT_KEY, JSON.stringify([...notes]));
    } catch (error) {
      /* no storage: it lasts as long as the preview */
    }
  }
  // In the preview, and on the email's full page.
  document.addEventListener("input", keepCorrection);
  document.addEventListener("change", keepCorrection);

  function bringBackCorrection(root) {
    const notes = keptNotes();
    for (const form of correcting(root)) {
      const left = notes.get(correctionOf(form));
      if (!left) continue;
      if (left.category) form.elements.category.value = left.category;
      form.elements.reason.value = left.reason || "";
      if (left.open && form.closest("details")) form.closest("details").open = true;
    }
  }

  // Which one was sent, for the page that comes next: saved, its words go; not saved, Back opens the preview again.
  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (event.defaultPrevented || !CORRECT_PATH.test(form.getAttribute("action") || "")) return;
    try {
      sessionStorage.setItem(CORRECTING_KEY, JSON.stringify({ kept: correctionOf(form), at: here(), preview: Boolean(drawer?.contains(form)) }));
    } catch (error) {
      /* no storage here */
    }
  });

  function afterCorrection() {
    let sent = null;
    try {
      sent = JSON.parse(sessionStorage.getItem(CORRECTING_KEY));
      sessionStorage.removeItem(CORRECTING_KEY);
    } catch (error) {
      return;
    }
    if (!sent) return;
    if (arrived.redirectCount && ["corrected", "corrected-safe"].includes(noticed)) {
      const notes = keptNotes();
      notes.delete(sent.kept);
      try {
        sessionStorage.setItem(KEPT_KEY, JSON.stringify([...notes]));
      } catch (error) {
        /* no storage here */
      }
    } else if (sent.preview && arrived.type === "back_forward" && sent.at === here()) openPreview(sent.kept.slice("correction:".length));
  }

  /* ---------- Open original, draft a reply ---------- */

  // A refused request says why in "detail" (for example, files open only on the computer running CloseDesk).
  const refusal = (response, data) =>
    typeof data.detail === "string" && data.detail ? data.detail : `That didn't work (CloseDesk had error ${response.status}).`;

  /* A download as a link with "download" is one: the page stays, and the CloseDesk window saves it (going to it
     instead, the macOS window would show a file it can show, with no way back). */
  function saveFrom(href) {
    const link = document.createElement("a");
    link.href = href;
    link.download = "";
    link.hidden = true;
    document.body.append(link);
    link.click();
    link.remove();
  }

  async function openOriginal(id) {
    try {
      const response = await fetch(`/inbox/${encodeURIComponent(id)}/open`, { method: "POST", headers: JSON_HEADERS });
      const data = (await response.json().catch(() => null)) || {};
      if (!response.ok) return toast(refusal(response, data), 6000);
      toast(data.message || "Opening…");
      if (!data.ok && data.download) saveFrom(data.download);
    } catch (error) {
      toast(NOT_ANSWERING, 8000);
    }
  }

  async function openCodes() {
    try {
      const response = await fetch("/coding/open", { method: "POST", headers: JSON_HEADERS });
      const data = (await response.json().catch(() => null)) || {};
      toast(response.ok ? data.message || "Opening the workbook…" : refusal(response, data), 6000);
    } catch (error) {
      toast(NOT_ANSWERING, 8000);
    }
  }

  // The folder with the files that couldn't be read, or the drop folder, opened on this computer.
  async function openFolder(path) {
    try {
      const response = await fetch(path, { method: "POST", headers: JSON_HEADERS });
      const data = (await response.json().catch(() => null)) || {};
      toast(response.ok ? data.message || "Opened the folder." : refusal(response, data), 6000);
    } catch (error) {
      toast(NOT_ANSWERING, 8000);
    }
  }

  // Revise: narrow the list of cost codes as you type.
  document.addEventListener("input", (event) => {
    const filter = event.target.closest("[data-code-filter]");
    if (!filter) return;
    const form = filter.closest("form");
    const words = filter.value.toLowerCase().split(/\s+/).filter(Boolean);
    let shown = 0;
    $$("label[data-code-text]", form).forEach((label) => {
      const match = words.every((word) => label.dataset.codeText.includes(word));
      label.hidden = !match;
      shown += match ? 1 : 0;
    });
    $("[data-code-none]", form).hidden = shown > 0;
  });

  // Save and confirm with no code ticked: said beside it, and nothing is sent.
  document.addEventListener("submit", (event) => {
    const say = $("[data-code-pick]", event.target);
    if (!say || $("input[name='codes']:checked", event.target)) return;
    event.preventDefault();
    say.hidden = false;
  });
  document.addEventListener("change", (event) => {
    const say = event.target.name === "codes" && $("[data-code-pick]", event.target.form);
    if (say) say.hidden = true;
  });
  /* An answer that can let a held email go (``data-asks``) is asked first, with Cancel where the keys are. A held or
     repeated Enter, or the second click of a double-click, never says yes. */
  function sure(words, from) {
    const button = (text, style) => Object.assign(document.createElement("button"), { type: "button", textContent: text, className: style });
    const box = Object.assign(document.createElement("dialog"), { className: "sure" });
    box.setAttribute("role", "alertdialog");
    box.setAttribute("aria-labelledby", "sure-words");
    const said = Object.assign(document.createElement("p"), { id: "sure-words", textContent: words });
    const no = button("Cancel", "ghost");
    const yes = button("OK", "danger");
    no.addEventListener("click", () => box.close());
    yes.addEventListener("click", (event) => event.detail < 2 && box.close("yes"));
    // A click beside the buttons (the second of a double-click) leaves the keys on Cancel.
    box.addEventListener("mousedown", (event) => event.target.closest("button") || (event.preventDefault(), no.focus()));
    box.addEventListener("keydown", (event) => {
      event.stopPropagation();
      if (event.repeat && (event.key === "Enter" || event.key === " ")) event.preventDefault();
    });
    box.append(said, no, " ", yes);
    return new Promise((resolve) => {
      box.addEventListener("close", () => {
        box.remove();
        if (from && from.isConnected) from.focus({ preventScroll: true });
        resolve(box.returnValue === "yes");
      });
      document.body.append(box);
      box.showModal();
      no.focus();
    });
  }
  window.addEventListener(
    "submit",
    (event) => {
      const form = event.target;
      const by = event.submitter;
      let asks = by && by.dataset.asks;
      let lets = (by && by.dataset.lets) || "This email will no longer be held, and its files will open.";
      // What the page tells CloseDesk was asked: nothing, until OK.
      const asked = $("input[data-asked]", form);
      if (asked && !form.dataset.sure) asked.value = "0";
      // On Fraud check, trusting a domain that held mail is from.
      if (by && form.dataset.heldDomains) {
        const domain = form.elements.domain.value.trim().toLowerCase().replace(/^.*@/, "");
        if (form.dataset.heldDomains.split(" ").some((held) => held === domain || held.endsWith(`.${domain}`))) [asks, lets] = [`Trust everyone at @${domain}?`, "Held mail from there may be let go, and its files will open."];
      }
      const plain = !asks && by?.dataset.confirm;
      if (!(asks || plain) || form.dataset.sure) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if ($("dialog.sure")) return;
      sure(plain || `${asks} ${lets} Press OK only if you have checked by phone, on a number you already had.`, by).then((yes) => {
        if (!yes) return;
        form.dataset.sure = "1";
        // Only the question about held mail says that it was checked by phone.
        if (asked && !plain) asked.value = "1";
        form.requestSubmit(by);
      });
    },
    true
  );
  // The yes counts until the press has gone past everything that holds one back to send it again.
  document.addEventListener("submit", (event) => delete event.target.dataset.sure);

  /* "Wrong category?" on a held email: another category marks it Not fraud too, so the button says so, and it is asked
     before anything is sent. The server releases nothing without that yes. */
  const releases = (form) => form.elements.category.value !== "payment_instruction_change";
  function sayRelease(root = document) {
    $$("form[data-held]", root).forEach((form) => {
      const button = $("button", form);
      button.textContent = releases(form) ? "Not fraud: save and learn" : "Save and learn";
      // A release is asked first as the fraud check's answers are (``sure``, above), with Cancel where the keys are.
      if (releases(form)) button.dataset.asks = "Not fraud?";
      else delete button.dataset.asks;
    });
  }
  sayRelease();
  window.addEventListener("pageshow", () => sayRelease()); // Back, with another category still chosen
  document.addEventListener("change", (event) => event.target.closest("form[data-held]") && sayRelease());
  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (event.defaultPrevented || !form.hasAttribute("data-held")) return;
    let yes = $("input[name='release']", form);
    if (!yes) form.append((yes = Object.assign(document.createElement("input"), { type: "hidden", name: "release" })));
    // Only a press that was asked about reaches here with a release (the question stops the others).
    yes.value = releases(form) && event.submitter?.dataset.asks ? "1" : "";
  });
  // How long something has been is counted from when the page opened, not by the computer's clock: set back an hour or
  // a day, that would make every wait here last as long.
  const tick = () => performance.now();

  /* The same button pressed again while CloseDesk still works on the first press: sent once, so a verdict or a
     correction isn't learned from twice. With something else chosen meanwhile, it is sent. */
  const AGAIN = 30000; // by then the page stayed: the press counts as a new one
  const sent = new Map();
  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (event.defaultPrevented || form.getAttribute("method") !== "post") return;
    const button = event.submitter || form;
    const says = new URLSearchParams(new FormData(form)).toString();
    const before = sent.get(button);
    if (before && before.says === says && tick() - before.at < AGAIN) return event.preventDefault();
    sent.set(button, { says, at: tick() });
  });
  window.addEventListener("pageshow", () => sent.clear()); // Back to this page: its buttons work again
  /* CloseDesk may have been closed while this page stayed open: the browser would put its own error page in this one's
     place, with what was typed here. So it is asked whether it still answers when the page is come back to, when the
     pointer or the keys reach a button or a link, and at the press itself when it hasn't said so in the last seconds: the
     press goes on once it has answered. While it doesn't, the page stays and says why. A press that waits longer than
     usual is told it is still at it. */
  const SLOW = 3000;
  // A page just loaded came from it a moment ago; one that Back brought may be the browser's own copy.
  const server = { gone: false, at: performance.getEntriesByType("navigation")[0]?.type === "back_forward" ? -Infinity : tick(), asked: null };
  const settled = new WeakSet(); // the forms let through after the wait

  function askAnswering(now = false) {
    if (server.asked) return server.asked;
    if (!now && !server.gone && tick() - server.at < 3000) return Promise.resolve(true);
    server.asked = fetch("/static/icon.svg?answering", { method: "HEAD", cache: "no-store" })
      .then(() => false, () => true)
      .then((gone) => {
        Object.assign(server, { gone, at: tick(), asked: null });
        return !gone;
      });
    return server.asked;
  }
  // Whether a press has to wait for the answer. Refused at once on a Mac; Windows tries for about two seconds first.
  function mayBeGone() {
    askAnswering();
    return server.gone || server.asked;
  }
  const leads = (target) => target instanceof Element && target.closest("form[action], a[href]");
  document.addEventListener("pointerover", (event) => leads(event.target) && askAnswering());
  document.addEventListener("focusin", (event) => leads(event.target) && askAnswering());
  window.addEventListener("focus", () => askAnswering(true));
  document.addEventListener("visibilitychange", () => document.hidden || askAnswering(true));

  // First of all that looks at a press (window, capture): one held back here isn't counted as sent.
  window.addEventListener(
    "submit",
    async (event) => {
      const form = event.target;
      if (event.defaultPrevented || !form.hasAttribute("action") || settled.delete(form) || !mayBeGone()) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      const button = event.submitter;
      if (!(await askAnswering(true))) return sayGone();
      settled.add(form);
      form.requestSubmit(button);
      settled.delete(form);
    },
    true
  );
  const sayGone = () => toast(NOT_ANSWERING, 12000);
  function toHere(event) {
    if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return null;
    const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
    if (!link || link.target || link.hasAttribute("download") || link.origin !== location.origin) return null;
    return link.pathname === location.pathname && link.search === location.search && link.hash ? null : link;
  }
  window.addEventListener("click", async (event) => {
    const link = toHere(event);
    if (!link || !mayBeGone()) return;
    event.preventDefault();
    if (await askAnswering(true)) location.assign(link.href);
    else sayGone();
  });

  /* A button whose work takes a while says so once it is pressed, and can't be pressed again. */
  const loading = new Map(); // button: what it said before
  window.addEventListener("submit", (event) => {
    const button = event.submitter;
    if (event.defaultPrevented || !button?.dataset.loading) return;
    loading.set(button, button.textContent);
    button.disabled = true;
    button.textContent = button.dataset.loading;
  });
  window.addEventListener("pageshow", () => {
    loading.forEach((said, button) => ((button.disabled = false), (button.textContent = said))); // Back to this page
    loading.clear();
  });

  let slow = 0;
  let sentAt = -Infinity; // when a form was sent whose answer isn't here yet
  let pressed = null; // the button that sent it: it looks pressed until the next page is here, or it can be pressed again
  let pressable = 0;
  window.addEventListener("submit", (event) => {
    if (event.defaultPrevented || !event.target.hasAttribute("action") || event.target.target) return;
    if (pressed) release(pressed);
    pressed = event.submitter;
    if (pressed) claim(pressed);
    clearTimeout(pressable);
    pressable = setTimeout((button) => button && release(button), AGAIN, pressed);
    clearTimeout(slow);
    sentAt = tick();
    slow = setTimeout(() => toast("CloseDesk is still working on that. No need to press it again.", 60000), SLOW);
  });
  window.addEventListener("pagehide", () => {
    clearTimeout(slow);
    sentAt = -Infinity;
    if (pressed) release(pressed); // for Back
  });

  document.addEventListener("submit", keepPlace);

  // Settings: signing in to Microsoft 365. Once the code was typed there, or ran out, its part of the page is put anew:
  // a question or a choice under way elsewhere on the page stays.
  if ($("[data-signing-in]")) {
    const watch = setInterval(async () => {
      const response = await fetch("/api/settings/graph-sign-in", { headers: JSON_HEADERS, cache: "no-store" }).catch(() => null);
      const now = response && response.ok ? await response.json().catch(() => null) : null;
      if (!now || now.state === "waiting") return;
      const html = await fetch("/settings", { cache: "no-store" }).then((page) => (page.ok ? page.text() : ""), () => "");
      const part = new DOMParser().parseFromString(html, "text/html").querySelector("#graph-sign-in");
      if (!part) return;
      clearInterval(watch);
      // What is connected, at the top of the page and in the side bar, too.
      for (const name of [".stand-list", ".stand-box"]) if ($(name, part.ownerDocument)) $(name).replaceWith($(name, part.ownerDocument));
      $("#graph-sign-in").replaceWith(part);
    }, 3000);
  }

  /* A reply being written is kept in the tab's own storage until the tab is closed, so reading another email, marking
     this one done or loading the page again loses nothing; one with words of yours in it (``typed``) stays for a month,
     also when CloseDesk is closed meanwhile. The workspace keeps its replies in the same places (ui/kept.js), under the
     same names. */
  const KEPT_KEY = "closedesk-kept";
  const REPLIES_KEY = "closedesk-replies";
  const REPLY_DAYS = 30;
  const REPLIES_KEPT = 50;
  // A mail link longer than this doesn't open in every mail app (assistant.draft_reply cuts at the same length).
  const MAIL_CHARS = 1500;

  function keptNotes() {
    try {
      return new Map(JSON.parse(sessionStorage.getItem(KEPT_KEY) || "[]"));
    } catch (error) {
      return new Map();
    }
  }

  // The month-long copy of each reply as this tab last saw or wrote it: one that reads otherwise was written somewhere
  // else, and isn't written over (ui/kept.js does the same).
  const seen = new Map();
  const words = (one) => (one && (one.text.trim() || one.ask.trim()) ? JSON.stringify([one.text, one.ask]) : "");

  function sayApart(box, apart) {
    let said = $(".draft-apart", box);
    if (!said) {
      if (!apart) return;
      said = Object.assign(document.createElement("p"), { className: "note draft-apart", textContent: "This reply was changed somewhere else, in another tab say. What you type here is kept in this tab only. " });
      said.setAttribute("role", "status");
      const mine = Object.assign(document.createElement("button"), { type: "button", className: "tiny ghost", textContent: "Keep this one instead" });
      mine.addEventListener("click", () => {
        seen.set(replyKey(box), words(keptReplies().get(replyKey(box))));
        box.dataset.typed = "1";
        keepReply(box);
      });
      said.append(mine);
      $(".draft-text", box).before(said);
    }
    said.hidden = !apart;
  }

  function keptReplies() {
    try {
      return new Map(JSON.parse(localStorage.getItem(REPLIES_KEY) || "[]").filter(([, one]) => Date.now() - one.at < REPLY_DAYS * 86400000));
    } catch (error) {
      return new Map();
    }
  }

  // Held as possible fraud, an email's reply is the advice for such mail, kept apart from one written before.
  const replyKey = (box) => `${box.dataset.held ? "held-reply" : "reply"}:${box.dataset.draftFor}`;

  /** The mail app gets the words in the box, not the first draft's. */
  function linkReply(box) {
    const words = [...$(".draft-text", box).value].slice(0, MAIL_CHARS).join("").replace(/\r?\n/g, "\r\n");
    const mailto = $(".draft-mailto", box);
    mailto.hidden = !box.dataset.mail || Boolean(box.dataset.held);
    if (box.dataset.mail) mailto.href = `${box.dataset.mail}&body=${encodeURIComponent(words)}`;
  }

  function keepReply(box) {
    linkReply(box);
    const notes = keptNotes();
    const reply = {
      text: $(".draft-text", box).value,
      ask: $(".draft-ask", box).value,
      note: $(".draft-note", box).textContent,
      mail: box.dataset.mail || "",
      safety: box.classList.contains("safety"),
      typed: Boolean(box.dataset.typed),
    };
    const replies = keptReplies();
    const theirs = words(replies.get(replyKey(box)));
    const apart = reply.typed && Boolean(theirs) && theirs !== seen.get(replyKey(box)) && theirs !== words(reply);
    notes.set(replyKey(box), apart ? { ...reply, apart } : reply);
    sayApart(box, apart);
    try {
      sessionStorage.setItem(KEPT_KEY, JSON.stringify([...notes]));
      if (!reply.typed || apart) return;
      seen.set(replyKey(box), words(reply));
      replies.delete(replyKey(box));
      // Emptied, there are no words of yours left to stay.
      if (reply.text.trim() || reply.ask.trim()) replies.set(replyKey(box), { ...reply, at: Date.now() });
      localStorage.setItem(REPLIES_KEY, JSON.stringify([...replies].slice(-REPLIES_KEPT)));
    } catch (error) {
      /* no storage: it lasts as long as the page */
    }
  }

  function fillReply(box, reply) {
    $(".draft-text", box).value = reply.text;
    $(".draft-ask", box).value = reply.ask || "";
    $(".draft-note", box).textContent = reply.note || "";
    box.dataset.mail = /^mailto:/i.test(reply.mail || "") ? reply.mail : "";
    box.classList.toggle("safety", Boolean(reply.safety));
    linkReply(box);
  }

  /** The replies left on the emails now on the page, back as they were. */
  function bringBackReplies(root = document) {
    const notes = keptNotes();
    const replies = keptReplies();
    $$(".draft-box[data-draft-for]", root).forEach((box) => {
      const own = notes.get(replyKey(box));
      const reply = (!own?.apart && replies.get(replyKey(box))) || own; // typed in another tab since: the newer one
      seen.set(replyKey(box), reply?.apart ? null : words(replies.get(replyKey(box))));
      if (!reply || !(reply.text || "").trim()) return;
      fillReply(box, reply);
      if (reply.typed) box.dataset.typed = "1";
      sayApart(box, Boolean(reply.apart));
      box.hidden = false;
    });
  }
  bringBackReplies();
  // Come back to with Back, the browser puts what was in the boxes then over that: filled again with what is kept now.
  window.addEventListener("pageshow", () => bringBackReplies());

  document.addEventListener("input", (event) => {
    const box = event.target.closest(".draft-box[data-draft-for]");
    if (!box) return;
    box.dataset.typed = "1";
    keepReply(box);
  });
  document.addEventListener("click", (event) => {
    const box = event.target.closest(".draft-mailto") && event.target.closest(".draft-box");
    if (box && [...$(".draft-text", box).value].length > MAIL_CHARS)
      toast("A mail app gets only the first 1,500 characters of a reply this long. Use Copy for all of it.", 9000);
  });

  async function draftReply(id, button) {
    const scope = button.closest(".preview, .detail") || document;
    const box = $(`.draft-box[data-draft-for="${CSS.escape(id)}"]`, scope);
    if (!box) return;
    const text = $(".draft-text", box);
    const note = $(".draft-note", box);
    const back = $("[data-action='undo-draft']", box);
    box.hidden = false;
    // A reply is there already: back to it, as it was left. Write it again asks for another.
    // The request to a vendor (about a statement) is another text: what is there can be brought back.
    if (text.value.trim() && !box.contains(button) && !button.dataset.about) return text.focus({ preventScroll: true });
    if (button.dataset.about) box.scrollIntoView({ block: "center" });
    // The keys are in the box from here on: what is typed next goes into the reply.
    // Also from Write it again, which is switched off while it writes and would drop them.
    if (!box.contains(button) || document.activeElement === button) text.focus({ preventScroll: true });
    const before = { text: text.value, note: note.textContent, mail: box.dataset.mail, safety: box.classList.contains("safety") };
    // What is there stays until the new draft has come, and can't be typed over by it meanwhile.
    text.readOnly = true;
    text.placeholder = "Writing a draft…";
    note.textContent = before.text ? "Writing a new draft…" : "";
    $$("button[data-action='draft']", scope).forEach((b) => (b.disabled = true));
    try {
      const response = await fetch(`/inbox/${encodeURIComponent(id)}/draft`, {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({ instructions: $(".draft-ask", box).value, about: button.dataset.about || "" }),
      }).catch(() => null);
      if (!response) throw new Error(NOT_ANSWERING);
      if (!response.ok) {
        const why = await response.json().catch(() => null);
        const said = why && typeof why.detail === "string" ? why.detail : "";
        // A letter asked for (a statement's, say) says why in whole sentences of its own.
        throw new Error(said && button.dataset.about ? said : `Couldn't write a draft: ${said || `CloseDesk had an error (${response.status}).`}`);
      }
      const data = await response.json();
      fillReply(box, {
        text: data.text || before.text,
        ask: $(".draft-ask", box).value,
        note: [data.mode === "model" ? "Written by your local model. Check it before sending." : "", data.note].filter(Boolean).join(" "),
        mail: (data.mailto || "").split("&body=")[0],
        safety: data.mode === "safety",
      });
      if (!before.text) text.setSelectionRange(0, 0); // typing goes on from its top, not after your name
      keepReply(box);
      back.hidden = !before.text.trim() || before.text === text.value;
      back.onclick = () => {
        fillReply(box, { ...before, ask: $(".draft-ask", box).value });
        keepReply(box);
        back.hidden = true;
        text.focus({ preventScroll: true });
      };
    } catch (error) {
      note.textContent = error.message;
    } finally {
      text.readOnly = false;
      text.placeholder = "";
      $$("button[data-action='draft']", scope).forEach((b) => (b.disabled = false));
    }
  }

  async function copyDraft(button) {
    const text = $(".draft-text", button.closest(".draft-box"));
    try {
      await navigator.clipboard.writeText(text.value);
    } catch (error) {
      text.select();
      document.execCommand("copy");
    }
    toast("Draft copied. Paste it into your reply.");
  }

  /* ---------- Chat ---------- */

  const chat = $("#chat");
  const chatToggle = $("#chat-toggle");
  let chatOpener = null;
  const chatLog = $("#chat .chat-log");
  const chatForm = $("#chat .chat-form");
  const chatInput = $("#chat textarea");
  const chatSend = $("#chat .chat-form button[type='submit']");
  const chatHint = $("#chat .chat-hint");
  const chatWindow = document.body.classList.contains("chat-window");
  const CHAT_KEY = "closedesk-chat-id";
  const SIZE_KEY = "closedesk-chat-size";
  // The conversation something was just asked, answered or added in, and when: other windows showing it look again.
  const NEWS_KEY = "closedesk-chat-news";
  const LOOK_AGAIN_MS = 2500;
  const TYPED_KEY = "closedesk-chat-typed"; // a question typed and not sent, this tab's
  let chatId = null;
  let turns = [];
  let chatFiles = [];
  let loaded = false;
  let busy = false;
  let chatRound = 0; // a later load wins over an earlier one
  let live = null; // the conversation an answer is being written in, kept while another is shown
  let answering = null; // what ends this page's reading of that answer
  let questionNo = ""; // the page's own number for its question, to stop it by
  let adding = []; // files still being read: { id, round, names }, the conversation they go to (no id: a new one)
  let making = null; // that new conversation, on its way
  let missed = false; // something was asked or added in another window while this one was busy: look again after
  let lookTimer = 0;
  let loadingNow = 0; // the round of the load on its way: a look at the conversation before it would undo it
  const bubbles = new WeakMap(); // each turn's element, so an answer is drawn where it is after coming back to it
  try {
    chatId = localStorage.getItem(CHAT_KEY);
  } catch (error) {
    chatId = null;
  }

  /* ``same``: the conversation shown has only now got its number. */
  const rememberChat = (id, same = false) => {
    if (same) boxOf = id;
    else boxFor(id);
    chatId = id;
    try {
      if (id) localStorage.setItem(CHAT_KEY, id);
      else localStorage.removeItem(CHAT_KEY);
    } catch (error) {
      /* private mode: the conversation is still saved, just not reopened on the next page */
    }
  };

  /* Words typed and not sent belong to the conversation they were typed in ("" is a new one). The box shows the words
     of the conversation shown; the others wait here, in this tab only (ui/chat.js keeps its own the same way). */
  let boxOf = chatId;

  function drafts(change) {
    try {
      const kept = JSON.parse(sessionStorage.getItem(TYPED_KEY)) || {};
      if (change) {
        change(kept);
        sessionStorage.setItem(TYPED_KEY, JSON.stringify(kept));
      }
      return kept;
    } catch (error) {
      return {}; // no storage: nothing is kept
    }
  }

  const putAway = () =>
    drafts((kept) => {
      if (chatInput.value.trim()) kept[boxOf || ""] = { text: chatInput.value, about };
      else delete kept[boxOf || ""];
    });

  function takeOut() {
    const typed = drafts()[boxOf || ""];
    drafts((kept) => delete kept[boxOf || ""]);
    chatInput.value = typed?.text || "";
    about = typed?.about || null;
  }

  function boxFor(id) {
    if (!chatInput || (id || "") === (boxOf || "")) return;
    putAway();
    boxOf = id;
    takeOut();
  }

  /* A question that didn't get there goes back to its conversation's box, in front of what was typed since. */
  function giveBack(id, question, emailId) {
    const joined = (typed) => (typed?.trim() ? `${question}\n${typed}` : question);
    const its = emailId === undefined ? null : { lead: question, id: emailId };
    if ((id || "") !== (boxOf || "")) return drafts((kept) => (kept[id || ""] = { text: joined(kept[id || ""]?.text), about: its }));
    if (!chatInput.value.trim()) about = its;
    chatInput.value = joined(chatInput.value);
  }

  /* Tells CloseDesk's other windows that this conversation has something new. */
  const chatNews = (id) => {
    try {
      if (id) localStorage.setItem(NEWS_KEY, `${id} ${Date.now()}`);
    } catch (error) {
      /* private mode: they show it when the conversation is opened again */
    }
  };

  /* While an answer is written, Send is Stop; while the model is reloaded, neither. */
  function setBusy(value, reloading = false) {
    busy = value;
    chatSend.disabled = reloading;
    chatSend.textContent = value && !reloading ? "Stop" : "Send";
    chatHint.textContent = "";
    sayTooLong();
  }

  const isHere = (upload) => (upload.id ? upload.id === chatId : upload.round === chatRound);
  const addingHere = () => adding.filter(isHere).flatMap((upload) => upload.names);

  /* A question sent while an answer is written, or a file is read, stays in the box, and the line above it says why. */
  function notYet() {
    const names = addingHere();
    if (!busy && names.length) {
      const what = names.length === 1 ? `${names[0]} is` : `${names.length} files are`;
      chatHint.textContent = `Not sent yet: ${what} still being read. Press Enter again once ${names.length === 1 ? "it is" : "they are"} done.`;
      return;
    }
    const why = chatSend.disabled ? "the model is being reloaded" : live && live.turns !== turns ? "an answer in another conversation is still being written" : "the answer above is still being written";
    chatHint.textContent = `Not sent yet: ${why}. Press Enter again once it is done${chatSend.disabled ? "" : ", or Stop to end it"}.`;
  }

  /* Said above the box while the question is too long to be sent, until it isn't. */
  function sayTooLong() {
    const why = shared().tooLong(chatInput.value);
    if (why || chatHint.classList.contains("over")) chatHint.textContent = why;
    chatHint.classList.toggle("over", Boolean(why));
    return Boolean(why);
  }

  /* End the answer being written: leaving the page doesn't, it is finished and waiting in the conversation. */
  function stopAnswer() {
    if (!answering) return;
    shared().stopWriting({ ask: questionNo });
    answering.abort();
  }

  /* Stop the answer being written in the conversation shown, asked in another window or on the page before. */
  async function stopElsewhere(button) {
    if (!claim(button)) return;
    const keys = document.activeElement === button;
    const id = chatId;
    await shared().stopWriting({ chatId: id });
    chatNews(id);
    await lookAgain(id);
    // The conversation is drawn again: the keys go to its Stop while there is one, else to the question box.
    if (keys && document.activeElement === document.body) ($("#chat [data-action='stop-elsewhere']") || chatInput).focus({ preventScroll: true });
  }

  const mailHref = (source, context = "", whole = "") =>
    source.calendar
      ? shared().calendarHref?.(source, context, whole) || "/app/calendar"
      : source.chat && (source.files || []).length
      ? `/inbox/${encodeURIComponent(source.id)}/files/1`
      : `/inbox/${encodeURIComponent(source.id)}`;

  /* Answers are formatted, and their citations linked, by the workspace's format.js (static/ui/classic.js hands
     it over); a citation of an email opens its page here. Without it (the module didn't load), the plain text. */
  const WITHOUT = {
    asked: { get: () => null, set() {} },
    questionId: () => "",
    stopWriting: async () => null,
    tooLong: () => "",
    watchAnswer: () => ({ event() {}, end() {} }),
    watchModel: () => ({ look: async () => {}, ask: async () => null, told() {}, act() {}, soon() {}, now: () => null, doing: () => false, problem: () => "" }),
    waitingLine: () => "",
    notRunning: () => false,
  };
  const shared = () => window.CloseDeskShared || WITHOUT;
  const formatAnswer = (text, sources) =>
    shared().formatAnswer ? shared().formatAnswer(text, sources, { mailHref, nav: false }) : escapeHtml(text).replace(/\n/g, "<br>");
  const fileHref = (source, file, context) => shared().fileHref(source, file, context);

  const fileLink = (href, title, inner, cls) =>
    `<a class="${cls}" href="${escapeHtml(href)}" target="_blank" rel="noopener" title="Open ${escapeHtml(title)}">${inner}</a>`;

  function renderSteps(turn) {
    const steps = turn.steps || [];
    const notes = turn.notes || [];
    if (!steps.length && !notes.length) return "";
    const items =
      steps.map((step) => `<li>${escapeHtml(step)}</li>`).join("") +
      notes.map((note) => `<li class="noted">Noted: ${escapeHtml(note)}</li>`).join("");
    // "Read as: which bills are due Friday?" stands above the answer when the steps are closed too.
    const read = steps.find((step) => step.startsWith("Read as: "));
    const label = `${read ? `${escapeHtml(read)} · ` : ""}${steps.length} step${steps.length === 1 ? "" : "s"}${notes.length ? `, noted ${notes.length}` : ""}`;
    return `<details class="msg-steps"${turn.pending ? " open" : ""}><summary>${label}</summary><ul>${items}</ul></details>`;
  }

  /* The page reader at work on a scan before the answer, then which reading the answer used: the page reader's
     (OvisOCR2), or the older method (OCR, or a general model's vision beside it) and why. */
  function renderReadingNow(now) {
    const done = Math.max(0, Math.min(1, ((Number(now.index) || 1) - 1) / (Number(now.of) || 1)));
    return (
      `<div class="msg-reading running" role="status"><b>${escapeHtml(now.reader)} is reading</b>` +
      `<span>${escapeHtml(now.text)}</span><span class="reading-bar" aria-hidden="true"><i style="width:${Math.round(done * 100)}%"></i></span></div>`
    );
  }

  function renderReading(reading) {
    if (!reading || !reading.label) return "";
    if (reading.state === "vision") return `<p class="msg-reading vision" title="${escapeHtml(reading.text)}">${escapeHtml(reading.label)}</p>`;
    return `<div class="msg-reading fallback" role="note"><b>${escapeHtml(reading.label)}</b><span>${escapeHtml(reading.text)}</span></div>`;
  }

  /* While the model works: what it reads and about how long, then that it writes (the workspace also draws a bar). */
  /* "…" after a line still going on, but not after one that ends in a full stop ("…with less text." stays so). */
  const going = (text) => (/[.…]$/.test(text) ? text : `${text}…`);

  function progressLine(now) {
    if (now.state === "elsewhere") return "Still being answered. The answer shows here once it is written…";
    if (now.state === "writing") return "Writing the answer…";
    if (now.state === "thinking") return "Thinking…";
    // Past its estimate, the line below says so instead (static/ui/waiting.js).
    const late = Number(now.seconds) > 0 && (Date.now() - now.at) / 1000 >= Number(now.seconds);
    return `${going(now.text)}${now.about && !late ? ` ${now.about}` : ""}`;
  }

  /* The model thinks: a new box, or after it was asked again, the same box going on below a blank line. "Thought for
     N s" then counts the thinking of both, not the reading between. */
  function startThinking(answer) {
    const thought = answer.thinking;
    if (!thought) answer.thinking = { text: "", started: Date.now() };
    else if (thought.ended) {
      thought.spent = (thought.spent || 0) + (thought.ended - thought.started);
      if (thought.text) thought.text += "\n\n";
      thought.started = Date.now();
      thought.ended = 0;
      thought.open = undefined;
    }
  }

  /* The thinking has ended: the box closes (the user can open it again) and keeps how long it took. */
  function endThinking(answer) {
    if (answer.thinking && !answer.thinking.ended) {
      answer.thinking.ended = Date.now();
      answer.thinking.open = false;
    }
  }

  const nearBottom = () => chatLog.scrollHeight - chatLog.scrollTop - chatLog.clientHeight < 80;

  /* "Today", "Yesterday", "Sep 22", or "Sep 22, 2025" in another year. */
  function dayWord(stamp) {
    const when = new Date(stamp);
    const days = Math.round((zoneDay(new Date()) - zoneDay(when)) / 86400000);
    if (days === 0) return "Today";
    if (days === 1) return "Yesterday";
    const year = zoneParts(when).year === zoneParts(new Date()).year ? undefined : "numeric";
    return when.toLocaleDateString("en-US", { timeZone: displayZone, month: "short", day: "numeric", year });
  }

  function timeWord(stamp) {
    const parts = zoneParts(new Date(stamp));
    return shared().clockTime ? shared().clockTime(`2000-01-01T${parts.hour}:${parts.minute}`) : "";
  }

  /* A line above a question says its day, when it isn't the day of the line before. */
  function dayLine(turn) {
    if (turn.role !== "user" || !turn.at) return;
    const last = [...chatLog.querySelectorAll(".msg-day")].pop();
    if (last && dayWord(last.dataset.at) === dayWord(turn.at)) return;
    const line = document.createElement("p");
    line.className = "msg-day";
    line.dataset.at = turn.at;
    line.textContent = daySaid(turn.at);
    chatLog.append(line);
  }
  const daySaid = (at) => `${dayWord(at)}, ${timeWord(at)}`;

  /* The page is left open over midnight: "Today" above yesterday's question becomes "Yesterday". */
  function sayDays() {
    if (!chatLog) return;
    for (const line of chatLog.querySelectorAll(".msg-day")) if (line.textContent !== daySaid(line.dataset.at)) line.textContent = daySaid(line.dataset.at);
  }
  setInterval(sayDays, 60000);
  document.addEventListener("visibilitychange", sayDays);

  function renderTurn(turn, bubble) {
    const el = bubble || document.createElement("div");
    // An answer being written is followed only from the end of the chat, not away from what is being read above.
    const follow = !bubble || nearBottom();
    el.className = `msg ${turn.role}${turn.pending ? " pending" : ""}`;
    if (turn.role === "user") {
      el.textContent = turn.text;
    } else {
      let html = turn.warning ? `<p class="msg-warn">${escapeHtml(turn.warning)}</p>` : "";
      if (turn.note) html += `<p class="msg-note">${escapeHtml(turn.note)}</p>`;
      const now = turn.pending && !turn.text ? turn.readingNow : null;
      html += now ? renderReadingNow(now) : renderReading(turn.reading);
      html += renderSteps(turn);
      if (turn.thinking && turn.thinking.text) {
        // The model's reasoning as it streams (escaped: it is model output); it closes once the answer starts. A box
        // the user opened or closed stays so, though the bubble is drawn again with every piece that comes.
        const thought = turn.thinking;
        const live = turn.pending && !thought.ended;
        const seconds = Math.max(1, Math.round(((thought.spent || 0) + (thought.ended || Date.now()) - thought.started) / 1000));
        const open = thought.open === undefined ? live : thought.open;
        html += `<details class="msg-thinking${live ? " live" : ""}"${open ? " open" : ""}><summary>${live ? "Thinking…" : `Thought for ${seconds} s`}</summary><div class="think-text">${escapeHtml(turn.thinking.text)}</div></details>`;
      }
      const waiting = turn.progress ? progressLine(turn.progress) : turn.steps && turn.steps.length ? going(turn.steps[turn.steps.length - 1]) : "Thinking…";
      // While the model thinks, the box above says "Thinking…": the line below doesn't say it again.
      const thinking = turn.pending && turn.thinking && turn.thinking.text && !turn.thinking.ended;
      if (turn.text) html += `<div class="msg-text">${formatAnswer(turn.text, turn.sources)}</div>`;
      else if (!now && !turn.stopped) html += `<div class="msg-text">${thinking ? "" : `<span class="typing">${escapeHtml(waiting)}</span>`}</div>`;
      if (turn.pending && turn.waiting) html += `<p class="msg-waiting" role="status">${escapeHtml(turn.waiting)}</p>`;
      if (turn.later) html += '<div class="msg-later"></div>';
      if (turn.elsewhere) html += '<p class="msg-elsewhere"><button type="button" class="ghost" data-action="stop-elsewhere">Stop</button></p>';
      if (turn.checks && turn.checks.length) {
        // A correction has the tick, and a figure to check (a warning) the warning sign and makes the box amber.
        const warned = turn.checks.some((item) => item.warning);
        html += `<ul class="msg-check${warned ? " warn" : ""}">${turn.checks.map((item) => `<li class="${item.warning ? "warn" : "ok"}">${escapeHtml(item.text)}</li>`).join("")}</ul>`;
      }
      if (turn.context) html += `<p class="msg-context">${escapeHtml(turn.context)} <a href="/settings">Settings</a></p>`;
      if (turn.vision && !turn.pending) html += visionOffer(turn.vision);
      if (turn.more_time) html += moreTimeOffer(turn.more_time);
      // Closed: answered before (reloaded, or kept as is), and saved so with the conversation.
      if (turn.step_back && !turn.pending && !turn.step_back.dismissed && !turn.step_back.closed) html += stepBackOffer(turn.step_back);
      const cited =
        turn.mode === "model" ? (turn.sources || []).filter((s) => turn.text.includes(`[${s.n}]`)) : [];
      if (!turn.pending && cited.length) {
        html +=
          '<ul class="msg-sources">' +
          cited
            .map(
              (s) =>
                `<li><a class="cite" href="${mailHref(s)}">[${s.n}] ${escapeHtml(s.subject)}</a> <small>${escapeHtml(s.sender)}</small>` +
                (s.vendor ? ` <small>· <a href="/vendor/${encodeURIComponent(s.vendor.key)}">Vendor page: ${escapeHtml(s.vendor.where)}</a></small>` : "") +
                (s.caution ? ' <span class="tag caution">Check before paying</span>' : "") +
                (s.files || [])
                  .filter((file) => turn.text.toLowerCase().includes(file.name.toLowerCase()))
                  .map((file) => fileLink(fileHref(s, file, ""), file.name, escapeHtml(file.name), "cite-file"))
                  .join("") +
                "</li>"
            )
            .join("") +
          "</ul>";
      }
      if (turn.stopped) html += '<p class="msg-note">Stopped.</p>';
      html += answerTools(turn);
      el.innerHTML = html;
      drawLater(turn, el);
      const box = $(".msg-thinking", el);
      if (box) {
        const thought = turn.thinking;
        const text = $(".think-text", box);
        // While it thinks, the box shows the latest lines of the reasoning, not its first; once done, where the user
        // had scrolled to.
        if (box.classList.contains("live")) text.scrollTop = text.scrollHeight;
        else if (thought.scrolled) text.scrollTop = thought.scrolled;
        text.addEventListener("scroll", () => (thought.scrolled = text.scrollTop));
        // Only the user's own click is kept: a box drawn open says so with a "toggle" a moment later, which can come
        // after the thinking ended and would open the box again at the next drawing.
        $("summary", box).addEventListener("click", () => (thought.open = !box.open));
      }
    }
    if (!bubble) {
      dayLine(turn);
      chatLog.append(el);
    }
    if (follow) chatLog.scrollTop = chatLog.scrollHeight;
    return el;
  }

  /* Under a finished answer: Copy, and Try again (the same question about the same email), as in the workspace
     (ui/chat.js). A question of a conversation from an older version doesn't say which email it was about: that one
     isn't asked again. */
  const questionOf = (turn) => {
    const before = turns[turns.indexOf(turn) - 1];
    return before && before.role === "user" && before.email_id !== undefined ? before : null;
  };

  function answerTools(turn) {
    if (turn.pending || turn.unasked || !turns.includes(turn) || (!turn.text && !questionOf(turn))) return "";
    return (
      '<p class="msg-tools">' +
      (turn.text ? '<button type="button" class="msg-tool" data-action="copy-answer">Copy</button>' : "") +
      (questionOf(turn) && !turn.later ? '<button type="button" class="msg-tool" data-action="ask-again">Try again</button>' : "") +
      '<span class="msg-tools-said" role="status"></span></p>'
    );
  }

  const answerOf = (button) => turns.find((turn) => bubbles.get(turn) === button.closest(".msg"));

  async function copyAnswer(button) {
    const turn = answerOf(button);
    if (!turn) return;
    const done = await shared().copyText(shared().plainAnswer(turn.text, turn.warning));
    button.textContent = done ? "Copied" : "Couldn't copy: select the words instead";
    setTimeout(() => (button.textContent = "Copy"), 2000);
  }

  function askAgain(button) {
    const turn = answerOf(button);
    const question = turn && questionOf(turn);
    if (!question) return;
    if (waitsForAnother(turn)) return;
    ask(question.text, question.email_id || null, turn);
    chatInput.focus({ preventScroll: true });
  }

  /* One question at a time: said beside the button, which can be pressed again once that answer is done. */
  function waitsForAnother(turn) {
    const wait = busy || turns.some((each) => each.elsewhere);
    const said = $(".msg-tools-said", bubbles.get(turn));
    if (said) said.textContent = wait ? "Another answer is being written. Once it is done, try again." : "";
    return wait;
  }

  /* The place in the saved conversation of the question ``answer`` is to: one that didn't get there isn't in it. */
  function placeOf(answer) {
    const at = turns.indexOf(answer) - 1;
    if (at < 0) return null;
    return turns.slice(0, at).filter((turn, n) => !turn.unasked && !(turns[n + 1] && turns[n + 1].unasked)).length;
  }

  /* The first questions that fit this page, or the email open, and the mail today (starters.py), after the ones always
     here: two at most, and none that is here already. Without an answer, those always here are all there is. */
  const PAGES = { "": "today", actions: "tasks", bills: "bills", later: "later", fraud: "fraud", "month-end": "month-end", digest: "digest", settings: "settings" };
  const starterRow = $("#chat .chat-starters");
  let startersRound = 0;

  function starterButton({ label, question }, email) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "ghost tiny";
    button.textContent = label;
    button.dataset.ask = question;
    if (email) button.dataset.askEmail = email;
    else button.dataset.askAll = "";
    return button;
  }

  async function fitStarters() {
    if (!starterRow) return;
    const mine = ++startersRound;
    const email = currentEmailId() || "";
    const view = PAGES[location.pathname.split("/")[1]] || "";
    const response = await fetch(`/api/chat/starters?view=${view}&email_id=${encodeURIComponent(email)}`, { headers: JSON_HEADERS }).catch(() => null);
    const found = response && response.ok ? await response.json().catch(() => []) : [];
    if (mine !== startersRound) return;
    const always = $$("#chat .chat-suggest > [data-ask]").map((button) => button.dataset.ask);
    const held = starterRow.contains(document.activeElement) ? document.activeElement.dataset.ask : null;
    const fitting = found.filter((each) => !always.includes(each.question)).slice(0, 2);
    starterRow.replaceChildren(...fitting.map((each) => starterButton(each, email)));
    // The keys were on one of them, which was drawn again or is gone.
    if (held) ($$("[data-ask]", starterRow).find((button) => button.dataset.ask === held) || chatInput).focus({ preventScroll: true });
  }

  function renderChat(problem = "") {
    if (!chatLog) return;
    chatLog.innerHTML = "";
    if (problem) renderTurn({ role: "assistant", text: problem });
    else if (!turns.length) {
      renderTurn({
        role: "assistant",
        text:
          "Ask about your mail, files and bills. It works on every page.\n" +
          "Add files with the paperclip, or drop them here, to ask about them too.",
      });
    }
    turns.forEach((turn) => bubbles.set(turn, renderTurn(turn)));
    chat.classList.toggle("has-turns", turns.length > 0);
    renderFiles();
  }

  function setTitle(title) {
    const box = $("[data-chat-title]", chat);
    if (!box) return;
    box.textContent = title || "Ask CloseDesk";
    box.title = title || "";
  }

  /* A saved conversation: { saved }, or { gone } when it isn't here any more, or { why } CloseDesk didn't give it. */
  async function savedChat(id) {
    const response = await fetch(`/chats/${encodeURIComponent(id)}`).catch(() => null);
    if (!response) return { why: NOT_ANSWERING };
    const saved = response.ok ? await response.json().catch(() => null) : null;
    return saved ? { saved } : { gone: true };
  }

  /* An answer to its last question is still being written: by another window, or by this page before it was reloaded. */
  const stillAnswering = (saved) => Boolean(saved.answering && saved.turns.length && saved.turns[saved.turns.length - 1].role === "user");

  function lookLater(id, wait) {
    clearTimeout(lookTimer);
    lookTimer = setTimeout(() => lookAgain(id), wait);
  }

  /* An answer still being written elsewhere has a line saying so, and the conversation is looked at until it is there. */
  function showSaved(saved) {
    rememberChat(saved.id);
    turns = saved.turns.map(fromSaved);
    if (stillAnswering(saved)) turns = [...turns, { role: "assistant", text: "", pending: true, elsewhere: true, progress: { state: "elsewhere" } }];
    chatFiles = saved.files || [];
    setTitle(saved.title);
    if (saved.answering || waits()) lookLater(saved.id, LOOK_AGAIN_MS);
    if (waits()) theModel.soon();
    if (!saved.answering && shared().asked.get() === saved.id) shared().asked.set(null); // what was asked on the page before
  }

  /* This page writes an answer in the conversation shown, or reloads the model for it: nothing is drawn over it. */
  const atWork = () => busy && (!live || live.turns === turns);

  /* Look at the conversation shown again, and draw it when something was added to it elsewhere. A full answer that was
     waited for is put in its place, also while the next one is being written. */
  async function lookAgain(id) {
    const waited = waits();
    if (id !== chatId || loadingNow || (atWork() && !waited)) return;
    if (waited && !chatOpen() && !turns.some((turn) => turn.elsewhere)) return; // looked at when the chat is opened
    const round = ++chatRound;
    clearTimeout(lookTimer);
    const { saved, why } = await savedChat(id);
    if (round !== chatRound || id !== chatId || (atWork() && !waited)) return;
    if (!saved) {
      if (why) lookLater(id, LOOK_AGAIN_MS * 4);
      return;
    }
    if (waited) takeLater(saved);
    if (atWork()) {
      if (waits()) lookLater(id, LOOK_AGAIN_MS);
      return;
    }
    const own = turns.filter((turn) => !turn.elsewhere).length;
    const same = own === saved.turns.length && chatFiles.length === saved.files.length && stillAnswering(saved) === own < turns.length;
    if (same && saved.answering) return lookLater(id, LOOK_AGAIN_MS); // nothing new yet
    // What waited is in its place already. More here than saved: a question that didn't get there, and says so.
    if (waited && (same || own > saved.turns.length)) return waits() ? lookLater(id, LOOK_AGAIN_MS) : undefined;
    const top = nearBottom() ? null : chatLog.scrollTop;
    // "Not sent yet: the answer above is still being written": not any more.
    if (!stillAnswering(saved) && turns.some((turn) => turn.elsewhere)) chatHint.textContent = "";
    showSaved(saved);
    renderChat();
    if (top !== null) chatLog.scrollTop = top;
  }

  /* The conversation an answer is being written in is put back as it stands, the answer still coming; another leaves
     that answer going on behind it. */
  async function loadChat(id) {
    const round = (loadingNow = ++chatRound);
    clearTimeout(lookTimer);
    boxFor(id); // at once: what is typed while it loads is this conversation's
    let problem = "";
    if (id && live && live.id === id) {
      rememberChat(id);
      turns = live.turns;
      chatFiles = live.files;
      setTitle(live.title);
      if (waits()) lookLater(id, 0);
    } else {
      const { saved, why } = id ? await savedChat(id) : {};
      if (round !== chatRound) return;
      if (saved) showSaved(saved);
      else {
        // Only a conversation that is gone is forgotten: when CloseDesk isn't answering, it is still there.
        problem = why || "";
        rememberChat(problem ? id : null);
        missed = Boolean(problem);
        turns = [];
        chatFiles = [];
        setTitle("");
      }
    }
    loadingNow = 0;
    loaded = true;
    chatHint.textContent = "";
    renderChat(problem);
  }

  /* Until the saved conversation is loaded. A load started meanwhile (the chat button clicked while it loads)
     makes the one being waited for return without loading it, so load again until one finishes. */
  async function chatLoaded() {
    while (chat && !loaded) await loadChat(chatId);
  }

  function newChat() {
    stopAnswer();
    // Asked on the page before this one: ended too, or the new question would wait behind it.
    const { asked, stopWriting } = shared();
    if (chatId && asked.get() === chatId && turns.some((turn) => turn.elsewhere)) stopWriting({ chatId });
    asked.set(null);
    rememberChat(null);
    closeHistory();
    loadChat(null);
    chatInput.focus();
  }

  function openChat(focusInput = true) {
    if (!chat) return;
    const opened = chat.hidden;
    if (chat.hidden) chatOpener = document.activeElement;
    chat.hidden = false;
    if (chatToggle) {
      chatToggle.setAttribute("aria-expanded", "true");
      chatToggle.classList.add("hidden-fab");
    }
    if (!loaded) loadChat(chatId);
    else if (opened && waits()) lookAgain(chatId);
    if (opened) theModel.look();
    fitStarters();
    chatLog.scrollTop = chatLog.scrollHeight;
    if (focusInput) chatInput.focus();
  }

  function closeChat() {
    if (chatWindow) return window.close();
    if (!chat || chat.hidden) return false;
    if (!busy) shared().asked.set(null); // closed by the user: it doesn't come back on the next page
    chat.hidden = true;
    chatToggle.setAttribute("aria-expanded", "false");
    chatToggle.classList.remove("hidden-fab");
    const opener = chatOpener?.closest("button, a");
    (opener?.getClientRects().length && !opener.closest("[inert]") ? opener : chatToggle).focus();
    chatOpener = null;
    return true;
  }

  const currentEmailId = () => openId || document.body.dataset.emailId || null;

  /* The line at the top says whether a model answers, as the page was loaded: an answer ("mode") that knows better (LM
     Studio's server was started or stopped since) has it written again. */
  async function modelLine(mode) {
    if (theModel.now()) theModel.look(); // that line says more than yes or no; this one, out of sight, is kept true too
    const line = $("[data-chat-model]");
    if (!line || !["model", "lookup"].includes(mode) || (mode === "model") === line.hasAttribute("data-active")) return;
    const response = await fetch("/api/state", { headers: JSON_HEADERS }).catch(() => null);
    if (!response || !response.ok) return;
    const { model } = await response.json();
    line.toggleAttribute("data-active", Boolean(model.active));
    line.textContent = model.active ? `Answers from ${model.name} ${model.where}` : "No local model running: I'll look things up instead";
  }

  /* The email the words in the box are about (null: all mail), when it isn't simply the one open: as long as they
     begin as they were put there ("About <file>:", or a question kept for later). */
  let about = null; // { lead, id, file }
  const aboutBox = () => (about && chatInput.value.startsWith(about.lead) ? about.id : undefined);

  /* The question waits in the box, and the line above it says why. */
  function hold(question, emailId, why = "") {
    openChat();
    const typed = chatInput.value.trim();
    chatInput.value = typed ? `${chatInput.value}\n${question}` : question;
    if (!typed) about = emailId === undefined ? null : { lead: question, id: emailId };
    if (why) chatHint.textContent = `Not sent yet. ${why}`;
    else notYet();
  }

  /* ``again``: the answer whose question is asked again. It goes on from what stood above that one, not from the last. */
  async function ask(question, emailId, again) {
    question = (question || "").trim();
    if (!question) return;
    if (busy || addingHere().length) return hold(question, emailId); // asked from somewhere else on the page meanwhile (a file, an email)
    const place = again ? placeOf(again) : null;
    setBusy(true);
    closeHistory();
    // Load the saved conversation first: its earlier turns go above this question.
    await chatLoaded();
    if (addingHere().length) {
      setBusy(false);
      return hold(question, emailId);
    }
    if (turns.some((turn) => turn.elsewhere)) {
      // An answer another window asked for, or the page before this one: one at a time in a conversation.
      setBusy(false);
      await lookAgain(chatId);
      if (busy || turns.some((turn) => turn.elsewhere)) return hold(question, emailId);
      setBusy(true);
    }
    clearTimeout(lookTimer);
    openChat(false);
    if (!turns.length) chatLog.innerHTML = "";
    const answer = { role: "assistant", text: "", sources: [], steps: [], notes: [], pending: true };
    // null: about all mail, whatever is open; none given: the email open.
    const mail = emailId === null ? null : emailId || currentEmailId();
    for (const turn of [{ role: "user", text: question, email_id: mail || "", at: new Date().toISOString() }, answer]) {
      turns.push(turn);
      bubbles.set(turn, renderTurn(turn));
    }
    chat.classList.add("has-turns");
    const talk = (live = { id: chatId, title: $("[data-chat-title]", chat).textContent, turns, files: chatFiles });
    const onScreen = () => talk.turns === turns; // not while another conversation is looked at: the answer goes on
    const paint = () => onScreen() && renderTurn(answer, bubbles.get(answer));
    if (waits()) lookLater(chatId, LOOK_AGAIN_MS); // an earlier question's full answer can come meanwhile
    answering = new AbortController();
    questionNo = shared().questionId();
    const watch = shared().watchAnswer(answer, paint);
    let refused = "";
    let taken = false; // CloseDesk has the question
    let failed = false;
    let lost = false; // the page is being left, or CloseDesk stopped: the answer may still be on its way
    try {
      const body = { message: question, chat_id: chatId, email_id: mail, ask: questionNo, again: place };
      await shared().postStream("/chat", body, (event) => {
        if (event.type === "chat") {
          taken = true;
          talk.id = event.id;
          shared().asked.set(event.id);
          talk.title = event.title || talk.title;
          if (onScreen()) {
            rememberChat(event.id, true);
            setTitle(talk.title);
          }
          chatNews(event.id);
        } else if (event.type === "sources") {
          answer.sources = event.sources || [];
          if (event.warning) answer.warning = event.warning;
          answer.mode = event.mode;
          modelLine(event.mode);
        } else if (event.type === "warning") {
          answer.warning = event.text;
          paint();
        } else if (event.type === "step" || event.type === "note") {
          const list = event.type === "step" ? (answer.steps = answer.steps || []) : (answer.notes = answer.notes || []);
          list.push(event.text);
          paint();
        } else if (event.type === "revise") {
          answer.text = event.text;
          paint();
        } else if (event.type === "check") {
          answer.checks = event.items || [];
          paint();
        } else if (event.type === "context") {
          answer.context = event.text;
          paint();
        } else if (event.type === "mode") {
          answer.mode = event.mode;
          answer.note = event.note || "";
          paint();
        } else if (event.type === "thinking") {
          startThinking(answer);
          answer.thinking.text += event.text || "";
          paint();
        } else if (event.type === "progress") {
          // Writing, or reading again (asked again after the model stopped): the thinking so far has ended.
          if (event.state === "writing" || event.state === "reading") endThinking(answer);
          answer.progress = { ...event, at: Date.now() };
          paint();
        } else if (event.type === "more_time") {
          answer.more_time = event;
          paint();
        } else if (event.type === "step_back") {
          answer.step_back = event;
        } else if (event.type === "vision") {
          answer.vision = event;
        } else if (event.type === "reading") {
          if (event.state === "running") answer.readingNow = event;
          else {
            if (event.label) answer.reading = event;
            answer.readingNow = null;
          }
          paint();
        } else if (event.type === "waiting") {
          answer.later = { id: event.id, state: "waiting", email_id: mail };
          paint();
          lookAround();
        } else if (event.type === "error") {
          answer.text = (answer.text ? answer.text + "\n\n" : "") + event.text;
          paint();
        } else if (event.type === "delta") {
          endThinking(answer);
          answer.text += event.text;
          paint();
        }
        const said = answer.waiting;
        watch.event(event);
        if (said) paint(); // the model goes on: the line that it took long goes
      }, { signal: answering.signal });
    } catch (error) {
      lost = error.name !== "AbortError" && !(error.status > 0);
      failed = true;
      if (error.name === "AbortError") answer.stopped = true;
      // Another answer is being written (409), or the database couldn't take the question (503): nothing was asked.
      else if (error.status === 409 || error.status === 503) refused = error.message;
      // CloseDesk not answering says so, and what to do, in its own words: not in brackets, nor with "Try again".
      else answer.text = (answer.text ? answer.text + "\n\n" : "") + (error.status === 0 ? error.message : `Something went wrong (${error.message}). Try again.`);
    }
    // Ended while it still thought (out of time, an error): the box keeps how long it thought, not a growing count.
    endThinking(answer);
    watch.end();
    if (!lost) shared().asked.set(null);
    live = answering = null;
    setBusy(false);
    answer.pending = false;
    if (refused) {
      talk.turns.splice(talk.turns.indexOf(answer) - 1, 2);
      if (onScreen()) renderChat();
      hold(question, emailId, refused);
      if (chatId) lookAgain(chatId);
      return;
    }
    if (failed && !taken) {
      answer.unasked = true; // the question is back in the box: nothing to copy or ask again
      giveBack(talk.id, question, emailId);
    }
    if (!answer.text && !answer.stopped && !answer.later) answer.text = "I didn't get an answer. Try asking another way.";
    paint();
    chatNews(talk.id);
    if (onScreen()) chatInput.focus({ preventScroll: true });
    if (missed && chatId) {
      missed = false;
      lookAgain(chatId);
    } else if (waits()) {
      lookLater(chatId, LOOK_AGAIN_MS);
      theModel.soon();
    }
  }

  /* ---------- The local model, and the answers that wait for it ---------- */

  /* As in the workspace's chat (ui/chat.js), with the same words (ui/model_state.js, ui/waiting.js). A CloseDesk that
     can't say where the model stands leaves everything here as it was, and isn't asked again on this page. */

  const AROUND_MS = 15000;
  const strip = $("#chat .chat-model");
  const fabDot = $(".dot", chatToggle || document.createElement("i"));
  const fabWas = fabDot && { dot: fabDot.className, title: chatToggle.title }; // as the page was written
  const chatOpen = () => Boolean(chat) && !chat.hidden;
  const waits = () => turns.some((turn) => turn.later && turn.later.state !== "over");
  const letGo = new Set(); // the waiting questions "Don't wait" was pressed for
  const laterSaid = new WeakMap(); // each box under an answer that waits, and what it says
  let waitingAll = 0; // questions waiting for the model, in every conversation
  let shown = null; // the full answer last said or put in sight here, and when: { id, at }
  let untold = false; // a full answer came, and another message is in the way of saying so
  let around = null; // the look around on its way: never two at once
  let lookOnce = false; // and once more after it
  let aroundTimer = 0;
  let stripSaid = "";

  const theModel = shared().watchModel({
    open: chatOpen,
    waits: () => waitingAll > 0 || waits(),
    changed() {
      drawStrip();
      for (const turn of turns) if (turn.later && bubbles.get(turn)) drawLater(turn, bubbles.get(turn));
    },
  });

  if (window.CloseDeskPage) window.CloseDeskPage.model = theModel; // the first set-up says how it stands as the chat does

  const settingsOr = (next, button, link) => {
    button.hidden = !next || Boolean(next.href);
    link.hidden = !next || !next.href;
    if (!next) return;
    (next.href ? link : button).textContent = next.label;
    if (next.href) link.href = next.href;
    else button.dataset.do = next.id;
  };

  /* The line at the top, its button and details, and the dot on Ask CloseDesk. Its parts stay the same elements, so the
     keys and what was opened stay as they were while it changes. */
  function drawStrip() {
    const now = theModel.now();
    const as = now && shared().modelDot(now);
    if (fabDot) {
      fabDot.className = as ? `dot ${{ live: "on", getting: "getting" }[as.dot] || "off"}` : fabWas.dot;
      chatToggle.title = as ? as.title : fabWas.title;
    }
    if (!strip) return;
    strip.hidden = !now;
    $("[data-chat-model]", chat).hidden = Boolean(now);
    if (!now) return;
    const { modelLine: line, modelDetails, modelButton } = shared();
    const button = $("button", strip);
    const link = $("a", strip);
    const keys = [button, link].includes(document.activeElement);
    $(".model-dot", strip).className = `model-dot ${as.dot}`;
    $(".model-line", strip).textContent = line(now);
    $(".model-said", strip).innerHTML = modelDetails(now).map((text) => `<p>${escapeHtml(text)}</p>`).join("");
    settingsOr(modelButton(now), button, link);
    if (theModel.doing()) claim(button);
    else release(button);
    if (keys) [button, link, $("summary", strip)].find((each) => !each.hidden).focus({ preventScroll: true }); // the button may be gone
    $(".model-problem", strip).textContent = theModel.problem();
    const said = line(now, { percent: false });
    if (stripSaid && stripSaid !== said) $(".unseen", strip).textContent = said; // not the first time, and not each percent
    stripSaid = said;
  }

  /* A saved turn as it is shown. ``later``: { id, state } while its full answer is still to come. */
  function fromSaved(turn) {
    const later = turn.waiting && turn.waiting.id && !letGo.has(turn.waiting.id) ? turn.waiting : null;
    return { ...turn, waiting: "", later };
  }

  /* Under the answer looked up: why there is no more yet, and that it comes by itself. */
  function drawLater(turn, el) {
    const box = $(".msg-later", el);
    if (!box || !turn.later) return;
    const { id, state, why, again = true } = turn.later;
    const now = theModel.now();
    const line = shared().waitingLine(state, now, why);
    const next = state === "waiting" && shared().notRunning(now) ? shared().modelButton(now) : null;
    const said = JSON.stringify([id, state, line, again, next, theModel.doing()]);
    if (laterSaid.get(box) === said) return; // nothing else to say: what is being read or pressed stays
    laterSaid.set(box, said);
    const held = box.contains(document.activeElement) ? document.activeElement.textContent : "";
    box.innerHTML =
      `<p>${escapeHtml(line)}</p><div class="later-row"><button type="button" class="ghost tiny" data-later="model"></button><a class="ghost tiny"></a>` +
      `<button type="button" class="ghost tiny" data-later="${state === "over" ? "again" : "stop"}">${state === "over" ? "Ask again" : "Don't wait"}</button></div>`;
    settingsOr(next, $("[data-later='model']", box), $("a", box));
    if (theModel.doing()) claim($("[data-later='model']", box));
    $("[data-later]:last-child", box).hidden = state === "over" && !again; // the email it is about was removed: asking again can't help
    $("[data-later='model']", box).onclick = () => theModel.act(next.id);
    $("[data-later]:last-child", box).onclick = (event) => {
      if (state !== "over") return dontWait(turn, event.currentTarget);
      const question = turns[turns.indexOf(turn) - 1];
      // About the email it was about, or about all mail: not whatever is open now.
      if (event.detail > 1 || !question || waitsForAnother(turn)) return;
      ask(question.text, turn.later.email_id || null, turn);
      chatInput.focus({ preventScroll: true });
    };
    if (held) ($$("button, a", box).find((each) => !each.hidden && each.textContent === held) || chatInput).focus({ preventScroll: true });
  }

  /* Draw one answer again where it is. What is read stays in its place, and keys on a button that went go to the box. */
  function redraw(turn) {
    const el = bubbles.get(turn);
    if (!el || !el.isConnected) return;
    const held = el.contains(document.activeElement);
    shared().keepPlace(chatLog, () => renderTurn(turn, el));
    if (held && !el.contains(document.activeElement)) chatInput.focus({ preventScroll: true });
  }

  async function dontWait(turn, button) {
    if (!claim(button)) return;
    const id = chatId;
    const token = turn.later.id;
    const response = await fetch("/chat/waiting/stop", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ id: token }) }).catch(() => null);
    const reply = response && response.ok ? await response.json().catch(() => null) : null;
    if (!reply) {
      release(button);
      return toast(response ? "CloseDesk is still waiting with this question. Try again in a moment." : NOT_ANSWERING, 8000);
    }
    if (reply.stopped) {
      letGo.add(token);
      if (turn.later && turn.later.id === token) {
        turn.later = null;
        redraw(turn);
      }
      chatNews(id);
    }
    // Not stopped: its full answer was there already, or it was given up.
    if (id === chatId && loaded) await lookAgain(id);
    if (button.isConnected) release(button);
    lookAround();
  }

  /* Put what became of the waiting answers in their place, one by one: the rest of the conversation, an answer being
     written below included, isn't drawn again. */
  function takeLater(saved) {
    turns.forEach((turn, i) => {
      if (turn.role !== "assistant" || turn.pending) return;
      const there = shared().savedFor(saved, turns, i);
      if (!there) return;
      const next = fromSaved(there);
      const was = turn.later;
      const hidden = there.mode === "safety" && turn.mode !== "safety"; // what it drew on is held since
      if (next.later && was && next.later.id === was.id && !hidden) {
        if (next.later.state === was.state) return;
        if (next.later.state !== "over") {
          turn.later = { ...was, ...next.later };
          return shared().keepPlace(chatLog, () => drawLater(turn, bubbles.get(turn)));
        }
      } // over: drawn with why, and with what would help
      if (!next.later && !was && !next.late) return;
      for (const key of Object.keys(turn)) delete turn[key];
      Object.assign(turn, next);
      redraw(turn);
      if (!was || next.later || !chatOpen() || document.hidden) return;
      if (shared().inSight(chatLog, bubbles.get(turn))) {
        shared().markTold(was.id); // seen here: no window says it came
        shown = { id: was.id, at: Date.now() };
      } else untold = true; // above or below what is on screen: said (tellAnswered)
    });
  }

  /* Where the model stands, and which full answers came: as a page is opened or come back to, and every quarter of a
     minute only while a question waits. A click opens another page here, so the answer mostly comes on a later one. */
  function lookAround() {
    if (around) {
      lookOnce = true; // it may have been asked before what this look is for
      return around;
    }
    clearTimeout(aroundTimer);
    around = (async () => {
      await theModel.look();
      if (!theModel.now()) return;
      const response = await fetch("/api/state", { headers: JSON_HEADERS, cache: "no-store" }).catch(() => null);
      const state = response && response.ok ? await response.json().catch(() => null) : null;
      if (!state) return;
      // Said to the first page that asks, here or in the workspace (web_api.py).
      if (state.shortcut_note) toast(state.shortcut_note, 20000);
      tellAnswered(state.chat || {});
    })().finally(() => {
      around = null;
      theModel.soon();
      const now = theModel.now();
      if (lookOnce) {
        lookOnce = false;
        return void lookAround();
      }
      // "CloseDesk isn't answering" in sight is looked at again too: it may be back.
      const back = chatOpen() && now && ["unanswered", "unknown"].includes(now.state);
      if (now && !document.hidden && (waitingAll > 0 || untold || waits() || back)) aroundTimer = setTimeout(lookAround, AROUND_MS);
    });
    return around;
  }

  /* A full answer that came where nobody saw it is said, once in all of CloseDesk's windows. */
  function tellAnswered({ waiting = 0, answered = [] }) {
    waitingAll = waiting;
    untold = false;
    if (document.hidden) return; // nobody would see it: said when the page is looked at again
    const { toldAlready, inSight, markTold, firstToTell, answerCame } = shared();
    for (const item of answered) {
      if (toldAlready(item.id)) continue;
      if (chatOpen() && item.chat_id === chatId) {
        if (!loaded || loadingNow) return void (untold = true);
        if (turns.some((turn) => turn.later && turn.later.id === item.id)) return void lookAgain(chatId);
        const there = turns.find((turn) => turn.late === item.id);
        if (!there || inSight(chatLog, bubbles.get(there))) {
          markTold(item.id);
          continue;
        }
      }
      untold = true; // one at a time, and never in the place of another message: the next look says the rest
      if (!$("#toast").hidden) return;
      firstToTell(item.id).then((first) => {
        if (!first) return;
        shown = { id: item.id, at: Date.now() };
        toast(answerCame(item), 12000, null, () => showAnswer(item));
      });
      return;
    }
  }

  /* Open the chat at a full answer: its question at the top, the keys on the answer. */
  async function showAnswer(item) {
    closeHistory();
    if (item.chat_id !== chatId) await loadChat(item.chat_id);
    openChat(false);
    await chatLoaded();
    if (item.chat_id === chatId && turns.some((turn) => turn.later && turn.later.id === item.id)) await lookAgain(chatId);
    if (!chatOpen()) return;
    const at = item.chat_id === chatId ? shared().answerAt(turns, item) : -1;
    const el = bubbles.get(turns[at]);
    if (!el || !el.isConnected) return chatInput.focus({ preventScroll: true }); // the conversation was deleted since
    const first = bubbles.get(turns[at - 1]) || el;
    chatLog.scrollTop += first.getBoundingClientRect().top - chatLog.getBoundingClientRect().top - 14;
    el.tabIndex = -1;
    el.focus({ preventScroll: true });
  }

  if (chat) {
    $("button", strip).addEventListener("click", (event) => theModel.act(event.currentTarget.dataset.do));
    document.addEventListener("visibilitychange", () => document.hidden || lookAround());
    window.addEventListener("pageshow", (event) => event.persisted && lookAround());
    // Another page was clicked just as the answer, or the word of it, came: nobody read it, so the next page says it.
    window.addEventListener("pagehide", () => shown && Date.now() - shown.at < 1500 && shared().forgetTold(shown.id));
    lookAround();
  }

  /* A button that waits is marked busy, not switched off, which would drop the keyboard off the page. False when it is
     waiting already, so a second press does nothing. */
  function claim(button) {
    if (button.getAttribute("aria-disabled") === "true") return false;
    button.setAttribute("aria-disabled", "true");
    return true;
  }
  const release = (button) => button.removeAttribute("aria-disabled");

  /* ---------- More time for a slow model ---------- */

  /* The model ran out of time: how long it was given, how long it likely needs (prefilled), and Save and ask again,
     which keeps the new wait for that model and asks the same question again in this conversation. */
  function moreTimeOffer(offer) {
    return (
      `<form class="more-time" novalidate data-more-time data-model="${escapeHtml(offer.model)}" data-question="${escapeHtml(offer.question || "")}" data-email="${escapeHtml(offer.email_id || "")}">` +
      `<p>${escapeHtml(offer.text)}</p>` +
      `<label>Minutes <input type="number" name="minutes" min="2" max="120" step="1" inputmode="numeric" value="${Number(offer.suggest) || ""}"></label> ` +
      `<button type="submit">Save and ask again</button>` +
      `<span class="more-time-status" role="status" aria-live="polite"></span></form>`
    );
  }

  document.addEventListener("submit", async (event) => {
    const form = event.target.closest("[data-more-time]");
    if (!form) return;
    event.preventDefault();
    const status = $(".more-time-status", form);
    const turn = answerOf(form); // now: the answer may be drawn again meanwhile
    const button = $("button", form);
    if (button.getAttribute("aria-disabled") === "true") return; // saved, or being saved
    if (busy) {
      // The chat asks one question at a time: nothing is saved, so the button still works once the answer is done.
      status.textContent = "Another answer is being written. Once it is done, save and ask again.";
      return;
    }
    claim(button);
    try {
      const response = await fetch("/chat/wait", {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({ model: form.dataset.model, minutes: $("input", form).value.trim() }),
      });
      const reply = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(reply.detail || `CloseDesk had an error (${response.status})`);
      status.textContent = reply.message || "Saved.";
      // The same question about the same email, or about all mail (null) if it was: not whatever is open now.
      ask(form.dataset.question, form.dataset.email || null, turn);
    } catch (error) {
      status.textContent = error.message;
      release(button);
    }
  });

  /* ---------- Reloading a model that ran out of memory ---------- */

  /* The model ran out of memory with the context CloseDesk gave it: nothing is reloaded until the user says so.
     Reload and ask again loads it with the smaller context offered and asks the same question again in this
     conversation; Keep as is puts the offer away and changes nothing. */
  function stepBackOffer(offer) {
    return (
      `<div class="step-back" data-step-back data-model="${escapeHtml(offer.model)}" data-size="${Number(offer.size) || 0}" data-question="${escapeHtml(offer.question || "")}" data-email="${escapeHtml(offer.email_id || "")}">` +
      `<p>${escapeHtml(offer.text)}</p>` +
      `<button type="button" data-action="step-back">Reload and ask again</button> ` +
      `<button type="button" class="ghost" data-action="step-back-keep">Keep as is</button> ` +
      `<span class="step-back-status" role="status" aria-live="polite"></span></div>`
    );
  }

  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-action='step-back'], [data-action='step-back-keep']");
    if (!button) return;
    const box = button.closest("[data-step-back]");
    if (!box || button.getAttribute("aria-disabled") === "true") return;
    // Answered: not offered again when this conversation is drawn again.
    const settled = () => turns.forEach((turn) => turn.step_back && (turn.step_back.closed = true));
    if (button.dataset.action === "step-back-keep") {
      chatInput.focus({ preventScroll: true }); // the buttons go: the keys stay in the chat
      box.remove(); // nothing changes: the model stays as it is
      settled();
      // Kept for good: not offered again when the conversation is opened again.
      if (chatId) fetch(`/chats/${encodeURIComponent(chatId)}/step-back-closed`, { method: "POST", headers: JSON_HEADERS, body: "{}" }).catch(() => {});
      return;
    }
    const status = $(".step-back-status", box);
    const turn = answerOf(box);
    if (busy) {
      status.textContent = "Another answer is being written. Once it is done, reload and ask again.";
      return;
    }
    const buttons = Array.from(box.querySelectorAll("button"));
    buttons.forEach(claim);
    status.textContent = `Reloading ${box.dataset.model} in LM Studio with ${Number(box.dataset.size).toLocaleString("en-US")} tokens…`;
    // No other question while it reloads: it would go to the model mid-reload, and this one wouldn't be asked again.
    setBusy(true, true);
    const free = () => setBusy(false);
    try {
      const response = await fetch("/chat/step-back", {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({ model: box.dataset.model, size: Number(box.dataset.size), chat_id: chatId }),
      });
      const reply = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(reply.detail || `CloseDesk had an error (${response.status})`);
      status.textContent = reply.message || "Reloaded.";
      if (buttons.includes(document.activeElement)) chatInput.focus({ preventScroll: true });
      buttons.forEach((each) => each.remove());
      settled();
      free();
      // The same question about the same email, or about all mail (null) if it was: not whatever is open now.
      ask(box.dataset.question, box.dataset.email || null, turn);
    } catch (error) {
      free();
      status.textContent = error.message;
      buttons.forEach(release);
    }
  });

  /* ---------- Reading a scan with the vision model ---------- */

  function visionOffer(offer) {
    const href = `/inbox/${encodeURIComponent(offer.email_id)}/files/${Number(offer.n)}/vision`;
    return (
      `<div class="vision-offer"><p>${escapeHtml(offer.text || "")}</p>` +
      `<button type="button" class="ghost" data-action="vision-read" data-href="${escapeHtml(href)}" data-question="${escapeHtml(offer.question || "")}" data-email="${escapeHtml(offer.email_id || "")}">Read with the vision model</button>` +
      `<span class="vision-status" data-vision-status aria-live="polite"></span></div>`
    );
  }

  /* Starts the read (a background job, one at a time) and follows it. On the file page the page then shows both
     readings; in the chat, the question can be asked again to use them. */
  async function visionRead(button) {
    const box = button.closest(".vision-offer, .vision-box") || button.parentElement;
    const status = $("[data-vision-status]", box);
    const say = (text) => {
      if (status) status.textContent = text;
    };
    if (!claim(button)) return;
    try {
      const response = await fetch(button.dataset.href, { method: "POST", headers: { "X-CloseDesk": "1" } });
      const reply = await response.json().catch(() => ({}));
      if (!reply.started) {
        say(reply.message || `It didn't start (CloseDesk had error ${response.status}).`);
        release(button);
        return;
      }
      say(reply.message || "Reading…");
      for (;;) {
        await new Promise((done) => setTimeout(done, 2000));
        const job = await (await fetch("/process/status")).json();
        if (job.state === "running") {
          say(`Reading ${job.note || ""}${job.total > 1 ? ` · ${job.done} of ${job.total}` : ""}…`);
          continue;
        }
        if (job.state === "error") {
          say(`It stopped: ${job.error}`);
          release(button);
          return;
        }
        const read = job.result && job.result.kind === "vision" ? job.result.pages : 0;
        say((job.result && job.result.message) || "Done.");
        if (!read) {
          // Nothing was read (every page failed, or it was stopped first): say why and offer the read again.
          release(button);
          return;
        }
        if (box.hasAttribute("data-reload")) {
          if (!inUse()) return location.reload();
          const show = document.createElement("button");
          show.type = "button";
          show.className = "ghost";
          show.textContent = "Show both readings";
          show.addEventListener("click", () => location.reload());
          const keys = document.activeElement === button;
          button.replaceWith(show);
          if (keys) show.focus({ preventScroll: true });
          return;
        }
        if (button.dataset.question) {
          const again = document.createElement("button");
          again.type = "button";
          again.className = "ghost";
          again.dataset.ask = button.dataset.question;
          // A file added to the conversation is read with the conversation; an email's file, about that email.
          if (button.dataset.email && !button.dataset.email.startsWith("chat-")) again.dataset.askEmail = button.dataset.email;
          again.textContent = "Ask again";
          box.append(again);
        }
        if (document.activeElement === button) (box.querySelector("button[data-ask]") || chatInput).focus({ preventScroll: true });
        button.remove();
        return;
      }
    } catch (error) {
      say(`Couldn't follow the read (${error.message}). It may still be running; see Settings.`);
      release(button);
    }
  }

  function askFile(id, file, mode) {
    if (mode === "summary") {
      return ask(`Summarize the attachment "${file}": what it is, the key figures, and anything I need to act on.`, id);
    }
    openChat(false);
    // What is typed already stays, after the file's name (this one's, not another's before it).
    const typed = about?.file && aboutBox() !== undefined ? chatInput.value.slice(about.lead.length) : chatInput.value;
    about = { lead: `About "${file}": `, id, file: true };
    chatInput.value = about.lead + typed.trimStart();
    chatInput.focus();
    chatInput.setSelectionRange(chatInput.value.length, chatInput.value.length);
  }

  /* Past conversations */

  const historyPanel = $("#chat .chat-history");
  const historySearch = $("#chat .chat-history input");
  const historyList = $("#chat .chat-history-list");

  function dayLabel(iso) {
    const when = new Date(iso);
    if (Number.isNaN(when.getTime())) return "";
    const days = Math.round((zoneDay(new Date()) - zoneDay(when)) / 86400000);
    if (days === 0) return "Today";
    if (days === 1) return "Yesterday";
    if (days < 7) return "This week";
    return when.toLocaleDateString(undefined, { month: "long", year: "numeric", timeZone: displayZone });
  }

  /* The list from before shows while the new one is on its way: keys already on one of its buttons stay on that
     button, or go to the search box when it isn't listed any more. */
  function drawHistory(html) {
    const held = historyList.contains(document.activeElement) ? document.activeElement : null;
    historyList.innerHTML = html;
    if (!held) return;
    const name = held.dataset.chatOpen ? "chatOpen" : "chatDelete";
    const same = held.dataset[name] && $$("button", historyList).find((button) => button.dataset[name] === held.dataset[name]);
    (same || historySearch).focus({ preventScroll: true });
  }

  async function showHistory(limit = 100) {
    const query = historySearch.value.trim();
    const response = await fetch(`/chats?q=${encodeURIComponent(query)}&limit=${limit}`).catch(() => null);
    if (!response || !response.ok) {
      const why = response ? `Past conversations couldn't be loaded (CloseDesk had error ${response.status}).` : NOT_ANSWERING;
      drawHistory(`<li class="chat-history-empty" role="status">${escapeHtml(why)}</li>`);
      return;
    }
    const { chats: saved, total } = await response.json();
    if (!saved.length) {
      drawHistory(`<li class="chat-history-empty">${query ? "No conversation mentions that." : "Your conversations will show up here."}</li>`);
      return;
    }
    let group = "";
    const rows = saved
      .map((item) => {
        const label = dayLabel(item.updated_at);
        const heading = label !== group ? `<li class="chat-history-day">${escapeHtml((group = label))}</li>` : "";
        const time = `${dayWord(item.updated_at)}, ${timeWord(item.updated_at)}`;
        const bits = [`${item.questions} question${item.questions === 1 ? "" : "s"}`];
        if (item.files) bits.push(`${item.files} file${item.files === 1 ? "" : "s"}`);
        return (
          heading +
          `<li class="chat-history-item${item.id === chatId ? " current" : ""}">` +
          `<button type="button" class="chat-history-open" data-chat-open="${escapeHtml(item.id)}">` +
          `<b>${escapeHtml(item.title || "Files only")}</b><small>${escapeHtml(time)} · ${bits.join(" · ")}</small></button>` +
          `<button type="button" class="icon chat-history-delete" data-chat-delete="${escapeHtml(item.id)}" title="Delete this conversation" aria-label="Delete conversation: ${escapeHtml(item.title || "Files only")}">` +
          '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg>' +
          "</button></li>"
        );
      })
      .join("");
    const more =
      total > saved.length
        ? `<li class="chat-history-empty">The newest ${saved.length} of ${total}. <button type="button" class="tiny ghost" data-chat-more="${limit}">Show more</button></li>`
        : "";
    drawHistory(rows + more);
  }

  function toggleHistory() {
    if (!historyPanel) return;
    historyPanel.hidden = !historyPanel.hidden;
    $("[data-action='chat-history']", chat).classList.toggle("on", !historyPanel.hidden);
    $("[data-action='chat-history']", chat).setAttribute("aria-expanded", String(!historyPanel.hidden));
    if (!historyPanel.hidden) {
      showHistory();
      historySearch.focus();
    }
  }

  function closeHistory() {
    if (!historyPanel || historyPanel.hidden) return false;
    const inside = historyPanel.contains(document.activeElement);
    historyPanel.hidden = true;
    const button = $("[data-action='chat-history']", chat);
    button.classList.remove("on");
    button.setAttribute("aria-expanded", "false");
    if (inside) button.focus(); // not left on something out of sight
    return true;
  }

  async function deleteChat(id) {
    const ask = shared().confirmAfterKeys || ((question) => window.confirm(question));
    if (!(await ask("Delete this conversation and the files added to it?"))) return;
    const response = await fetch(`/chats/${encodeURIComponent(id)}/delete`, { method: "POST", headers: JSON_HEADERS }).catch(() => null);
    // Not there any more (deleted in another window): it comes off this list too.
    if (!response || (!response.ok && response.status !== 404)) return toast("That conversation couldn't be deleted.");
    if (!response.ok) toast("That conversation was already deleted.");
    if (live && live.id === id) stopAnswer();
    // Its words go with it.
    drafts((kept) => delete kept[id]);
    if (id === boxOf) {
      chatInput.value = "";
      about = null;
    }
    if (id === chatId) {
      rememberChat(null);
      loadChat(null);
    }
    const at = $$("[data-chat-delete]", historyList).findIndex((button) => button.dataset.chatDelete === id);
    await showHistory();
    // The keys go to the conversation that took its place, else to the search box.
    const rows = $$("[data-chat-open]", historyList);
    if (!historyPanel.hidden) (rows[Math.min(Math.max(at, 0), rows.length - 1)] || historySearch).focus();
  }

  /* Files added to the conversation */

  const filesRow = $("#chat .chat-files");
  const fileInput = $("#chat .chat-file-input");
  const dropZone = $("#chat .chat-drop");

  const fileSize = (bytes) =>
    bytes >= 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : bytes >= 1e3 ? `${Math.round(bytes / 1e3)} KB` : `${bytes} B`;

  // Files taken out of a conversation while this page is open, each with the word its Undo asks with.
  let takenOut = [];

  function renderFiles() {
    if (!filesRow) return;
    const pending = addingHere();
    const gone = takenOut.filter((each) => each.id === chatId && !chatFiles.some((file) => file.name === each.name));
    filesRow.hidden = !chatFiles.length && !pending.length && !gone.length;
    filesRow.innerHTML =
      chatFiles
        .map(
          (file) =>
            `<span class="chat-file${file.text ? "" : " no-text"}" title="${file.text ? "" : "No readable text found"}">` +
            `<a href="${escapeHtml(file.href)}" target="_blank" rel="noopener">${escapeHtml(file.name)}</a>` +
            `<small>${fileSize(file.size)}</small>` +
            `<button type="button" data-file-remove="${file.n}" aria-label="Remove ${escapeHtml(file.name)}" title="Remove">&times;</button></span>`
        )
        .join("") +
      gone.map((each) => `<span class="chat-file removed">Removed ${escapeHtml(each.name)}<button type="button" data-file-back="${escapeHtml(each.undo)}" aria-label="Undo removing ${escapeHtml(each.name)}">Undo</button></span>`).join("") +
      pending.map((name) => `<span class="chat-file pending">${escapeHtml(name)}<small>Reading…</small></span>`).join("");
  }

  /* The conversation files are added to: the one shown, or a new one. Another shown meanwhile stays on screen. */
  // A request the chat couldn't make, in CloseDesk's own words when it sent some (the database is busy, the disk full).
  async function notTaken(response) {
    const data = await response.json().catch(() => ({}));
    const why = typeof data.detail === "string" ? data.detail : "";
    return Object.assign(new Error(why || `CloseDesk had error ${response.status}`), { said: Boolean(why) });
  }

  function ensureChat() {
    if (chatId) return Promise.resolve(chatId);
    const round = chatRound;
    if (making && making.round === round) return making.id;
    const made = (async () => {
      const response = await fetch("/chats", { method: "POST", headers: JSON_HEADERS });
      if (!response.ok) throw await notTaken(response);
      const { id } = await response.json();
      for (const upload of adding) if (!upload.id && upload.round === round) upload.id = id;
      if (!chatId && round === chatRound) rememberChat(id, true);
      return id;
    })();
    making = { round, id: made };
    const over = () => making?.id === made && (making = null);
    made.then(over, over);
    return made;
  }

  async function addFiles(list) {
    const files = Array.from(list || []);
    if (!files.length) return;
    // As in ask(): a conversation still loading would replace the list of files this upload returns.
    await chatLoaded();
    openChat(false);
    const upload = { id: chatId, round: chatRound, names: files.map((file) => file.name) };
    adding.push(upload);
    renderFiles();
    const what = files.length === 1 ? files[0].name : `${files.length} files`;
    let said = "";
    let trouble = false;
    let added = null;
    try {
      const id = await ensureChat();
      const form = new FormData();
      files.forEach((file) => form.append("files", file, file.name));
      const response = await fetch(`/chats/${encodeURIComponent(id)}/files`, { method: "POST", headers: { "X-CloseDesk": "1" }, body: form });
      if (!response.ok) throw await notTaken(response);
      const result = await response.json();
      added = result.files || [];
      if (live && live.id === id) live.files = added;
      chatNews(id);
      trouble = Boolean(result.problems && result.problems.length);
      const told = [...(result.problems || []), ...(result.notes || [])];
      said = told.length ? told.join(" ") : `Added ${what}. Ask away.`;
    } catch (error) {
      trouble = true;
      // A fetch that got no answer at all fails with a TypeError in the browser's own words.
      const why = error instanceof TypeError ? NOT_ANSWERING : error.said ? error.message : "";
      said = why ? `The files weren't added. ${why}` : `The files weren't added (${error.message}).`;
    }
    const here = isHere(upload);
    adding = adding.filter((other) => other !== upload);
    // Another conversation is shown by now: these files aren't in it, and only trouble with them is said.
    if (!here) return trouble ? toast(said, 8000) : undefined;
    if (added) chatFiles = added;
    // Said in the chat, above the box: a message over the page lay on the box it asks to type in.
    chatHint.textContent = said;
    renderFiles();
    chatInput.focus();
  }

  async function removeFile(n) {
    const id = chatId;
    const name = chatFiles.find((file) => String(file.n) === String(n))?.name;
    const response = await fetch(`/chats/${encodeURIComponent(id)}/files/${n}/delete`, { method: "POST", headers: JSON_HEADERS }).catch(() => null);
    if (id !== chatId) return;
    chatHint.textContent = response && response.ok ? "" : "That file couldn't be removed.";
    if (chatHint.textContent) return;
    const reply = await response.json();
    takenOut.push({ id, name, undo: reply.undo });
    filesChanged(id, reply.files || []);
    // The × went with the file: the keys go to its Undo.
    if (!document.activeElement || document.activeElement === document.body) $(`[data-file-back="${reply.undo}"]`, filesRow)?.focus();
  }

  async function putFileBack(undo) {
    const id = chatId;
    const gone = takenOut.find((each) => each.undo === undo);
    const response = await fetch(`/chats/${encodeURIComponent(id)}/files/restore`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ undo }) }).catch(() => null);
    if (id !== chatId) return;
    if (!response || !response.ok) {
      chatHint.textContent = (response && (await notTaken(response)).message) || "That file couldn't be put back.";
      return;
    }
    chatHint.textContent = "";
    takenOut = takenOut.filter((each) => each !== gone);
    filesChanged(id, (await response.json()).files || []);
    $(`[aria-label="Remove ${CSS.escape(gone.name)}"]`, filesRow)?.focus();
  }

  function filesChanged(id, now) {
    chatFiles = now;
    // Answers link to a file by its place in the list, which changed.
    for (const turn of turns)
      for (const source of turn.sources || [])
        if (source.id === `chat-${id}`) for (const file of source.files || []) file.n = chatFiles.find((each) => each.name === file.name)?.n || 0;
    renderChat();
    if (live && live.turns === turns) live.files = chatFiles;
    chatNews(id);
    renderFiles();
  }

  /* Size: drag the top-left corner, or switch to the large panel */

  function applySize() {
    if (!chat || chatWindow) return;
    let size = null;
    try {
      size = JSON.parse(localStorage.getItem(SIZE_KEY) || "null");
    } catch (error) {
      size = null;
    }
    const large = Boolean(size && size.large);
    chat.classList.toggle("large", large);
    $("[data-action='expand-chat']", chat).setAttribute("aria-pressed", String(large));
    chat.style.width = size && size.width && !large ? `${size.width}px` : "";
    chat.style.height = size && size.height && !large ? `${size.height}px` : "";
  }

  function saveSize(size) {
    try {
      if (size) localStorage.setItem(SIZE_KEY, JSON.stringify(size));
      else localStorage.removeItem(SIZE_KEY);
    } catch (error) {
      /* the size just isn't remembered */
    }
    applySize();
  }

  const grip = $("#chat .chat-grip");
  if (grip) {
    grip.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      const box = chat.getBoundingClientRect();
      const start = { x: event.clientX, y: event.clientY, width: box.width, height: box.height };
      chat.classList.remove("large");
      chat.classList.add("resizing");
      grip.setPointerCapture(event.pointerId);
      const move = (e) => {
        const width = Math.min(window.innerWidth - 24, Math.max(340, start.width + start.x - e.clientX));
        const height = Math.min(window.innerHeight - 24, Math.max(380, start.height + start.y - e.clientY));
        chat.style.width = `${width}px`;
        chat.style.height = `${height}px`;
      };
      const stop = () => {
        grip.removeEventListener("pointermove", move);
        chat.classList.remove("resizing");
        const box = chat.getBoundingClientRect();
        saveSize({ width: Math.round(box.width), height: Math.round(box.height) });
      };
      grip.addEventListener("pointermove", move);
      grip.addEventListener("pointerup", stop, { once: true });
      grip.addEventListener("pointercancel", stop, { once: true });
    });
    grip.addEventListener("dblclick", () => saveSize(null));
  }

  function toggleLarge() {
    saveSize(chat.classList.contains("large") ? null : { large: true });
  }

  /* The pop-out keeps the conversation on screen: an email or page it links to opens in the window it
     came from, or in a new tab when that window is closed or has gone to another site. */
  function openBeside(href) {
    try {
      const opener = window.opener;
      if (opener && !opener.closed && opener.location.origin === location.origin) {
        opener.location.href = href;
        opener.focus();
        return;
      }
    } catch (error) {
      /* another site's window: its address can't be read, so it isn't used */
    }
    window.open(href, "_blank", "noopener");
  }

  function popOut() {
    const about = currentEmailId();
    const popup = window.open("/chat/window" + (about ? `?email=${encodeURIComponent(about)}` : ""), "closedesk-chat", "popup,width=560,height=820");
    if (!popup) return toast("Your browser blocked the window. Allow pop-ups for CloseDesk and try again.");
    closeChat();
    loaded = false; // what is asked in that window shows here when the chat is opened again
  }

  if (chat) {
    applySize();
    chatForm.addEventListener("submit", (event) => {
      event.preventDefault();
      // Only a click on Stop stops an answer: Enter on the next question keeps the question, and the answer.
      if (busy) return event.submitter === chatSend ? stopAnswer() : chatInput.value.trim() ? notYet() : undefined;
      if (addingHere().length) return chatInput.value.trim() ? notYet() : undefined;
      if (sayTooLong()) return;
      const question = chatInput.value;
      const emailId = aboutBox();
      chatInput.value = "";
      about = null;
      ask(question, emailId);
    });
    chatInput.addEventListener("input", sayTooLong);
    // Send is Stop once it is pressed: the second click of a double-click doesn't end the answer.
    chatSend.addEventListener("click", (event) => event.detail > 1 && event.preventDefault());
    // Emptied, or begun with other words: about the email open again.
    chatInput.addEventListener("input", () => aboutBox() === undefined && (about = null));
    chatInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        chatForm.requestSubmit();
      }
    });
    // A question typed and not sent is in the box again after the page is loaded again or another is opened (this tab
    // only; the workspace's box keeps its own in the same place, ui/chat.js).
    takeOut();
    window.addEventListener("pagehide", putAway);
    chatInput.addEventListener("paste", (event) => {
      const files = event.clipboardData && event.clipboardData.files;
      if (files && files.length) {
        event.preventDefault();
        addFiles(files);
      }
    });
    if (chatToggle) chatToggle.addEventListener("click", () => (chat.hidden ? openChat() : closeChat()));
    fileInput.addEventListener("change", () => {
      addFiles(fileInput.files);
      fileInput.value = "";
    });
    let dragDepth = 0;
    const carriesFiles = (event) => event.dataTransfer && Array.from(event.dataTransfer.types || []).includes("Files");
    chat.addEventListener("dragenter", (event) => {
      if (!carriesFiles(event)) return;
      event.preventDefault();
      dragDepth++;
      dropZone.hidden = false;
    });
    chat.addEventListener("dragover", (event) => {
      if (carriesFiles(event)) event.preventDefault();
    });
    chat.addEventListener("dragleave", () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (!dragDepth) dropZone.hidden = true;
    });
    chat.addEventListener("drop", (event) => {
      if (!carriesFiles(event)) return;
      event.preventDefault();
      dragDepth = 0;
      dropZone.hidden = true;
      addFiles(event.dataTransfer.files);
    });
    let searchTimer = null;
    historySearch.addEventListener("input", () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => showHistory(), 200);
    });
    chat.addEventListener("click", (event) => {
      const open = event.target.closest("[data-chat-open]");
      if (open) {
        closeHistory();
        chatInput.focus(); // to go on with it
        return loadChat(open.dataset.chatOpen);
      }
      const more = event.target.closest("[data-chat-more]");
      if (more) {
        const had = Number(more.dataset.chatMore);
        // The first conversation it brings has the focus, as the button pressed is gone.
        return showHistory(had + 100).then(() => historyList.querySelectorAll("[data-chat-open]")[had]?.focus());
      }
      const remove = event.target.closest("[data-chat-delete]");
      if (remove) return deleteChat(remove.dataset.chatDelete);
      const back = event.target.closest("[data-file-back]");
      if (back) return event.detail > 1 ? undefined : putFileBack(back.dataset.fileBack);
      const file = event.target.closest("[data-file-remove]");
      // The second click of a double-click lands on the file that moved up.
      if (file) return event.detail > 1 ? undefined : removeFile(file.dataset.fileRemove);
    });
    // Another window (the pop-out or a second tab) switched conversations: follow it when idle.
    window.addEventListener("storage", (event) => {
      if (event.key === CHAT_KEY && !busy && event.newValue !== chatId) {
        chatId = event.newValue;
        if (!chat.hidden || chatWindow) loadChat(chatId);
        else loaded = false;
      }
      // Something was asked in this conversation, or its answer is there: look at it again.
      if (event.key === NEWS_KEY && event.newValue && event.newValue.split(" ")[0] === chatId) {
        if (atWork()) missed = true;
        else if (chat.hidden && !chatWindow) loaded = false;
        else if (loaded) lookAgain(chatId);
      }
    });
    if (chatWindow) openChat();
    // Asked on the page before this one, and its answer still being written: the panel is there on this page too.
    else if (chatId && shared().asked.get() === chatId) openChat(false);
  }

  /* ---------- One click handler for the whole page ---------- */

  /* The second click of a double-click: it would open the program or folder again, or save a second copy. */
  const ONCE = "a[download], [data-action^='open-']";
  window.addEventListener(
    "click",
    (event) => {
      if (event.detail < 2 || !event.target.closest?.(ONCE)) return;
      event.preventDefault();
      event.stopImmediatePropagation();
    },
    true
  );

  document.addEventListener("click", (event) => {
    if (event.defaultPrevented || event.button !== 0) return;
    const target = event.target;

    const actionButton = target.closest("[data-action]");
    if (actionButton) {
      const id = actionButton.dataset.id;
      // Shown as pressed until the program or the folder has opened, or it is said why not.
      const opening = (work) => claim(actionButton) && work().finally(() => release(actionButton));
      switch (actionButton.dataset.action) {
        case "open-original":
          return opening(() => openOriginal(id));
        case "open-codes":
          return opening(openCodes);
        case "open-failed":
          return opening(() => openFolder("/files-not-read/open"));
        case "print":
          return window.print();
        case "open-drop-folder":
          return opening(() => openFolder("/drop-folder/open"));
        case "draft":
          return draftReply(id, actionButton);
        case "copy-draft":
          return copyDraft(actionButton);
        case "ask":
          return ask("What does this email need from me?", id);
        case "ask-file":
          return askFile(id, actionButton.dataset.file, actionButton.dataset.mode);
        case "close-drawer":
          return closePreview();
        case "close-chat":
          return closeChat();
        case "new-chat":
          return newChat();
        case "copy-answer":
          return copyAnswer(actionButton);
        case "ask-again":
          return askAgain(actionButton);
        case "stop-elsewhere":
          return stopElsewhere(actionButton);
        case "chat-history":
          return toggleHistory();
        case "expand-chat":
          return toggleLarge();
        case "about-all-mail":
          delete document.body.dataset.emailId;
          $$(".chat-about, [data-ask^='Summarize this email']").forEach((el) => el.remove());
          history.replaceState(history.state, "", "/chat/window");
          fitStarters();
          return chatInput.focus();
        case "popout-chat":
          return popOut();
        case "attach-file":
          return fileInput.click();
        case "vision-read":
          return visionRead(actionButton);
      }
    }

    const suggestion = target.closest("[data-ask]");
    if (suggestion) return ask(suggestion.dataset.ask, suggestion.hasAttribute("data-ask-all") ? null : suggestion.dataset.askEmail, answerOf(suggestion));

    // Not the second click of the double-click that opened it, which lands here.
    if (target === backdrop) return event.detail > 1 ? undefined : closePreview();

    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;

    const link = target.closest("a[href]");
    if (link) {
      // From the preview to a part of the page under it ("See why"): the preview gives way.
      if (link.hash && link.pathname === location.pathname && drawer?.contains(link)) closePreview();
      if (chatWindow && !link.target && !link.hasAttribute("download") && link.origin === location.origin) {
        event.preventDefault();
        return openBeside(link.href);
      }
      const id = mailIdFromLink(link);
      if (id) {
        event.preventDefault();
        openPreview(id, link);
      }
      return;
    }

    const row = target.closest("[data-email]");
    if (row && !target.closest("button, form, input, select, textarea, label, details") && !window.getSelection().toString()) {
      openPreview(row.dataset.email, row);
    }
  });

  const contextSlider = $("[data-context-steps]");
  if (contextSlider) {
    const steps = JSON.parse(contextSlider.dataset.contextSteps);
    const form = contextSlider.closest("form");
    const showStep = () => {
      const step = steps[Number(contextSlider.value)] || steps[0];
      $("[data-context-label]", form).textContent = step.label;
      const text = $("[data-context-text]", form);
      text.textContent = step.text;
      text.className = `context-capacity ${step.tier}`;
    };
    contextSlider.addEventListener("input", showStep);
    showStep();
  }

  const citedPart = $(".file-part.target");
  if (citedPart && !location.hash) ($("mark.cited", citedPart) || citedPart).scrollIntoView({ block: "center" });

  /* A hold, an OK or "We have it" loads the page again: the keys go back to that bill or invoice, not to the top. */
  const KEYS_AT = "closedesk-keys-at";
  const rowOf = (form) => {
    const said = (name) => form.elements[name]?.value || "";
    if (form.closest("#paying")) return `pay ${said("bill")} ${said("state") === "ok" ? "ok" : "hold"}`;
    return form.closest("#statement") && form.elements.number ? `stmt ${said("number")}` : "";
  };
  document.addEventListener("submit", (event) => {
    const row = event.target instanceof HTMLFormElement ? rowOf(event.target) : "";
    try {
      if (row) sessionStorage.setItem(KEYS_AT, JSON.stringify([location.pathname, row, Date.now()]));
    } catch (error) {
      /* no storage: the page starts at its panel */
    }
  });
  try {
    const [path, row, at] = JSON.parse(sessionStorage.getItem(KEYS_AT) || "[]");
    sessionStorage.setItem(KEYS_AT, "[]");
    const form = path === location.pathname && Date.now() - at < 30000 ? $$("#paying form, #statement form").find((one) => rowOf(one) === row) : null;
    const control = form && $(form.closest("#paying") ? "summary" : "button", form.closest("details") || form);
    // Once the browser has gone to the panel, which takes the keys from where they were.
    if (control) window.addEventListener("load", () => setTimeout(() => control.focus()));
  } catch (error) {
    /* no storage */
  }

  // Later's menu (_later.html) closes when another opens, on a click elsewhere, and on Esc.
  const closeMenus = (except = null) => {
    const open = $$("details.later[open]").filter((menu) => menu !== except);
    open.forEach((menu) => (menu.open = false));
    return open[0];
  };
  document.addEventListener("click", (event) => closeMenus(event.target instanceof Element ? event.target.closest("details.later") : null), true);
  // One that opens below the window's edge is scrolled into sight.
  document.addEventListener("toggle", (event) => {
    if (event.target.matches?.("details.later[open]")) $(".later-pop", event.target).scrollIntoView({ block: "nearest" });
  }, true);

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      const menu = closeMenus();
      if (menu) {
        event.preventDefault();
        $("summary", menu).focus();
        return;
      }
      // "Put on hold" and "Note an OK": the form closes, and the keys go back to what opened it.
      const form = event.target instanceof Element ? event.target.closest(".pay-actions details[open]") : null;
      if (form) {
        event.preventDefault();
        form.open = false;
        $("summary", form).focus();
        return;
      }
      const inChat = !chatWindow && chat?.contains(event.target);
      // In a field of the preview (a reply draft, what it should say, why the category was wrong), Esc leaves the field,
      // not the preview, as in /app. The keys stay with what the field is part of, so the next Esc closes.
      if (!inChat && drawer?.contains(event.target) && shared().isTyping(event.target, { text: true })) {
        event.preventDefault();
        const around = event.target.closest(".draft-box, form") || $(".drawer-close", drawer);
        if (!around.matches("button")) around.tabIndex = -1;
        around.focus({ preventScroll: true });
        return;
      }
      if (closeHistory() || (inChat && closeChat()) || closePreview() || (!chatWindow && closeChat())) event.preventDefault();
      return;
    }
    // z is the Undo of the message while it is up, as in the workspace. Never while typing, or in the chat.
    if (event.key.toLowerCase() === "z" && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey && !isTyping(event.target) && !chat?.contains(event.target)) {
      const undo = $("#toast:not([hidden]) button[aria-keyshortcuts='z']");
      if (undo) {
        event.preventDefault();
        if (!event.repeat) undo.click();
      }
      return;
    }
    // With a preview open the search box is behind it: its draft or correction isn't lost to a "/".
    if (event.key === "/" && !isTyping(event.target) && !event.metaKey && !event.ctrlKey && !shell?.inert) {
      const search = $(".top-search input");
      if (search) {
        event.preventDefault();
        search.focus();
        search.select();
      }
    }
  });

  /* The colors chosen in Setup are written on <html> as a page is sent. A page the browser kept as it was (Back,
     from its back/forward cache) or one left open (the chat in a window of its own) asks again when it is shown, so
     it follows a change made since in Setup or the workspace. */
  async function followColors() {
    try {
      const response = await fetch("/api/settings/colors", { headers: { "X-CloseDesk": "1" }, cache: "no-store" });
      if (!response.ok) return;
      const look = (await response.json()).appearance;
      const html = document.documentElement;
      if (look.colors === "color-blind") html.dataset.colors = "color-blind";
      else delete html.dataset.colors;
      if (look.importance_words) html.dataset.importanceWords = "on";
      else delete html.dataset.importanceWords;
      if (look.text_size) html.dataset.textSize = look.text_size;
      else delete html.dataset.textSize;
      // Setup → Colors: its boxes show the change too, and what they show is what Save compares with (the form's
      // _was fields). A box ticked or unticked here and not saved yet stays as it is.
      const form = $("#colors form");
      if (!form) return;
      for (const [name, on, value] of [["colors", look.colors === "color-blind", (yes) => (yes ? "color-blind" : "standard")], ["importance_words", Boolean(look.importance_words), (yes) => (yes ? "1" : "0")]]) {
        const box = form.querySelector(`input[name="${name}"]`);
        const was = form.querySelector(`input[name="${name}_was"]`);
        if (!box || !was || value(box.checked) !== was.value) continue;
        box.checked = box.defaultChecked = on;
        was.value = value(on);
      }
    } catch (error) {
      /* CloseDesk isn't answering: the page stays as it is */
    }
  }
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    forgetNotice();
    followColors();
  });
  window.addEventListener("focus", followColors);

  /* A page is written for the day it was opened on: left open overnight (or on a laptop that slept), "Due today" is
     yesterday's. When the day has changed the page is loaded again, or, while it is being used, says so. A list is
     loaded again too when the mail changed meanwhile (new mail, one marked done in another tab): as it is come back to
     (``shown``), or once nobody has touched it for a minute, never under the pointer. */
  const writtenOn = document.body.dataset.day;
  const mailThen = document.body.dataset.mail; // the mail's mark as the page was written, on a list only
  let askedDay = -Infinity;
  let touched = tick();
  for (const name of ["pointermove", "pointerdown", "keydown", "wheel", "scroll"]) window.addEventListener(name, () => (touched = tick()), { capture: true, passive: true });
  async function followDay(shown = false) {
    if (!writtenOn || document.hidden || (!shown && tick() - askedDay < 5000)) return;
    askedDay = tick();
    try {
      const response = await fetch("/api/day", { headers: { "X-CloseDesk": "1" }, cache: "no-store" });
      if (!response.ok) return;
      const now = await response.json();
      // A note already up says the day it is now, and goes when that is the page's own day again (a clock set back).
      if (now.today === writtenOn) {
        $("#new-day")?.remove();
        const changed = mailThen && now.mail !== mailThen;
        const quiet = shown || tick() - touched > 60000;
        // A form on its way, words picked out to copy, an Undo still on the screen, or a run whose end loads the page
        // (_job.html): not now.
        if (changed && quiet && tick() - sentAt > 60000 && !inUse() && getSelection().isCollapsed && !$("#toast:not([hidden]) button, .job.running")) location.reload();
        return;
      }
      if (!inUse()) return location.reload();
      const words = `It is ${now.today_long} now, and this page is from an earlier day. `;
      if ($("#new-day")) {
        const first = $("#new-day").firstChild;
        if (first.textContent !== words) first.textContent = words;
        return;
      }
      const said = document.createElement("p");
      said.className = "notice";
      said.id = "new-day";
      said.setAttribute("role", "status");
      said.innerHTML = `${escapeHtml(words)}<a href="">Show it as it is today</a>`;
      $("a", said).addEventListener("click", (event) => {
        event.preventDefault();
        // Month-end with no month in its address moves on after the 20th: not from under a note that was typed.
        const [typed] = typedNotes();
        if (typed && !new URLSearchParams(location.search).has("month")) return location.assign(`/month-end?month=${fieldOf(typed, "month").value}`);
        location.reload();
      });
      $(".main .top").after(said);
    } catch (error) {
      /* CloseDesk isn't answering: asked again later */
    }
  }
  if (writtenOn) {
    window.addEventListener("focus", () => followDay());
    window.addEventListener("pageshow", (event) => event.persisted && followDay(true));
    document.addEventListener("visibilitychange", () => followDay(true));
    setInterval(followDay, 60000);
  }

  /* Setup: show the time in the zone being chosen, before it is saved. */
  const tzSelect = $("[data-tz-select]");
  const tzPreview = $("[data-tz-preview]");
  if (tzSelect && tzPreview) {
    const showZone = () => {
      const option = tzSelect.selectedOptions[0];
      if (!option) return;
      const p = zoneParts(new Date(), option.dataset.zone);
      const name = option.textContent.replace(/^This computer: /, "").replace(/^\([^)]*\)\s*/, "");
      const daylight = option.dataset.daylight ? " (daylight saving time)" : "";
      tzPreview.innerHTML =
        `Time there now: <b>${escapeHtml(`${p.weekday} ${p.month} ${Number(p.day)}, ${p.year}, ${shared().clockTime ? shared().clockTime(`2000-01-01T${p.hour}:${p.minute}`) : `${p.hour}:${p.minute}`}`)}</b>` +
        ` · ${escapeHtml(name)} is ${escapeHtml(option.dataset.now)} right now${daylight}.`;
    };
    tzSelect.addEventListener("change", showZone);
  }

  /* Headings in order for a screen reader: a panel's title is an h3 for its look, one step under the page's h1. */
  const above = [];
  for (const heading of $$(".main :is(h1, h2, h3, h4, h5, h6)")) {
    const tag = Number(heading.tagName[1]);
    while (above.length && above[above.length - 1].tag >= tag) above.pop();
    const level = above.length ? above[above.length - 1].level + 1 : 1;
    above.push({ tag, level });
    if (level !== tag) heading.setAttribute("aria-level", String(level));
  }
  afterCorrection(); // last: opening the preview again needs all of the page's parts
  // The full page says a refused correction on a page loaded afresh: its words go back in the box.
  bringBackCorrection($(".main") || document);
})();

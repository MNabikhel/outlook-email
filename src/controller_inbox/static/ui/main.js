/* The CloseDesk workspace: a side bar, a list, a reading pane and Ask CloseDesk, rendered in the browser
   from /api. Moving around changes the address (so Back works and a link reopens the same email) without
   reloading the page. */

import { $, h, icon, replace, settle, toast, plural, isTyping, keepTabIn, keysAfterReload, keysWereAsked, reducedMotion, skeletonList, skeletonReader, stateSaid, claim, release } from "./dom.js";
import { getJSON, inSentence, postJSON, unanswered, whenSlow } from "./api.js";
import { alsoWaiting, folded, hasWords, listSpec, loadList, markedFraud, needsReview, pageOf, rowEl, rowId, toReview, typedWords, wordsFor } from "./lists.js";
import { emailView, fileView, errorView, closeTip, draftReply, openOriginal, showPosition, toKept, undoWith } from "./reader.js";
import { typedAbout } from "./kept.js";
import { todayView, todayBrief, cameIn, clearFolder, fraudCheckLink, meetingsCard, getStarted, notRead, fraudView, codingView, codingBrief, billsView, billsBrief, digestView, emptyReader } from "./pages.js";
import { createSettings } from "./settings.js";
import { createSetup } from "./setup.js";
import { railLines, standing, underWay } from "./standing.js";
import { createChat } from "./chat.js";
import { createOverlays } from "./palette.js";
import { traceView } from "./trace.js";
import { vendorUrl, vendorView } from "./vendor.js";
import { calendarView, isDay, rangeOf } from "./calendar.js";
import { monthEndView, unsaved } from "./month_end.js";
import { chooseView, runView } from "./pay_run.js";
import { OTHER_HERE, SLOW, askOnOpening, isMine, waitForCloseDesk } from "./update_ask.js";
// In the CloseDesk window, what leaves CloseDesk opens where it would from a browser.
import { pageLoaded } from "./in_window.js";
import { chooseMail, setUpMailDrop } from "./drop_mail.js";

const enc = encodeURIComponent;
const root = document.documentElement;
const ws = $("#ws");
const listPane = $("#list");
const reader = $("#reader");

const S = {
  meta: null,
  route: null,
  cache: new Map(), // list key -> { data, items }
  want: new Map(), // list key -> how many rows "Load more" has asked for
  files: new Map(), // "id:n" -> file JSON
  stay: new Map(), // email id -> its place on Today, kept when one of its tasks is ticked (inPlace)
  cameOpen: false, // Today's line on what came in is open
  list: null, // { spec, data, items, error }
  headerKey: "",
  filter: "all",
  query: "",
  sel: null, // selected row key
  at: -1, // where that row stood, for the keys to go on from when it has gone
  gone: "", // the open email whose row has gone from the list, while the row chosen is the one after it
  drawn: "", // what the rows on the screen were made from (rowsFrom)
  made: new Map(), // row key -> { li, from, item }: this list's rows made so far, shown again as they are (rowFor)
  goneLast: "", // the row chosen then, when it is the one before it: the one that went was the last
  opening: null, // r or f pressed while its email is still opening: {key, id, typed}
  rows: 500, // how many of the list's rows are drawn (ROWS_DRAWN)
  top: 0, // where a list gone back to was scrolled, until its rows are here
  places: new Map(), // list key -> where it was left, for the browser's Back
  readAt: new Map(), // a page of the reading pane (placeOf) -> how far down it was read, for the browser's Back
  back: false, // the browser's Back or Forward is being followed
  returning: false, // the page gone back to isn't drawn yet
  searched: "", // the search asked for from the box, which keeps the keys until something is found (renderList)
  busy: new Set(), // the emails whose Done is on its way
  undo: [], // { short, act, close, button }: what was done that can be undone, the last one at the end (z)
  email: null, // the open email's JSON
  shown: "", // what the reading pane shows, so a repeat visit doesn't redraw it
  listToken: 0,
  emailToken: 0,
  poll: 0,
  polling: false, // a status check is on its way
  jobSeq: 0, // bumped when this page starts a job, so a status fetched before that doesn't undo it
  lookSeq: 0, // bumped when this page changes the colors, so a status fetched before that doesn't undo them
  topJob: "", // what the job bar shows
  focus: null, // { emailId, at: "heading" | "matter" }: where keys go once that email is drawn
};

/* ---------- Addresses ---------- */

function parse() {
  const parts = location.pathname.replace(/\/+$/, "").split("/").slice(2).map((part) => {
    try {
      return decodeURIComponent(part);
    } catch (error) {
      return part;
    }
  });
  const q = new URLSearchParams(location.search);
  const [first = "", second = "", third = "", fourth = ""] = parts;
  const route = { view: first || "today", list: "today", emailId: null, file: null, tab: q.get("tab") || "", date: q.get("date") || "" };
  if (first === "folder") route.list = `folder:${second}${q.get("done") === "1" ? ":done" : ""}`;
  else if (first === "all") route.list = q.get("q") ? `search:${q.get("q")}` : "all";
  else if (first === "tasks") route.list = `tasks:${q.get("status") || "open"}`;
  else if (first === "later") route.list = "later";
  else if (first === "fraud") route.list = "fraud";
  else if (first === "bills") route.list = "bills";
  else if (first === "coding") route.list = `coding:${q.get("status") || "review"}`;
  else if (["digest", "settings", "setup"].includes(first)) route.list = null;
  else if (first === "month-end") {
    route.list = null;
    route.month = q.get("month") || "";
  }
  else if (first === "pay-run") {
    route.list = null;
    route.run = /^\d{1,9}$/.test(q.get("run") || "") ? Number(q.get("run")) : null;
    route.change = q.get("change") === "1";
  }
  else if (first === "calendar") {
    route.list = null;
    route.calView = q.get("view") || "week";
    route.meeting = q.get("meeting") || "";
  } else if (first === "trace" && second) {
    route.list = null;
    route.traceId = second;
  } else if (first === "vendor" && second) {
    route.list = null;
    route.vendor = second;
  }
  else if (first === "mail") {
    route.emailId = second;
    route.list = q.get("in") || null;
    if (third === "file" && Number(fourth) > 0) route.file = Number(fourth);
  } else if (first !== "today") route.view = "today";
  return route;
}

const currentKey = () => (S.list ? S.list.spec.key : null);
const mailUrl = (id, key = currentKey()) => `/app/mail/${enc(id)}${key ? `?in=${enc(key)}` : ""}`;
const fileUrl = (id, n, tab, key = currentKey()) => `/app/mail/${enc(id)}/file/${n}?${new URLSearchParams({ ...(key ? { in: key } : {}), tab })}`;

/** The page of the classic view that shows what is open here; Today for what only the workspace has (the calendar). */
function classicUrl() {
  const { view, emailId, file, traceId, list, date } = S.route || {};
  const [key, value = ""] = (list || "").split(":");
  if (emailId || traceId) return `/inbox/${enc(emailId || traceId)}${file ? `/files/${file}` : ""}`;
  if (view === "vendor") return `/vendor/${enc(S.route.vendor)}`;
  if (view === "digest") return date ? "/digests" : "/digest";
  if (view === "month-end") return `/month-end${S.route.month ? `?month=${enc(S.route.month)}` : ""}`;
  if (view === "pay-run") return "/bills";
  if (key === "search") return `/inbox?q=${enc(list.slice(7))}`;
  if (view === "folder") return `/folder/${enc(value)}${list.endsWith(":done") ? "?done=1" : ""}`;
  if (view === "tasks") return `/actions?status=${enc(value)}`;
  if (view === "coding") return `/coding?status=${enc(value)}`;
  if (view === "all") return "/inbox";
  return ["later", "fraud", "bills", "settings"].includes(view) ? `/${view}` : "/";
}

function navigate(url, { replace: swap = false } = {}) {
  const here = location.pathname + location.search;
  // A section of Settings ("/app/settings#set-about"), with Settings open: shown there, and what is typed there stays.
  const [page, section = ""] = url.split("#");
  if (section && page === here && S.route && S.route.view === "settings" && settings.goTo(section)) return;
  if (!section && page === here && location.hash) history.replaceState(history.state, "", url);
  // Each address keeps the one it was opened from: closing an email opened from the calendar goes back there.
  if (url !== here) history[swap ? "replaceState" : "pushState"](swap ? history.state || {} : { from: here }, "", url);
  sync();
}

const openedFrom = () => (history.state && typeof history.state.from === "string" ? history.state.from : "");

window.addEventListener("popstate", () => {
  S.back = true; // the list gone back to is shown where it was left (ensureList)
  sync();
  S.back = false;
});

/* ---------- The side bar ---------- */

const NAV = [
  { id: "today", label: "Today", icon: "today", url: "/app", count: () => S.todayCount ?? "" },
  { id: "tasks", label: "Tasks", icon: "tasks", url: "/app/tasks", count: (m) => m.counts.open_actions },
  { id: "later", label: "Later", icon: "later", url: "/app/later", count: (m) => m.counts.later || "" },
  { id: "calendar", label: "Calendar", icon: "calendar", url: "/app/calendar" },
  { heading: "Mail" },
  { id: "folder:important", label: "Important", icon: "important", url: "/app/folder/important", count: (m) => m.counts.important },
  { id: "folder:informational", label: "Informational", icon: "informational", url: "/app/folder/informational", count: (m) => m.counts.informational },
  { id: "folder:reference", label: "Reference", icon: "reference", url: "/app/folder/reference", count: (m) => m.counts.reference },
  { id: "all", label: "All mail", icon: "all", url: "/app/all", count: (m) => m.counts.emails },
  { heading: "Review" },
  { id: "fraud", label: "Fraud check", icon: "fraud", url: "/app/fraud", count: (m) => m.counts.fraud_alerts, tone: "danger" },
  { id: "coding", label: "AP coding", icon: "coding", url: "/app/coding", count: (m) => (m.coding.waiting ? 0 : m.coding.review) },
  { id: "bills", label: "Bills to pay", icon: "bills", url: "/app/bills" },
  { id: "month-end", label: "Month-end", icon: "month", url: "/app/month-end" },
  { heading: "" },
  { id: "digest", label: "Daily digest", icon: "digest", url: "/app/digest" },
  { id: "settings", label: "Settings", icon: "settings", url: "/app/settings" },
];

function buildRail() {
  replace(
    $("#rail-nav"),
    NAV.map((item) =>
      item.heading !== undefined
        ? h("div", { class: "rail-heading" }, item.heading)
        : h(
            "a",
            { class: "rail-item", href: item.url, dataset: { nav: "", id: item.id }, title: item.label },
            icon(item.icon, 17),
            h("span", { class: "rail-label" }, item.label),
            item.count ? h("span", { class: `rail-count${item.tone ? ` ${item.tone}` : ""}`, dataset: { count: item.id } }) : null
          )
    )
  );
  replace($(".rail-toggle"), icon("sidebar", 17));
  nameRailToggle();
}

/** What the side bar's button would do now, as its name. */
function nameRailToggle() {
  const button = $(".rail-toggle");
  const said = root.dataset.rail === "collapsed" ? "Show the side bar labels" : "Collapse the side bar";
  button.setAttribute("aria-label", said);
  button.title = `${said} ( [ )`;
}

function updateRail(active) {
  const meta = S.meta;
  for (const item of NAV) {
    if (!item.id) continue;
    const link = $(`.rail-item[data-id="${item.id}"]`);
    if (!link) continue;
    const on = item.id === active;
    // A short window (or zoom) shows only part of the menu: the place just gone to is brought into it.
    if (on && !link.classList.contains("on")) link.scrollIntoView({ block: "nearest" });
    link.classList.toggle("on", on);
    if (on) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
    const badge = $(".rail-count", link);
    if (badge && meta) {
      const value = item.count(meta);
      badge.textContent = value === "" || value === undefined ? "" : String(value);
      badge.classList.toggle("zero", !value);
    }
  }
  if (!meta) return;
  // Drawn again only when what it says has changed, so that the keys stay on the row they are on.
  const foot = JSON.stringify([meta.finance, meta.days_to_close, classicUrl(), meta.closedesk && meta.closedesk.label]);
  if (foot === S.railFoot) return railStand();
  S.railFoot = foot;
  replace(
    $("#rail-foot"),
    h("div", { class: "rail-stand", id: "rail-stand", role: "group", "aria-label": "What is connected" }),
    meta.finance ? h("div", { class: "rail-chip close", title: `Month-end ${meta.close_label || meta.close_date}` }, h("b", null, String(meta.days_to_close)), h("span", { class: "rail-label" }, `day${meta.days_to_close === 1 ? "" : "s"} to month-end`)) : null,
    h("a", { class: "rail-item rail-classic", href: classicUrl(), title: "This page in the classic CloseDesk pages" }, icon("classic", 17), h("span", { class: "rail-label" }, "Classic view")),
    meta.closedesk ? h("span", { class: "rail-version rail-label", title: meta.closedesk.label }, meta.closedesk.label) : null
  );
  railStand();
}

/* ---------- What is connected ---------- */

/** The mail, the calendar and the local model as they stand now, a line each (standing.js). */
const standingNow = () => standing(S.meta && S.meta.standing, S.setup);

function railStand() {
  const box = $("#rail-stand");
  const lines = standingNow();
  const said = JSON.stringify(lines);
  if (!box || (box.dataset.said === said && box.children.length)) return;
  const on = box.contains(document.activeElement) ? document.activeElement.dataset.stand : "";
  box.dataset.said = said;
  replace(box, railLines(lines));
  if (on) $(`[data-stand="${on}"]`, box)?.focus({ preventScroll: true });
}

/** Ask how the model stands, where CloseDesk answers that: once a minute, and every few seconds while something is on
    its way. The chat asks (model_state.js), and tells the side bar and Settings what it hears: one look for them all. */
async function askSetup() {
  clearTimeout(S.setupTimer);
  if (S.updating) return;
  await chat.lookAtModel();
  askSetupLater();
}

/** How the model stands, as the chat was told just now; null: what the state of the workspace says of it is shown. */
function modelIs(view) {
  const before = JSON.stringify(standingNow());
  S.setup = { ...S.setup, model: view };
  if (JSON.stringify(standingNow()) === before) return;
  railStand();
  if (S.route && S.route.view === "settings") settings.stand();
}

/** One question to come at a time, whoever set the last one. */
function askSetupLater(wait = document.hidden ? 120000 : underWay(standingNow()) ? 3000 : 60000) {
  clearTimeout(S.setupTimer);
  S.setupTimer = setTimeout(askSetup, wait);
}

function toggleRail() {
  const collapsed = root.dataset.rail !== "collapsed";
  if (collapsed) root.dataset.rail = "collapsed";
  else delete root.dataset.rail;
  nameRailToggle();
  try {
    localStorage.setItem("closedesk-rail", collapsed ? "collapsed" : "open");
  } catch (error) {
    /* not remembered */
  }
  if (S.route && S.route.view === "settings") settings.redraw();
}

/* ---------- The top bar ---------- */

/* Where the top bar's buttons would be pushed past its edge (a narrow window, the chat open beside it), its parts give
   way in turn, each only while it is still too tight (app.css): the search box, to its icon alone; the date's second
   half and the sample chip; "Update ready", to "Update…"; and last the date and that, cut short. */
const TIGHT = ["data-tight", "data-tight-date", "data-tight-update", "data-tight-cut"];

function fitTop() {
  const top = $("#top");
  if (!top) return;
  for (const name of TIGHT) top.removeAttribute(name);
  top.removeAttribute("data-short");
  // The search box says what it is for before the bar says how many emails are sorted (All mail says that too).
  const words = $(".palette-text", top);
  if (words && words.clientWidth && words.scrollWidth > words.clientWidth + 1) top.setAttribute("data-short", "");
  // By where the last button ends, to the part of a pixel: the bar's own width counts whole pixels, and lets one pass.
  const ends = top.getBoundingClientRect().right - parseFloat(getComputedStyle(top).paddingRight) + 0.1;
  const last = [...top.children].filter((part) => part.offsetWidth).pop();
  for (const name of TIGHT) {
    if (top.scrollWidth <= top.clientWidth && (!last || last.getBoundingClientRect().right <= ends)) return;
    top.setAttribute(name, "");
  }
}

function renderTop() {
  const meta = S.meta;
  if (!meta) return;
  replace(
    $("#top-date"),
    h("b", null, meta.today_long),
    h("span", { class: meta.finance ? "muted" : "muted sorted" }, meta.finance ? ` · ${plural(meta.days_to_close, "day")} to month-end` : ` · ${plural(meta.counts.emails, "email")} sorted`),
    meta.is_sample ? h("a", { class: "chip faint sample", href: "/app/setup", dataset: { nav: "" }, title: "Invented mail, on its own day. Click to use your own." }, "sample mailbox") : null
  );
  // A newer CloseDesk is ready: a small link to Settings, where its Update button is ("Update…" where the top bar is
  // tight: heard whole all the same).
  const ready = Boolean(meta.closedesk && meta.closedesk.newer);
  let notice = $("#top-update");
  if (ready && !notice) {
    notice = h(
      "a",
      { id: "top-update", class: "top-update", href: "/app/settings#set-about", dataset: { nav: "" }, "aria-label": "Update ready" },
      "Update",
      h("span", { class: "top-update-more" }, " ready")
    );
    $(".top-tools").before(notice);
  } else if (!ready && notice) {
    notice.remove();
  }
  // The date, the link or the progress may have changed width.
  fitTop();
  if (ready) notice.title = meta.closedesk.message;
  const job = meta.job;
  const running = job.state === "running";
  const button = $("#process-btn");
  // Not "disabled", which would drop the keys: a second press is refused where it is pressed (COMMANDS).
  button.setAttribute("aria-disabled", String(running));
  nameProcess(running ? "Processing…" : "Process new mail");
  $("#top").toggleAttribute("data-busy", running);
  // How long the step has taken, once it is a minute: a file's summary can keep the same line up for many minutes.
  const minutes = Math.floor((job.step_seconds || 0) / 60);
  const took = minutes ? `${minutes} minute${minutes === 1 ? "" : "s"} so far` : "";
  // Stop: reading scans stops after its page; the model writing a file's summary (or answering a related-mail
  // question) is hung up on at once (can_stop).
  const stoppable = Boolean(job.can_stop) || (job.stage === "vision" && !job.stopping);
  // Redrawn only when it changes (the time once a minute), so a click on Stop isn't lost to a redraw between press
  // and release.
  const shown = JSON.stringify(running ? [job.stage_label, job.done, job.total, job.note, Boolean(job.about), job.stopping, took, stoppable] : null);
  if (shown === S.topJob) return;
  S.topJob = shown;
  replace(
    $("#top-job"),
    running
      ? h(
          "div",
          { class: "job" },
          h("span", { class: "spin", "aria-hidden": "true" }),
          // A long note (a file's name) is cut short, not the bar or Stop: the whole line is on hover.
          h(
            "span",
            { class: "job-text", title: [job.stage_label || "Working", job.total > 1 ? `${job.done} of ${job.total}` : "", job.note || "", took].filter(Boolean).join(" · ") },
            h("b", null, job.stage_label || "Working"),
            job.total > 1 ? ` · ${job.done} of ${job.total}` : "",
            job.note ? h("span", { class: "muted" }, ` · ${job.note}`) : null,
            took ? h("span", { class: "muted" }, ` · ${took}`) : null
          ),
          h("span", { class: "job-bar" }, h("span", { style: { width: job.total ? `${Math.round((100 * job.done) / job.total)}%` : "30%" }, class: job.total ? "" : "indeterminate" })),
          stoppable
            ? h(
                "button",
                {
                  type: "button",
                  class: "btn btn-sm btn-quiet",
                  title: job.about && job.about.kind === "sort"
                    ? "Stop after the email being read now: what is sorted stays so, and Settings goes on from there"
                    : job.stage === "importing"
                    ? "Stop after the page or email being read now: the mail that is left stays in the drop folder and is read next time"
                    : job.stage === "scans"
                    ? "Stop after the page being read now: the pages that are left are read next time"
                    : job.stage === "rereading"
                    ? "Stop after the file being read now: the rest of the run carries on, and the next one reads the files that are left"
                    : job.can_stop
                    ? "Stop the local model now: the rest of the run carries on, and what it didn't get to is done next run"
                    : "Stop reading pages with the vision model after the page being read now",
                  onclick: stopJob,
                },
                "Stop"
              )
            : null
        )
      : null
  );
  fitTop();
}

async function stopJob(event) {
  const button = event.currentTarget;
  if (!claim(button)) return;
  S.jobSeq += 1; // a status fetched before the click mustn't bring the button back
  try {
    const reply = await postJSON("/api/process/stop");
    if (reply && reply.stopping === false) return toast("Nothing is running now.");
    toast((reply && reply.message) || "Stopping after the page being read now.", { ms: 7000 });
    if (S.meta) {
      S.meta.job = { ...S.meta.job, stopping: true, can_stop: false };
      renderTop();
    }
  } catch (error) {
    release(button);
    toast(error.message, { tone: "error" });
  }
}

/* ---------- Theme ---------- */

const theme = () => {
  try {
    return localStorage.getItem("closedesk-theme") || "system";
  } catch (error) {
    return "system";
  }
};
const isDark = () => root.dataset.theme === "dark" || (!root.dataset.theme && window.matchMedia("(prefers-color-scheme: dark)").matches);

function setTheme(value) {
  if (value === "light" || value === "dark") root.dataset.theme = value;
  else delete root.dataset.theme;
  try {
    if (value === "light" || value === "dark") localStorage.setItem("closedesk-theme", value);
    else localStorage.removeItem("closedesk-theme");
  } catch (error) {
    /* not remembered */
  }
  themeButton();
  if (S.route && S.route.view === "settings") settings.redraw();
}

function themeButton() {
  const button = $("#theme-btn");
  const dark = isDark();
  replace(button, icon(dark ? "sun" : "moon", 17));
  button.setAttribute("aria-label", dark ? "Switch to light theme" : "Switch to dark theme");
  button.title = dark ? "Light theme" : "Dark theme";
}

window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", themeButton);

/** The colors, importance words and text size chosen in Settings (saved on the server, which writes them on <html> as it sends
    the page): put on <html> again when they change here (``mine``), or in another window or the classic pages. */
function applyAppearance(look, { mine = false } = {}) {
  if (!look) return;
  if (mine) S.lookSeq += 1;
  const shown = () => [root.dataset.colors, root.dataset.importanceWords, root.dataset.textSize].join("|");
  const before = shown();
  // Settings gets longer or shorter with the text: the choice just made stays where it was on the screen.
  const choice = mine ? $("#set-appearance-text-normal", reader) : null;
  const was = choice ? choice.getBoundingClientRect().top : 0;
  if (look.colors === "color-blind") root.dataset.colors = "color-blind";
  else delete root.dataset.colors;
  if (look.importance_words) root.dataset.importanceWords = "on";
  else delete root.dataset.importanceWords;
  if (look.text_size) root.dataset.textSize = look.text_size;
  else delete root.dataset.textSize;
  if (choice) reader.scrollTop += choice.getBoundingClientRect().top - was;
  // Changed elsewhere while Settings is open here: its boxes say so.
  if (!mine && before !== shown() && S.route && S.route.view === "settings") settings.redraw();
}

async function toggleColors() {
  try {
    const reply = await postJSON("/api/settings/colors", { colors: root.dataset.colors === "color-blind" ? "standard" : "color-blind" });
    applyAppearance(reply.appearance, { mine: true });
    // No box in sight to show which way it went: the message says.
    toast(
      reply.appearance && reply.appearance.colors === "color-blind"
        ? "Colors for color blindness on: the workspace and the classic pages on this computer now use them."
        : "Colors for color blindness off: the workspace and the classic pages on this computer are back to the standard colors.",
      { tone: "ok" }
    );
    if (S.route && S.route.view === "settings") settings.redraw();
  } catch (error) {
    toast(error.message, { tone: "error" });
  }
}

/* ---------- The list ---------- */

function visible() {
  if (!S.list || !S.list.items) return [];
  const filter = S.list.spec.filters.find((f) => f.id === S.filter);
  const words = wordsFor(S.query, S.list.items.map((item) => item.text));
  return S.list.items.filter((item) => (!filter || !filter.test || filter.test(item.data)) && hasWords(item.text, words));
}

/** How many emails the filter and the words typed keep: of a list longer than the rows sent so far, as the server
    counted. */
function keptCount(shown = visible()) {
  const data = S.list && S.list.data;
  return data && data.filters && !S.query.trim() ? data.total || 0 : shown.length;
}

/** A quick filter chosen. A list longer than the rows sent so far is asked for again with it, so the filter finds
    every email it should, not only those among the first 200. */
function pickFilter(id) {
  if (S.filter === id) return renderItems();
  const was = S.filter;
  S.filter = id;
  S.at = -1;
  const { spec, data } = S.list;
  if (!data || !data.filters) return renderItems();
  S.want.delete(spec.key);
  S.list.loading = true;
  S.list.was = was;
  renderItems();
  ensureList(spec.key, { force: true, quiet: true });
}

/** The words typed that a search doesn't have already: what it found is narrowed by these alone, since a row's own text
    needn't have the others (they can be in the email's text or its files). */
function added(typed, searched) {
  const had = typedWords(searched);
  return typedWords(typed)
    .filter((word) => !had.some((one) => one.includes(word)))
    .map((word) => (word.includes(" ") || folded(typed).includes(`"${word}"`) ? `"${word}"` : word))
    .join(" ");
}

function listHeader(spec) {
  const data = S.list.data;
  const search = h("input", {
    type: "search",
    class: "list-search",
    placeholder: spec.kind === "mail" ? "Filter, or Enter to search all mail" : "Filter this list",
    "aria-label": "Filter this list",
    value: spec.q || S.query, // a filter kept from before (a visit to Settings) shows in the box
    autocomplete: "off",
  });
  if (spec.q) S.query = "";
  search.addEventListener("input", () => {
    S.searched = ""; // typed on: the keys stay in the box
    S.at = -1;
    S.query = spec.q ? added(search.value, spec.q) : search.value;
    renderItems();
  });
  search.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      const q = search.value.trim();
      // Today, Tasks and the like only filter what they list; with nothing left there, Enter looks in all mail too.
      if (q && q === spec.q) {
        S.searched = spec.key; // the search that is shown: into what it found, or the words are chosen again
        search.select();
        intoFound();
      } else if (q && (spec.kind === "mail" || !visible().length)) {
        S.searched = `search:${q}`;
        navigate(`/app/all?q=${enc(q)}`);
      } else {
        if (!visible().some((item) => item.key === S.sel)) S.sel = null; // the row chosen is filtered out: the first one
        focusList();
      }
    } else if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      if (search.value) {
        search.value = "";
        S.query = "";
        renderItems();
      } else focusList();
    } else if (event.key === "ArrowDown") {
      event.preventDefault();
      // Into the list, on its first row; a row already chosen moves on to the next.
      const chosen = visible().some((item) => item.key === S.sel);
      if (!chosen) S.sel = null;
      focusList();
      if (chosen) move(1);
    }
  });
  // Until the list is here, the room for what comes above its rows (Today's line, a row of quick filters) is kept, so that
  // the search box and the rows don't move down as it comes.
  const waits = !data && !S.list.error;
  // Not for a list the side bar counts nothing in: it has no quick filters, and what it says would move up.
  const { counts } = S.meta;
  const rows = { later: counts.later, "tasks:open": counts.open_actions, all: counts.emails }[spec.key] ?? (spec.folder && !spec.done ? counts[spec.folder] : null);
  const chips = h(
    "div",
    { class: "filters", role: "group", "aria-label": "Quick filters" },
    waits && rows !== 0 && spec.kind !== "bill" && spec.filters.length > 1 ? h("span", { class: "fchip sk", "aria-hidden": "true" }, "\u00a0") : null,
    spec.filters.length > 1
      ? spec.filters.map((f) =>
          h("button", { type: "button", class: `fchip${S.filter === f.id ? " on" : ""}${f.tile ? " in-tiles" : ""}`, hidden: true, "aria-pressed": String(S.filter === f.id), dataset: { filter: f.id }, onclick: () => pickFilter(f.id) }, f.label, h("span", { class: "fcount" }))
        )
      : null
  );
  let extra = null;
  if (spec.kind === "task") {
    extra = h("div", { class: "segs small" }, ["open", "done", "all"].map((status) => h("a", { class: `seg${spec.status === status ? " on" : ""}`, href: listSpec(`tasks:${status}`).url, dataset: { nav: "" }, "aria-current": spec.status === status ? "true" : null }, status.charAt(0).toUpperCase() + status.slice(1))));
  } else if (spec.kind === "coding") {
    const counts = (data && data.counts) || (S.meta && S.meta.coding) || {};
    const labels = { review: "To review", suggested: "Suggested", unmatched: "No code", confirmed: "Confirmed", all: "All" };
    extra = h(
      "div",
      { class: "filters status-row", role: "group", "aria-label": "Coding status" },
      Object.entries(labels).map(([status, label]) =>
        h("a", { class: `fchip${spec.status === status ? " on" : ""}`, href: listSpec(`coding:${status}`).url, dataset: { nav: "" }, "aria-current": spec.status === status ? "true" : null }, label, counts[status] !== undefined && !counts.waiting ? h("span", { class: "fcount" }, ` ${counts[status]}`) : null)
      )
    );
  } else if (spec.folder) {
    const doneCount = data ? data.done_count : 0;
    extra = spec.done
      ? h("a", { class: "link-sm", href: listSpec(`folder:${spec.folder}`).url, dataset: { nav: "" } }, "← Back to open mail")
      : doneCount
        ? h("a", { class: "link-sm", href: listSpec(`folder:${spec.folder}:done`).url, dataset: { nav: "" } }, `Done (${doneCount})`)
        : null;
  }
  const subtitle = spec.kind === "focus" && data && S.meta && S.meta.counts.emails ? dayLine(data) : spec.q ? `Results for “${spec.q}”` : waits && spec.kind === "focus" ? h("div", { "aria-hidden": "true" }, h("p", { class: "sk" }, "\u00a0"), h("div", { class: "day-bar" })) : "";
  return h(
    "div",
    { class: "list-head" },
    h("div", { class: "list-title" }, h("h1", null, spec.title(data)), h("span", { class: "list-count", "aria-live": "polite" }), extra),
    subtitle ? h("div", { class: "list-sub" }, subtitle) : null,
    h("div", { class: "list-search-wrap" }, icon("search", 14), search, h("kbd", null, "/")),
    chips
  );
}

/** Today's line and its bar: how many are left for the day, or that it is done. */
function dayLine({ today }) {
  const said = `Today: ${today.dealt_with} of ${today.total} dealt with`;
  return [h("p", null, today.line), today.left ? h("progress", { class: "day-bar", max: String(today.total), value: String(today.dealt_with), "aria-label": said, title: said }) : null];
}

function renderList() {
  const spec = S.list.spec;
  if (S.headerKey !== spec.key || !$(".list-head", listPane)) {
    S.headerKey = spec.key;
    const at = document.activeElement;
    const had = at !== listPane && listPane.contains(at);
    const link = had ? at.getAttribute("href") : "";
    const chip = had ? at.dataset.filter : "";
    const searching = had && S.searched === spec.key;
    replace(listPane, listHeader(spec), h("div", { class: "list-body" }));
    // Asked for from the box: the keys stay in it, with the words chosen, until something is found (intoFound). What is
    // typed meanwhile, or when nothing is, is the next search, and never one of the list's keys (e is Done).
    if (searching) {
      $(".list-search", listPane).focus({ preventScroll: true });
      $(".list-search", listPane).select();
    }
    // The keys were on the list: on the same tab or filter of the new one, else on the list once its rows are here.
    else if (had) {
      const again = (link && $(`.list-head a[href="${CSS.escape(link)}"]`, listPane)) || (chip && $(`.list-head [data-filter="${CSS.escape(chip)}"]:not([hidden])`, listPane));
      S.toList = !again;
      (again || listPane).focus({ preventScroll: true });
    }
  }
  renderItems();
}

/** What was searched for is here: the keys go from the box to its first row. With nothing found they stay in the box. */
function intoFound() {
  if (!S.searched || !S.list.items) return;
  const mine = S.searched === S.list.spec.key && document.activeElement === $(".list-search", listPane);
  S.searched = "";
  if (mine && visible().length) focusList();
}

function refreshHeader() {
  // Counts or a headline that arrived after the header was drawn.
  const spec = S.list.spec;
  const old = $(".list-head", listPane);
  if (!old) return renderList();
  const query = S.query;
  const fresh = listHeader(spec);
  S.query = query;
  // The box being typed in and the quick filters stay as they are (renderItems counts those); the title, its links and
  // the line under it are drawn again, with the keys left where they were.
  const at = document.activeElement;
  const inTitle = Boolean(at) && $(".list-title", old).contains(at);
  const link = inTitle ? at.getAttribute("href") : "";
  const onHeading = inTitle && at.tagName === "H1";
  $(".list-title", old).replaceWith($(".list-title", fresh));
  if (onHeading) takeKeys($(".list-title h1", old));
  if (link) $(`.list-title a[href="${CSS.escape(link)}"]`, old)?.focus({ preventScroll: true });
  const said = $(".list-sub", fresh);
  $(".list-sub", old)?.remove();
  if (said) $(".list-title", old).after(said);
}

// A list sent whole (Tasks, Bills) can have thousands of rows: this many are drawn, and as many again when asked for or
// reached with the keys. Mail comes a page at a time already.
const ROWS_DRAWN = 500;
// Today shows its first seven, and the rest when asked for.
const firstRows = (spec) => (spec.kind === "focus" ? 7 : ROWS_DRAWN);

function drawMore() {
  S.rows += ROWS_DRAWN;
  renderItems();
}

// Paper gets them all.
window.addEventListener("beforeprint", () => {
  if (!S.list || !S.list.items || S.list.items.length <= S.rows) return;
  const rows = S.rows;
  S.rows = Infinity;
  renderItems();
  window.addEventListener("afterprint", () => {
    S.rows = rows;
    renderItems();
  }, { once: true });
});

/** Grey shapes while a list is on its way. While new mail is being read it can take several seconds: said, then. */
function waitingList() {
  const box = h("div", null, skeletonList());
  setTimeout(() => {
    if (box.isConnected && S.meta && S.meta.job.state === "running")
      box.prepend(h("p", { class: "muted small", role: "status" }, "CloseDesk is reading new mail, so this list takes a little longer."));
  }, BUSY_SAID_MS);
  return box;
}
const BUSY_SAID_MS = 2000;

function renderItems() {
  const body = $(".list-body", listPane);
  if (!body) return;
  const { spec, items, error } = S.list;
  if (items || error) $(".filters > .sk", listPane)?.remove();
  if (error) {
    replace(body, h("div", { class: "list-empty" }, icon("alert", 24), stateSaid(error), h("button", { type: "button", class: "btn btn-sm", onclick: () => ensureList(spec.key, { force: true }) }, "Try again")));
    return;
  }
  if (!items) {
    replace(body, waitingList());
    return;
  }
  if (S.list.loading) {
    // Another quick filter was chosen, and its rows are on their way.
    for (const chip of listPane.querySelectorAll("button.fchip[data-filter]")) {
      chip.classList.toggle("on", chip.dataset.filter === S.filter);
      chip.setAttribute("aria-pressed", String(chip.dataset.filter === S.filter));
    }
    replace(body, waitingList());
    return;
  }
  // A filter that is only there while it has rows, and has none left: back to all of them.
  const chosen = spec.filters.find((f) => f.id === S.filter);
  if (chosen && chosen.spare && !items.some((item) => chosen.test(item.data))) S.filter = "all";
  const shown = visible();
  // A list longer than the rows sent so far: how many there are in all, and of each quick filter, as the server counted.
  const every = (S.list.data && S.list.data.filters) || null;
  const matching = (S.list.data && S.list.data.total) || 0;
  const total = every ? every.all : Math.max(items.length, matching);
  // Only the quick-filter buttons: the coding status links carry their own counts from the server.
  for (const chip of listPane.querySelectorAll("button.fchip[data-filter]")) {
    const f = spec.filters.find((x) => x.id === chip.dataset.filter);
    if (!f) continue;
    const n = every && every[f.id] !== undefined ? every[f.id] : f.test ? items.filter((item) => f.test(item.data)).length : items.length;
    chip.classList.toggle("on", chip.dataset.filter === S.filter);
    chip.setAttribute("aria-pressed", String(chip.dataset.filter === S.filter));
    $(".fcount", chip).textContent = n ? ` ${n}` : "";
    // Only a filter with something in it is offered, and the one chosen.
    if (f.id !== "all") chip.hidden = !n && f.id !== S.filter;
  }
  // "All" is offered beside them. Set once, never hidden and shown again: a button hidden under the keys loses them.
  const offered = [...listPane.querySelectorAll("button.fchip[data-filter]")];
  const narrowed = S.filter !== "all" || offered.some((chip) => chip.dataset.filter !== "all" && !chip.hidden);
  for (const chip of offered) if (chip.dataset.filter === "all") chip.hidden = !narrowed;
  const count = $(".list-count", listPane);
  // What the words typed keep is of the rows here; what a quick filter keeps, of them all.
  const kept = keptCount(shown);
  // The words typed look through the rows here only: a list with more of them says so, and where the others are found.
  const partly = !!S.query.trim() && matching > items.length;
  // Today's line says how many there are; here, only what a filter keeps of them.
  if (count) count.textContent = partly ? `${kept} in the first ${items.length}` : kept === total ? (spec.kind === "focus" ? "" : String(total)) : `${kept} of ${total}`;
  // A phone shows Today's list without the overview beside it: its warnings and meetings come first here. So do
  // what the bills of each week add up to.
  const empty = (spec.kind === "focus" || spec.key === "all") && S.meta && !S.meta.counts.emails;
  const brief = !S.list.data ? [] : (empty && ONE_PANE.matches) || (spec.kind === "focus" && setupInList()) ? [getStarted(S.meta, todayActions)] : empty ? [] : spec.kind === "focus" ? [fraudCheckLink(S.list.data), ...todayBrief(narrowBrief(S.list.data, shown), S.meta, todayActions)].filter(Boolean) : spec.kind === "bill" ? billsBrief(S.list.data, { show: showGroup, putBack: putBillBack, pay: payMark }) : spec.kind === "coding" ? codingBrief(S.list.data, { openCodes, check: checkCoding }) : [];
  if (partly && shown.length) brief.push(h("p", { class: "muted small" }, `Only the first ${items.length} of ${matching} are looked through. Press Enter in the box to search all mail.`));
  const top = brief.length ? h("div", { class: "list-brief" }, ...brief) : null;
  const whole = S.filter === "all" && !S.query.trim();
  const clear = spec.folder && !spec.done && whole ? clearFolder(items, todayActions) : null;
  // What still needs the reader and isn't on Today's list (past its end, or older): counted, with where it is.
  const also = spec.kind === "focus" && whole ? alsoWaiting(S.list.data.more) : null;
  const more =
    also ||
    (matching > items.length
      ? h(
          "div",
          { class: "list-more" },
          `Showing ${items.length} of ${matching} · `,
          h("button", { type: "button", class: "btn btn-sm", onclick: () => loadMore(spec) }, "Load more"),
          spec.kind === "coding" ? " to filter them too." : " or search to narrow."
        )
      : null);
  // Today's meetings and what came in, where the overview that says them isn't beside the list.
  const foot = spec.kind === "focus" && S.list.data && !empty ? h("div", { class: "list-foot" }, meetingsCard(S.list.data.meetings_today || []), whole ? cameIn(S.list.data, todayActions) : null) : null;
  if (!shown.length) {
    const none =
      !items.length && S.filter === "all"
        ? empty
          ? S.meta.outlook_reading ? "Your mail is being read from Outlook." : "No mail yet."
          : spec.kind === "coding" && !S.list.data.counts.all
          ? "No AP invoices here yet."
          : spec.kind === "focus" && S.list.data.today.finished
          ? "Nothing left on the list."
          : also
          ? "Nothing new needs you."
          : spec.folder && S.meta && !S.meta.counts.emails
          ? S.meta.outlook_reading ? "Your mail is being read from Outlook." : "No mail yet. Process new mail to fill it."
          : spec.kind === "task" && spec.status !== "done" && !S.meta?.counts?.emails
          ? "No tasks yet. They show here once your mail is in."
          : spec.kind === "fraud" && S.list.data.checking
          ? "Nothing is flagged so far."
          : spec.empty
        : S.query.trim()
          ? `Nothing ${more ? `in the first ${items.length}` : "here"} matches. Press Enter in the box to search all mail.`
          : "Nothing matches this filter.";
    // The last row went with the keys on it (brought back from Later, say): they go to the list's heading.
    const held = body.contains(document.activeElement);
    replace(body, top, h("div", { class: "list-empty" }, icon(spec.kind === "focus" ? "ok" : "all", 24), stateSaid(none)), more, foot);
    const heading = held && $("h1", listPane);
    if (heading) takeKeys(heading);
    drawPosition();
    return intoFound();
  }
  const openId = S.email && S.route && S.route.emailId ? S.email.id : null;
  const at = shown.findIndex((item) => item.key === S.sel);
  if (at >= S.rows) S.rows = at + ROWS_DRAWN; // the chosen row is always drawn
  if (at >= 0) S.at = at;
  const undrawn = shown.length - S.rows;
  const hadFocus = body.contains(document.activeElement) || (S.toList && document.activeElement === listPane);
  S.toList = false;
  const scrolled = body.scrollTop;
  // The rows already there stay where they are, and only those that come or go are touched: laying out hundreds of rows
  // again at every letter typed was most of the wait.
  const ul = $(".items", body) || h("ul", { role: "listbox", tabindex: "0", onfocus: chooseFirst });
  // Where every row is of one category, saying it on each tells nothing.
  ul.className = shown.length > 1 && shown.every((item) => item.data.category_label && item.data.category_label === shown[0].data.category_label) ? "items one-kind" : "items";
  ul.setAttribute("aria-label", spec.title(S.list.data));
  const rows = shown.slice(0, S.rows);
  const used = new Set();
  settle(ul, rows.map((item) => rowFor(item, spec, used, { selected: item.key === S.sel, open: item.emailId === openId && (item.kind !== "task" || item.key === S.sel || !S.sel) })));
  // Rows filtered out are kept for when they come back, but not thousands of them.
  if (S.made.size > rows.length + ROWS_DRAWN) for (const key of S.made.keys()) if (!used.has(key)) S.made.delete(key);
  const rest = undrawn > 0 && spec.kind === "focus"
    ? h("div", { class: "list-more" }, h("button", { type: "button", class: "btn btn-sm", onclick: drawMore }, `and ${undrawn} more after these`))
    : undrawn > 0
    ? h("div", { class: "list-more" }, `Showing ${S.rows} of ${shown.length} · `, h("button", { type: "button", class: "btn btn-sm", onclick: drawMore }, "Show more"))
    : more;
  settle(body, [top, clear, ul, rest, rest === more ? null : also, foot].filter(Boolean));
  // A list gone back to is where it was left, once its rows are here.
  body.scrollTop = S.top || scrolled;
  S.top = 0;
  if (hadFocus) {
    ul.focus({ preventScroll: true });
    chooseFirst();
  }
  updateSelection(false);
  drawPosition();
  S.drawn = rowsFrom(S.list);
  intoFound();
}

/** The row of ``item``: the one made before while it still says the same, else a new one. ``used``: the keys of the rows
    drawn so far this time (two alike each have a row of their own). */
function rowFor(item, spec, used, how) {
  const from = JSON.stringify([item.kind, Boolean(item.done), item.data]);
  const again = used.has(item.key) ? null : S.made.get(item.key);
  if (again && again.from === from) {
    used.add(item.key);
    again.item = item; // read from CloseDesk again since: its buttons act on the one in the list now
    if (!item.leaving) again.li.classList.remove("leaving"); // it was on its way out, and was put back
    // Ticked, or no longer, while it wasn't in the list for tickRow to find.
    $(".item-done", again.li)?.classList.toggle("ticked", Boolean(item.ticked));
    return again.li;
  }
  const row = { from, item };
  row.li = rowEl(item, spec, { ...how, onDone: () => doneItem(row.item), onNotBill: () => setBill(row.item, "not_bill") });
  if (!used.has(item.key)) S.made.set(item.key, row);
  used.add(item.key);
  return row.li;
}

/** The keys come to the list with no row chosen: the open email's, or the first. */
function chooseFirst() {
  const shown = S.sel ? [] : visible();
  if (!shown.length) return;
  const openId = S.email && S.route && S.route.emailId ? S.email.id : null;
  S.sel = (shown.find((item) => item.emailId === openId) || shown[0]).key;
  updateSelection();
}

/** All that the rows on the screen are made from, in one text: two that are alike draw the same list. */
const rowsFrom = ({ spec, data, items }) =>
  JSON.stringify([spec.key, S.filter, S.query, S.rows, ONE_PANE.matches, setupInList(), { ...S.meta, job: null }, data, items.map((item) => [item.key, Boolean(item.done), Boolean(item.leaving), item.data])]);

/** Whether the rows on the screen are already the ones ``list`` would draw. Opening an email, or moving on to the next
    one, then leaves them alone: drawing hundreds of rows again was most of the wait. */
function asDrawn(list) {
  const ul = $(".list-body > .items", listPane);
  if (!ul || S.headerKey !== list.spec.key || !list.items || list.error || S.list.loading) return false;
  if (S.sel && !$(`#${CSS.escape(rowId(S.sel))}`, ul)) return false; // the chosen row is always drawn
  if ($(".item.leaving", ul)) return false; // one was on its way out: it goes, or comes back
  return S.drawn === rowsFrom(list) && (list === S.list || S.drawn === rowsFrom(S.list));
}

/** The rows stay: what drawing them again would do for the keys and the chosen row. */
function keepRows() {
  const ul = $(".list-body > .items", listPane);
  const at = document.activeElement;
  if (at !== ul && (ul.parentElement.contains(at) || (S.toList && at === listPane))) ul.focus({ preventScroll: true });
  S.toList = false;
  updateSelection(false);
  drawPosition();
}

/** Today's data for the cards above its list in a narrow window. Meetings go under the list. The red box is left out
    only while every held email in it is a held row drawn right now: a search, a quick filter or a row not drawn yet
    brings it back. */
function narrowBrief(data, shown) {
  const rows = Math.max(S.rows, shown.findIndex((item) => item.key === S.sel) + 1); // the chosen row is always drawn
  const held = new Set(shown.slice(0, rows).filter((item) => item.data.locked || item.data.kind === "fraud").map((item) => item.emailId));
  const listed = S.filter === "all" && !S.query.trim() && (data.alerts || []).every((alert) => held.has(alert.id));
  return { ...data, alerts: listed ? [] : data.alerts, meetings_today: [] };
}

/** Where the open email stands in the list ("4 of 12"), as the list loads and changes. */
function drawPosition() {
  const box = S.email && $(".rd-pos", reader);
  if (box) showPosition(box, ctx);
}

function updateSelection(scroll = true) {
  const ul = $(".items", listPane);
  if (!ul) return;
  const openId = S.email && S.route && S.route.emailId ? S.email.id : null;
  // Only the rows that change are touched: a list of thousands stays quick under the keys.
  const chosen = S.sel ? ul.querySelector(`#${CSS.escape(rowId(S.sel))}`) : null;
  const choose = (li, on) => {
    li.classList.toggle("is-sel", on);
    li.setAttribute("aria-selected", String(on));
    for (const button of li.querySelectorAll(".item-done, .item-off")) button.tabIndex = on ? 0 : -1;
  };
  for (const li of ul.querySelectorAll(".is-sel")) if (li !== chosen) choose(li, false);
  if (chosen) choose(chosen, true);
  const open = new Set(openId ? S.list.items.filter((item) => item.emailId === openId).map((item) => rowId(item.key)) : []);
  for (const li of ul.querySelectorAll(".is-open")) if (!open.delete(li.id)) li.classList.remove("is-open");
  for (const id of open) ul.querySelector(`#${CSS.escape(id)}`)?.classList.add("is-open");
  if (!chosen) return ul.removeAttribute("aria-activedescendant");
  S.at = Array.prototype.indexOf.call(ul.children, chosen);
  ul.setAttribute("aria-activedescendant", chosen.id);
  // At once, not gliding: a key held down would start the glide again each time, and the list never got anywhere.
  if (scroll) chosen.scrollIntoView({ block: "nearest" });
}

function focusList() {
  const ul = $(".items", listPane);
  if (ul) ul.focus({ preventScroll: true });
}

// The mouse button (or a finger) is down on the list: drawn again now, the row under it would be another when it comes up,
// and the click would open nothing. What has changed is drawn once it is up and the click is done.
let pressed = null;
listPane.addEventListener("pointerdown", () => {
  if (pressed) return;
  let release;
  pressed = new Promise((resolve) => (release = resolve));
  const up = () => {
    for (const name of ["pointerup", "pointercancel", "blur"]) window.removeEventListener(name, up, true);
    setTimeout(() => {
      pressed = null;
      release();
    });
  };
  for (const name of ["pointerup", "pointercancel", "blur"]) window.addEventListener(name, up, true);
});

/** Where the list being left stands. */
function keepPlace() {
  const body = $(".list-body", listPane);
  if (S.list && S.list.items && body) S.places.set(S.list.spec.key, { sel: S.sel, filter: S.filter, query: S.query, rows: S.rows, top: body.scrollTop });
}

async function ensureList(key, { force = false, quiet = false } = {}) {
  const spec = listSpec(key);
  const same = S.list && S.list.spec.key === spec.key;
  if (same && !force && S.list.items) {
    if (asDrawn(S.list)) keepRows();
    else renderList();
    return S.list;
  }
  const token = ++S.listToken;
  if (!same) {
    keepPlace();
    // Back (the browser's) shows the list as it was left: its filter, its row and how far down it was.
    const place = S.back ? S.places.get(spec.key) : null;
    S.filter = place ? place.filter : "all";
    S.query = place ? place.query : "";
    S.sel = place ? place.sel : null;
    S.at = -1;
    S.rows = Math.max(firstRows(spec), place ? place.rows : 0);
    S.stay.clear();
    S.made.clear();
    S.top = place ? place.top : 0;
    const cached = S.cache.get(spec.key);
    S.list = cached ? { spec, ...cached } : { spec, data: null, items: null };
    renderList();
  } else if (!quiet) {
    S.list.error = "";
  }
  try {
    // The quick filter chosen, for a list whose rows weren't all sent (nothing to ask for on the others).
    let only = S.list.data && S.list.data.filters && S.filter !== "all" ? S.filter : "";
    let data = await loadList(spec, undefined, S.want.get(spec.key), only);
    // Gone back to with its quick filter on, and it is such a list after all: the filter's own rows.
    if (token === S.listToken && !only && data.filters && S.filter !== "all") {
      only = S.filter;
      data = await loadList(spec, undefined, S.want.get(spec.key), only);
    }
    await pressed;
    if (token !== S.listToken) return S.list;
    const items = spec.kind === "focus" ? inPlace(spec.items(data)) : spec.items(data);
    if (spec.key === "today") S.todayCount = data.today.left;
    const next = { spec, data, items };
    // Asked for again with nothing changed since: the list and its rows stay as they are.
    const alike = asDrawn(next);
    if (!alike) S.list = next;
    if (only) S.cache.delete(spec.key);
    else S.cache.set(spec.key, { data: S.list.data, items: S.list.items });
    // Its title says what only the data knows (Today's headline, how many are done), also the first time.
    if (alike) keepRows();
    else {
      refreshHeader();
      renderItems();
    }
    updateRail(navId());
    if (S.route && !S.route.emailId && S.route.list) showOverview();
    // Bills to pay came before every amount was compared (usual.py): asked for again until all are.
    if (data.compared === false) setTimeout(() => token === S.listToken && ensureList(spec.key, { force: true, quiet: true }), 3000);
  } catch (error) {
    if (token !== S.listToken) return S.list;
    if (S.list.loading) {
      // The quick filter's rows didn't come: the rows here are the one before's.
      S.filter = S.list.was;
      toast(inSentence(error, (why) => `Couldn't filter this list (${why}).`), { tone: "error" });
    }
    S.list.loading = false;
    if (S.list.items) renderItems();
    else {
      S.list.error = inSentence(error, (why) => `Couldn't load this list (${why}).`);
      refreshHeader();
      renderItems();
      // The list says so: no grey shapes go on beside it as if the page were still on its way.
      if (S.route && !S.route.emailId && S.route.list) showOverview();
    }
  }
  return S.list;
}

/** Today's rows with those one of whose tasks was ticked here where they were, though their next task ranks lower: the
    list doesn't move under the pointer. Until another list is opened. */
function inPlace(items) {
  for (const [id, at] of [...S.stay].sort((a, b) => a[1] - b[1])) {
    const now = items.findIndex((item) => item.emailId === id);
    if (now >= 0) items.splice(Math.min(at, items.length - 1), 0, ...items.splice(now, 1));
  }
  if (S.stay.size) items.forEach((item, i) => (item.data.rank = i + 1));
  return items;
}

function loadMore(spec) {
  S.rows = Infinity; // asked for a page at a time, and all of it drawn
  S.want.set(spec.key, S.list.items.length + pageOf(spec));
  const buttons = [...listPane.querySelectorAll(".list-more button")];
  for (const button of buttons) claim(button);
  return ensureList(spec.key, { force: true, quiet: true }).finally(() => buttons.forEach(release));
}

const railOf = (view) => (view === "pay-run" ? "bills" : view);
const navId = () => (S.route && S.route.list ? listSpec(S.route.list).nav : S.route && !S.route.list && ["digest", "settings", "setup", "calendar", "month-end", "pay-run"].includes(S.route.view) ? railOf(S.route.view) : S.list ? listSpec(S.list.spec.key).nav : "");

/* ---------- Moving and opening ---------- */

let stepTimer = 0;

/** At the last of the rows sent so far, the keys ask for the next page, as Load more does. */
function moreBelow() {
  const button = $(".list-more button", listPane);
  if (button && button.getAttribute("aria-disabled") !== "true") button.click();
}

function move(dir) {
  const shown = visible();
  if (!shown.length) return;
  const reading = S.route && S.route.emailId && !S.route.file;
  let from = shown.findIndex((item) => item.key === S.sel);
  // The row of the email being read has gone (its last task was ticked): the row chosen is the one after it, and next.
  const gone = from >= 0 && reading && !stepTimer && S.gone === S.route.emailId && shown[from].emailId !== S.gone;
  if (gone && S.sel === S.goneLast) {
    // It was the last one: up to the row chosen, and nothing is below but what wasn't sent yet.
    if (dir > 0 && from === shown.length - 1) return moreBelow();
    if (dir < 0) from += 1;
  } else if (gone && dir > 0) from -= 1;
  else if (from < 0 && S.email) from = shown.findIndex((item) => item.emailId === S.email.id);
  // The row chosen went some other way: on from where it stood.
  if (from < 0 && S.sel && S.at >= 0) from = dir > 0 ? S.at - 1 : S.at;
  else if (from < 0 && dir < 0) from = shown.length;
  if (dir > 0 && from === shown.length - 1) moreBelow();
  if (dir > 0 && from + 1 === S.rows && from + 1 < shown.length) drawMore();
  const i = Math.max(0, Math.min(shown.length - 1, from + dir));
  S.sel = shown[i].key;
  updateSelection();
  // Keys act on the list from now on (Enter opens the row, not a link that had focus).
  if (document.activeElement !== $(".items", listPane)) focusList(); // nor a quick filter just chosen
  if (reading) {
    // Reading: the next email opens as you move, like a mail app's reading pane.
    clearTimeout(stepTimer);
    const target = shown[i];
    stepTimer = setTimeout(() => {
      stepTimer = 0;
      navigate(mailUrl(target.emailId), { replace: true });
    }, 90);
  }
}

function openSelected() {
  const item = visible().find((x) => x.key === S.sel);
  if (item) navigate(mailUrl(item.emailId));
}

/** Whether the open email was opened from a page that lists mail of its own: it goes back there, not on in a list. */
const fromAPage = () => ["/app/month-end", "/app/vendor/", "/app/pay-run"].some((page) => openedFrom().startsWith(page));

function closeEmail() {
  if (!S.route) return;
  if (S.route.file && S.email) {
    // Opened from its email: back to that very entry, so the email still knows where it was opened from (a
    // meeting, a list) and Esc again goes there.
    if (openedFrom().split("?")[0] === `/app/mail/${enc(S.email.id)}`) return history.back();
    return navigate(mailUrl(S.email.id));
  }
  if (S.route.view === "trace") {
    // The whole matter: back to the email it was traced from, as Esc does.
    S.focus = { emailId: S.route.traceId, at: "matter" };
    return navigate(`/app/mail/${enc(S.route.traceId)}`);
  }
  if (S.route.view === "vendor" && openedFrom()) return history.back(); // to the email, bill or answer it was opened from
  if (["vendor", "calendar", "settings", "setup", "digest", "month-end", "pay-run"].includes(S.route.view)) {
    // The back arrow on a page of its own: to the list left open behind it.
    return backToList();
  }
  if (S.route.emailId) {
    // Opened from the daily digest: back to it, where it was being read.
    if (openedFrom().startsWith("/app/digest")) return history.back();
    // Opened from the month's list or a vendor's page: back to it, where it was being read.
    if (fromAPage()) return history.back();
    // Opened from a meeting: back to the calendar, with the meeting open.
    if (openedFrom().startsWith("/app/calendar")) return navigate(openedFrom());
    navigate(S.list ? S.list.spec.url : "/app");
    focusList();
  }
}

/** To the list left open behind a page, with the keys on it: the button pressed to get there goes from the screen. */
function backToList() {
  navigate(S.list ? S.list.spec.url : "/app");
  keysToList();
}

/** The keys on the list, now or once its rows are here. */
function keysToList() {
  if (!listPane.offsetParent) return;
  if ($(".items", listPane)) return focusList();
  S.toList = true;
  listPane.focus({ preventScroll: true });
}

/** The way on from a page about something that isn't here: trying again would only find the same. */
const listButton = () => h("button", { type: "button", class: "btn btn-sm", onclick: backToList }, icon("back", 14), "Back to the list");

/* Keys go to the email just opened from a link in the reading pane (a Related row, a meeting's mail): its
   heading, or back from its whole matter, the link that opened it. */
function focusOpened(id) {
  const want = S.focus;
  S.focus = null;
  if (!want || want.emailId !== id) return;
  const view = [...reader.querySelectorAll(".rd[data-email]")].find((el) => el.dataset.email === id);
  if (!view) return;
  const target =
    (want.at === "said" && ($("#said", view) || $(".rd-body", view))) || (want.at === "matter" && ($('#rd-related a[href^="/app/trace/"]', view) || $("#rd-related", view))) || (want.at === "fraud" && $("#rd-fraud", view)) || $(".rd-subject", view);
  if (!target) return;
  if (target.tagName === "DETAILS") target.open = true;
  if (!target.matches("a, button")) target.setAttribute("tabindex", "-1");
  target.focus({ preventScroll: want.at === "heading" });
  if (want.at === "said") target.scrollIntoView({ block: target.id ? "center" : "start" });
}

/* ---------- The reading pane ---------- */

function setReader(node, key = "", { animate = true, same = false, keys = same } = {}) {
  // CloseDesk is updating (or another one answers here): its page stays until CloseDesk is back (and this page loads
  // again).
  if (S.updating && key !== "updating" && key !== "another-here") return;
  const top = reader.scrollTop;
  const at = document.activeElement;
  // The keys were on something drawn here: given back once there is a page again (not the placeholder before it).
  if (at !== reader && reader.contains(at)) S.lostKeys = keysAcross(at, keys);
  S.shown = key;
  // A Page tab's card is for a box in what is shown now: with that gone, its box can't close it.
  closeTip();
  replace(reader, node);
  reader.scrollTop = same ? top : 0;
  // Gone back to: where it was being read.
  if (S.returning && placeOf(key)) {
    S.returning = false;
    reader.scrollTop = S.readAt.get(placeOf(key)) || 0;
  }
  if (S.lostKeys && [document.body, reader].includes(document.activeElement)) {
    // Until there is a page again they stay in the pane, rather than nowhere.
    if (node.classList.contains("sk-reader")) reader.focus({ preventScroll: true });
    else S.lostKeys();
  }
  // Not given back once they have gone somewhere else meanwhile.
  if (!node.classList.contains("sk-reader")) S.lostKeys = null;
  if (animate && !same && !reducedMotion()) {
    node.classList.add("enter");
    node.addEventListener("animationend", () => node.classList.remove("enter"), { once: true });
  }
}

/** What the reading pane shows, as its place is remembered: an email, the digest of a day, a whole matter, or the page
    beside a list, whatever has changed on it since. "" for the others. */
const placeOf = (key) => (/^(email|digest|trace|vendor|pay-run):/.test(key) ? key : (key.match(/^(overview:.*):data:[^:]*$/) || [])[1] || "");

/** How to give the keys back after ``at``'s page is drawn over: to the same control, else to the page's heading. On
    another page only links, the arrows to the next one and the calendar's own buttons count as the same: never a
    button that changes something, such as another held email's Not fraud. */
function keysAcross(at, samePage) {
  const same = samePage || at.matches("a[href], summary, .rd-pos button, .cal-bar button") ? keysIn() : null;
  const file = (S.shown.match(/^file:.*:(\d+):[^:]*$/) || [])[1];
  if (!file) S.byPicture = at.matches(".file-thumb");
  return () => {
    // Back from a file: on what opened it, its picture or the link under it, brought in sight if it isn't.
    const opened = file && ((S.byPicture && $(`.file-thumb[href*="/file/${file}"]`, reader)) || $(`.file-actions a[href*="/file/${file}"]`, reader));
    if (opened) return opened.focus();
    if (!same || !same()) takeKeys($(".rd-subject, .cal-title, .page-title", reader) || reader);
  };
}

/** The control of the reading pane that has the keys, before what it is on is drawn again; returns how to give them to
    the one that takes its place: a field with its cursor, a link by its address, a button by its words, and one whose
    words change by its data-keep. */
function keysIn() {
  const at = document.activeElement;
  if (at === reader || !reader.contains(at)) return null;
  // An address says which list it was opened from only once the list has come: the same link either way.
  const address = (el) => (el.getAttribute("href") || "").replace(/([?&])in=[^&#]*&?/, "$1").replace(/[?&]$/, "");
  const name = (el) => el.dataset.keep || el.id || address(el) || el.getAttribute("aria-label") || el.textContent;
  const like = () => [...reader.querySelectorAll(at.tagName)].filter((el) => name(el) === wanted);
  const wanted = name(at);
  const nth = like().indexOf(at);
  const cursor = isTyping(at, { text: true }) && typeof at.selectionStart === "number" ? [at.selectionStart, at.selectionEnd] : null;
  return () => {
    const found = like();
    const again = found[nth] || found[0];
    if (!again) return false;
    again.focus({ preventScroll: true });
    if (cursor) again.setSelectionRange(...cursor);
    return document.activeElement === again;
  };
}

function showOverview() {
  if (!S.list) return;
  S.email = null;
  chat.setScope(null);
  const { spec, data } = S.list;
  document.title = `${spec.title(data)} · CloseDesk`;
  const failed = !data && S.list.error;
  const key = `overview:${spec.key}:${data ? "data" : failed ? "failed" : "none"}:${S.meta ? S.meta.version : ""}${data && data.compared === false ? ":comparing" : ""}`;
  if (S.shown === key) return;
  if (!data) return setReader(failed ? emptyReader("Nothing to show yet. It comes here once the list has loaded.", false) : skeletonReader(), key, { animate: false });
  // The same page after a change (mail filed beside it, an email marked done): where it was being read, and its keys.
  const again = { same: S.shown.startsWith(`overview:${spec.key}:data:`) };
  if (ONE_PANE.matches && (setupInList() || (S.meta && !S.meta.counts.emails))) setReader(h("div"), key, again);
  else if (spec.kind === "focus") setReader(todayView(data, S.meta, todayActions), key, again);
  else if (spec.kind === "fraud") setReader(fraudView(data), key, again);
  else if (spec.kind === "coding") setReader(codingView(data, { openCodes, check: checkCoding }), key, again);
  else if (spec.kind === "bill") setReader(billsView(data, { clearOld: clearOldBills, show: showGroup, putBack: putBillBack, pay: payMark }), key, again);
  // With no mail at all there is none to choose: how to bring it in. (One pane shows it in the list, or not at all.)
  else if (spec.kind === "mail" && !spec.q && S.meta && !S.meta.counts.emails && !ONE_PANE.matches) setReader(getStarted(S.meta, todayActions), key, again);
  // Nothing in the list: no email to choose, and no keys to move with.
  else if (!S.list.items.length) setReader(emptyReader(spec.q ? `${spec.empty.split("”. ")[0]}”. An email you choose in a list opens on this side.` : "Nothing to read here. An email you choose in a list opens on this side.", false), key, again);
  else setReader(emptyReader(spec.q ? foundSaid(data.filters ? data.filters.all : data.total, spec) : "Choose an email to read it here."), key, again);
}

/** What the top bar's button says; a narrow window has room for its icon alone, with this as its name. */
function nameProcess(said) {
  const button = $("#process-btn");
  $(".process-label", button).textContent = said;
  button.setAttribute("aria-label", said);
  button.title = said;
}

function foundSaid(n, spec) {
  if (!n) return spec.empty;
  return `${plural(n, "email")} ${n === 1 ? "mentions" : "mention"} “${spec.q}”. ${n === 1 ? "Choose it to read it." : "Choose one to read it."}`;
}

/* The open email's row: the selected one when it is this email's (an email can have several task rows). */
function openIndex(shown) {
  if (!S.email) return -1;
  const i = shown.findIndex((item) => item.key === S.sel && item.emailId === S.email.id);
  return i >= 0 ? i : shown.findIndex((item) => item.emailId === S.email.id);
}

/** The row that took the place of the open email's, which went with its last task while a reply is being written on it
    (past the last one, when it was the last); -1 when its own is there. */
function afterGone(shown) {
  if (!S.email || S.gone !== S.email.id || openIndex(shown) >= 0) return -1;
  const at = shown.findIndex((item) => item.key === S.sel);
  return at >= 0 && S.sel === S.goneLast ? at + 1 : at;
}

const ctx = {
  position() {
    const shown = visible();
    return { index: openIndex(shown), next: afterGone(shown), total: keptCount(shown) };
  },
  step(dir) {
    const shown = visible();
    let i = openIndex(shown);
    const place = afterGone(shown);
    if (place >= 0) i = dir > 0 ? place - 1 : place; // Next is the row that took its place
    else if (i < 0) return;
    // Past the other rows of the same email, to the next email.
    do i += dir;
    while (shown[i] && shown[i].emailId === S.email.id);
    const next = shown[i];
    if (next) {
      S.sel = next.key;
      if (i >= S.rows) renderItems(); // its row is drawn too
      updateSelection(); // and in sight
      navigate(mailUrl(next.emailId), { replace: true });
    } else if (dir > 0 && keptCount(shown) > shown.length) {
      // Past the rows sent so far: the next page of them first.
      loadMore(S.list.spec).then(() => visible().length > shown.length && ctx.step(1));
    }
  },
  pay: payMark,
  emailDone: (d, done) => setEmailDone(d.id, done),
  review: () => showCheck(),
  later: (d, until) => (until === undefined ? askLater(d.id) : setLater(d.id, until)),
  taskStatus: (task, status) => setTask(task.id, status),
  ask: (question, emailId) => chat.ask(question, emailId),
  // Asked, and the keys in the box for the next question about it.
  askHere: (question, emailId) => {
    chat.ask(question, emailId);
    chat.open();
  },
  prefill: (text) => chat.prefill(text),
  closeEmail,
  fileUrl: (n, tab) => fileUrl(S.email.id, n, tab),
  emailUrl: () => mailUrl(S.email.id),
  mailUrl: (id) => mailUrl(id),
  // ``lists``: something the email's row shows changed too (its category, its codes, a fraud verdict).
  reload: (lists) => reloadEmail(lists),
  // A fix saved on the Page tab changes the file's reading: its Text and Tables tabs fetch it again.
  fileChanged: (emailId, n, fields = false) => {
    S.files.delete(`${emailId}:${n}`);
    // A field taught on the page, or a figure fixed there, changes the email itself (its invoice number, total,
    // due date, tasks, the clip of its file's text).
    if (!fields) return;
    refreshLists();
    S.staleEmail = emailId;
    // Undo from the note still showing after going back to the email: the email shown is redrawn now.
    if (S.email && S.email.id === emailId && S.shown === `email:${emailId}`) {
      S.staleEmail = "";
      reloadEmail();
    }
  },
  categories: () => (S.meta ? S.meta.categories : []),
  visionRead,
  visionReading,
};

/* Reading a file's pages with the vision model: started from the file view or from an answer's offer, it runs as
   the background job; when it finishes the file view shows both readings and the chat offers to ask again. */
async function visionRead(emailId, n, again = false) {
  try {
    const result = await postJSON(`/api/mail/${enc(emailId)}/files/${Number(n)}/vision${again ? "?again=1" : ""}`);
    if (result.started) {
      toast(result.message, { ms: 8000 });
      S.jobSeq += 1;
      if (S.meta) {
        S.meta.job = {
          ...S.meta.job,
          state: "running", stage: "vision", stage_label: "Reading scans with the vision model", done: 0, total: result.pages.length, note: "",
          about: { kind: "vision", email_id: emailId, n: Number(n) }, stopping: false,
        };
        renderTop();
      }
      clearTimeout(S.poll);
      S.poll = setTimeout(poll, 600);
    } else toast(result.message);
    return result;
  } catch (error) {
    toast(error.message, { tone: "error", ms: 9000 });
    return null;
  }
}

/* Whether the vision model is reading this file now (the file view's button waits for it). */
function visionReading(emailId, n) {
  const job = S.meta && S.meta.job;
  return Boolean(job && job.state === "running" && job.about && job.about.email_id === emailId && Number(job.about.n) === Number(n));
}

function visionDone(result) {
  const key = `${result.email_id}:${result.n}`;
  S.files.delete(key);
  const here = S.route && S.route.emailId === result.email_id && S.route.file === result.n;
  if (here && S.email) {
    S.shown = "";
    showFile(S.email, result.n, S.route.tab, S.emailToken);
  }
  window.dispatchEvent(new CustomEvent("closedesk:vision", { detail: result }));
  // A file added to a conversation has no page here: it opens on its classic page.
  const fromChat = String(result.email_id).startsWith("chat-");
  const show = result.pages && !here;
  toast(result.message, {
    tone: result.pages ? "ok" : "error",
    ms: 10000,
    action: show ? "See the file" : "",
    onAction: show ? () => (fromChat ? window.open(result.href, "_blank", "noopener") : navigate(fileUrl(result.email_id, result.n, "text"))) : null,
  });
}

// The part of the open email just opened or closed by its heading. The browser says so ("toggle") a moment later, and an
// email drawn again in that moment would have it as it was.
let folding = null;
reader.addEventListener("click", (event) => {
  const heading = event.target.closest && event.target.closest("summary");
  if (heading) folding = heading.parentElement;
});
reader.addEventListener("toggle", (event) => {
  if (event.target === folding) folding = null;
}, true);

function drawEmail({ keepScroll = false } = {}) {
  if (folding && reader.contains(folding)) folding.dispatchEvent(new Event("toggle"));
  folding = null;
  // Changed under the reader (a task ticked, a run read it): where it was being read, with the cursor where it was.
  // A reply being written is one box, moved into the new view as that is built: where the keys and the cursor were is
  // noted before. Lost, what is typed next would be the list's keys (e is Done).
  const give = keepScroll ? keysIn() : null;
  setReader(emailView(S.email, ctx), `email:${S.email.id}`, { same: keepScroll });
  if (give && document.activeElement === document.body) give();
}

/** In the place of an email that isn't here any more (the sample making way for your own mail, one deleted in
    Outlook), with what was typed about it and not saved, so none of it goes without a word. */
function goneView(id) {
  const view = errorView("That email isn't here any more.", null, listButton());
  const typed = typedAbout(id);
  if (typed.length) view.append(h("p", null, "What you typed about it wasn't saved. Copy anything you still need:"));
  for (const [what, words] of typed) view.append(h("label", { class: "gone-typed" }, what, h("textarea", { class: "draft-text", rows: "4", readonly: true }, words)));
  return view;
}

/** The open email was removed: it leaves the screen. */
function showGone(id) {
  S.email = null;
  chat.setScope(null);
  document.title = "CloseDesk";
  setReader(goneView(id), "error");
}

/** An email or file CloseDesk didn't answer for is opened by itself, ``again``, once it answers (poll), while its message
    is still what the pane shows. Gives the pane's key. */
function whenBack(error, again) {
  if (!unanswered(error)) return "error";
  S.openAgain = again;
  return "unanswered";
}

async function showEmail(id, file, tab) {
  const token = ++S.emailToken;
  if (S.opening && S.opening.id !== id) S.opening = null; // r or f was for another email
  const have = S.email && S.email.id === id && S.staleEmail !== id ? S.email : null;
  if (S.staleEmail === id) S.staleEmail = "";
  let skeleton = 0;
  if (!have) {
    S.email = null;
    skeleton = setTimeout(() => token === S.emailToken && setReader(skeletonReader(), "", { animate: false }), 120);
  }
  let d = have;
  if (!d) {
    try {
      d = await getJSON(`/api/mail/${enc(id)}`);
    } catch (error) {
      clearTimeout(skeleton);
      if (token === S.emailToken) {
        const again = () => showEmail(id, file, tab);
        S.opening = null;
        chat.setScope(null); // it isn't on the screen, and the one before it isn't either
        setReader(error.status === 404 ? goneView(id) : errorView(inSentence(error, (why) => `Couldn't open it (${why}).`), again), whenBack(error, again));
      }
      return null;
    }
    clearTimeout(skeleton);
    if (token !== S.emailToken) return null;
    S.email = d;
  }
  chat.setScope(d);
  updateSelection(false);
  const item = S.list && S.list.items ? S.list.items.find((x) => x.emailId === id) : null;
  if (item && (!S.sel || !S.list.items.some((x) => x.key === S.sel && x.emailId === id))) {
    S.sel = item.key;
    updateSelection();
  }
  if (file) {
    await showFile(d, file, tab, token);
  } else {
    document.title = `${d.subject} · CloseDesk`;
    if (S.shown !== `email:${d.id}`) drawEmail();
    focusOpened(d.id);
  }
  if (S.opening && token === S.emailToken) nowOpen(d.id);
  return d;
}

async function showFile(d, n, tab, token) {
  const key = `${d.id}:${n}`;
  let data = S.files.get(key);
  if (!data) {
    setReader(skeletonReader(), "", { animate: false });
    try {
      data = await getJSON(`/api/mail/${enc(d.id)}/files/${n}`);
    } catch (error) {
      if (token !== S.emailToken) return;
      if (error.status === 403 || error.status === 404) {
        // Held as possible payment fraud, or gone: trying again gives the same answer. The way on is the email
        // (its fraud check, where it can be marked safe).
        const held = error.status === 403;
        const back = h("a", { class: "btn btn-sm", href: mailUrl(d.id), dataset: { nav: "", focus: held ? "fraud" : "heading" } }, held ? "See the fraud check" : "Back to the email");
        setReader(errorView(error.message, null, back), held ? `shut:${key}` : "error");
      } else {
        const again = () => showFile(d, n, tab, token);
        setReader(errorView(error.message, again), whenBack(error, again));
      }
      return;
    }
    if (token !== S.emailToken) return;
    S.files.set(key, data);
  }
  const shownKey = `file:${key}:${tab}`;
  document.title = `${data.file.name} · CloseDesk`;
  const here = S.shown.startsWith(`file:${key}:`); // another of its tabs
  if (S.shown !== shownKey) setReader(fileView(data, tab, ctx), shownKey, { animate: !here, keys: here });
}

/** The lists again, after the open email changed in a way its row shows. */
function refreshLists() {
  for (const key of [...S.cache.keys()]) if (key !== currentKey()) S.cache.delete(key);
  if (S.list) ensureList(S.list.spec.key, { force: true, quiet: true });
}

/** The open email drawn again with what is known of it now. Held since as possible payment fraud, its file goes from the
    screen, and the way to the fraud check takes its place. */
function redrawEmail() {
  const { id, locked, attachments } = S.email;
  const file = S.route.file;
  if (S.shown === `email:${id}`) drawEmail({ keepScroll: true });
  else if (file && S.shown.startsWith(`file:${id}:`) && (locked || attachments.some((one) => one.n === file && one.locked))) {
    S.files.delete(`${id}:${file}`);
    showFile(S.email, file, S.route.tab, S.emailToken);
  } else if (file && S.shown === `shut:${id}:${file}`) showFile(S.email, file, S.route.tab, S.emailToken); // open now, or shut for another reason
}

/** The open email again, after a run or a change made elsewhere: drawn again only when something in it changed. What was
    typed in it stays, and an answer older than a change made here meanwhile is dropped. */
async function refreshEmail() {
  if (!S.email) return;
  const id = S.email.id;
  const had = JSON.stringify(S.email);
  try {
    const d = await getJSON(`/api/mail/${enc(id)}`);
    if (!S.email || S.email.id !== id || JSON.stringify(S.email) !== had || JSON.stringify(d) === had) return;
    S.email = d;
    redrawEmail();
  } catch (error) {
    if (error.status === 404 && S.email && S.email.id === id) showGone(id);
    /* anything else: the next check, or opening it again, shows it */
  }
}

async function reloadEmail(lists = false) {
  if (!S.email) return;
  const id = S.email.id;
  S.files.clear();
  if (lists) refreshLists();
  try {
    const d = await getJSON(`/api/mail/${enc(id)}`);
    if (!S.email || S.email.id !== id) return;
    S.email = d;
    redrawEmail();
  } catch (error) {
    if (error.status === 404 && S.email && S.email.id === id) showGone(id);
    /* anything else: the next visit shows it */
  }
  poll();
}

function showDigest(date) {
  document.title = "Daily digest · CloseDesk";
  const key = `digest:${date}`;
  if (S.shown !== key) setReader(skeletonReader(), "", { animate: false });
  // An answer that comes back after you've moved on (another page, another date) is dropped.
  const wanted = () => S.route.view === "digest" && S.route.date === date;
  getJSON(`/api/digest${date ? `?date=${enc(date)}` : ""}`)
    .then((data) => {
      if (wanted()) setReader(digestView(data, { rebuild: rebuildDigest }), key);
    })
    .catch((error) => {
      if (!wanted()) return;
      // No digest was saved for the day asked for, and none will be now: the latest one is the way on.
      const latest = date && error.status === 404 ? h("button", { type: "button", class: "btn btn-sm", onclick: () => navigate("/app/digest") }, "Show the latest digest") : null;
      setReader(errorView(error.message, latest ? null : () => showDigest(date), latest), "error");
    });
}

/** AP coding's workbook, opened in Excel. */
async function openCodes(button) {
  // Busy, not switched off: switching it off would drop the keyboard off the page.
  if (button.getAttribute("aria-disabled") === "true") return;
  button.setAttribute("aria-disabled", "true");
  try {
    const reply = await postJSON("/coding/open");
    toast(reply.message, { tone: reply.ok ? "ok" : "error", ms: 8000 });
  } catch (error) {
    toast(error.message, { tone: "error", ms: 8000 });
  }
  button.removeAttribute("aria-disabled");
}

/** The workbook read again, and its codes looked for on every invoice. */
async function checkCoding(button) {
  // Busy, not switched off: switching it off would drop the keyboard off the page.
  if (button.getAttribute("aria-disabled") === "true") return;
  button.setAttribute("aria-disabled", "true");
  try {
    const reply = await postJSON("/api/coding/check");
    toast(reply.counts.waiting ? "There are no codes in the workbook yet." : reply.message, { ms: 6000 });
    refreshData();
    poll();
  } catch (error) {
    toast(error.message, { tone: "error", ms: 8000 });
  }
  button.removeAttribute("aria-disabled");
}

/** Write today's digest again: what was done since it was written comes off it. */
async function rebuildDigest(button) {
  if (!claim(button)) return;
  try {
    await postJSON("/api/digest/rebuild");
    toast("Today's digest is written.");
    if (S.route.view === "digest") showDigest(S.route.date);
  } catch (error) {
    toast(error.message, { tone: "error" });
  }
  release(button);
}

// What a run started in Settings is called until the next look at it.
const STARTED = { index: "Indexing for search", outlook: "Copying mail from Outlook", sort: "Sorting your mail again" };

whenSlow(() => toast("CloseDesk is still working on that. No need to press it again.", { ms: 60000 }));

const settings = createSettings({
  classicUrl,
  standing: standingNow,
  stood(lines) {
    if (!S.meta) return;
    S.meta.standing = lines;
    railStand();
  },
  // Settings asks how the model stands more often than the side bar does: what it was told counts for both.
  modelStands(view) {
    askSetupLater(); // put off while Settings asks
    chat.modelTold(view);
  },
  openSetting: (id) => navigate(`/app/settings#set-${id}`),
  appearance: () => ({
    theme: theme(),
    railCollapsed: root.dataset.rail === "collapsed",
    colors: root.dataset.colors === "color-blind" ? "color-blind" : "standard",
    importanceWords: root.dataset.importanceWords === "on",
    textSize: root.dataset.textSize || "normal",
  }),
  setTheme,
  toggleRail,
  processMail: () => processMail(),
  openDropFolder: () => openDropFolder(),
  syncOutlook: () => syncOutlook(),
  job: () => (S.meta ? S.meta.job : { state: "idle" }),
  isShown: () => Boolean(S.route && S.route.view === "settings"),
  updating: (reply) => updating(reply),
  show(node, { keepScroll = false } = {}) {
    const top = reader.scrollTop;
    setReader(node, "settings", { animate: !keepScroll && S.shown !== "settings" });
    if (keepScroll) reader.scrollTop = top;
  },
  changed(reply) {
    // New colors, importance words or text size: on <html> at once. Nothing else follows from them.
    if (reply.appearance) return applyAppearance(reply.appearance, { mine: true });
    // A new time zone shows in every date the workspace writes; a new profile in the top bar and Today.
    if (reply.tz) document.body.dataset.tz = reply.tz;
    if (reply.job) jobStarted(reply.job, STARTED[(reply.job.about || {}).kind] || "Starting");
    S.cache.clear();
    S.files.clear();
    // The list left open behind Settings was written with the old zone or profile: ask for it again.
    if (S.list) ensureList(S.list.spec.key, { force: true, quiet: true });
    clearTimeout(S.poll);
    S.poll = setTimeout(poll, 300);
    askSetup();
  },
});

/** A page that couldn't be drawn: Try again, but for one about something that isn't here, the way back to the list. */
const missingView = (error, retry) => (error.status === 404 ? errorView(error.message, null, listButton()) : errorView(error.message, retry));

function showTrace(id) {
  const key = `trace:${id}`;
  if (S.shown !== key) setReader(skeletonReader(), "", { animate: false });
  const wanted = () => S.route.view === "trace" && S.route.traceId === id;
  getJSON(`/api/trace/${enc(id)}`)
    .then((data) => {
      if (!wanted()) return;
      document.title = `The whole matter: ${data.email.subject} · CloseDesk`;
      // The chat answers about the email the matter was traced from.
      chat.setScope({ id: data.email.id, subject: data.email.subject });
      setReader(traceView(data), key);
    })
    .catch((error) => {
      if (wanted()) setReader(missingView(error, () => showTrace(id)), "error");
    });
}

function showVendor(vendor, { again = false, quiet = false } = {}) {
  const key = `vendor:${vendor}`;
  if (S.shown !== key) setReader(skeletonReader(), "", { animate: false });
  const wanted = () => S.route.view === "vendor" && S.route.vendor === vendor;
  const drawn = S.shown === key;
  getJSON(`/api/vendor/${enc(vendor)}`)
    .then((data) => {
      if (!wanted() || (quiet && JSON.stringify(data) === drawnFrom)) return;
      drawnFrom = JSON.stringify(data);
      document.title = `${data.heading} · CloseDesk`;
      // Drawn over itself: what was unfolded stays unfolded, and the place stays.
      const over = again && S.shown === key;
      const opened = over ? [...reader.querySelectorAll("details")].map((one) => one.open) : [];
      const top = over ? $(".rd-scroll", reader)?.scrollTop || 0 : 0;
      setReader(vendorView(data, closeEmail), key, { same: over });
      reader.querySelectorAll("details").forEach((one, n) => (one.open = Boolean(opened[n])));
      if (over && $(".rd-scroll", reader)) $(".rd-scroll", reader).scrollTop = top;
      if (!drawn && !S.back && !isTyping(document.activeElement)) $(".rd-subject", reader).focus({ preventScroll: true });
    })
    .catch((error) => {
      if (wanted() && !quiet) setReader(missingView(error, () => showVendor(vendor)), "error");
    });
}

/** The page of the vendor of the email that is open, or of the row chosen (v). */
async function vendorSelected() {
  const { email, item } = underKeys();
  if (!email && !item) return;
  let key = email ? email.vendor_links.vendor || email.vendor_links.sender : item.data.vendor_key;
  if (key === undefined) key = (await getJSON(`/api/vendor-of/${enc(item.emailId)}`).catch(() => ({ key: "" }))).key;
  if (key) return navigate(vendorUrl(key));
  toast("There is no vendor page for this one: it is held, or CloseDesk can't tell whose it is.");
}

let calendarPage = null;
let calendarMeetings = ""; // those on show, to tell whether a sync changed them

/** ``quiet``: looked at again after a sync, and drawn again only when its meetings changed. */
function showCalendar(route, { quiet = false } = {}) {
  document.title = "Calendar · CloseDesk";
  if (!["day", "week", "month"].includes(route.calView) || (route.date && !isDay(route.date))) {
    // An address edited by hand ("date=abc", "date=2026-11"): the calendar's own day and view instead.
    const view = ["day", "week", "month"].includes(route.calView) ? route.calView : "week";
    return navigate(`/app/calendar?${new URLSearchParams({ view })}`, { replace: true });
  }
  const key = `calendar:${route.calView}:${route.date}:${route.meeting}`;
  if (!S.shown.startsWith("calendar:")) setReader(skeletonReader(), "", { animate: false });
  const wanted = () => S.route.view === "calendar" && S.route.calView === route.calView && S.route.date === route.date;
  const [first, last] = rangeOf(route.calView, route.date || new Date().toISOString().slice(0, 10));
  const span = { start: first.toISOString().slice(0, 10), end: last.toISOString().slice(0, 10) };
  getJSON(`/api/calendar?${new URLSearchParams(span)}`)
    .then((data) => {
      if (!wanted()) return;
      if (!route.date && rangeOf(route.calView, data.today).map((day) => day.toISOString().slice(0, 10)).join() !== `${span.start},${span.end}`) {
        // The days asked for, by this browser's UTC day, aren't those of the board's day (its time zone, or the sample's
        // date): the board's are asked for. A month's six weeks hold the day either side, so they are compared whole.
        return navigate(`/app/calendar?${new URLSearchParams({ view: route.calView, date: data.today })}`, { replace: true });
      }
      const meetings = JSON.stringify(data.meetings);
      if (quiet && meetings === calendarMeetings) return;
      calendarMeetings = meetings;
      const at = quiet && calendarPage && calendarPage.contains(document.activeElement) ? document.activeElement.dataset.id : "";
      calendarPage = calendarView(data, route, {
        navigate,
        // A meeting opened here goes into the address without drawing the calendar again.
        remember(url) {
          if (url === location.pathname + location.search) return;
          history.replaceState(history.state || {}, "", url);
          S.route = parse();
        },
        ask: (question, emailId) => chat.ask(question, emailId),
        getJSON,
      });
      setReader(calendarPage, key, { animate: !S.shown.startsWith("calendar:") });
      if (route.meeting && !quiet) calendarPage.focusMeeting();
      if (at) calendarPage.querySelector(`.cal-chip[data-id="${CSS.escape(at)}"]`)?.focus({ preventScroll: true });
    })
    .catch((error) => {
      if (wanted() && !quiet) setReader(errorView(error.message, () => showCalendar(route)), "error");
    });
}

// What was being written on the Month-end page and isn't saved, and what was folded away, by month: kept while other pages are open.
const monthNotes = new Map();
const monthFolds = new Map();
const ofMonth = (kept, month) => kept.get(month) || kept.set(month, new Map()).get(month);

// Closing the tab would drop a note that isn't saved: the browser asks first.
window.addEventListener("beforeunload", (event) => {
  if (![...monthNotes.values()].some((notes) => [...notes.values()].some(unsaved))) return;
  event.preventDefault();
  event.returnValue = "";
});

// What the Month-end page and a vendor's page were last drawn from, and how many notes and ticks have been sent.
let drawnFrom = "";
let monthSaves = 0;

/** Opened without a month, the page moves on to the next one after the 20th: not from under a note being written. */
function keepMonth() {
  if (S.route.month || ![...(monthNotes.get(S.monthShown) || new Map()).values()].some(unsaved)) return;
  history.replaceState(history.state || {}, "", `/app/month-end?month=${enc(S.monthShown)}`);
  S.route = parse();
  S.shown = `month-end:${S.monthShown}`; // the same page still: no placeholder over the note on the way
}

/** ``again``: the page shown is drawn over, keeping the place. ``quiet``: only if something on it changed (new mail). */
function showMonthEnd(route, { again = false, quiet = false } = {}) {
  document.title = "Month-end · CloseDesk";
  const key = `month-end:${route.month}`;
  if (S.shown !== key) setReader(skeletonReader(), "", { animate: false });
  const wanted = () => S.route.view === "month-end" && S.route.month === route.month;
  const saves = monthSaves;
  getJSON(`/api/month-end${route.month ? `?month=${enc(route.month)}` : ""}`)
    .then((data) => {
      if (!wanted()) return;
      // A note or tick on its way: asked again, so an answer from before it isn't drawn over it.
      if (quiet && (saves !== monthSaves || sending.size)) return void setTimeout(() => wanted() && showMonthEnd(route, { again, quiet }), 1000);
      // With no mail the page is Get started, which also names the files that couldn't be read: one taken off changes it.
      const drawn = JSON.stringify(data.empty ? [data, S.meta && [S.meta.not_read, S.meta.outlook_reading]] : data);
      if (quiet && drawn === drawnFrom) return;
      drawnFrom = drawn;
      if (data.empty) return setReader(getStarted(S.meta, todayActions), key);
      document.title = `Month-end: ${data.label} · CloseDesk`;
      S.monthShown = data.month;
      // Drawn again under your hands (a new day): the keys stay where they were, in a note at the same letter.
      const active = document.activeElement;
      const held = again && active && active.closest && active.closest(".month-row");
      const at = held ? held.dataset.item : "";
      const caret = held && active.tagName === "TEXTAREA" ? [active.selectionStart, active.selectionEnd] : null;
      // A box that is open with nothing typed yet stays open too.
      if (again && S.shown === key) {
        for (const area of reader.querySelectorAll(".month-row textarea")) {
          const notes = ofMonth(monthNotes, data.month);
          const item = area.closest(".month-row").dataset.item;
          if (!notes.has(item)) notes.set(item, { words: area.value, was: area.value });
        }
      }
      const save = (change) => {
        monthSaves += 1;
        return onItsWay(postJSON("/api/month-end/mark", change));
      };
      const say = (error) => {
        toast(error.message, { tone: "error" });
        if (error.status === 400 && wanted()) showMonthEnd(route, { again: true }); // the row went: the page as it is now
      };
      setReader(monthEndView(data, { save, say, notes: ofMonth(monthNotes, data.month), open: ofMonth(monthFolds, data.month) }), key, { same: again && S.shown === key });
      const row = at && [...reader.querySelectorAll(".month-row")].find((el) => el.dataset.item === at);
      const area = row && caret && row.querySelector("textarea");
      if (area) {
        area.focus({ preventScroll: true });
        area.setSelectionRange(...caret);
      } else if (row && !row.contains(document.activeElement)) row.querySelector("input").focus({ preventScroll: true });
    })
    .catch((error) => {
      if (wanted() && !quiet) setReader(missingView(error, () => showMonthEnd(route)), "error");
    });
}

// What is ticked for a run and not saved yet, by the run it is for: kept through a look at a bill and a reload. One begun
// before the run was changed somewhere else is dropped: the run's own bills are ticked.
const TICKS_KEY = (n) => `closedesk-pay-run:${n || "new"}`;
const runDrafts = new Map();
function draftOf(data) {
  if (!runDrafts.has(data.n)) {
    let kept = null;
    try {
      kept = JSON.parse(sessionStorage.getItem(TICKS_KEY(data.n)));
    } catch (error) {
      /* no room to keep it, or none kept */
    }
    if (kept) runDrafts.set(data.n, { was: kept.was, day: kept.day, ticks: new Map(kept.ticks), lost: new Map(kept.lost) });
  }
  if (runDrafts.get(data.n)?.was !== data.made_of) {
    const chosen = data.groups.flatMap((group) => group.bills).filter((row) => row.chosen);
    runDrafts.set(data.n, {
      was: data.made_of,
      day: runDrafts.get(data.n)?.day || "",
      ticks: new Map(chosen.map((row) => [`${row.id}#${row.bill}`, [row.amount_label, [row.vendor, row.invoice].filter(Boolean).join(" ")]])),
      lost: new Map(data.gone.map((one) => [one.key, one.name])),
    });
  }
  return runDrafts.get(data.n);
}
function keepDraft(n, draft) {
  try {
    if (draft) sessionStorage.setItem(TICKS_KEY(n), JSON.stringify({ ...draft, ticks: [...draft.ticks], lost: [...draft.lost] }));
    else sessionStorage.removeItem(TICKS_KEY(n));
  } catch (error) {
    /* it stays on the page */
  }
  if (!draft) runDrafts.delete(n);
}

/** Where a row of the page is on the screen, the one under the pointer or else the first in sight: returns how to put it
    there again once the page is drawn with others above it. */
function rowInPlace() {
  const top = reader.getBoundingClientRect().top;
  const rows = [...reader.querySelectorAll(".pr-row")];
  const row = reader.querySelector(".pr-row:hover") || rows.find((el) => el.getBoundingClientRect().bottom > top);
  if (!row) return () => {};
  const was = row.getBoundingClientRect().top;
  return () => {
    const now = [...reader.querySelectorAll(".pr-row")].find((el) => el.dataset.key === row.dataset.key);
    if (now) reader.scrollTop += now.getBoundingClientRect().top - was;
  };
}

/** From choosing a run's bills to the run: back to its own page, when that is where they came from. */
const toRun = (n) => (openedFrom() === `/app/pay-run?run=${n}` ? history.back() : navigate(`/app/pay-run?run=${n}`, { replace: true }));
const seeRun = (n) => h("button", { type: "button", class: "btn btn-sm", onclick: () => toRun(n) }, `See payment run ${n}`);

/** The payment runs (pay_run.js): choosing bills, or one run. ``again`` and ``quiet`` as for the Month-end page. */
function showPayRun(route, { again = false, quiet = false } = {}) {
  const choosing = !route.run || route.change;
  const key = `pay-run:${route.run || ""}:${choosing}`;
  document.title = `${route.run ? `Payment run ${route.run}` : "Make a payment run"} · CloseDesk`;
  if (S.shown !== key) setReader(skeletonReader(), "", { animate: false });
  const wanted = () => S.route === route || (S.route.view === "pay-run" && S.route.run === route.run && S.route.change === route.change);
  return getJSON(choosing ? `/api/pay-runs${route.run ? `?run=${route.run}` : ""}` : `/api/pay-runs/${route.run}`)
    .then((data) => {
      if (!wanted()) return;
      const drawn = JSON.stringify(data);
      if (quiet && S.shown === key && drawn === drawnFrom) return;
      drawnFrom = drawn;
      const at = reader.contains(document.activeElement) ? document.activeElement : null;
      const row = at?.closest(".pr-row")?.dataset.key;
      const draft = choosing ? draftOf(data) : null;
      const redraw = () => wanted() && S.shown === key && showPayRun(route, { again: true });
      const page = choosing
        ? chooseView(data, { draft, keep: () => runDrafts.get(data.n) === draft && keepDraft(data.n, draft), save: (bills) => savePayRun(route, bills, data.made_of), undoable, again: redraw })
        : runView(data, { act: (what, button) => changePayRun(route, data, what, button), settled: () => performance.now() - runActed < 700 });
      const inPlace = again && S.shown === key ? rowInPlace() : null;
      setReader(page, key, { same: again && S.shown === key });
      if (inPlace && quiet) inPlace();
      const same = row && [...reader.querySelectorAll(".pr-row")].find((el) => el.dataset.key === row);
      if (same && !reader.contains(document.activeElement)) (same.querySelector("input:not(:disabled)") || same.querySelector("a"))?.focus({ preventScroll: true });
    })
    .catch((error) => {
      if (!wanted() || quiet) return;
      // The bills of a run that isn't open any more can't be changed, however often it is tried: on to the run itself.
      const closed = choosing && route.run && error.status === 400;
      setReader(closed ? errorView(error.message, null, seeRun(route.run)) : missingView(error, () => showPayRun(route)), "error");
    });
}

async function savePayRun(route, bills, was) {
  // They may have gone on to something else while it was saved: that stays on the screen.
  const here = () => S.route.view === "pay-run" && S.route.run === route.run && S.route.change === route.change;
  try {
    const { n } = await onItsWay(postJSON("/api/pay-runs", { run: route.run, bills, was }));
    keepDraft(route.run, null);
    billsChanged();
    // Changed from the run's own page: back to it, so that Back leaves it at once.
    if (here() && route.run && openedFrom() === `/app/pay-run?run=${n}`) history.back();
    else if (here()) navigate(`/app/pay-run?run=${n}`, { replace: Boolean(route.run) });
    else toast(`Payment run ${n} is saved. Open it from Bills to pay, Make a payment run.`, { ms: 6000 });
    return true;
  } catch (error) {
    toast(error.message, { tone: "error", ms: 8000 });
    if (error.status === 400 && here()) showPayRun(route, { again: true });
    return false;
  }
}

const runUndo = new Map(); // of each run, how to take away the Undo that was last offered for it
let runActed = -Infinity; // when a run was last marked: the page is drawn again under the pointer then
/** Mark a run paid, set it aside, or take either back. */
async function changePayRun(route, run, what, button) {
  if (button && !claim(button)) return true;
  const redraw = async () => {
    if (S.route.view !== "pay-run") return;
    runActed = performance.now();
    await showPayRun(S.route, { again: true });
    runActed = performance.now();
  };
  try {
    const result = await onItsWay(postJSON(`/api/pay-runs/${run.n}/${what}`, { seen: run.seen }));
    billsChanged(result.counts);
    // Put back on the page, or changed again: the message from before no longer says how the run is, nor can z undo it.
    runUndo.get(run.n)?.();
    runUndo.delete(run.n);
    const others = (n) => (n ? ` ${plural(n, "other")} stayed as ${n === 1 ? "it was" : "they were"}: the run says why.` : "");
    if (what === "paid") runUndo.set(run.n, undoable(`${plural(result.marked, "bill")} marked paid.${others(result.left)}`, () => changePayRun(route, run, "unpaid"), 10000, `${plural(result.marked, "bill")} marked paid.`));
    else if (what === "aside") runUndo.set(run.n, undoable(`Payment run ${run.n} is set aside. Its bills are still to pay.`, () => changePayRun(route, run, "open"), undefined, `Payment run ${run.n} set aside.`));
    else if (what === "unpaid") toast(`${plural(result.back, "bill")} put back to pay.${result.left ? ` ${result.left} stayed as ${result.left === 1 ? "it was" : "they were"}: marked again since, or gone.` : ""}`, { ms: 6000 });
    await redraw();
    return true;
  } catch (error) {
    if (button) release(button);
    toast(error.message, { tone: "error", ms: 8000 });
    if (error.status === 400) redraw();
    return notUndone(error);
  }
}

function showSettings() {
  document.title = "Settings · CloseDesk";
  settings.open();
}

/* ---------- Rendering what the address says ---------- */

/** A window this narrow shows the list or what is read, not both (app.css): the first set-up stands in the list then. */
const ONE_PANE = matchMedia("(max-width: 900px)");
ONE_PANE.addEventListener("change", () => {
  if (!S.route || !S.meta || S.meta.counts.emails) return;
  S.shown = "";
  if (S.list && S.list.data) renderItems();
  sync();
});

/** Today, with no mail at all, is the first set-up on a page of its own. */
const firstPage = (route) => Boolean(!ONE_PANE.matches && route.list === "today" && !route.emailId && S.meta && !S.meta.counts.emails);

/** The first set-up: at its own address (from Settings, and Today's line for one left part way), and in Today's place
    while there is no mail. */
function showSetup() {
  document.title = "Get started · CloseDesk";
  if (S.shown === "setup") return;
  setReader(getStarted(S.meta, todayActions), "setup");
}

let setupPage = null;
/** It is in the list, in a narrow window, and somebody is at it: the first email coming in doesn't take it away. */
const setupInList = () => Boolean(setupPage && listPane.contains(setupPage.node));
/** One set-up for as long as it shows, so that what was pressed on it isn't lost when the page is drawn again. */
function setup() {
  if (!setupPage)
    setupPage = createSetup({
      home: "/app",
      settings: "/app/settings",
      title: "Get started",
      sample: (button) => loadSample({ currentTarget: button }),
      notRead: (rows) => notRead(rows, todayActions),
      // The first email is in: this page has to know before Today can be opened.
      model: chat.model,
      looked(setup) {
        if (!S.meta) return;
        // What is connected is said in the side bar too, beside this page: the same, as of the same look.
        S.meta.standing = setup.standing;
        railStand();
        if (setup.emails && !S.meta.counts.emails) poll();
      },
      go: async (url) => {
        // Today is there only once this page knows of the mail. A look already on its way may be from before it came.
        for (let tries = 0; tries < 30 && !(S.meta && S.meta.counts.emails); tries += 1) {
          await poll();
          if (S.polling) await new Promise((done) => setTimeout(done, 100));
        }
        S.cache.clear();
        S.shown = "";
        setupPage = null;
        navigate(url, { replace: true });
        if (S.list && S.list.data) renderItems();
      },
      job(job) {
        if (!S.meta) return;
        S.jobSeq += 1;
        S.meta.job = { ...job, stage_label: STARTED[(job.about || {}).kind] || "Starting" };
        renderTop();
        clearTimeout(S.poll);
        S.poll = setTimeout(poll, 600);
      },
    });
  setupPage.start();
  return setupPage.node;
}

// Whether CloseDesk sent this page with no list (web_api.py, ``workspace``): Today so is the first set-up, before the
// counts have come to say that there is no mail.
const sentWhole = ws.classList.contains("doc");

/** The panes the address asks for. A page of its own (``true``) has no list beside it. */
function shape(route) {
  const first = S.meta ? firstPage(route) : sentWhole && !ONE_PANE.matches && route.list === "today" && !route.emailId;
  const doc = ["digest", "settings", "setup", "trace", "vendor", "calendar", "month-end", "pay-run"].includes(route.view) || first;
  ws.classList.toggle("doc", doc);
  ws.classList.toggle("wide", Boolean(route.file));
  ws.classList.toggle("reading", Boolean(route.emailId) || doc);
  $(".skip").textContent = doc ? "Skip to the page" : "Skip to the mail list";
  return doc;
}

async function sync() {
  if (S.updating) return; // the updating page stays (setReader), and nothing is fetched from a CloseDesk that is down
  const route = parse();
  const before = S.route;
  if (placeOf(S.shown)) S.readAt.set(placeOf(S.shown), reader.scrollTop);
  S.returning = S.back;
  S.route = route;
  // No email in the address now: one still on its way (a slow email, or its file) is dropped when it lands.
  if (!route.emailId) {
    S.emailToken += 1;
    S.opening = null;
  }
  const doc = shape(route);
  $(".top-back").hidden = !(route.emailId || doc) || firstPage(route);
  fitTop(); // the way back takes room from the rest
  if (doc) {
    S.email = null;
    chat.setScope(null);
    updateRail(route.list ? listSpec(route.list).nav : railOf(route.view));
    if (route.view === "setup" || route.list) return showSetup(); // Today, with no mail yet
    if (route.view === "pay-run") return showPayRun(route);
    if (route.view === "trace") return showTrace(route.traceId);
    if (route.view === "vendor") return showVendor(route.vendor);
    if (route.view === "calendar") return showCalendar(route);
    if (route.view === "month-end") return showMonthEnd(route);
    return route.view === "digest" ? showDigest(route.date) : showSettings();
  }
  if (before && (before.view === "digest" || before.view === "settings") && S.list) {
    S.headerKey = "";
  }
  let key = route.list;
  if (route.emailId && !key) key = currentKey();
  if (key) {
    const pending = ensureList(key);
    updateRail(listSpec(key).nav);
    if (!route.emailId) {
      showOverview();
      return pending;
    }
  }
  if (route.emailId) {
    const d = await showEmail(route.emailId, route.file, route.tab);
    if (d && !key && S.route === route) {
      // Opened from a link: show the email's folder beside it.
      const folderKey = d.folder ? `folder:${d.folder}` : "all";
      await ensureList(folderKey);
      updateRail(listSpec(folderKey).nav);
      updateSelection();
    }
  }
}

/* ---------- Done, with Undo ---------- */

function afterChange(counts) {
  if (counts && S.meta) {
    S.meta.counts = counts;
    updateRail(navId());
  }
  // Other lists changed too; the current one is already right.
  for (const key of [...S.cache.keys()]) if (key !== currentKey()) S.cache.delete(key);
  countToday();
  clearTimeout(S.poll);
  S.poll = setTimeout(poll, 400);
}

/** How many Today lists, for the side bar on every page: read again after a change made while another list shows. */
function countToday() {
  clearTimeout(S.countingToday);
  S.countingToday = setTimeout(async () => {
    if (currentKey() === "today") return;
    try {
      const spec = listSpec("today");
      const data = await loadList(spec);
      const items = spec.items(data);
      S.todayCount = data.today.left;
      if (currentKey() !== "today") S.cache.set("today", { data, items });
      updateRail(navId());
    } catch (error) {
      /* the count stays as it was until the next change */
    }
  }, 500);
}

/** Take a row out of the current list; returns how to put it back. ``stay``: its email stays open (one of its tasks
    was ticked, and others are still to do). ``whole``: the email's other rows go too (leaveAll); ``place``: where it
    stood before they did. */
function leave(item, { stay = false, whole = false, place = -1 } = {}) {
  const list = S.list;
  if (!list.items.includes(item) || item.leaving) return () => {};
  const at = place >= 0 ? place : list.items.indexOf(item);
  const shown = visible().filter((x) => x === item || !x.leaving);
  const i = shown.indexOf(item);
  const another = (x) => !whole || x.emailId !== item.emailId;
  const next =
    (stay && shown.find((x) => x !== item && x.emailId === item.emailId)) || shown.slice(i + 1).find(another) || shown.slice(0, Math.max(0, i)).reverse().find(another) || null;
  const reading = S.route.emailId && !S.route.file;
  // Stepped to with j a moment ago and not open yet: it isn't opened any more, the one after it is.
  const stepping = Boolean(reading && stepTimer && S.sel === item.key);
  if (stepping) {
    clearTimeout(stepTimer);
    stepTimer = 0;
  }
  // Also while it is still loading.
  const wasOpen = reading && (stepping || S.route.emailId === item.emailId);
  const li = $(`.item[data-key="${CSS.escape(item.key)}"]`, listPane);
  // How many there are in all, for a list whose rows weren't all sent.
  const counted = (now, by) => {
    if (!now.data) return;
    if (typeof now.data.total === "number") now.data.total += by;
    if (now.data.filters) now.data.filters.all += by;
  };
  const onto = wasOpen && !stay && next && next.emailId !== item.emailId ? next.emailId : "";
  let timer = 0;
  const drop = async () => {
    timer = 0;
    item.leaving = false;
    const now = list.items.indexOf(item);
    if (now >= 0) list.items.splice(now, 1);
    if (pressed) await pressed;
    if (S.list !== list) return;
    renderItems();
    // Done on the open email: the list follows to the one that opens. A row done under the pointer moves nothing.
    if (onto && S.sel === next.key) updateSelection();
  };
  item.leaving = true;
  counted(list, -1);
  // The keys are on the next row at once: pressed again while this one fades, they act on that.
  // Also when no row was chosen (Done was clicked further down): the first row would be chosen, and scrolled to.
  if (!S.sel || S.sel === item.key) S.sel = next ? next.key : null;
  if (wasOpen && stay) {
    S.gone = item.emailId;
    S.goneLast = next && shown.indexOf(next) < i ? next.key : "";
  }
  if (li && !reducedMotion()) {
    li.classList.add("leaving");
    timer = setTimeout(drop, 170);
    updateSelection(false);
  } else drop();
  if (onto) {
    // The keys were on the email that goes (its Done button): on the list, not nowhere.
    if (reader.contains(document.activeElement)) focusList();
    if (fromAPage()) history.back();
    else navigate(mailUrl(onto), { replace: true });
  }
  return () => {
    // Put back before it had gone (the change was refused at once): it doesn't go after all.
    const going = item.leaving;
    clearTimeout(timer);
    item.leaving = false;
    // Into the list as it is now: it may have been read again since, or be another one that is shown.
    const now = S.list && S.list.items && S.list.spec.key === list.spec.key ? S.list : list;
    const there = now.items.some((x) => x.key === item.key);
    if (going || !there) counted(now, 1);
    if (!there) now.items.splice(Math.min(at, now.items.length), 0, item);
    if (S.list !== now) return;
    // The email it went on to is still the one open: back to this one, so the keys act on what is highlighted.
    // Another opened since stays open, and its row the chosen one.
    const open = S.route.emailId;
    const back = Boolean(onto && open === onto && !S.route.file && !stepTimer);
    const chosen = now.items.find((x) => x.key === S.sel);
    if ((back || !open || open === item.emailId) && !(chosen && chosen !== item && chosen.emailId === item.emailId)) S.sel = item.key;
    renderItems();
    if (back) navigate(mailUrl(item.emailId), { replace: true });
  };
}

/** Every row given out of the list (one email's), and on to the next email; returns how to put them back. */
function leaveAll(rows) {
  const at = new Map(rows.map((row) => [row, S.list.items.indexOf(row)]));
  const first = rows.find((row) => row.key === S.sel) || rows[0];
  const back = [first, ...rows.filter((row) => row !== first)].map((row) => [at.get(row), leave(row, { whole: true, place: at.get(row) })]);
  return () => back.sort((a, b) => a[0] - b[0]).forEach(([, putBack]) => putBack());
}

const UNDO_KEPT = 50;
const sending = new Set(); // what can be undone and is still on its way
let undoing = Promise.resolve();

/** Something being done that can be undone: z pressed meanwhile waits for it. */
function onItsWay(work) {
  const end = () => sending.delete(work);
  sending.add(work);
  work.then(end, end);
  return work;
}

/** Say what was done, with Undo: the button, or z, also once the message has gone (again, the one before it).
    ``act`` undoes it and gives whether it could; null when CloseDesk didn't answer, and it can be tried again. ``short``: what was done, without what is no longer true once it is
    undone (its bill stays, the email is done too). ``also``: another button beside Undo; when what it ``run``s gives
    a new message (``said``, ``act``), that one's Undo is of the whole step, in this one's place. Returns how to take it
    all back: the message, and what z would undo. */
function undoable(said, act, ms = 6500, short = said, also = null) {
  const mine = { short };
  mine.act = () => {
    const at = S.undo.indexOf(mine);
    S.undo = S.undo.filter((one) => one !== mine);
    return onItsWay(
      act().then((could) => {
        if (could === null && at >= 0) S.undo.splice(at, 0, mine);
        return could;
      })
    );
  };
  const run = async () => {
    const now = await also.run();
    if (!now) return;
    S.undo = S.undo.filter((one) => one !== mine);
    undoable(now.said, now.act, undefined, short);
  };
  mine.close = toast(said, { action: "Undo", ms, onAction: mine.act, also: also && { label: also.label, run: () => onItsWay(run()) } });
  mine.button = undoShown();
  S.undo = [...S.undo, mine].slice(-UNDO_KEPT);
  return () => {
    mine.close();
    S.undo = S.undo.filter((one) => one !== mine);
  };
}

// Not one on its way out: z pressed twice at once is two of them.
const undoShown = () => [...document.querySelectorAll("#toasts .toast:not(.leaving) .toast-action")].find((button) => button.textContent === "Undo" && !("swapped" in button.dataset)) || null;

/** One after the other: the last thing done, also when it is still on its way, and only then the one before it. */
function undoLast() {
  undoing = undoing.then(undoOne, undoOne);
}

async function undoOne() {
  while (sending.size) await Promise.allSettled(sending);
  const last = S.undo[S.undo.length - 1];
  // The Undo on the screen is of something else, done since (a reply closed, a box you fixed on a page): that one.
  const shown = undoShown();
  if (shown && !(last && last.button === shown)) return shown.click();
  if (!last) return toast("Nothing to undo.");
  last.close();
  if (await last.act()) toast(`Undone: ${last.short}`);
}

/** What an undo gives when it failed. */
const notUndone = (error) => (unanswered(error) ? null : false);

async function optimistic({ apply, revert, request, undo, message, short, item, changed = null, also = null }) {
  apply();
  let result;
  // A second click or key while the first is on its way does nothing (doneItem).
  if (item) item.busy = true;
  try {
    result = await onItsWay(request());
  } catch (error) {
    revert();
    toast(error.message, { tone: "error" });
    return;
  } finally {
    if (item) item.busy = false;
  }
  afterChange(result && result.counts);
  if (changed) changed(result);
  undoable(typeof message === "function" ? message(result) : message, async () => {
    revert();
    try {
      const back = await undo();
      afterChange(back.counts);
      if (changed) changed(back);
      if (back.message) toast(back.message); // back as it was, which isn't in this list (put away until later)
      return !back.message;
    } catch (error) {
      apply();
      toast(error.message, { tone: "error" });
      return notUndone(error);
    }
  }, undefined, short, also && also(result));
}

// A reply closed with its × comes back like what was marked done, for as long as the page is open.
// One that such an Undo put away has its own on its message alone: with z the two would only take turns.
undoWith((said, act, subject, swapped) => {
  if (!swapped) return undoable(said, async () => (act(), true), 10000, stop(`Reply draft closed: ${called(subject)}`));
  toast(said, { action: "Undo", ms: 10000, onAction: act });
  undoShown().dataset.swapped = "";
});

/** An email changed here: read again when it is the one open, or still on its way (that answer may be from before). */
function emailChanged(id) {
  if (S.email && S.email.id === id) return refreshEmail();
  if (S.route.emailId === id && !S.route.file) showEmail(id);
}

/** What something is called in a message: its first words, with nothing after them that a sentence would end on twice. */
const called = (name) => (name.length > 70 ? `${name.slice(0, 69).trimEnd()}…` : name);
const stop = (said) => (/[.?!…]$/.test(said) ? said : `${said}.`);

/** What marking an email done did, and which it was: its open tasks are done with it, and its bills (``bills``: how many
    of them were in the list). The classic pages say it the same way (static/app.js). */
function doneSaid(result, name, bills = 0) {
  const tasks = result && result.tasks ? (result.tasks === 1 ? "open task" : `${result.tasks} open tasks`) : "";
  const along = [tasks, bills > 1 ? `${bills} bills` : ""].filter(Boolean).join(" and ");
  // Marked done elsewhere, its bill goes from a list that isn't in sight.
  const off = !bills && result && result.bills ? ` Its ${result.bills === 1 ? "bill is" : `${result.bills} bills are`} off Bills to pay too.` : "";
  // Marking an email done verifies nothing: that task stays open, and isn't among those said to be done with it.
  const call = result && result.call ? " The call to make before paying stays in Tasks." : "";
  return stop(`Marked done${along ? `, with its ${along}` : ""}: ${called(name)}`) + call + off;
}

function setEmailDone(id, done, item = null) {
  if (S.busy.has(id)) return; // a second key or click while the first is on its way
  const spec = S.list ? S.list.spec : null;
  const listed = S.list && S.list.items ? S.list.items.filter((x) => x.emailId === id && !x.leaving) : [];
  item = item || listed.find((x) => x.kind === "mail") || null;
  // The rows it takes out of the list: its own in a folder or in Later, and on Today, Tasks and Bills each one it has.
  const going = listed.filter((x) =>
    x.kind === "mail" ? spec.folder || (spec.later && done) : done && (x.kind === "focus" || x.kind === "bill" || (x.kind === "task" && spec.status === "open"))
  );
  const bills = going.filter((x) => x.kind === "bill").length;
  const name = (S.email && S.email.id === id && S.email.subject) || (listed[0] && listed[0].data.subject) || "the email";
  const stays = !going.length && item && item.kind === "mail" ? item : null;
  // Search keeps what is done in its results: on to the next one below that isn't. After the last it stays, and e undoes it.
  const results = done && stays && spec.q && S.route.emailId === id && !S.route.file ? visible() : [];
  const at = results.indexOf(stays);
  const toDo = (x) => x !== stays && !x.done && !needsReview(x);
  const onto = (at >= 0 && results.slice(at + 1).find(toDo)) || null;
  const goTo = (row) => {
    S.sel = row.key;
    updateSelection();
    if (reader.contains(document.activeElement)) focusList();
    navigate(mailUrl(row.emailId), { replace: true });
  };
  let putBack = () => {};
  const show = (value) => {
    if (S.email && S.email.id === id) {
      S.email.done = value;
      if (S.shown === `email:${id}`) drawEmail({ keepScroll: true });
    }
    if (stays) {
      stays.done = stays.data.done = value;
      renderItems();
    }
  };
  return optimistic({
    item,
    apply() {
      show(done);
      if (going.length) putBack = leaveAll(going);
      if (onto) {
        goTo(onto);
        putBack = () => S.route.emailId === onto.emailId && !S.route.file && S.list && S.list.spec.key === spec.key && goTo(stays);
      }
    },
    revert() {
      show(!done);
      putBack();
    },
    request: async () => {
      S.busy.add(id);
      try {
        return await postJSON(`/api/mail/${enc(id)}/done`, { done });
      } finally {
        S.busy.delete(id);
      }
    },
    undo: () => postJSON(`/api/mail/${enc(id)}/done`, { done: !done }),
    message: (result) => (done ? doneSaid(result, name, bills) : result.message || stop(`Back in its list: ${called(name)}`)),
    short: stop(`${done ? "Marked done" : "Put back in its list"}: ${called(name)}`),
    // Its open tasks were done with it, or are open again: the open email shows them.
    changed() {
      emailChanged(id);
      refreshPage(); // the run it was opened from, gone back to: its sum is another now
      if (bills) poll(); // the totals beside the list
    },
    also: (result) => (done && !bills && result.keep ? { label: result.bills === 1 ? "Keep it to pay" : "Keep them to pay", run: () => keepToPay(id, name, result.bills, () => (show(false), putBack())) } : null),
  });
}

/** An email marked done took its bills off Bills to pay, and they are only entered, not paid: they are to pay again, and
    its tasks stay done, as when those are ticked. ``putBack``: its rows, for the Undo, which undoes Done as well. */
async function keepToPay(id, name, bills, putBack) {
  const now = (result) => {
    afterChange(result.counts);
    emailChanged(id);
    refreshPage(); // the run it was opened from: the bill counts there again
    refreshLists();
  };
  let kept;
  try {
    kept = await postJSON(`/api/mail/${enc(id)}/keep-to-pay`);
  } catch (error) {
    toast(error.message, { tone: "error" });
    return null;
  }
  now(kept);
  return {
    said: `${bills === 1 ? "Its bill is" : `Its ${bills} bills are`} on Bills to pay again${kept.tasks.length ? `, and the ${kept.tasks.length === 1 ? "task stays" : "tasks stay"} done` : ""}: ${stop(called(name))}`,
    act: async () => {
      try {
        let back = kept;
        for (const task of kept.tasks) back = await postJSON(`/api/tasks/${enc(task)}`, { status: "open" });
        putBack();
        now(back);
        return true;
      } catch (error) {
        toast(error.message, { tone: "error" });
        return notUndone(error);
      }
    },
  };
}

function setTask(actionId, status, item = null) {
  const spec = S.list ? S.list.spec : null;
  // Ticked on the open email: it stays open while it has other tasks to do, or a reply being written. Done on its row
  // in the list moves on.
  const stay = !item && Boolean(S.email && (S.email.tasks.some((t) => t.id !== actionId && t.status === "open") || $(".draft", reader)));
  item = item || (S.list && S.list.items ? S.list.items.find((x) => (x.kind === "task" && x.key === actionId) || (x.kind === "focus" && x.data.action_id === actionId)) : null);
  const ticked = S.email && S.email.tasks.find((t) => t.id === actionId);
  const owner = ticked ? S.email.id : item ? item.emailId : "";
  const title = (ticked && ticked.title) || (item && item.data.title) || "";
  // On Today, an email with another task to do stays where it is, and shows that one next.
  const place = item && item.kind === "focus" && status === "done" && item.data.more_tasks > 0 ? S.list.items.indexOf(item) : -1;
  if (place >= 0) S.stay.set(item.emailId, place);
  const leaves = Boolean(item && spec && (item.kind === "focus" ? status === "done" && place < 0 : spec.status !== "all"));
  let putBack = () => {};
  const setOpen = (value) => {
    const task = S.email && S.email.tasks.find((t) => t.id === actionId);
    if (task) {
      task.status = value;
      if (S.shown === `email:${S.email.id}`) drawEmail({ keepScroll: true });
    }
  };
  const back = status === "done" ? "open" : "done";
  return optimistic({
    item,
    apply() {
      setOpen(status);
      if (!item) return;
      if (place >= 0) tickRow(item);
      if (leaves) putBack = leave(item, { stay });
      else if (item.kind === "task") {
        item.done = status === "done";
        item.data.status = status;
        renderItems();
      }
    },
    revert() {
      setOpen(back);
      if (!item) return;
      if (place >= 0) tickRow(item, false);
      if (leaves) putBack();
      else if (item.kind === "task") {
        item.done = back === "done";
        item.data.status = back;
        renderItems();
      }
    },
    request: () => postJSON(`/api/tasks/${enc(actionId)}`, { status }),
    undo: () => postJSON(`/api/tasks/${enc(actionId)}`, { status: back, undo: true }),
    message: (result) => result.message || (status === "done" ? taskSaid(result, title) : "Task reopened."),
    short: status === "done" ? taskSaid({}, title) : title ? stop(`Task reopened: ${called(title)}`) : "Task reopened.",
    changed: () => {
      // Done with its last task, or not after all; or put away until later, and the task waits with it.
      if (owner) emailChanged(owner);
      if (place >= 0) poll();
    },
  });
}

/** What ticking a task did, and which it was: the next one's turn, or that its email is done with its last (static/app.js
    says the same). */
function taskSaid({ left, closed, bill, held }, title) {
  const said = title ? stop(`Task done: ${called(title)}`) : "Task done.";
  if (closed) return `${said} It was the last one, so the email is done too.`;
  if (bill) return `${said} The bill stays in Bills to pay until you mark it done there.`;
  if (held && !left) return `${said} The email is still held as possible payment fraud.`;
  return left ? `${said} ${plural(left, "more task")} on this email.` : said;
}

/* ---------- What came in ---------- */

/** One of Today's changes, with Undo, and Today read again after both. */
async function onToday(button, ask, undo, said) {
  // Busy, not switched off: the keys stay on it until Today is drawn again.
  if (button.getAttribute("aria-disabled") === "true") return;
  button.setAttribute("aria-disabled", "true");
  try {
    const done = await onItsWay(ask());
    afterChange(done.counts);
    poll();
    undoable(said(done), async () => {
      try {
        afterChange((await undo(done)).counts);
        poll();
        return true;
      } catch (error) {
        toast(error.message, { tone: "error" });
        return notUndone(error);
      }
    }, 8000);
  } catch (error) {
    button.removeAttribute("aria-disabled");
    toast(error.message, { tone: "error" });
  }
}

/** A filed email put on Today until it is dealt with. */
const needsMe = (id, button) => {
  const send = (on) => postJSON(`/api/mail/${enc(id)}/needs-me`, { on });
  return onToday(button, () => send(true), () => send(false), () => "It is on Today until you mark it done.");
};

/** The filed emails with nothing left to do, marked done together. */
const filedDone = (ids, button) =>
  onToday(
    button,
    () => postJSON("/api/today/filed/done", { ids }),
    (done) => postJSON("/api/today/filed/done", { undo: done.ids }),
    (done) => `${plural(done.ids.length, "email")} marked done.`
  );

/** The same from a folder's list. ``kept``: how many of the others stay, and why. */
const folderDone = (ids, button, kept) => {
  const again = () => {
    refreshLists();
    if (S.email && ids.includes(S.email.id)) emailChanged(S.email.id);
  };
  return onToday(
    button,
    () => postJSON("/api/today/filed/done", { ids, folder: true }).finally(again),
    (done) => postJSON("/api/today/filed/done", { undo: done.ids }).finally(again),
    (done) => (done.ids.length === ids.length ? `${plural(done.ids.length, "email")} marked done.${kept}` : `${plural(done.ids.length, "email")} marked done. The others changed since, and stay here.`)
  );
};

/** Put back those marked done together, while the day lasts: the message with Undo goes after a few seconds. */
async function undoFiled(button) {
  if (!claim(button)) return;
  try {
    afterChange((await postJSON("/api/today/filed/done", { undo: true })).counts);
    toast("Put back: the filed emails you had marked done.");
  } catch (error) {
    release(button);
    toast(error.message, { tone: "error" });
  }
  poll();
}

const cameOpen = (open) => (open === undefined ? S.cameOpen : (S.cameOpen = open));

/** Today's line on the set-up is put away for good: Settings still has it. */
async function setupClose(button) {
  if (!claim(button)) return;
  try {
    await postJSON("/api/setup", { close: true });
    toast("The set-up stays in Settings, under Getting mail in.", { ms: 6000 });
  } catch (error) {
    release(button);
    toast(error.message, { tone: "error" });
  }
  await poll();
}

const todayActions = { setup, setupClose, processMail, loadSample, loadModel, keepModel, sortAgain, needsMe, filedDone, folderDone, undoFiled, cameOpen, openFailed: () => openFailed(), openDropFolder: () => openDropFolder(), okFailed };

/* ---------- Bills to pay ---------- */

/** Narrow the list to one of the overview's groups; again, back to all. */
function showGroup(group) {
  S.at = -1;
  S.filter = S.filter === group ? "all" : group;
  renderItems();
}

/** Mark the long past due bills done, with Undo. */
async function clearOldBills(button) {
  if (!claim(button)) return;
  try {
    const done = await onItsWay(postJSON("/api/bills/old/done"));
    billsChanged(done.counts);
    undoable(`${plural(done.bills.length, "bill")} marked done.`, async () => {
      try {
        billsChanged((await postJSON("/api/bills/old/done", { undo: done.bills })).counts);
        return true;
      } catch (error) {
        toast(error.message, { tone: "error" });
        return notUndone(error);
      }
    }, 8000);
  } catch (error) {
    release(button);
    toast(error.message, { tone: "error" });
  }
}

/** Bills changed: the totals beside the list are worked out again. The check for changes, made at once, reads the list
    again (``poll``): asked for here as well, it would be worked out twice. */
function billsChanged(counts) {
  afterChange(counts);
  poll();
}

// What a bill is called in a message: its number or file, else whose it is, so that one can be told from the next.
const billName = (bill) => {
  const from = bill.vendor && !bill.vendor.startsWith("Vendor not read") ? ` from ${bill.vendor}` : "";
  return `${bill.invoice || bill.file || "The bill"}${from}`;
};

/** One bill marked "done" or "not_bill", and only that one: another in the same email stays to pay, and says so.
    The email is marked done with its last. */
function setBill(item, mark) {
  if (item.leaving) return;
  const bill = item.data;
  const back = leave(item);
  return onItsWay(postJSON("/api/bills/mark", { id: bill.id, bill: bill.key, mark })).then(
    (result) => {
      billsChanged(result.counts);
      const more = result.left ? ` ${plural(result.left, "other bill")} of this email ${result.left === 1 ? "stays" : "stay"} to pay.` : "";
      const said = mark === "not_bill" ? `${billName(bill)} is taken off: not a bill.${more}` : more ? `${billName(bill)} marked done.${more}` : doneSaid(result, billName(bill));
      undoable(said, () => putBillBack(bill), undefined, `${billName(bill)} ${mark === "not_bill" ? "taken off" : "marked done"}.`);
    },
    (error) => {
      back();
      ensureList("bills", { force: true });
      toast(error.message, { tone: "error" });
    }
  );
}

/** A bill to pay after all: Undo, and Put back in "Taken off this list". */
async function putBillBack(bill, button) {
  // Busy, not switched off, which would drop the keys.
  if (button && button.getAttribute("aria-disabled")) return;
  if (button) button.setAttribute("aria-disabled", "true");
  try {
    // Pressed on its list, its other copies marked done come back with it (one still done would keep it out of the total).
    const put = await postJSON("/api/bills/mark", { id: bill.id, bill: bill.key, mark: "", copies: Boolean(button) });
    billsChanged(put.counts);
    // Said, and off again with Undo. Without a button it is an Undo itself.
    if (button) undoable(`${billName(bill)} is back on Bills to pay.`, async () => {
      try {
        let off = await postJSON("/api/bills/mark", { id: bill.id, bill: bill.key, mark: bill.mark });
        for (const copy of put.with) off = await postJSON("/api/bills/mark", { ...copy, mark: "done" });
        billsChanged(off.counts);
        return true;
      } catch (error) {
        toast(error.message, { tone: "error" });
        return notUndone(error);
      }
    }, undefined, `${billName(bill)} put back.`);
    // Pressed from the keys, its button goes with it: on to the restored row, where Enter only opens it. Never to the
    // next Put back.
    if (button && button.matches(":focus-visible") && S.list?.spec.kind === "bill") {
      await ensureList(S.list.spec.key, { force: true, quiet: true });
      S.sel = `${bill.id}#${bill.key || ""}`;
      updateSelection();
      focusList();
    }
    return true;
  } catch (error) {
    if (button) button.removeAttribute("aria-disabled");
    toast(error.message, { tone: "error" });
    return notUndone(error);
  }
}

/** What you say about paying a bill (a hold, its end, an OK you were given), with Undo. ``undo``: the bill it was set
    on, when that isn't the one named. False when it was refused, with why. */
async function payMark(mark) {
  // Undo in the message goes with it: the keys go back to the bill.
  if (mark.state === "undo" && $("#toasts").contains(document.activeElement)) toKept(`pay ${mark.bill} hold`);
  try {
    const result = await onItsWay(postJSON("/api/bills/pay", mark));
    billsChanged(result.counts);
    if (S.email) ctx.reload();
    const undo = { id: mark.id, bill: mark.bill || "", state: "undo" };
    if (mark.state === "undo") toast(result.message, { tone: "ok" });
    else undoable(result.message, () => payMark(undo).then((could) => could && false)); // it says so itself
    return true;
  } catch (error) {
    toast(error.message, { tone: "error", ms: 6000 });
    return notUndone(error);
  }
}

/* ---------- Later ---------- */

/** Ask until when to put an email away. */
async function askLater(id) {
  try {
    overlays.later(await getJSON(`/api/mail/${enc(id)}/later`), (until, saved) => setLater(id, until, { saved }));
  } catch (error) {
    toast(error.message, { tone: "error" });
  }
}

/** Put an email away until a day, or bring it back (""). The day can be refused, so the rows go once the server has
    said yes: every row of the email in the list shown, but on All mail and in search, where it stays and says so. */
async function setLater(id, until, { undo = false, putBack = null, saved = null } = {}) {
  let result;
  try {
    result = await onItsWay(postJSON(`/api/mail/${enc(id)}/later`, { until, undo }));
  } catch (error) {
    toast(error.message, { tone: "error" });
    return notUndone(error);
  }
  if (saved) saved(); // the dialog goes before anything on the page moves
  const spec = S.list && S.list.spec;
  const stays = !spec || spec.key === "all" || spec.q || spec.key === "tasks:all" || spec.kind === "fraud" || spec.kind === "coding" || spec.kind === "bill";
  const goes = !stays && Boolean(until) !== Boolean(spec.later);
  const rows = goes && S.list.items ? S.list.items.filter((x) => x.emailId === id && !x.leaving) : [];
  const row = S.list && S.list.items ? S.list.items.find((x) => x.emailId === id) : null;
  const name = (S.email && S.email.id === id && S.email.subject) || (row && row.data.subject) || "";
  const back = rows.length ? leaveAll(rows) : null;
  // Undone: its rows are back where they stood, and it is the email open again if the next one still is (leave).
  if (putBack) putBack();
  afterChange(result.counts);
  // Undone, or a list it stays in: read again (Today ranks its rows).
  if (!goes && spec) ensureList(spec.key, { force: true });
  if (S.email && S.email.id === id) reloadEmail();
  if (undo) return toast(result.message), false; // it says so itself
  // Which email it was goes after its first sentence: "Put away until Mon Dec 7: Bank reconciliation."
  const said = name ? result.message.replace(/\.(?= |$)/, () => stop(`: ${called(name)}`)) : result.message;
  undoable(said, () => setLater(id, result.was, { undo: true, putBack: back }), 8000);
}

/** What the keys act on: the email being read (``email``), with its row in the list when it has one there, or else the
    row chosen in the list. Never a row whose email isn't the one being read. */
function underKeys() {
  const shown = visible();
  const chosen = shown.find((x) => x.key === S.sel) || null;
  // In a list, or stepping through it with an email open (the next one opens a moment after the key): the row chosen.
  if (!S.route || !S.route.emailId || stepTimer) return { email: null, item: chosen };
  if (S.email && S.email.id === S.route.emailId) return { email: S.email, item: shown[openIndex(shown)] || null };
  return { email: null, item: chosen && chosen.emailId === S.route.emailId ? chosen : null }; // still opening
}

/** A held email is dealt with in its fraud check: shown there with the keys on it, and why (``said``). */
function showCheck(said = "") {
  if (said) toast(said);
  const box = $("#rd-fraud", reader);
  if (!box) return;
  bringUp(box);
  takeKeys(box);
}

/** Scrolled to the top of what shows it: in the reading pane, under the button bar, which stays there and is one to
    three rows tall. */
function bringUp(target, { smooth = true } = {}) {
  const bar = $(".rd-bar", reader);
  if (bar && reader.contains(target)) target.style.scrollMarginTop = `${bar.offsetHeight + 8}px`;
  target.scrollIntoView({ behavior: reducedMotion() || !smooth ? "auto" : "smooth", block: "start" });
}

/** What is folded away around ``target`` (and ``target`` itself) is opened, so that it shows. */
function openAround(target) {
  for (let part = target.closest("details"); part; part = part.parentElement.closest("details")) part.open = true;
}

/** A screenful on (1) or back (-1) in what is open, less the button bar over it and a line or two to go on from. */
function readOn(way) {
  const bar = $(".rd-bar", reader);
  reader.scrollBy({ top: way * Math.max(80, reader.clientHeight - (bar ? bar.offsetHeight : 0) - 40) });
}

/** The keys go on from here: a part of the page that isn't a control itself, or a closed part's line, opened. */
function takeKeys(target) {
  if (target.tagName === "DETAILS") {
    target.open = true;
    return ($("summary", target) || target).focus({ preventScroll: true });
  }
  if (!target.matches("a[href], button, input, select, textarea, [tabindex]")) target.setAttribute("tabindex", "-1");
  target.focus({ preventScroll: true });
}

const CHECK_FIRST = "Held as possible payment fraud: check it by phone first.";
const MARKED_HELD = "You marked this email as fraud, so it stays in sight.";

function laterSelected() {
  const { email, item } = underKeys();
  if (!email && !item) return;
  const data = email || item.data;
  const why = data.said_fraud || markedFraud(data) ? MARKED_HELD : CHECK_FIRST;
  if (email ? email.locked : item.data.locked || needsReview(item)) return email ? showCheck(why) : toast(why);
  askLater(email ? email.id : item.emailId);
}

/** A row that stays until CloseDesk has answered (the email's next task takes its place, or it is brought back from Later):
    its tick is filled at once, so that the press shows. */
function tickRow(item, on = true) {
  item.ticked = on;
  $(`#${CSS.escape(rowId(item.key))} .item-done`, listPane)?.classList.toggle("ticked", on);
}

function doneItem(item) {
  if (item.leaving || item.busy) return;
  if (needsReview(item)) return navigate(mailUrl(item.emailId));
  const spec = S.list.spec;
  if (spec.later) {
    item.busy = true;
    tickRow(item);
    return setLater(item.emailId, "").finally(() => {
      item.busy = false;
      tickRow(item, false);
    });
  }
  if (item.kind === "task") return setTask(item.data.id, item.done ? "open" : "done", item);
  if (item.kind === "focus") return item.data.action_id ? setTask(item.data.action_id, "done", item) : setEmailDone(item.emailId, true, item);
  if (item.kind === "mail") return setEmailDone(item.emailId, !(spec.done || item.done), item);
  if (item.kind === "bill") return setBill(item, "done");
  toast("Nothing to mark done in this list. Open the email to act on it.");
}

function doneSelected() {
  const { email, item } = underKeys();
  if (email) {
    // An email is open: what its own Done button does, whichever list it was opened from.
    if (toReview(email)) return showCheck(CHECK_FIRST);
    return email.folder ? setEmailDone(email.id, !email.done) : undefined;
  }
  if (!item || item.leaving || item.busy) return;
  // Stepping through the emails, or the next one still opening: the same, for the one the key has reached.
  if (S.route.emailId && !S.route.file && ["focus", "task", "bill"].includes(item.kind) && !needsReview(item)) return setEmailDone(item.emailId, true);
  return doneItem(item);
}

/** The open email's Draft reply button, by its key. On a held one it writes the same advice to verify by phone. */
function replyToOpen(typed = null) {
  const { email } = underKeys();
  if (!email) return S.route.emailId ? onceOpen("r") : toast("Open the email first, then press r to draft a reply.");
  if (S.route.file) navigate(mailUrl(email.id));
  draftReply(email, $(".rd", reader), typed);
}

/** r or f on an email that is still opening: done once it is here (``nowOpen``). */
function onceOpen(key) {
  const { item } = underKeys();
  const id = stepTimer ? item && item.emailId : S.route.emailId;
  if (!id || (!stepTimer && ["error", "unanswered"].includes(S.shown))) return toast("This email isn't open.");
  S.opening = { key, id, typed: "" };
}

/** What r or f waited for, when it is this email's; dropped when another one opened. */
function nowOpen(id) {
  const asked = S.opening;
  S.opening = null;
  if (!asked || asked.id !== id) return;
  if (asked.key === "f") openFirstFile();
  else replyToOpen(asked.typed);
}

/** A key pressed while r waits: a word of the reply, and never one of the list's keys (e is Done there). Gives whether
    it was taken. Another key goes on as ever, and what waited is dropped. */
function typedAhead(event) {
  if (S.opening.key === "r") {
    if (event.key === "Backspace") S.opening.typed = S.opening.typed.slice(0, -1);
    else if (event.key === "Enter") S.opening.typed += "\n";
    else if (event.key.length === 1) S.opening.typed += event.repeat && event.key === "r" && !S.opening.typed ? "" : event.key;
    else {
      if (event.key !== "Shift" && event.key !== "CapsLock") S.opening = null;
      return false;
    }
    event.preventDefault();
    return true;
  }
  if (!event.repeat && event.key !== "Shift") S.opening = null;
  return false;
}

/** The first file of the open email that can be looked at here, as a click on it opens it. */
function openFirstFile() {
  const { email } = underKeys();
  if (!email) return S.route.emailId ? onceOpen("f") : toast("Open the email first, then press f for its first file.");
  if (S.route.file) return toast("A file is open already. Esc goes back to its email.");
  const link = $(".file-thumb, .file-actions > a[data-nav]", reader);
  if (link) {
    link.focus({ preventScroll: true }); // the keys come back here from the file
    return link.click();
  }
  if (toReview(email)) return toast(CHECK_FIRST);
  toast(email.attachments.length ? "This email's files can't be shown here." : "This email has no files.");
}

/* ---------- Live status ---------- */

/** The dot on Ask CloseDesk: filled while a local model runs, a ring when none does, and words on hover. They start
    with what the button does: on a narrow window it shows only its icon. Its name stays "Ask CloseDesk" (app.html). */
function modelDot(model) {
  if (chat.modelKnown()) return; // the chat says it, with more than yes or no (modelDotAs)
  const button = $("#chat-btn");
  button.classList.remove("getting");
  button.classList.toggle("live", model.active);
  button.title = model.active ? "Ask CloseDesk: local model running" : "Ask CloseDesk: no local model running";
}

/** The same as the line at the top of the chat says (model_state.js): half filled while the model gets ready. */
function modelDotAs(as, view) {
  modelIs(view);
  if (!as) return S.meta && modelDot(S.meta.model);
  const button = $("#chat-btn");
  button.classList.toggle("live", as.dot === "live");
  button.classList.toggle("getting", as.dot === "getting");
  button.title = as.title;
}

/** The CloseDesk shortcut was just added, or couldn't be: said once, long enough to read. */
function shortcutNote(meta) {
  if (meta.shortcut_note) toast(meta.shortcut_note, { ms: 20000 });
}

/** CloseDesk's folder is synced, on a network drive or open on another computer (app.html): kept as it is now on a
    page left open. A warning that is new opens the line again if it was closed. */
function folderWarnings(said = []) {
  const box = $("#folder-warning");
  const lines = Array.from(box.querySelectorAll("p"));
  const shown = lines.map((line) => line.textContent);
  if (shown.length === said.length && said.every((text, i) => text === shown[i])) return;
  if (said.some((text) => !shown.includes(text))) box.open = true;
  lines.forEach((line) => line.remove());
  box.append(...said.map((text) => h("p", { role: "alert" }, text)));
  box.hidden = !said.length;
}

async function poll() {
  clearTimeout(S.poll);
  if (S.updating) return; // CloseDesk is stopping to update: updating() waits for it instead
  // One loop: a call while a check is still on its way (the tab shown again, a job started) leaves it to that one.
  if (S.polling) {
    S.askAgain = true; // what changed since that one was asked is looked for as soon as it is back
    return;
  }
  S.polling = true;
  S.askAgain = false;
  const seq = S.jobSeq;
  const lookSeq = S.lookSeq;
  try {
    const meta = await getJSON("/api/state");
    shortcutNote(meta);
    folderWarnings(meta.folder_warnings);
    if (seq !== S.jobSeq) throw new Error("a job started while this was on its way: ask again");
    const before = S.meta;
    if (before && before.whose && !isMine(meta.whose || {}, before.whose)) {
      S.polling = false;
      return anotherHere();
    }
    S.meta = meta;
    if (lookSeq === S.lookSeq) applyAppearance(meta.appearance);
    renderTop();
    updateRail(navId());
    chat.setModel(meta.model);
    modelDot(meta.model);
    chat.tellAnswered(meta.chat);
    if (before && meta.job.state !== "running" && meta.job.finished_at && meta.job.finished_at !== before.job.finished_at) {
      finished(meta.job);
      askSetup();
    }
    if (JSON.stringify(before && before.standing) !== JSON.stringify(meta.standing) && S.route && S.route.view === "settings") settings.stand(meta.standing);
    S.looked = Date.now();
    if (before && before.version !== meta.version) refreshData();
    if (before && (before.today !== meta.today || before.tz !== meta.tz)) newDay(before.today, meta.today);
    if (S.route && S.route.view === "settings") settings.job(meta.job);
    if (S.shown === "unanswered") S.openAgain();
  } catch (error) {
    /* offline for a moment: try again later */
  } finally {
    S.polling = false;
  }
  chat.sayDays();
  chat.lookAtModel(); // also when CloseDesk didn't answer: the line doesn't go on saying it is ready
  const running = S.meta && S.meta.job.state === "running";
  clearTimeout(S.poll);
  S.poll = setTimeout(poll, S.askAgain ? 50 : document.hidden ? 60000 : running ? 1500 : 15000);
}

/* ---------- Updating ---------- */

/** Settings' Update button (or the question as CloseDesk opened) was answered: CloseDesk stops, its launcher
    fetches the newest version and starts it again. Say so, and load the page again once CloseDesk answers (with the
    new version, or as it was when the update couldn't be done). */
function updating(reply) {
  S.updating = true;
  clearTimeout(S.poll);
  overlays.hide();
  // Until CloseDesk is back, the rest of the workspace is out of reach (it would only fail: CloseDesk is down), and
  // nothing in it offers the update or new work: the reading pane says what is happening.
  $("#ws").dataset.updating = "";
  for (const part of ["#rail", "#list", "#chat", "#top"]) $(part)?.setAttribute("inert", "");
  $("#top-update")?.remove();
  const button = $("#process-btn");
  button.disabled = true;
  nameProcess("Updating…");
  const line = h("p", { class: "lede" }, reply.message);
  const bar = h("div", { class: "job" }, h("span", { class: "spin", "aria-hidden": "true" }), h("span", { class: "job-bar" }, h("span", { class: "indeterminate", style: { width: "30%" } })));
  setReader(
    h(
      "div",
      { class: "page", id: "updating" },
      h(
        "div",
        { class: "page-inner narrow" },
        h("p", { class: "kicker" }, "Update"),
        h("h1", { class: "page-title" }, "Updating CloseDesk"),
        line,
        bar
      )
    ),
    "updating"
  );
  waitForCloseDesk(reply.commit || "", {
    run: reply.run,
    whose: reply.whose,
    onBack: () => location.reload(),
    onSlow: () => (line.textContent = SLOW),
    // Another CloseDesk at this address: this one opens again at another, in a tab of its own.
    onOther: () => {
      line.textContent = reply.other || OTHER_HERE;
      bar.hidden = true;
    },
  });
}

/** This tab's CloseDesk closed and another one answers at its address (another folder's, or another person's on a
    shared computer): said, with the rest of the workspace out of reach, rather than that one's mail shown here as if
    it were this one's. */
function anotherHere() {
  S.updating = true; // nothing more is asked of the CloseDesk here
  clearTimeout(S.poll);
  overlays.hide();
  for (const part of ["#rail", "#list", "#chat", "#top"]) $(part)?.setAttribute("inert", "");
  setReader(
    h(
      "div",
      { class: "page", id: "another-here" },
      h(
        "div",
        { class: "page-inner narrow" },
        h("p", { class: "kicker" }, "CloseDesk"),
        h("h1", { class: "page-title" }, "Another CloseDesk is at this address"),
        h(
          "p",
          { class: "lede" },
          "The CloseDesk this tab showed has closed, and another one answers at its address now: another CloseDesk folder's, or another person's on this computer. Yours opens at an address of its own when it starts. Close this tab, or show the CloseDesk that is here now."
        ),
        h("p", null, h("button", { type: "button", class: "btn btn-sm", onclick: () => location.reload() }, "Show the CloseDesk here"))
      )
    ),
    "another-here"
  );
}

function refreshData() {
  countToday();
  S.files.clear();
  refreshLists();
  refreshEmail();
  refreshPage();
}

/** The pages made from the mail that are neither a list nor an email, as they are now. */
function refreshPage() {
  if (S.route?.view === "month-end" && S.shown.startsWith("month-end:")) {
    keepMonth();
    showMonthEnd(S.route, { again: true, quiet: true });
  } else if (S.route?.view === "pay-run" && S.shown.startsWith("pay-run:")) showPayRun(S.route, { again: true, quiet: true });
  else if (S.route?.view === "vendor" && S.shown.startsWith("vendor:")) showVendor(S.route.vendor, { again: true, quiet: true });
  else if (S.route?.view === "calendar" && S.shown.startsWith("calendar:")) showCalendar(S.route, { quiet: true });
}

/** Midnight passed with the page open (or the laptop slept through it): the pages with days in them that aren't a list or
    an email (the calendar's "today", today's digest, a matter's times) are drawn again too. */
function newDay(was, today) {
  if (!S.route) return;
  if (S.route.view === "calendar") {
    // The calendar was on the day that is over, as "today": it goes on to the new one, unless a meeting is open there.
    if (S.route.date === was && was !== today && !S.route.meeting) navigate(`/app/calendar?${new URLSearchParams({ view: S.route.calView, date: today })}`, { replace: true });
    else showCalendar(S.route);
  }
  else if (S.route.view === "digest") showDigest(S.route.date);
  else if (S.route.view === "month-end") {
    keepMonth();
    showMonthEnd(S.route, { again: true });
  }
  else if (S.route.view === "trace") showTrace(S.route.traceId);
  else if (S.route.view === "pay-run") showPayRun(S.route, { again: true });
  else if (S.route.view === "vendor") showVendor(S.route.vendor, { again: true });
}

// The run whose end this browser has said, so a run that went wrong is said once to a page opened after it.
const TOLD_KEY = "closedesk-run-told";

function told(job) {
  try {
    return localStorage.getItem(TOLD_KEY) === job.finished_at;
  } catch (error) {
    return true; // nowhere to remember it: never said on every visit
  }
}

function remember(job) {
  try {
    if (job.finished_at) localStorage.setItem(TOLD_KEY, job.finished_at);
  } catch (error) {
    /* said now; maybe again on the next visit */
  }
}

/* A page opened after a run ended (one at the start that nobody watched, say): what went wrong in it (the model
   stopped partway, a model couldn't be loaded, files couldn't be read, the run failed) is said once, as it would
   have been to a page that saw it end. A run that went well isn't said again. */
function toldOnOpening(job) {
  if (job.state === "running" || !job.finished_at || told(job)) return;
  const result = job.result || {};
  // A read of scans or an index started from a page: said there, to whoever started it.
  const own = (job.about && job.about.kind === "vision") || result.kind === "vision" || result.kind === "index";
  const wrong =
    !own &&
    (job.state === "error" ||
      Boolean(result.model && result.model_note) ||
      Boolean(result.model_load && result.model_load.failed) ||
      Boolean((result.outlook && result.outlook.note) || result.graph_note || (result.failed_files || []).length));
  // What sorting the mail again changed is said even so: it may have gone on after the page was closed.
  if (wrong || result.kind === "sort") finished(job);
  else remember(job);
}

function finished(job) {
  remember(job);
  // "Syncing Outlook…" goes once the run has ended, however it ended: what it found (or why not) is said next.
  if (S.syncing) S.syncing();
  S.syncing = null;
  if (job.state === "error" && job.about && job.about.kind === "vision") {
    return visionDone({ ...job.about, pages: 0, message: `The read stopped: ${job.error}` });
  }
  if (job.state === "error") return toast(`${{ index: "Indexing", sort: "Sorting", recheck: "Checking for fraud again" }[job.about && job.about.kind] || "Processing"} stopped: ${job.error}`, { tone: "error", ms: 9000 });
  const result = job.result || {};
  // Sorted again after an update: what changed, and where to look at what is held now.
  if (result.kind === "sort") {
    return toast(result.message, { tone: "ok", ms: 20000, ...(result.held ? { action: "Fraud check", onAction: () => navigate("/app/fraud") } : {}) });
  }
  if (result.kind === "recheck") return toast(result.message, { tone: "ok" });
  if (result.kind === "index") return toast(result.indexed ? `Indexed for search: ${plural(result.indexed, "email or file section", "emails and file sections")}.` : "Nothing new to index.", { tone: "ok" });
  if (result.kind === "vision") return visionDone(result);
  if (result.kind === "outlook") {
    // The new mail had the model loaded in LM Studio first (or couldn't, and the mail was filed without it): said
    // with what was synced, and a failed load is never kept quiet.
    const load = result.model_load || null;
    // The model stopped reading the new mail partway (it ran out of memory, say): why, as Process new mail says.
    const stopped = result.model && result.model_note ? ` ${result.model_note}` : "";
    const failed = Boolean((result.outlook && result.outlook.note) || (load && load.failed) || stopped);
    // A message or a folder Outlook wouldn't hand over is named in what is said.
    const unread = ((result.outlook && result.outlook.failed) || []).length > 0;
    // An automatic sync that found nothing new says nothing.
    if (!result.quiet || !(job.about && job.about.auto) || failed) {
      const halted = result.stop_note ? ` ${result.stop_note}` : "";
      const said = `${result.message || "Outlook synced."}${load ? ` ${load.message}` : ""}${stopped}${halted}`;
      toast(said, { tone: failed || unread ? "error" : "ok", ms: load || stopped || halted || unread ? 12000 : 7000 });
    }
    return;
  }
  // CloseDesk looked in the drop folder by itself, and there was nothing to tell.
  if (result.quiet && job.about && job.about.auto) return;
  // Only the drop folder's files are counted: with new mail from Outlook (said next), "No new files." would say nothing
  // new came in, so a count of none is left out then, or said as the drop folder's when dropped files were already
  // filed, as in the launcher window (cli.files_read_said). Files already filed are said, so someone who just dropped
  // them knows why nothing was read.
  const brought = Boolean((result.outlook && result.outlook.new) || result.graph_synced);
  const already = result.already_read || 0;
  const count = result.ingested ? `Read ${plural(result.ingested, "new file")}` : !brought ? "No new files" : already ? "No new files in the drop folder" : "";
  const files = typeof result.ingested !== "number" || !count ? "" : `${count}${already ? `, ${already} already filed` : ""}.`;
  const read = [files, result.files_summarized ? `Summarized ${plural(result.files_summarized, "file")}.` : ""].filter(Boolean).join(" ");
  // Files still in the drop folder (waiting for their message, or open in another program): why, or "No new files."
  // would leave the person who just put them there guessing.
  const left = result.files_left ? ` ${result.files_left}` : "";
  const calendar = result.calendar_note ? ` ${result.calendar_note}` : ""; // what a calendar file dropped in brought
  const gone = result.sample_note ? ` ${result.sample_note}` : "";
  const halted = result.stop_note ? ` ${result.stop_note}` : ""; // what Stop left for next time
  const processed = `${read ? `Processed. ${read}` : "Processed."}${gone}${calendar}${left}${halted}`;
  const synced = result.outlook_message ? ` ${result.outlook_message}` : "";
  // Microsoft 365 couldn't be read (it needs a sign-in, say): why, or the rest would read as all done.
  const cloud = result.graph_note ? ` ${result.graph_note}` : "";
  // The start loaded a model in LM Studio (or couldn't, and says why).
  const load = result.model_load || null;
  // No model was running: said only to someone whose mail one has read, as the classic page does.
  const without = !result.model && !load && !result.stop_note && S.meta && S.meta.counts && S.meta.counts.read_by_bionic;
  const loaded = load ? ` ${load.message}` : without ? " No local model was running, so your mail was sorted without it." : "";
  // The model stopped reading partway (it ran out of memory, say): why, and what to do, never a toast that says all
  // is well while the mail waits unread.
  const stopped = result.model && result.model_note ? ` ${result.model_note}` : "";
  const failed = (result.failed_files || []).length;
  const wrong = Boolean((load && load.failed) || stopped || cloud);
  // Nothing was there to read, and no Outlook brings any: where mail goes, for someone who doesn't know yet.
  const nowhere = result.ingested === 0 && !already && !left && !brought && !synced && !cloud && S.route && S.route.view !== "setup" && !firstPage(S.route);
  const how = nowhere ? { action: "How to add mail", onAction: () => navigate("/app/setup") } : {};
  if (!failed) return toast(`${processed}${synced}${cloud}${loaded}${stopped}`, { tone: wrong ? "error" : "ok", ms: load || wrong || left || halted || calendar || nowhere ? 12000 : 6000, ...how });
  // A file that can't be read is moved aside, not retried: which, and Today says why and what to do.
  toast(`${processed}${synced}${cloud}${loaded}${stopped} ${failed === 1 ? `${result.failed_files[0].file} couldn't be read` : `${failed} files couldn't be read`}: Today says what to do.`, { tone: "error", ms: 12000 });
}

/** Whether how the run ``job`` ended was said already: a status check saw it end before the answer that it had started
    arrived, so "Syncing Outlook…" now would come after its end. */
const saidAlready = (job) => Boolean(S.meta && (S.meta.job.finished_at || "") > ((job && job.finished_at) || ""));

/** The answer to a button that starts a run: shown in the top bar until the next status check. A run can be over by the
    time the answer is written (Outlook closed, nothing to read). The status checks say only an end they haven't seen,
    and this answer has it already, so it is said here. */
function jobStarted(job, label) {
  if (!S.meta) return;
  S.jobSeq += 1;
  if (S.polling) S.askAgain = true; // the check on its way is thrown away: asked again at once, not in 15 seconds
  if (saidAlready(job)) return;
  const known = S.meta.job.finished_at || "";
  const running = job.state === "running";
  S.meta.job = { ...job, stage_label: running ? label : "" };
  renderTop();
  if (!running && job.finished_at && job.finished_at !== known) finished(job);
}

async function syncOutlook() {
  try {
    const result = await postJSON("/api/outlook/sync");
    if (!saidAlready(result.job)) {
      // "Syncing Outlook…" goes when the sync ends, whatever it says then (finished).
      if (S.syncing) S.syncing();
      S.syncing = toast(result.message, { ms: result.started ? 120000 : 4000 });
    }
    if (result.started) jobStarted(result.job, "Copying mail from Outlook");
    clearTimeout(S.poll);
    S.poll = setTimeout(poll, 600);
  } catch (error) {
    toast(error.message, { tone: "error" });
  }
}

async function loadSample(event) {
  const button = event.currentTarget; // gone from the event once it has waited
  if (!claim(button)) return;
  try {
    await postJSON("/api/settings/sample");
    keysAfterReload();
    // The whole mailbox changed: start again on Today, as Settings does.
    location.assign("/app");
  } catch (error) {
    release(button);
    toast(error.message, { tone: "error" });
  }
}

/* Today's suggestion of a model that fits this computer better: Load switches to it (as Settings does), Keep leaves
   the one answering and stops the suggestion. */
async function modelTipAction(path, body, button, busyText) {
  const label = button.textContent;
  if (!claim(button)) return;
  button.textContent = busyText;
  try {
    const reply = await postJSON(path, body);
    toast(reply.message, { tone: "ok" });
  } catch (error) {
    toast(error.message, { tone: "error", ms: 12000 });
    release(button);
    button.textContent = label;
  }
  // The state's version changes with the suggestion: Today (and a phone's list) is drawn again without it.
  await poll();
}

/** The folder with the files that couldn't be read, or the drop folder, opened on this computer. */
const openFailed = () => openFolder("/files-not-read/open");
const openDropFolder = () => openFolder("/drop-folder/open");
async function openFolder(path) {
  try {
    const reply = await postJSON(path);
    toast(reply.message, { tone: reply.ok ? "ok" : "error", ms: reply.ok ? 4000 : 12000 });
  } catch (error) {
    toast(error.message, { tone: "error" });
  }
}

/** The files that couldn't be read have been seen: off Today. */
async function okFailed(to) {
  try {
    await postJSON("/api/files-not-read/ok", { to });
    await poll(); // draws Today again without them
  } catch (error) {
    toast(error.message, { tone: "error" });
  }
}

function loadModel(tip, button) {
  return modelTipAction("/api/settings/chat-model", { model: tip.suggested }, button, "Loading in LM Studio…");
}

function keepModel(tip, button) {
  return modelTipAction("/api/settings/chat-model/keep", { model: tip.current }, button, "Saving…");
}

/* Today's question after an update, whether to sort the mail again: begun, or put away. */
async function sortAgain(answer, button) {
  if (!claim(button)) return;
  try {
    const reply = await postJSON("/api/sort-again", { answer });
    if (!reply.started || !saidAlready(reply.job)) toast(reply.message, { ms: 7000 });
    if (reply.started) jobStarted(reply.job, "Starting");
  } catch (error) {
    release(button);
    toast(error.message, { tone: "error", ms: 9000 });
  }
  // Today is drawn again without the question.
  await poll();
}

async function processMail() {
  claim($("#process-btn")); // shown as pressed until CloseDesk has answered (renderTop)
  try {
    const result = await postJSON("/api/process");
    const reading = !result.started && result.job && result.job.about && result.job.about.kind === "vision";
    if (!result.started || !saidAlready(result.job)) {
      toast(
        result.started
          ? "Processing new mail. The lists update as it goes."
          : reading
            ? "The vision model is reading pages of a scan. Stop it from the bar at the top, or try again when it's done."
            : "Already processing."
      );
    }
    if (result.started) jobStarted(result.job, "Starting");
    clearTimeout(S.poll);
    S.poll = setTimeout(poll, 600);
  } catch (error) {
    toast(error.message, { tone: "error" });
  } finally {
    if (S.meta) renderTop();
  }
}

// Mail files dropped on the page, or picked with a button.
let adding = null; // takes "Adding 3 files…" away
const saidOfMail = (text, { wrong = false, busy = false } = {}) => {
  if (adding) adding();
  const close = toast(text, { tone: wrong ? "error" : "", ms: busy ? 120000 : wrong ? 15000 : 6000 });
  adding = busy ? close : null;
};
setUpMailDrop({
  say: saidOfMail,
  added(reply, text, { wrong }) {
    saidOfMail(text, { wrong });
    if (reply.job && S.meta && S.meta.job.state !== "running") jobStarted(reply.job, "Starting");
    clearTimeout(S.poll);
    S.poll = setTimeout(poll, 600);
  },
});

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) poll();
  if (S.setupTimer) askSetupLater(document.hidden ? undefined : 0);
});
// Back at a laptop that slept with this window in front: nothing was hidden, and the next check may be a while away.
window.addEventListener("focus", () => {
  if (S.looked && Date.now() - S.looked > 15000) poll();
});

/* ---------- Chat, palette, help ---------- */

// In a phone-wide window the chat covers the whole page (app.css: min(420px, 100vw)). While it does, the page under
// it is out of reach: Tab and a screen reader stay in the chat, and Esc closes it wherever the focus is.
const CHAT_COVERS = matchMedia("(max-width: 420px)");
const chatCovers = () => !$("#chat").hidden && CHAT_COVERS.matches;
function coverPage() {
  const covered = chatCovers();
  for (const el of [$(".skip"), $("#rail"), $("#top"), listPane, reader]) el.inert = covered;
}
CHAT_COVERS.addEventListener("change", coverPage);

const chat = createChat({
  root: $("#chat"),
  visionRead: (emailId, n) => visionRead(emailId, n),
  modelChanged: () => poll(),
  onModel: modelDotAs,
  onToggle(open) {
    coverPage();
    const button = $("#chat-btn");
    button.setAttribute("aria-expanded", String(open));
    button.classList.toggle("on", open);
  },
});

function localMail(words) {
  if (!words.length) return [];
  const out = [];
  for (const { items } of S.cache.values()) {
    for (const item of items || []) {
      if (!hasWords(item.text, words)) continue;
      const { subject, title, sender, sender_email, locked, amount_label, when } = item.data;
      out.push({ id: item.emailId, subject: subject || title, sender, sender_email, locked, amount_label, when });
    }
  }
  return out;
}

/** What can be done with the open email, for Ctrl+K: while it is held as possible payment fraud, only its check. */
function aboutOpen() {
  const d = S.route && S.route.emailId ? S.email : null;
  if (!d) return [];
  // From one of its files, what is done on the email itself goes back to it first.
  const onIt = (act) => () => {
    if (S.route.file) navigate(mailUrl(d.id));
    act();
  };
  if (toReview(d)) return [{ label: "Review warning", icon: "fraud", keywords: "fraud check payment", keys: "e", run: onIt(() => showCheck()) }];
  return [
    d.folder ? { label: d.done ? "Undo done" : "Mark done", icon: d.done ? "undo" : "check", keywords: "done finished", keys: "e", run: () => setEmailDone(d.id, !d.done) } : null,
    d.locked ? null : d.later ? { label: "Bring back", icon: "undo", keywords: "later", run: () => setLater(d.id, "") } : { label: "Later", icon: "later", keywords: "put away snooze", keys: "l", run: () => askLater(d.id) },
    { label: "Draft a reply", icon: "pen", keywords: "write answer", run: onIt(() => draftReply(d, $(".rd", reader))) },
    { label: "Ask about it", icon: "chat", keywords: "question this email", run: () => chat.ask("What does this email need from me?", d.id) },
    d.original_locked ? null : { label: "Open in Outlook", icon: "mail", keywords: "original mail app", run: () => openOriginal(d) },
  ].filter(Boolean);
}

/** To a page, by the keyboard. On a page of its own (Month-end, Settings) the keys go to its title once it is drawn:
    the list they were on is out of sight there, and the side bar's links come before anything on the page. */
function goByKeys(url) {
  if (!/^\/app\/(calendar|month-end|pay-run|digest|settings)\b/.test(url)) return navigate(url);
  const give = () => takeKeys($(".rd-subject, .cal-title, .page-title", reader) || reader);
  document.activeElement?.blur();
  S.lostKeys = give;
  navigate(url);
  // Drawn at once, or shown already: nothing is left that would give them back.
  if (!$(".sk-reader", reader) && document.activeElement === document.body) {
    S.lostKeys = null;
    give();
  }
}

/** The keys that go to a page: "g t" for Today. */
const goKeys = (url) => {
  const found = Object.entries(GO).find(([, to]) => to === url);
  return found ? `g ${found[0]}` : "";
};

const overlays = createOverlays({
  overlay: $("#overlay"),
  about: aboutOpen,
  localMail,
  ask(question) {
    chat.ask(question);
    chat.open(); // what is typed next is the next question, not the list's keys
  },
  openMail: (id) => navigate(mailUrl(id)),
  openVendor: (key) => navigate(vendorUrl(key)),
  openSetting: (id) => navigate(`/app/settings#set-${id}`),
  commands: () => [
    ...NAV.filter((item) => item.id).map((item) => ({ label: item.label, icon: item.icon, keywords: item.id === "today" ? "focus home" : "go", keys: goKeys(item.url), run: () => goByKeys(item.url) })),
    { label: "Payment runs", icon: "bills", keywords: "make a payment run pay bills together approve", run: () => goByKeys("/app/pay-run") },
    { label: "Ask CloseDesk", icon: "chat", keywords: "chat question", keys: "c", run: () => chat.open() },
    { label: "Process new mail", icon: "refresh", keywords: "import run", run: processMail },
    { label: "Add mail files", icon: "plus", keywords: "drop import eml msg upload calendar zip", run: chooseMail },
    { label: isDark() ? "Switch to light theme" : "Switch to dark theme", icon: isDark() ? "sun" : "moon", keywords: "theme dark light mode", run: () => setTheme(isDark() ? "light" : "dark") },
    { label: root.dataset.colors === "color-blind" ? "Turn off colors for color blindness" : "Turn on colors for color blindness", icon: "eye", keywords: "color colour blind red orange green", run: toggleColors },
    { label: root.dataset.rail === "collapsed" ? "Show the side bar labels" : "Collapse the side bar", icon: "sidebar", keywords: "rail sidebar", keys: "[", run: toggleRail },
    { label: "Keyboard shortcuts", icon: "help", keywords: "keys help", keys: "?", run: () => overlays.help() },
    { label: "Classic view", icon: "classic", keywords: "old dashboard", run: () => (location.href = classicUrl()) },
  ],
});

/* ---------- Clicks and keys ---------- */

const COMMANDS = {
  "toggle-rail": toggleRail,
  "back-to-list": closeEmail,
  palette: () => overlays.palette(),
  process: () => $("#process-btn").getAttribute("aria-disabled") === "true" || processMail(),
  theme: () => setTheme(isDark() ? "light" : "dark"),
  help: () => overlays.help(),
  chat: () => chat.toggle(),
};

// Undo (or x) pressed in a message takes the message, and the keys, with it: they go back to the list.
$("#toasts").addEventListener("click", (event) => {
  if (!event.target.closest("button") || !$("#toasts").contains(document.activeElement)) return;
  if ($(".items", listPane)?.offsetParent) focusList();
  else takeKeys($(".rd-subject, .page-title", reader) || reader);
});

document.addEventListener("click", (event) => {
  const command = event.target.closest("[data-cmd]");
  if (command && COMMANDS[command.dataset.cmd]) {
    event.preventDefault();
    return COMMANDS[command.dataset.cmd]();
  }
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const anchor = event.target.closest("a[href]");
  if (!anchor) return;
  const href = anchor.getAttribute("href");
  if (href.startsWith("#") && href.length > 1) {
    const target = document.getElementById(href.slice(1));
    if (target) {
      event.preventDefault();
      openAround(target);
      // Settings is long: a page still sliding moves the button away from under the pointer.
      bringUp(target, { smooth: S.route?.view !== "settings" });
      // The keys go on from there; on a page of its own (Settings, the digest) there is no list to skip to.
      takeKeys(target === listPane && !target.offsetParent ? reader : target);
    }
    return;
  }
  if (!("nav" in anchor.dataset) || anchor.target === "_blank") return;
  const url = new URL(anchor.href, location.href);
  if (url.origin !== location.origin || !url.pathname.startsWith("/app")) return;
  event.preventDefault();
  if (anchor.dataset.key) S.sel = anchor.dataset.key;
  // On a bill's row, what a colleague wrote opens their email there; the rest of the row opens the bill.
  const said = anchor.dataset.key ? event.target.closest("[data-said]") : null;
  if (said) {
    S.focus = { emailId: said.dataset.said, at: "said" };
    return navigate(mailUrl(said.dataset.said));
  }
  // On a task's row, "Another copy of ..." opens the other email.
  const other = anchor.dataset.key ? event.target.closest("[data-other]") : null;
  if (other) return navigate(mailUrl(other.dataset.other));
  const mail = url.pathname.match(/^\/app\/mail\/([^/]+)$/);
  if (mail && reader.contains(anchor)) {
    const id = decodeURIComponent(mail[1]);
    S.focus = { emailId: id, at: anchor.dataset.focus || (S.route && S.route.view === "trace" && S.route.traceId === id ? "matter" : "heading") };
  }
  // Enter on a link of the side bar.
  if (event.detail === 0 && $("#rail").contains(anchor)) return goByKeys(url.pathname + url.search + url.hash);
  navigate(url.pathname + url.search + url.hash, { replace: "replace" in anchor.dataset });
});

let goPending = 0;
const GO = { t: "/app", m: "/app/calendar", i: "/app/folder/important", n: "/app/folder/informational", r: "/app/folder/reference", a: "/app/all", k: "/app/tasks", l: "/app/later", f: "/app/fraud", c: "/app/coding", b: "/app/bills", e: "/app/month-end", d: "/app/digest", s: "/app/settings" };

// A key held down on a button presses it once, not again on what is drawn in its place (as on the classic pages). The
// arrows to the next email and the calendar's own buttons only move, so they go on while the key is down.
document.addEventListener("keydown", (event) => {
  const button = event.key === "Enter" && event.repeat && event.target.closest?.("button, summary");
  if (button && !button.closest(".rd-pos, .cal-bar")) event.preventDefault();
}, true);

document.addEventListener("keydown", (event) => {
  if (S.updating) return; // nothing to go to or start while CloseDesk is down to update
  if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "k") {
    event.preventDefault();
    if (overlays.isOpen()) overlays.hide();
    else overlays.palette();
    return;
  }
  if (overlays.isOpen()) {
    if (event.key === "Escape") {
      event.preventDefault();
      overlays.hide();
    }
    return;
  }
  if (event.key === "Tab" && chatCovers()) {
    keepTabIn($("#chat"), event);
    return;
  }
  if (event.key === "Escape") {
    // A file's More menu is closed first, not the email under it.
    const more = event.target.closest && event.target.closest("details.file-more[open]");
    if (more) {
      event.preventDefault();
      more.open = false;
      $("summary", more).focus();
      return;
    }
    if (chat.closeHistory()) return event.preventDefault();
    if (chatCovers() || (document.activeElement && document.activeElement.closest("#chat"))) {
      if (chat.busy()) return;
      event.preventDefault();
      chat.close();
      $("#chat-btn").focus();
      return;
    }
    // In a text field of the reading pane (a reply draft, a note, find in file), Esc leaves the field, not the
    // email. A ticked checkbox or a chosen option keeps focus but holds nothing typed, so Esc closes as usual.
    if (isTyping(event.target, { text: true })) {
      event.preventDefault();
      // The keys stay with what the field is part of (a reply's box, a form), so Tab goes on from there.
      const around = event.target.closest("form, section, .rd");
      if (around) takeKeys(around);
      else event.target.blur();
      return;
    }
    if (S.route && (S.route.view === "trace" || S.route.view === "vendor")) {
      event.preventDefault();
      closeEmail();
      return;
    }
    if (S.route && (S.route.emailId || S.route.file)) {
      event.preventDefault();
      closeEmail();
    }
    return;
  }
  // A chat button still receives letter keys. Don't let them change mail behind the chat.
  if (chatCovers() || $("#chat").contains(event.target)) return;
  if (isTyping(event.target) || event.metaKey || event.ctrlKey || event.altKey) return;
  if (S.opening && typedAhead(event)) return;
  // Caps Lock makes a "J" of the j key: the same key.
  const key = event.key.length === 1 && !event.shiftKey ? event.key.toLowerCase() : event.key;
  if (goPending) {
    clearTimeout(goPending);
    goPending = 0;
    if (GO[key]) {
      event.preventDefault();
      const nowhere = document.activeElement === document.body;
      goByKeys(GO[key]);
      // The keys were nowhere: on the page gone to they are on its list (now, or once its rows are here).
      if (nowhere && !ws.classList.contains("doc")) keysToList();
    }
    return;
  }
  // The calendar's own keys: t today, d / w / m the view, ← / → back and on.
  if (S.route && S.route.view === "calendar" && calendarPage && calendarPage.isConnected && calendarPage.keys(event)) return;
  // On a full page (the digest, Setup), the list behind it is hidden: its keys mustn't act on it.
  if (ws.classList.contains("doc") && ["j", "k", "ArrowDown", "ArrowUp", "Enter", "o", "e", "l", "v", "r", "f"].includes(key)) return;
  const inList = listPane.contains(document.activeElement) || document.activeElement === document.body;
  // A control or a focusable box in the reader (the Page tab's boxes, a table) takes Enter itself; the list doesn't.
  const onControl = event.target.closest && event.target.closest('a, button, summary, [role=tab], [role=button], [tabindex="0"]:not([role=listbox])');
  switch (key) {
    case "PageDown":
    case "PageUp":
    case " ":
      // With an email open, these read on in it, though the keys are still on the list: that would move instead.
      if (!S.route || !S.route.emailId || !inList || onControl) return;
      event.preventDefault();
      return readOn(key === "PageUp" || (key === " " && event.shiftKey) ? -1 : 1);
    case "j":
      event.preventDefault();
      return move(1);
    case "k":
      event.preventDefault();
      return move(-1);
    case "ArrowDown":
    case "ArrowUp":
      if (!inList || onControl) return;
      event.preventDefault();
      return move(key === "ArrowDown" ? 1 : -1);
    case "Enter":
    case "o":
      if (key === "Enter" && onControl) return;
      if (!S.sel) return;
      event.preventDefault();
      return openSelected();
    case "e":
      event.preventDefault();
      if (event.repeat) return; // held down: once
      return doneSelected();
    case "z":
      event.preventDefault();
      if (!event.repeat) undoLast();
      return;
    case "l":
      event.preventDefault();
      return laterSelected();
    case "v":
      event.preventDefault();
      return vendorSelected();
    case "r":
      event.preventDefault();
      return event.repeat ? undefined : replyToOpen();
    case "f":
      event.preventDefault();
      return event.repeat ? undefined : openFirstFile();
    case "/": {
      const search = $(".list-search", listPane);
      event.preventDefault();
      // Out of sight (in a file, on a page of its own, or behind an email in a narrow window) it can't take the keys.
      if (!search?.offsetParent) return overlays.palette();
      search.focus();
      search.select();
      return;
    }
    case "?":
      event.preventDefault();
      return overlays.help();
    case "c":
      event.preventDefault();
      return chat.toggle();
    case "[":
      event.preventDefault();
      return toggleRail();
    case "u":
      event.preventDefault();
      return closeEmail();
    case "g":
      goPending = setTimeout(() => (goPending = 0), 1200);
      return;
  }
});

/* One top heading for a screen reader. Beside a list, the list's title is it, and what is in the reading pane (a
   page's lead, an email's subject, and the headings under it) is told one level down. Where the list is out of sight
   (a page of its own, a narrow window) the reading pane's own stands. The headings look the same either way. */
function levelHeadings() {
  const under = listPane.getClientRects().length > 0 && Boolean($("h1", listPane));
  for (const heading of reader.querySelectorAll("h1, h2, h3, h4, h5")) {
    if (under) heading.setAttribute("aria-level", String(Number(heading.tagName[1]) + 1));
    else heading.removeAttribute("aria-level");
  }
}

function followHeadings() {
  const watch = new MutationObserver(levelHeadings);
  for (const pane of [listPane, reader]) watch.observe(pane, { childList: true, subtree: true });
  watch.observe(ws, { attributes: true, attributeFilter: ["class"] });
  window.addEventListener("resize", levelHeadings);
}

/* ---------- Start ---------- */

async function boot() {
  followHeadings();
  buildRail();
  themeButton();
  replace($(".palette-icon"), icon("search", 15));
  replace($("[data-cmd=help]"), icon("help", 17));
  replace($(".top-back"), icon("back", 17));
  replace($(".chat-icon"), icon("chat", 16));
  replace($(".process-icon"), icon("refresh", 16));
  replace($("#add-mail-btn"), icon("plus", 16));
  chat.lookAtModel();
  shape(parse()); // before CloseDesk answers, so no column is drawn and then taken away
  try {
    S.meta = await getJSON("/api/state");
  } catch (error) {
    replace(reader, errorView(inSentence(error, (why) => `CloseDesk didn't answer (${why}). Is it still running?`), () => location.reload()));
    return;
  }
  shortcutNote(S.meta);
  renderTop();
  // The top bar's width changes with the window and with the chat beside it.
  if (typeof ResizeObserver === "function") new ResizeObserver(() => fitTop()).observe($("#top"));
  toldOnOpening(S.meta.job);
  updateRail("");
  chat.setModel(S.meta.model);
  modelDot(S.meta.model);
  askSetup();
  chat.tellAnswered(S.meta.chat);
  await sync();
  // Loaded again by a button pressed on the page before: the keys start at this page's heading, not at nothing.
  if (keysWereAsked() && document.activeElement === document.body) takeKeys($(".rd-subject, .page-title", reader) || reader);
  countToday();
  S.poll = setTimeout(poll, S.meta.job.state === "running" ? 1500 : 15000);
  document.body.classList.add("ready");
  // In the CloseDesk window: the workspace is up (CI's check of the real window waits for this).
  pageLoaded();
  // Each time CloseDesk opens, its first page asks whether to update when a newer version is out.
  askOnOpening({ updating });
}

boot();

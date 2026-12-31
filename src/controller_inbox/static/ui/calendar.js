/* The calendar (/app/calendar?view=week&date=2026-10-05): meetings by day, week or month, from classic Outlook's
   calendar (read only) and the invitations that came by mail. A meeting opens beside the calendar with the mail
   about it. Keys: t today, d / w / m day, week, month, ← / → back and on. */

import { h, icon, plural, replace, skeletonReader } from "./dom.js";
import { clockTime as timeLabel, meetingTime, meetingWhen } from "./format.js";

const enc = encodeURIComponent;
const DAY_MS = 86400000;
const WEEKDAYS = [["Monday", "Mon"], ["Tuesday", "Tue"], ["Wednesday", "Wed"], ["Thursday", "Thu"], ["Friday", "Fri"], ["Saturday", "Sat"], ["Sunday", "Sun"]];
const VIEWS = [["day", "Day"], ["week", "Week"], ["month", "Month"]];

/* ---------- Dates, as the app's time zone writes them ("2026-10-05", "2026-10-05T09:30") ---------- */

const parseDay = (text) => {
  const [y, m, d] = text.slice(0, 10).split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
};
const dayText = (date) => date.toISOString().slice(0, 10);
const addDays = (date, n) => new Date(date.getTime() + n * DAY_MS);
const mondayOf = (date) => addDays(date, -((date.getUTCDay() + 6) % 7));
const minutesOf = (stamp) => Number(stamp.slice(11, 13)) * 60 + Number(stamp.slice(14, 16));
const fmt = (date, options) => date.toLocaleDateString(undefined, { timeZone: "UTC", ...options });

/** Whether ``text`` is a day the calendar can show ("2026-10-05"): an edited or saved address may hold anything. */
export const isDay = (text) => /^\d{4}-\d{2}-\d{2}$/.test(text) && !Number.isNaN(parseDay(text).getTime());

/** The days a view shows around ``date``: its first and last. */
export function rangeOf(view, date) {
  const day = parseDay(date);
  if (view === "day") return [day, day];
  if (view === "week") {
    const monday = mondayOf(day);
    return [monday, addDays(monday, 6)];
  }
  const first = new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth(), 1));
  const start = mondayOf(first);
  return [start, addDays(start, 41)];
}

function step(view, date, by) {
  const day = parseDay(date);
  if (view === "day") return dayText(addDays(day, by));
  if (view === "week") return dayText(addDays(day, 7 * by));
  // The same day of the next or last month (its last, in a shorter one), so Week and Day from there stay on it.
  const last = new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth() + by + 1, 0)).getUTCDate();
  return dayText(new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth() + by, Math.min(day.getUTCDate(), last))));
}

function title(view, date) {
  const [first, last] = rangeOf(view, date);
  if (view === "day") return fmt(first, { weekday: "long", month: "long", day: "numeric", year: "numeric" });
  if (view === "month") return fmt(parseDay(date), { month: "long", year: "numeric" });
  const sameMonth = first.getUTCMonth() === last.getUTCMonth();
  const end = sameMonth ? String(last.getUTCDate()) : fmt(last, { month: "long", day: "numeric" });
  const started = first.getUTCFullYear() === last.getUTCFullYear() ? "" : `, ${first.getUTCFullYear()}`;
  return `${fmt(first, { month: "long", day: "numeric" })}${started} – ${end}, ${last.getUTCFullYear()}`;
}

/** The meetings on one day: all-day ones covering it, then the others on it (starting it, or running into it from
 * the day before: 10pm to 2am, or Monday to Wednesday), earliest first. */
function onDay(meetings, day) {
  const text = dayText(day);
  const next = dayText(addDays(day, 1));
  return meetings.filter((m) => (m.all_day ? m.start <= text && m.end > text : m.start.slice(0, 10) === text || (m.start < next && m.end > `${text}T00:00`)));
}

/** A timed meeting's minutes on one day: from its start (the day's start, when it began before), to its end (the
 * day's end, when it runs on after). */
function minutesOn(m, text) {
  const start = m.start.slice(0, 10) < text ? 0 : minutesOf(m.start);
  const end = m.end.slice(0, 10) > text ? 24 * 60 : minutesOf(m.end);
  return [start, end];
}

/* ---------- The page ---------- */

export function calendarView(data, route, ctx) {
  const view = VIEWS.some(([v]) => v === route.calView) ? route.calView : "week";
  const date = route.date || data.today;
  // The days gone to are named at once, and pressed again meanwhile, it goes on from those. When their meetings take
  // longer than a moment, grey shapes take the place of the days before.
  let to = { view, date };
  let slow = 0;
  const named = () => {
    bar.querySelector(".cal-title").textContent = title(to.view, to.date);
    for (const button of bar.querySelectorAll(".seg-btn")) {
      button.classList.toggle("on", button.dataset.view === to.view);
      button.setAttribute("aria-pressed", String(button.dataset.view === to.view));
    }
  };
  const greyShapes = () => {
    const main = page.querySelector(".cal-main");
    // The keys were on a meeting that goes: on the name of the days, rather than nowhere.
    if (main.contains(document.activeElement)) {
      const heading = bar.querySelector(".cal-title");
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
    replace(main, skeletonReader());
  };
  // A meeting opened or closed here just after: its days are the ones asked for again, and stay.
  const stay = () => {
    if (!slow) return;
    clearTimeout(slow);
    slow = 0;
    to = { view, date };
    named();
  };
  const go = (nextView, nextDate) => {
    to = { view: nextView, date: nextDate };
    slow ||= setTimeout(greyShapes, 120);
    named();
    ctx.navigate(`/app/calendar?${new URLSearchParams({ view: nextView, date: nextDate })}`);
  };
  const turn = (by) => go(to.view, step(to.view, to.date, by));
  const panel = h("aside", { class: "cal-panel", "aria-live": "polite", "aria-label": "Meeting" });
  // The open meeting is in the address, so coming back from its mail (Esc, Back) opens it again.
  const open = (meeting) => {
    stay();
    for (const chipEl of page.querySelectorAll(".cal-chip")) {
      const on = chipEl.dataset.id === meeting.id;
      chipEl.classList.toggle("open", on);
      if (on) chipEl.setAttribute("aria-current", "true");
      else chipEl.removeAttribute("aria-current");
    }
    if (ctx.remember) ctx.remember(`/app/calendar?${new URLSearchParams({ view, date, meeting: meeting.id })}`);
    showMeeting(panel, meeting, { ...ctx, close });
  };
  // Back to the list of what is coming, with the keys on the meeting that was open.
  const close = () => {
    stay();
    const chipEl = page.querySelector(".cal-chip.open");
    if (chipEl) {
      chipEl.classList.remove("open");
      chipEl.removeAttribute("aria-current");
    }
    if (ctx.remember) ctx.remember(`/app/calendar?${new URLSearchParams({ view, date })}`);
    drawAgenda(panel, data, view, date, open);
    if (chipEl) chipEl.focus({ preventScroll: true });
  };
  let page = null;
  const bar = h(
    "div",
    { class: "rd-bar cal-bar" },
    h("button", { type: "button", class: "btn btn-sm", title: "Today (t)", onclick: () => go(to.view, data.today) }, "Today"),
    h("button", { type: "button", class: "icon-btn", title: "Back (←)", "aria-label": `Previous ${view}`, onclick: () => turn(-1) }, icon("back", 16)),
    h("button", { type: "button", class: "icon-btn cal-next", title: "On (→)", "aria-label": `Next ${view}`, onclick: () => turn(1) }, icon("back", 16)),
    h("h1", { class: "cal-title" }, title(view, date)),
    h("span", { class: "rd-bar-gap" }),
    h(
      "div",
      { class: "cal-views", role: "group", "aria-label": "Show" },
      VIEWS.map(([key, label]) => h("button", { type: "button", class: `seg-btn${key === view ? " on" : ""}`, "aria-pressed": String(key === view), title: `${label} (${key[0]})`, dataset: { view: key }, onclick: () => go(key, to.date) }, label))
    )
  );
  const body = view === "month" ? monthGrid(data, date, open, (day) => go("day", dayText(day))) : timeGrid(data, view, date, open);
  page = h("article", { class: "rd cal" }, bar, sourceNote(data.source), h("div", { class: "cal-main" }, h("div", { class: "cal-body" }, body), panel));
  page.keys = (event) => {
    const keys = { t: () => go(to.view, data.today), d: () => go("day", to.date), w: () => go("week", to.date), m: () => go("month", to.date), ArrowLeft: () => turn(-1), ArrowRight: () => turn(1) };
    const key = event.key.length === 1 && !event.shiftKey ? event.key.toLowerCase() : event.key; // Caps Lock on
    if (!keys[key]) return false;
    event.preventDefault();
    keys[key]();
    return true;
  };
  drawAgenda(panel, data, view, date, open);
  // Arriving with a meeting in the address (from Today, an answer, or back from its mail): it opens, and keys go to
  // it once the page is on screen.
  const meeting = route.meeting ? data.meetings.find((m) => m.id === route.meeting) : null;
  if (meeting) open(meeting);
  page.focusMeeting = () => {
    const heading = meeting && panel.querySelector(".cal-panel-title");
    if (!heading) return false;
    heading.focus({ preventScroll: true });
    panel.scrollIntoView({ block: "nearest" });
    return true;
  };
  return page;
}

/** Beside the calendar while no meeting is chosen: the next ones in the days shown, from today on, their names whole. */
function drawAgenda(panel, data, view, date, open) {
  const [first, last] = rangeOf(view, date);
  const days = [];
  let left = 8;
  for (let day = first; day <= last && left > 0; day = addDays(day, 1)) {
    if (dayText(day) < data.today && dayText(last) >= data.today) continue; // a week gone by shows its own
    const meetings = onDay(data.meetings, day).slice(0, left);
    left -= meetings.length;
    if (meetings.length) days.push([day, meetings]);
  }
  replace(
    panel,
    h("p", { class: "muted small", style: { margin: 0 } }, "Choose a meeting to see its details and the mail about it."),
    days.map(([day, meetings]) => [
      h("p", { class: "cal-agenda-day" }, dayText(day) === data.today ? `Today, ${fmt(day, { weekday: "short", month: "short", day: "numeric" })}` : fmt(day, { weekday: "short", month: "short", day: "numeric" })),
      h(
        "ul",
        { class: "cal-agenda" },
        meetings.map((m) =>
          h(
            "li",
            null,
            h(
              "button",
              { type: "button", class: `cal-agenda-row${m.cancelled ? " cancelled" : ""}`, onclick: () => open(m) },
              h("span", { class: "cal-time" }, m.all_day ? "All day" : timeLabel(m.start)),
              h("span", { class: "cal-agenda-name" }, m.subject, m.cancelled ? h("span", { class: "sr-only" }, " (cancelled)") : null)
            )
          )
        )
      ),
    ])
  );
}

function sourceNote(source) {
  if (source.calendar && !source.calendar_last) {
    return h("p", { class: "cal-note muted small" }, icon("info", 13), " Your Outlook calendar hasn't been read yet: it's read with the next sync. Meeting invitations in your mail show here meanwhile.");
  }
  if (source.calendar) {
    return h("p", { class: "cal-note muted small" }, icon("ok", 13), ` Your Outlook calendar, read only; read ${source.calendar_last}. Meeting invitations in your mail show here too.`);
  }
  if (source.sample) {
    // Only the sample mailbox is loaded: these meetings came with it, not from invitations in anyone's mail.
    return h("p", { class: "cal-note muted small" }, icon("info", 13), " ", h("span", null, "The sample calendar. ", h("a", { href: "/app/settings#set-calendar", dataset: { nav: "" } }, "Connect your own calendar"), ", or add mail: meetings from invitations in it show here."));
  }
  if (source.outlook_available) {
    return h(
      "p",
      { class: "cal-note muted small" },
      h("span", null, "Showing the meetings from invitations in your mail. ",
      h("a", { href: source.connected ? "/app/settings#set-calendar" : "/app/settings#set-outlook", dataset: { nav: "" } }, source.connected ? "Turn on Read my calendar too" : "Connect Outlook"),
      " to see your whole Outlook calendar here.")
    );
  }
  return h("p", { class: "cal-note muted small" }, "Showing the meetings from invitations in your mail (drop folder). Reading Outlook's calendar directly needs classic Outlook on Windows.");
}

function chip(meeting, open, { time = true } = {}) {
  const said = `${meetingTime(meeting)} · ${meeting.subject}${meeting.location ? ` · ${meeting.location}` : ""}${meeting.source === "outlook" && meeting.calendar ? ` · on the calendar of ${meeting.calendar}` : ""}${meeting.cancelled ? " (cancelled)" : ""}${meeting.off_calendar ? " · not on your Outlook calendar" : ""}${meeting.caution ? `. ${meeting.caution}` : ""}`;
  return h(
    "button",
    {
      type: "button",
      class: `cal-chip${meeting.cancelled ? " cancelled" : ""}${meeting.all_day ? " all-day" : ""}${meeting.caution ? " caution" : ""}`,
      title: said,
      // Its whole name, also where a phone's month shows the meeting as a dot.
      "aria-label": said,
      dataset: { id: meeting.id },
      onclick: () => open(meeting),
    },
    time && !meeting.all_day ? h("span", { class: "cal-time" }, timeLabel(meeting.start)) : null,
    // A doubtful invitation's meeting (a lookalike's, or with a payment caution) is marked where it shows.
    meeting.caution ? h("span", { class: "cal-caution", "aria-hidden": "true" }, icon("alert", 11)) : null,
    h("span", { class: "cal-subj" }, meeting.subject),
    meeting.cancelled ? h("span", { class: "sr-only" }, " (cancelled)") : null
  );
}

function monthGrid(data, date, open, showDay) {
  const [first] = rangeOf("month", date);
  const month = parseDay(date).getUTCMonth();
  const rows = [];
  for (let week = 0; week < 6; week += 1) {
    const cells = [];
    for (let i = 0; i < 7; i += 1) {
      const day = addDays(first, week * 7 + i);
      const meetings = onDay(data.meetings, day);
      const shown = meetings.slice(0, 3);
      cells.push(
        h(
          "td",
          { class: `cal-cell${day.getUTCMonth() !== month ? " other" : ""}${meetings.length < 3 ? " roomy" : ""}${dayText(day) === data.today ? " today" : ""}` },
          h("button", { type: "button", class: "cal-daynum", "aria-label": fmt(day, { weekday: "long", month: "long", day: "numeric" }) + (meetings.length ? `, ${plural(meetings.length, "meeting")}` : ""), onclick: () => showDay(day) }, String(day.getUTCDate())),
          ...shown.map((m) => chip(m, open)),
          meetings.length > 3 ? h("button", { type: "button", class: "cal-more", onclick: () => showDay(day) }, `+${meetings.length - 3} more`) : null
        )
      );
    }
    rows.push(h("tr", null, ...cells));
  }
  // A phone shows the weekdays as one letter.
  const head = WEEKDAYS.map(([long, short]) => h("th", { scope: "col", abbr: long }, h("span", { class: "cal-wd" }, short), h("span", { class: "cal-wd-1", "aria-hidden": "true" }, short[0])));
  // A weekend with no meetings gives its room to the working days.
  const cols = WEEKDAYS.map((_, i) => h("col", { class: i > 4 && !Array.from({ length: 6 }, (__, w) => addDays(first, w * 7 + i)).some((day) => onDay(data.meetings, day).length) ? "off" : null }));
  return h("table", { class: "cal-month" }, h("colgroup", null, cols), h("thead", null, h("tr", null, head)), h("tbody", null, ...rows));
}

function timeGrid(data, view, date, open) {
  const [first, last] = rangeOf(view, date);
  const days = [];
  for (let day = first; day <= last; day = addDays(day, 1)) days.push(day);
  const timed = data.meetings.filter((m) => !m.all_day);
  // 7am to 7pm, stretched to the earliest and latest meeting shown.
  const spans = days.flatMap((day) => onDay(timed, day).map((m) => minutesOn(m, dayText(day))));
  const starts = spans.map(([start]) => start);
  const ends = spans.map(([, end]) => end);
  const from = Math.min(7 * 60, ...starts.map((m) => Math.floor(m / 60) * 60));
  const to = Math.max(19 * 60, ...ends.map((m) => Math.ceil(m / 60) * 60));
  // As tall as the window has room for, so a meeting holds its name; never under 48 px an hour, more with larger text.
  const size = Number(getComputedStyle(document.documentElement).getPropertyValue("--size")) || 1;
  const hourPx = Math.round(Math.min(72, Math.max(48, (window.innerHeight - 220) / ((to - from) / 60) / size)) * size);
  // Saturday and Sunday are narrow while nothing is on them.
  const off = (day) => view === "week" && [0, 6].includes(day.getUTCDay()) && !onDay(data.meetings, day).length && dayText(day) !== data.today;
  const gridTemplateColumns = `56px ${days.map((day) => (off(day) ? `minmax(${Math.round(56 * size)}px, 0.5fr)` : "minmax(0, 1fr)")).join(" ")}`;
  const hours = [];
  for (let m = from; m < to; m += 60) hours.push(m);
  const head = h(
    "div",
    { class: "cal-days-head", style: { gridTemplateColumns } },
    h("span", null),
    ...days.map((day) => h("div", { class: `cal-dayhead${dayText(day) === data.today ? " today" : ""}` }, h("span", { class: "muted small" }, fmt(day, { weekday: "short" })), h("b", null, String(day.getUTCDate())), dayText(day) === data.today ? h("span", { class: "cal-today small" }, "Today") : null))
  );
  const allDay = h(
    "div",
    { class: "cal-allday", style: { gridTemplateColumns } },
    h("span", { class: "muted small" }, "All day"),
    ...days.map((day) => h("div", { class: "cal-allday-cell" }, onDay(data.meetings, day).filter((m) => m.all_day).map((m) => chip(m, open))))
  );
  const columns = days.map((day) => {
    const meetings = onDay(timed, day);
    // A short meeting is drawn taller than it lasts (20 px at least, more with larger text), so the next one goes beside it, not over it.
    const lanes = layout(meetings, ((20 * size + 2) / hourPx) * 60);
    // A list of the day's meetings, each a button in its place on the day.
    return h(
      "ul",
      { class: `cal-col${dayText(day) === data.today ? " today" : ""}${off(day) ? " off" : ""}`, style: { height: `${((to - from) / 60) * hourPx}px` }, "aria-label": fmt(day, { weekday: "long", month: "long", day: "numeric" }) },
      ...meetings.map((m) => {
        const [start, end] = minutesOn(m, dayText(day));
        const top = ((start - from) / 60) * hourPx;
        const height = Math.max(20 * size, ((Math.min(end, to) - start) / 60) * hourPx - 2);
        const { lane, of } = lanes.get(m.id);
        const block = chip(m, open, { time: true });
        block.classList.add("cal-block");
        if (height < 36 * size) block.classList.add("short"); // time and title on one line
        // Lines of title that fit the block's height; the last one ends in "…".
        else block.style.setProperty("--cal-lines", String(Math.max(1, Math.floor((height - 22 * size) / (15 * size)))));
        return h("li", { class: "cal-slot", style: { top: `${top}px`, height: `${height}px`, left: `calc(${(lane / of) * 100}% + 2px)`, width: `calc(${100 / of}% - 4px)` } }, block);
      })
    );
  });
  const grid = h(
    "div",
    { class: "cal-grid", style: { gridTemplateColumns } },
    h("div", { class: "cal-hours" }, hours.map((m) => h("div", { class: "cal-hour", style: { height: `${hourPx}px` } }, timeLabel(`0000-00-00T${String(m / 60).padStart(2, "0")}:00`)))),
    ...columns
  );
  const week = h("div", { class: `cal-week view-${view}` }, head, allDay, grid);
  week.style.setProperty("--cal-hour", `${hourPx}px`);
  return week;
}

/** Meetings at the same time side by side: each gets a lane, and every meeting in a cluster the cluster's lanes.
    ``least``: the minutes the shortest block takes on the page. */
function layout(meetings, least) {
  const out = new Map();
  const at = (stamp) => Date.parse(stamp) / 60000;
  const sorted = meetings
    .map((m) => ({ id: m.id, start: at(m.start), end: Math.max(at(m.end), at(m.start) + least) }))
    .sort((a, b) => a.start - b.start || b.end - a.end);
  let cluster = [];
  let clusterEnd = 0;
  const flush = () => {
    const lanes = [];
    for (const m of cluster) {
      let lane = lanes.findIndex((end) => end <= m.start);
      if (lane < 0) lane = lanes.push(m.end) - 1;
      else lanes[lane] = m.end;
      out.set(m.id, { lane, of: 0 });
    }
    for (const m of cluster) out.get(m.id).of = lanes.length;
    cluster = [];
  };
  for (const m of sorted) {
    if (cluster.length && m.start >= clusterEnd) flush();
    cluster.push(m);
    clusterEnd = cluster.length === 1 || m.end > clusterEnd ? m.end : clusterEnd;
  }
  flush();
  return out;
}

/* ---------- One meeting, and its mail ---------- */

async function showMeeting(panel, meeting, ctx) {
  const when = meetingWhen(meeting);
  const facts = [
    ["When", when],
    meeting.location ? ["Where", meeting.location] : null,
    meeting.organizer ? ["Organizer", meeting.organizer] : null,
    meeting.attendees.length ? ["With", meeting.attendees.join(", ")] : null,
    ["From", meeting.source === "outlook" ? (meeting.calendar ? `The calendar of ${meeting.calendar}, open in your Outlook` : "Your Outlook calendar") : meeting.calendar && !meeting.sender ? `The calendar file you dropped in, ${meeting.calendar}` : meeting.source === "demo" ? "The sample calendar" : `An invitation emailed by ${meeting.sender || "someone"}${meeting.off_calendar ? ". It isn't on your Outlook calendar." : ""}`],
  ].filter(Boolean);
  const list = h("div", { class: "cal-related" }, h("p", { class: "muted small" }, "Looking for the mail about it…"));
  const ask = h(
    "button",
    { type: "button", class: "btn btn-sm", onclick: () => ctx.ask(`What do I need to know before “${meeting.subject}” (${when})?`, meeting.email_id || undefined) },
    icon("chat", 14),
    "Ask about this meeting"
  );
  // replace() leaves out what is null (a meeting with no caution), where replaceChildren would write "null".
  replace(
    panel,
    h(
      "div",
      { class: "cal-panel-head" },
      h("h2", { class: "cal-panel-title", tabindex: "-1" }, meeting.subject, meeting.cancelled ? h("span", { class: "tag tag-fraud" }, "Cancelled") : null, meeting.recurring ? h("span", { class: "tag" }, "Repeats") : null),
      h("button", { type: "button", class: "icon-btn", title: "Close", "aria-label": "Close this meeting", onclick: ctx.close }, icon("x", 16))
    ),
    meeting.caution ? h("p", { class: "tag tag-due_soon cal-caution-note" }, icon("alert", 13), " ", meeting.caution) : null,
    h("dl", { class: "cal-facts" }, ...facts.flatMap(([k, v]) => [h("dt", null, k), h("dd", null, v)])),
    ask,
    h("h3", { class: "rel-h" }, "Mail about it"),
    list
  );
  panel.scrollIntoView({ block: "nearest" });
  try {
    const detail = await ctx.getJSON(`/api/calendar/${enc(meeting.id)}`);
    list.replaceChildren(
      detail.related.length
        ? h(
            "ul",
            { class: "rel-list" },
            detail.related.map((r) =>
              h(
                "li",
                { class: "rel-row" },
                h(
                  "a",
                  { class: "rel-link", href: `/app/mail/${enc(r.id)}`, dataset: { nav: "" } },
                  h("span", { class: "rel-main" }, h("span", { class: "rel-top" }, h("b", { class: "trunc" }, r.sender), h("span", { class: "muted small" }, r.when)), h("span", { class: "rel-subject trunc" }, r.subject), r.locked ? h("span", { class: "tag tag-fraud" }, "Held: possible fraud") : null)
                )
              )
            )
          )
        : h("p", { class: "muted small" }, meeting.private ? "It is marked private: CloseDesk shows only its time." : "No mail near its date names this meeting, and its people wrote nothing in the two working days before it.")
    );
  } catch (error) {
    list.replaceChildren(h("p", { class: "muted small" }, error.message));
  }
}

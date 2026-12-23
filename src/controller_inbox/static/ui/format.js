/* An answer from Ask CloseDesk as HTML: the text is escaped first, then a little markdown (bold, italics,
   code, lists, pipe tables) and the [n] citations are added. A citation opens the email it cites in the
   workspace, or the file the sentence is about (PDFs at the cited page, other files in the text view at the
   cited page, slide, sheet or cell). The classic chat (app.js) formats its answers with this too, through
   classic.js, and links a cited email to its classic page instead. */

import { escapeHtml, plural } from "./dom.js";
import { filePath } from "./api.js";

const PAGE_AT = /\b(?:page|p\.)\s?(\d{1,4})\b/i;
const SLIDE_AT = /\bslide\s?(\d{1,3})\b/i;
const SHEET_AT = /\bsheet\s+["“']([^"”'\n]+)["”']/i;
const CELL_AT = /(?:(?:'([^'\n]+)'|"([^"\n]+)"|([A-Za-z][\w]*))!)?\b([A-Z]{1,3}\d{1,6})\b/g;
const CELL_WORD = /\bcells?\s+$/i;
const SHEET_FILE = /\.(xlsx|xlsm|xls|csv|tsv)$/i;
const ABOUT_A_FILE = /\b(attach\w*|file|pdf|document|spreadsheet|workbook|sheet|tab|deck|slide|page|cell|row|table)\b/i;
const SENTENCE_END = /(?<!\b(?:p|pp|no|e\.g|i\.e|vs))[.!?](?=\s)|\n/gi;
const LOCATION = new RegExp([PAGE_AT, SLIDE_AT, SHEET_AT, /\bcells?\s+[A-Z]{1,3}\d/, /!\$?[A-Z]{1,3}\$?\d/].map((re) => re.source).join("|"), "i");

/** "Sep 22, 10:30am": a stamp ("2026-09-22T14:30:00+00:00") in the app's zone, as the server writes mail's. */
export function whenSaid(stamp) {
  const parts = {};
  const zone = document.body.dataset.tz || undefined;
  new Intl.DateTimeFormat("en-US", { timeZone: zone, month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(new Date(stamp)).forEach((part) => (parts[part.type] = part.value));
  return `${parts.month} ${parts.day}, ${clockTime(`2000-01-01T${parts.hour}:${parts.minute}`)}`;
}

/** "Today", "Yesterday", "Sep 22", or "Sep 22, 2025" in another year: the day of a stamp, in the app's zone. */
export function dayWord(stamp) {
  const zone = document.body.dataset.tz || undefined;
  const day = (when) => new Intl.DateTimeFormat("en-CA", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit" }).format(when);
  const [then, today] = [day(new Date(stamp)), day(new Date())];
  const ago = Math.round((Date.parse(today) - Date.parse(then)) / 86400000);
  if (ago === 0) return "Today";
  if (ago === 1) return "Yesterday";
  return new Intl.DateTimeFormat("en-US", { timeZone: zone, month: "short", day: "numeric", year: then.slice(0, 4) === today.slice(0, 4) ? undefined : "numeric" }).format(new Date(stamp));
}

/** "Today, 9:30am": when something in a chat was said. */
export const chatWhen = (stamp) => `${dayWord(stamp)}, ${whenSaid(stamp).split(", ").pop()}`;

/** "9:30am", "2pm": a time in the app's zone ("2026-10-05T09:30"), as every page writes it (clock.clock_time), or
    "14:00" on a computer set to 24 hours. */
export function clockTime(stamp) {
  const hh = Number(stamp.slice(11, 13));
  const mm = stamp.slice(14, 16);
  if (document.documentElement.dataset.hours === "24") return stamp.slice(11, 16);
  return `${((hh + 11) % 12) + 1}${mm === "00" ? "" : `:${mm}`}${hh < 12 ? "am" : "pm"}`;
}

const meetingDay = (day, options) => new Date(`${day}T00:00:00Z`).toLocaleDateString(undefined, { timeZone: "UTC", day: "numeric", ...options });
const dayPlus = (stamp, n) => new Date(Date.parse(`${stamp.slice(0, 10)}T00:00:00Z`) + n * 86400000).toISOString().slice(0, 10);

/** The last day of a meeting over several days, else "": an all-day one ends the morning after its last day, and one
    that merely passes midnight ("10pm–2am") is on the day it starts. */
function lastDay(m) {
  const first = m.start.slice(0, 10);
  const end = (m.end || "").slice(0, 10);
  if (m.all_day) return end > dayPlus(first, 1) ? dayPlus(end, -1) : "";
  if (end <= first) return "";
  const hours = (Date.parse(`${m.end}Z`) - Date.parse(`${m.start}Z`)) / 3600000;
  return end === dayPlus(first, 1) && (hours <= 12 || m.end.slice(11, 16) === "00:00") ? "" : end;
}

/** "9:30am–9:45am", or "All day"; one over several days with both: "Mon, Oct 5, 9am – Wed, Oct 7, 5pm". */
export function meetingTime(m) {
  const last = lastDay(m);
  const short = { weekday: "short", month: "short" };
  if (!last) return m.all_day ? "All day" : `${clockTime(m.start)}–${clockTime(m.end)}`;
  const [from, to] = [meetingDay(m.start.slice(0, 10), short), meetingDay(last, short)];
  return m.all_day ? `All day, ${from} – ${to}` : `${from}, ${clockTime(m.start)} – ${to}, ${clockTime(m.end)}`;
}

/** The same with its day in full, for the meeting's own panel: "Monday, October 5 · 9am–10am". */
export function meetingWhen(m) {
  const last = lastDay(m);
  const full = { weekday: "long", month: "long" };
  const from = meetingDay(m.start.slice(0, 10), full);
  if (!last) return `${from} · ${m.all_day ? "all day" : meetingTime(m)}`;
  const to = meetingDay(last, full);
  return m.all_day ? `${from} – ${to} · all day` : `${from}, ${clockTime(m.start)} – ${to}, ${clockTime(m.end)}`;
}

/** The calendar on the day of the meeting a citation's sentence names (else the first the answer names), open. */
export function calendarHref(source, context, whole) {
  const meetings = source.meetings || [];
  const named = (text) => {
    const lower = (text || "").toLowerCase();
    const found = meetings.map((m) => [m, lower.indexOf(m.subject.toLowerCase())]).filter(([m, at]) => at >= 0 && m.subject.length >= 4);
    return found.length ? found.sort((a, b) => a[1] - b[1])[0][0] : null;
  };
  const meeting = named(context) || named(whole);
  return meeting ? `/app/calendar?${new URLSearchParams({ view: "day", date: meeting.day, meeting: meeting.id })}` : "/app/calendar";
}

/** What an answer looked at, for the line above its sources: "Looked at your calendar and 1 email". */
export function lookedAt(sources) {
  const mail = sources.filter((source) => !source.calendar).length;
  const parts = [sources.some((source) => source.calendar) ? "your calendar" : "", mail ? plural(mail, "email") : ""].filter(Boolean);
  return `Looked at ${parts.join(" and ")}`;
}

export const mailHref = (source, context = "", whole = "") =>
  source.calendar
    ? calendarHref(source, context, whole)
    : source.chat && (source.files || []).length
      ? filePath(source.id, 1)
      : `/app/mail/${encodeURIComponent(source.id)}`;

function sentences(text) {
  const out = [];
  let start = 0;
  for (const match of text.matchAll(SENTENCE_END)) {
    out.push(text.slice(start, match.index + 1));
    start = match.index + 1;
  }
  if (start < text.length) out.push(text.slice(start));
  return out;
}

function citedCell(context) {
  // "cell C4" or Budget!C4 over a bare reference, which could as well be "Q4" in a sentence.
  const found = [...context.matchAll(CELL_AT)];
  return found.find((m) => CELL_WORD.test(context.slice(0, m.index))) || found.find((m) => m[1] || m[2] || m[3]) || found[found.length - 1] || null;
}

export function fileHref(source, file, context) {
  const base = filePath(source.id, file.n);
  context = context.split(file.name).join(" ");
  const page = context.match(PAGE_AT);
  if (file.view) return `${base}/view${/\.pdf$/i.test(file.name) && page ? `#page=${page[1]}` : ""}`;
  const slide = context.match(SLIDE_AT);
  // A CSV's one sheet is named after the file, which was just blanked out: an empty name means "the sheet".
  const sheet = ((context.match(SHEET_AT) || [])[1] || "").trim();
  const cell = SHEET_FILE.test(file.name) ? citedCell(context) : null;
  let at = "";
  if (page) at = `page ${page[1]}`;
  else if (slide) at = `slide ${slide[1]}`;
  else if (cell) {
    const name = [cell[1], cell[2], cell[3], sheet].map((part) => (part || "").trim()).find(Boolean);
    at = name ? `${name}!${cell[4]}` : cell[4];
  } else if (sheet) at = `sheet "${sheet}"`;
  return at ? `${base}?at=${encodeURIComponent(at)}` : base;
}

function citedFile(source, context) {
  const files = source.files || [];
  const lower = context.toLowerCase();
  const named = files.find((file) => lower.includes(file.name.toLowerCase()));
  if (named) return named;
  const readable = files.filter((file) => file.text);
  return readable.length === 1 && ABOUT_A_FILE.test(context) ? readable[0] : null;
}

const fileLink = (href, title, inner, cls) =>
  `<a class="${cls}" href="${escapeHtml(href)}" target="_blank" rel="noopener" title="Open ${escapeHtml(title)}">${inner}</a>`;

function citeTarget(source, context, whole) {
  // The sentence decides; else a file the rest of the answer names ("Source: roster.pdf, page 1").
  const file = citedFile(source, context);
  if (file) return { file, href: fileHref(source, file, context) };
  const files = source.files || [];
  const named = files.filter((item) => whole.toLowerCase().includes(item.name.toLowerCase()));
  if (named.length !== 1) return null;
  const where = LOCATION.test(context.split(named[0].name).join(" ")) ? context : whole;
  return { file: named[0], href: fileHref(source, named[0], where) };
}

function inline(sentence, context, sources, names, whole, links) {
  let html = escapeHtml(sentence)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[\s(])\*(?!\s)([^*\n]+?)\*(?=[\s).,!?:;]|$)/g, "$1<em>$2</em>")
    .replace(/`([^`\n]+)`/g, "<code>$1</code>");
  if (names.pattern) {
    html = html.replace(names.pattern, (match) => {
      const hit = names.byName.get(match.toLowerCase());
      return hit ? fileLink(fileHref(hit.source, hit.file, context), hit.file.name, match, "cite-name") : match;
    });
  }
  return outsideLinks(html, (text) =>
    text.replace(/\[(\d{1,2})\]/g, (match, n) => {
      const source = sources.find((item) => String(item.n) === n);
      if (!source) return match;
      const target = citeTarget(source, context, whole);
      if (target) return fileLink(target.href, target.file.name, `[${n}]`, "cite");
      const external = source.chat ? ' target="_blank" rel="noopener"' : links.nav ? " data-nav" : "";
      return `<a class="cite" href="${escapeHtml(links.mailHref(source, context, whole))}"${external} title="${escapeHtml(source.subject)}">[${n}]</a>`;
    })
  );
}

/** Apply ``replace`` to the text of ``html`` that is outside tags and links: a file named "Invoice [1].pdf"
 * is already a link, and its "[1]" is not a citation. */
function outsideLinks(html, replace) {
  let depth = 0;
  return html
    .split(/(<[^>]*>)/)
    .map((part) => {
      if (part.startsWith("<")) {
        if (/^<a[\s>]/i.test(part)) depth += 1;
        else if (/^<\/a>/i.test(part)) depth = Math.max(0, depth - 1);
        return part;
      }
      return depth ? part : replace(part);
    })
    .join("");
}

function fileNames(sources) {
  const byName = new Map();
  const counts = new Map();
  sources.forEach((source) =>
    (source.files || []).forEach((file) => {
      const key = file.name.toLowerCase();
      counts.set(key, (counts.get(key) || 0) + 1);
      byName.set(key, { source, file });
    })
  );
  // Matched in the escaped HTML, so keyed by the escaped name.
  const unique = new Map([...byName].filter(([key]) => counts.get(key) === 1 && key.length >= 5).map(([key, hit]) => [escapeHtml(key), hit]));
  if (!unique.size) return { byName: unique, pattern: null };
  const escaped = [...unique.keys()].sort((a, b) => b.length - a.length).map((key) => key.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  return { byName: unique, pattern: new RegExp(`(?<![\\w/])(?:${escaped.join("|")})(?![\\w])`, "gi") };
}

/** One line of the answer: its sentences, each with the citations it carries. */
function formatLine(line, previous, sources, names, whole, links) {
  const parts = sentences(line);
  return parts
    .map((sentence, index) => {
      // "... is blank. [1]": a citation after the full stop belongs to the sentence before.
      const lead = sentence.split(/\[\d{1,2}\]/)[0];
      const before = index ? parts[index - 1] : previous;
      const context = !lead.trim() && before ? before + sentence : sentence;
      return inline(sentence, context, sources, names, whole, links);
    })
    .join("");
}

const BULLET = /^\s*(?:[-*•])\s+(.*)$/;
const NUMBERED = /^\s*(\d{1,3})[.)]\s+(.*)$/;
const PIPE_ROW = /^\s*\|.*\|\s*$/;
const PIPE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
const HEADING = /^\s*#{1,4}\s+(.*)$/;

/** ``links``: where a citation of an email goes (``mailHref``), and whether the workspace opens it in place
 * (``nav``: a data-nav link). The classic chat passes its own pages' and no nav. */
export function formatAnswer(text, sources = [], links = { mailHref, nav: true }) {
  text = String(text || "");
  const names = fileNames(sources);
  const lines = text.split("\n");
  const out = [];
  let list = null;
  let table = null;
  let previous = "";
  const fmt = (line) => {
    const html = formatLine(line, previous, sources, names, text, links);
    previous = line;
    return html;
  };
  const closeList = () => {
    if (list) out.push(`<${list.tag}>${list.items.map((item) => `<li>${item}</li>`).join("")}</${list.tag}>`);
    list = null;
  };
  const closeTable = () => {
    if (table) {
      const [head, ...body] = table;
      const cells = (row, tag) => row.map((cell) => `<${tag}>${cell}</${tag}>`).join("");
      out.push(
        `<div class="md-table"><table><thead><tr>${cells(head, "th")}</tr></thead><tbody>${body
          .map((row) => `<tr>${cells(row, "td")}</tr>`)
          .join("")}</tbody></table></div>`
      );
    }
    table = null;
  };
  for (const line of lines) {
    if (PIPE_ROW.test(line)) {
      closeList();
      if (PIPE_RULE.test(line)) continue;
      const cells = line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => fmt(cell.trim()));
      (table = table || []).push(cells);
      continue;
    }
    closeTable();
    const bullet = line.match(BULLET);
    const numbered = !bullet && line.match(NUMBERED);
    if (bullet || numbered) {
      const tag = bullet ? "ul" : "ol";
      if (!list || list.tag !== tag) {
        closeList();
        list = { tag, items: [] };
      }
      list.items.push(fmt(bullet ? bullet[1] : numbered[2]));
      continue;
    }
    closeList();
    const heading = line.match(HEADING);
    if (heading) out.push(`<p class="md-h">${fmt(heading[1])}</p>`);
    else if (line.trim()) out.push(`<p>${fmt(line)}</p>`);
  }
  closeList();
  closeTable();
  return out.join("");
}

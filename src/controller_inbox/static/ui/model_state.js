/* Where the local model stands (GET /api/setup/model): the words for it, the same in both chats (chat.js, and
   static/app.js through classic.js), and one place that asks for it. A CloseDesk without that address answers 404:
   the pages then say what they said before, and it isn't asked again until the page is loaded again. */

import { getJSON, inSentence, postJSON, unanswered } from "./api.js";

const ADDRESS = "/api/setup/model";
// While the model gets ready, or a question waits for it, with the chat open. Otherwise the page's own look around.
const SOON_MS = 2500;
// "Ready" on an open chat stays true: the model may be closed while nothing is asked.
const OPEN_MS = 30000;
// No answer in this time is no answer: what was said before may not be so any more.
const GIVE_UP_MS = 10000;
const GIVE_UP_DOING_MS = 30000;

const RUNNING = ["ready", "elsewhere"];
const GETTING_READY = ["starting", "loading", "downloading"];
const NOT_RUNNING = ["off", "not_installed", "never_opened", "closed", "no_model", "paused", "away"]; // the last two: ``known``
const STOPPED = ["blocked", "failed"];
// What the page can ask for itself; any other button leads to Settings.
const CAN_DO = ["start", "download", "stop_download", "again", "get"];

const is = (kind, now) => Boolean(now) && kind.includes(now.state);
export const gettingReady = (now) => is(GETTING_READY, now);
export const notRunning = (now) => is(NOT_RUNNING, now) || is(STOPPED, now);

/** The line at the top of the chat. ``percent``: with how far it is, which a screen reader isn't told each time. */
export function modelLine(now, { percent = true } = {}) {
  const far = percent && typeof now.percent === "number" ? ` (${Math.round(now.percent)}%)` : "";
  if (now.state === "ready") return "Ready";
  if (now.state === "elsewhere") return "Ready. The model is on another computer: mail text is sent there.";
  if (now.state === "downloading") return `The local model is being downloaded${far}. You can ask now.`;
  if (gettingReady(now)) return `The local model is getting ready${far}. You can ask now.`;
  if (now.state === "paused") return `The download of the local model is paused${far}. Looking things up works.`;
  if (now.state === "away") return "The computer with the model isn't answering. Looking things up works.";
  if (is(NOT_RUNNING, now)) return "No local model running. Looking things up works.";
  if (is(STOPPED, now)) return "The local model has stopped. Looking things up works.";
  if (now.state === "unanswered") return "CloseDesk isn't answering.";
  return "CloseDesk can't tell whether the local model is running.";
}

/** What opens under the line: CloseDesk's own sentence, and the model's name. */
export function modelDetails(now) {
  if (now.state === "unanswered") return ["If it has closed, double-click CloseDesk to start it again."];
  const { said, model, suggested } = now;
  return [
    said,
    model && !String(said).includes(model) ? `Model: ${model}` : "",
    suggested && suggested.name && !String(said).includes(suggested.name) ? `Model to download: ${suggested.name}${suggested.gb ? `, ${suggested.gb} GB` : ""}` : "",
  ].filter(Boolean);
}

/** The one button: { id, label }, with ``href`` when it leads to Settings. Null when there is none. */
export function modelButton(now) {
  const action = now && now.action;
  if (!action || !action.label) return null;
  return CAN_DO.includes(action.id) ? { id: action.id, label: action.label } : { id: "", label: action.label, href: "/app/settings" };
}

/** The dot on Ask CloseDesk, and the words on hover: "live" (filled), "getting" (half) or "" (a ring). */
export function modelDot(now) {
  const dot = is(RUNNING, now) ? "live" : gettingReady(now) ? "getting" : "";
  const words =
    now.state === "ready" ? "local model running"
    : now.state === "elsewhere" ? "model running on another computer"
    : now.state === "downloading" ? "the local model is being downloaded"
    : gettingReady(now) ? "the local model is getting ready"
    : is(NOT_RUNNING, now) ? "no local model running"
    : is(STOPPED, now) ? "the local model has stopped"
    : now.state === "unanswered" ? "CloseDesk isn't answering"
    : "it isn't known whether a local model is running";
  return { dot, title: `Ask CloseDesk: ${words}` };
}

/** Under an answer that waits for the model. ``state``: "waiting", "writing" or "over"; ``now``: the model's, or null. */
export function waitingLine(state, now, why = "") {
  if (state === "over") return why || "The local model didn't give a full answer to this.";
  if (state === "writing") return "The local model is writing the full answer. It comes here by itself.";
  if (gettingReady(now)) return "This needs the local model, which is getting ready. The full answer comes here by itself.";
  if (notRunning(now)) return "This needs the local model, which isn't running. The full answer comes here once it is.";
  return "This needs the local model. The full answer comes here by itself."; // its turn is next, or it isn't known
}

/** Follows the model's state for one page. ``changed`` is called when there is something else to show; ``open`` says
    whether the chat is on screen, ``waits`` whether a question waits for the model. */
export function watchModel({ changed, open, waits }) {
  let now = null; // null: not known yet, or there is no such address
  let answered = null; // the same in CloseDesk's own words, for the side bar; null when it gave no answer
  let gone = false;
  let asking = null; // the look on its way: never two at once
  let lookAgain = false;
  let cut = null;
  let doing = false; // the button was pressed, and CloseDesk hasn't answered yet
  let problem = "";
  let round = 0;
  let timer = 0;

  function set(next) {
    if (JSON.stringify(next) === JSON.stringify(now)) return;
    if (!now || !next || now.state !== next.state) problem = "";
    now = next;
    changed();
  }

  /** CloseDesk's answer, with a word of its own for two cases it says in others: a download that stands still until
      its button is pressed, and a model on another computer that doesn't answer (it names no model then). */
  function known(got) {
    if (!got || typeof got.state !== "string") return { state: "unknown" };
    if (got.state === "downloading" && got.action && got.action.id === "download") return { ...got, state: "paused" };
    if (got.state === "elsewhere" && !got.model) return { ...got, state: "away" };
    return got;
  }

  function again() {
    clearTimeout(timer);
    if (!gone && !doing && !document.hidden && open()) timer = setTimeout(look, gettingReady(now) || waits() ? SOON_MS : OPEN_MS);
  }

  function look() {
    if (gone || doing) return Promise.resolve();
    if (asking) {
      lookAgain = true; // that one may have been answered before what this look is for
      return asking;
    }
    lookAgain = false;
    clearTimeout(timer);
    const mine = ++round;
    const mineCut = (cut = new AbortController());
    const late = setTimeout(() => mineCut.abort(), GIVE_UP_MS);
    const done = (async () => {
      let next = null;
      let got = null;
      try {
        got = await getJSON(ADDRESS, { signal: mineCut.signal });
        next = known(got);
      } catch (error) {
        if (mine === round && error.status === 404) gone = true;
        else if (now || !unanswered(error)) next = { state: unanswered(error) ? "unanswered" : "unknown" };
      } finally {
        clearTimeout(late);
      }
      if (mine !== round) return; // the button was pressed since: its answer counts
      asking = null;
      answered = got;
      set(next);
      if (lookAgain) return look();
      again();
    })();
    asking = done;
    return done;
  }

  /** How the model stands, for a page beside the chat that shows it too: the look on its way, or a new one. */
  const ask = () => (asking || look()).then(() => answered);

  /** What Settings or the first set-up has just been told: known here without a look of its own. */
  function told(got) {
    if (doing || !got) return;
    round += 1; // a look on its way was asked before this
    if (cut) cut.abort();
    asking = null;
    answered = got;
    set(known(got));
    again();
  }

  /** The button was pressed: what CloseDesk answers is shown at once, and so is that it didn't work. */
  async function act(id) {
    if (doing) return;
    round += 1; // a look on its way was asked before this
    if (cut) cut.abort();
    asking = null;
    clearTimeout(timer);
    doing = true;
    problem = "";
    changed();
    const offered = now && now.suggested && now.suggested.name; // a yes is to the model the page showed
    const stop = new AbortController();
    const late = setTimeout(() => stop.abort(), GIVE_UP_DOING_MS);
    let failed = "";
    try {
      const got = await postJSON(ADDRESS, id === "download" && offered ? { do: id, name: offered } : { do: id }, { signal: stop.signal });
      answered = got;
      set(known(got));
    } catch (error) {
      if (unanswered(error)) answered = null;
      if (unanswered(error)) set({ state: "unanswered" });
      failed = unanswered(error) ? "That didn't reach CloseDesk. Try again once it answers." : inSentence(error, (why) => `That didn't work: ${why}`);
    }
    clearTimeout(late);
    doing = false;
    problem = failed;
    changed();
    if (failed) look();
    else again();
  }

  return { look, ask, act, told, soon: again, now: () => now, answered: () => answered, doing: () => doing, problem: () => problem };
}

/* What is connected (mail, calendar, local model), one line each: the side bar's rows and the top of Settings. The
   lines come with the state of the workspace (connections.py). Where CloseDesk can also say more about the model or
   Outlook as it happens (/api/setup/model, /api/setup/outlook), what it says there takes the line's place. */

import { h, icon } from "./dom.js";

const ICONS = { mail: "mail", calendar: "calendar", model: "chat" };
export const SECTION = { mail: "/app/settings#set-outlook", calendar: "/app/settings#set-calendar", model: "/app/settings#set-model" };

// What /api/setup/... calls a state, as a line's own: how it stands, and the word beside its name. (connections.py has
// the model's too, for the pages it draws.)
const MODEL = {
  off: ["off", "Off"], not_installed: ["off", "Off"], never_opened: ["off", "Off"], closed: ["off", "Off"], no_model: ["off", "No model yet"],
  starting: ["busy", "Starting…"], downloading: ["busy", "Downloading…"], loading: ["busy", "Loading…"],
  ready: ["on", "On"], elsewhere: ["on", "On"], blocked: ["trouble", "Needs a look"], failed: ["trouble", "Needs a look"],
};
const OUTLOOK = {
  connected: ["on", "Connected"], reading: ["busy", "Reading…"], closed: ["off", "Outlook is closed"],
  blocked: ["trouble", "Needs a look"], failed: ["trouble", "Needs a look"],
};

/** ``line`` with what ``now`` (an answer of /api/setup/...) says in its place; ``states`` names the ones it knows. */
function told(line, now, states) {
  const [state, word] = (now && states[now.state]) || [];
  if (!state) return line;
  const percent = state === "busy" && typeof now.percent === "number" ? ` ${Math.round(now.percent)}%` : "";
  return { ...line, state, word: percent ? word.replace("…", percent) : word, said: now.said || line.said, action: now.action ? { id: "show", label: now.action.label } : null };
}

/** The model's line, from how it stands (model_ready.py): its button is the model's own. */
export function modelStands(line, now) {
  if (!now) return line;
  // One on another computer that doesn't answer isn't on, and a download waiting for its button isn't on its way.
  if (now.state === "elsewhere" && !now.model) return { ...told(line, { ...now, state: "closed" }, MODEL), action: null };
  if (now.state === "downloading" && now.action && now.action.id === "download") return { ...line, state: "off", word: "Paused", said: now.said, action: { id: "model", label: now.action.label } };
  const next = told(line, now, MODEL);
  return now.state === "off" ? { ...next, action: line.action } : { ...next, action: next.action && { ...next.action, id: "model" } };
}

/** The lines as they stand. ``more``: { model, outlook }, the answers of /api/setup/... that there are. */
export function standing(lines, more = {}) {
  const { model, outlook } = more;
  return (lines || []).map((line) => {
    if (line.id === "model") return modelStands(line, model);
    if (!outlook) return line;
    if (line.id === "mail") return told(line, outlook, OUTLOOK);
    const calendar = outlook.calendar;
    // A calendar that couldn't be read says so until it is: that it is turned on is no answer to that.
    if (!calendar || !calendar.said || line.state === "trouble") return line;
    return { ...line, said: calendar.said, ...(calendar.on ? { state: "on", word: "Connected", action: null } : {}) };
  });
}

/** Whether something is on its way (a model loading, mail being read), so that it is worth asking again soon. */
export const underWay = (lines) => lines.some((line) => line.state === "busy");

export const standingIcon = (line, size) => icon(line.state === "trouble" ? "alert" : ICONS[line.id], size);

/** The side bar's rows: a name, a word, and the way to that part of Settings. */
export function railLines(lines) {
  return lines.map((line) =>
    h(
      "a",
      { class: `rail-chip stand ${line.state}`, href: SECTION[line.id], dataset: { nav: "", stand: line.id }, title: line.said },
      standingIcon(line, 15),
      h("span", { class: "rail-label" }, line.label),
      h("span", { class: "rail-label stand-word" }, line.word)
    )
  );
}

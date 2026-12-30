/* What is connected (mail, calendar, local model), one line each: the side bar's rows and the top of Settings. The
   lines come with the state of the workspace (connections.py), those of Outlook in the words of its own state
   (outlook_state.py). Where CloseDesk can also say more about the model as it happens (/api/setup/model), what it says
   there takes the line's place. */

import { h, icon } from "./dom.js";

const ICONS = { mail: "mail", calendar: "calendar", model: "chat" };
export const SECTION = { mail: "/app/settings#set-outlook", calendar: "/app/settings#set-calendar", model: "/app/settings#set-model" };

// What /api/setup/... calls a state, as a line's own: how it stands, and the word beside its name.
const MODEL = {
  off: ["off", "Off"], not_installed: ["off", "Off"], never_opened: ["off", "Off"], closed: ["off", "Off"], no_model: ["off", "No model yet"],
  starting: ["busy", "Starting…"], downloading: ["busy", "Downloading…"], loading: ["busy", "Loading…"],
  ready: ["on", "On"], elsewhere: ["on", "On"], blocked: ["trouble", "Needs a look"], failed: ["trouble", "Needs a look"],
};

/** ``line`` with what ``now`` (an answer of /api/setup/...) says in its place; ``states`` names the ones it knows. */
function told(line, now, states) {
  const [state, word] = (now && states[now.state]) || [];
  if (!state) return line;
  const percent = state === "busy" && typeof now.percent === "number" ? ` ${Math.round(now.percent)}%` : "";
  return { ...line, state, word: percent ? word.replace("…", percent) : word, said: now.said || line.said, action: now.action ? { id: "show", label: now.action.label } : null };
}

/** The lines as they stand. ``more``: { model }, the answers of /api/setup/... that there are. */
export function standing(lines, more = {}) {
  return (lines || []).map((line) => (line.id === "model" ? told(line, more.model, MODEL) : line));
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

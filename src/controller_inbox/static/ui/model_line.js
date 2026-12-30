/* The line in Settings that says how the local model stands (model_ready.py), with its one button and the progress of a
   download. Both views draw it, each in its own markup, and this keeps it true in place: nothing around it is drawn
   again, and the keyboard stays where it was. The parts it looks for in ``box``:
   [data-model-said] the sentence, [data-model-do] the button, [data-model-wrong] why a press didn't work,
   [data-model-progress] around the bar (role=progressbar) and [data-model-percent] the same in words,
   [data-model-tried] the address that didn't answer, which stops being true once something does. */

import { getJSON, postJSON } from "./api.js";

const MOVING = new Set(["starting", "loading", "downloading"]); // asked about often, until it is over
const OFTEN = 1500;
const NOW_AND_THEN = 10000;
const NO_ANSWER = 30000; // a request nobody answers by then is asked again
const TONES = { ready: "on", failed: "error", blocked: "error", starting: "going", loading: "going", downloading: "going" };
// What the button says from the press until the answer.
const PRESSED = { start: "Starting…", again: "Trying again…", download: "Starting the download…", stop_download: "Stopping…", get: "Opening…" };

/** ``shown()``: whether the page with the line is still there. ``changed(view, before)`` is told each answer, and the
    one before it (null at first). Returns { start, view, running }: ``start`` asks now, and goes on asking. */
export function modelLine(box, { shown = () => true, changed = () => {} } = {}) {
  const part = (name) => box.querySelector(`[data-model-${name}]`);
  const said = part("said");
  const button = part("do");
  const wrong = part("wrong");
  const progress = part("progress");
  const bar = progress.querySelector("[role=progressbar]");
  let view = null;
  let timer = 0;
  let round = 0; // an answer asked for before the last press says nothing any more
  let asking = false;
  let pressing = false;

  const words = (node, text) => {
    if (node.textContent !== text) node.textContent = text; // the same words again would be read out again
  };

  function draw(next) {
    const before = view;
    view = next;
    // A download's figures change every moment: read out once, when it begins.
    said.setAttribute("aria-live", next.state === "downloading" && before && before.state === "downloading" ? "off" : "polite");
    words(said, next.said);
    for (const tone of ["on", "off", "error", "going"]) box.classList.toggle(tone, (TONES[next.state] || "off") === tone);
    box.dataset.state = next.state;
    if (next.action) {
      button.dataset.do = next.action.id;
      words(button, next.action.label);
      button.hidden = false;
    } else {
      const keys = document.activeElement === button;
      button.hidden = true;
      if (keys) said.focus({ preventScroll: true });
    }
    button.removeAttribute("aria-disabled");
    const loading = next.state === "downloading";
    const percent = loading && typeof next.percent === "number" ? Math.max(0, Math.min(100, Math.round(next.percent))) : null;
    progress.hidden = !loading;
    if (percent === null) for (const name of ["aria-valuenow", "aria-valuetext"]) bar.removeAttribute(name);
    else {
      bar.setAttribute("aria-valuenow", String(percent));
      bar.setAttribute("aria-valuetext", `${percent}% downloaded`);
    }
    bar.firstElementChild.style.width = `${percent || 0}%`;
    words(part("percent"), percent === null ? "" : `${percent}% downloaded`);
    const tried = part("tried");
    if (tried) tried.hidden = !["closed", "failed", "blocked", "elsewhere"].includes(next.state);
    if (before && before.state !== next.state) words(wrong, "");
    changed(next, before);
  }

  function later() {
    clearTimeout(timer);
    timer = setTimeout(ask, !view || MOVING.has(view.state) ? OFTEN : NOW_AND_THEN);
  }

  async function ask() {
    clearTimeout(timer);
    timer = 0;
    if (asking || pressing || document.hidden || !shown()) return;
    const mine = round;
    asking = true;
    let next = null;
    try {
      next = await getJSON("/api/setup/model", { signal: AbortSignal.timeout(NO_ANSWER) });
    } catch (error) {
      /* CloseDesk closed, or the connection lost: the line stays as it was, and it is asked again */
    }
    asking = false;
    if (pressing || !shown()) return;
    if (next && mine === round) draw(next);
    later();
  }

  // The second click of a double click, and Enter held down, are the same press: by then the button may say something else.
  button.addEventListener("keydown", (event) => event.repeat && event.key === "Enter" && event.preventDefault());
  button.addEventListener("click", async (event) => {
    if (pressing || event.detail > 1) return;
    pressing = true;
    round += 1;
    clearTimeout(timer);
    const what = button.dataset.do;
    const label = button.textContent;
    button.setAttribute("aria-disabled", "true"); // not disabled: the keyboard would lose its place
    button.textContent = PRESSED[what] || "One moment…";
    words(wrong, "");
    try {
      const next = await postJSON("/api/setup/model", what === "download" && view.suggested ? { do: what, name: view.suggested.name } : { do: what });
      pressing = false;
      draw(next);
    } catch (error) {
      pressing = false;
      button.textContent = label;
      button.removeAttribute("aria-disabled");
      words(wrong, error.message);
    }
    if (shown()) later();
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !timer) ask();
  });

  return { start: ask, view: () => view, running: () => Boolean(timer) || asking || pressing };
}

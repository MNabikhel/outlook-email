/* Ask CloseDesk, docked beside the reading pane. Answers stream in as newline-delimited JSON events
   (sources, warning, step, note, delta, revise, check, context, vision, more_time, step_back, reading, mode, waiting, error, done) from
   POST /chat, the same endpoint and events the classic chat uses. The question is about the open email unless you
   un-scope it. An answer is written to its end when the page is left; Stop ends it (waiting.js). A question that
   needs a model that isn't there yet has what was looked up, and its full answer takes that place later. */

import { h, icon, append, replace, toast, plural, reducedMotion, confirmAfterKeys, claim, release } from "./dom.js";
import { getJSON, inSentence, postJSON, postStream, unanswered } from "./api.js";
import { formatAnswer, mailHref, fileHref, lookedAt, chatWhen, dayWord } from "./format.js";
import { asked, firstToTell, markTold, questionId, stopWriting, tooLong, wasTold, watchAnswer } from "./waiting.js";
import { modelButton, modelDetails, modelDot, modelLine, notRunning, waitingLine, watchModel } from "./model_state.js";
import { vendorUrl } from "./vendor.js";
import { copyText, plainAnswer } from "./copy_answer.js";

const CHAT_KEY = "closedesk-chat-id";
const OPEN_KEY = "closedesk-ws-chat";
// The conversation something was just asked, answered or added in, and when: other windows showing it look again.
const NEWS_KEY = "closedesk-chat-news";
const HINT = "Enter to send · Shift+Enter for a new line";
const LOOK_AGAIN_MS = 2500;
// A question typed and not sent, this tab's: it is in the box again after the page is loaded again.
const TYPED_KEY = "closedesk-chat-typed";

const store = {
  get(key) {
    try {
      return localStorage.getItem(key);
    } catch (error) {
      return null;
    }
  },
  set(key, value) {
    try {
      if (value === null) localStorage.removeItem(key);
      else localStorage.setItem(key, value);
    } catch (error) {
      /* private mode */
    }
  },
};

export function createChat({ root, onToggle, visionRead, modelChanged, onModel }) {
  let chatId = store.get(CHAT_KEY);
  let turns = [];
  let loaded = false;
  let loading = null; // the load of the conversation on its way, if any
  let loadRound = 0; // a later load wins over an earlier one
  let busy = false;
  let controller = null;
  let put = ""; // "About <file>: ", put in the box by the file's own button
  let questionNo = ""; // the page's own number for the question being answered, to stop it by
  let live = null; // the conversation an answer is being written in: { id, title, turns, files }, kept while another is shown
  let files = []; // the files added to the conversation shown
  let missed = false; // something was asked or added in another window while this one was busy: look again after
  let lookTimer = 0;
  let scope = null; // { id, subject }
  let scopeOff = false;
  let model = { active: false, name: "" };
  let waitingAll = 0; // questions waiting for the model, in every conversation
  const letGo = new Set(); // the waiting questions "Don't wait" was pressed for

  const title = h("strong", { class: "chat-name" }, "Ask CloseDesk");
  const status = h("small", { class: "chat-status" });
  const historyBtn = h("button", { type: "button", class: "icon-btn", title: "Past conversations", "aria-label": "Past conversations", "aria-expanded": "false", onclick: () => toggleHistory() }, icon("history"));
  const head = h(
    "header",
    { class: "chat-head" },
    h("div", { class: "chat-title" }, title, status),
    h(
      "div",
      { class: "chat-tools" },
      historyBtn,
      h("button", { type: "button", class: "icon-btn", title: "New conversation", "aria-label": "New conversation", onclick: () => newChat() }, icon("plus")),
      h("button", { type: "button", class: "icon-btn", title: "Close (Esc)", "aria-label": "Close Ask CloseDesk", onclick: () => { close(); document.getElementById("chat-btn").focus(); } }, icon("x"))
    )
  );
  const log = h("div", { class: "chat-log", role: "log", "aria-live": "polite" });
  const historySearch = h("input", { type: "search", placeholder: "Search past conversations", "aria-label": "Search past conversations" });
  const historyList = h("ul", { class: "chat-history-list" });
  const history = h("div", { class: "chat-history", hidden: true }, h("div", { class: "chat-history-head" }, historySearch), historyList);
  const scopeBox = h("div", { class: "chat-scope" });
  const suggest = h("div", { class: "chat-suggest" });
  const input = h("textarea", { rows: "1", placeholder: "Ask about your mail…", "aria-label": "Your question" });
  const filesBox = h("ul", { class: "chat-files", hidden: true, "aria-label": "Files in this conversation" });
  const hint = h("p", { class: "chat-hint", role: "status" }, HINT);
  const send = h("button", { type: "submit", class: "chat-send", title: "Send (Enter)", "aria-label": "Send" }, icon("send"));
  const form = h("form", { class: "chat-form" }, input, send);
  const foot = h("div", { class: "chat-foot" }, scopeBox, suggest, filesBox, form, hint);
  const strip = modelStrip();
  replace(root, head, strip.el, h("div", { class: "chat-body" }, log, history), foot);

  /* ---------- Rendering ---------- */

  function sourcesEl(turn) {
    const sources = turn.sources || [];
    if (!sources.length) return null;
    return h(
      "details",
      { class: "msg-sources-all" },
      h("summary", null, lookedAt(sources)),
      h(
        "ul",
        null,
        sources.map((source) =>
          h(
            "li",
            null,
            h("a", { href: mailHref(source), dataset: source.chat ? {} : { nav: "" }, target: source.chat ? "_blank" : null }, `[${source.n}] ${source.subject}`),
            source.sender ? h("small", null, ` · ${source.sender}`) : null,
            source.vendor ? h("small", null, " · ", h("a", { href: vendorUrl(source.vendor.key), dataset: { nav: "" } }, `Vendor page: ${source.vendor.where}`)) : null,
            source.fraud ? h("span", { class: "chip chip-danger" }, "fraud check") : source.caution ? h("span", { class: "chip chip-warn" }, "Check before paying") : null
          )
        )
      )
    );
  }

  function stepsEl(turn) {
    const steps = turn.steps || [];
    const notes = turn.notes || [];
    if (!steps.length && !notes.length) return null;
    const items = [
      ...steps.map((step, index) =>
        h("li", { class: turn.pending && index === steps.length - 1 && !turn.text ? "now" : "" }, step)
      ),
      ...notes.map((note) => h("li", { class: "noted" }, `Noted: ${note}`)),
    ];
    // "Read as: which bills are due Friday?" stands above the answer when the steps are closed too.
    const read = steps.find((step) => step.startsWith("Read as: "));
    const label = `${read ? `${read} · ` : ""}${plural(steps.length, "step")}${notes.length ? `, noted ${notes.length}` : ""}`;
    const summary = h("summary", null, label);
    const box = h("details", { class: "msg-steps" }, summary, h("ol", { class: "timeline" }, items));
    // Open while it works and closed once the answer is there, unless the user opened or closed it: only their own
    // click is kept, as for the thinking below.
    box.open = turn.stepsOpen === undefined ? Boolean(turn.pending) : turn.stepsOpen;
    summary.addEventListener("click", () => (turn.stepsOpen = !box.open));
    return box;
  }

  /* The page reader at work on a scan before the answer (OvisOCR2 reading page 1 of 2), and afterwards which reading
     the answer used: the page reader's, or the older method (OCR, or a general model's vision beside it) and why. */
  function readingNowEl(now) {
    const done = Math.max(0, Math.min(1, ((Number(now.index) || 1) - 1) / (Number(now.of) || 1)));
    return h(
      "div",
      { class: "msg-reading running", role: "status" },
      h("span", { class: "reading-head" }, icon("eye", 14), h("b", null, `${now.reader} is reading`), h("span", { class: "reading-pulse", "aria-hidden": "true" })),
      h("span", { class: "reading-text" }, now.text),
      h("span", { class: "reading-bar", "aria-hidden": "true" }, h("i", { style: `width:${Math.round(done * 100)}%` }))
    );
  }

  /* While the model works on the question: what it reads and about how long that takes, with a bar that fills on
     that estimate; past it, "Taking longer than usual…" and a bar that keeps moving rather than one stuck full.
     Then "Writing the answer…" until the words arrive. */
  /* "…" after a line still going on, but not after one that ends in a full stop ("…with less text." stays so). */
  const going = (text) => (/[.…]$/.test(text) ? text : `${text}…`);

  function progressEl(turn) {
    const now = turn.progress;
    if (!now) return null;
    if (now.state === "writing") return h("span", { class: "typing" }, "Writing the answer…");
    if (now.state === "elsewhere")
      return h(
        "div",
        { class: "msg-elsewhere" },
        h("span", { class: "typing" }, "Still being answered. The answer shows here once it is written…"),
        h("button", { type: "button", class: "btn btn-sm", onclick: stopElsewhere }, icon("stop", 13), h("span", null, "Stop"))
      );
    if (now.state === "thinking") return turn.thinking && turn.thinking.text ? null : h("span", { class: "typing" }, "Thinking…");
    const elapsed = Math.max(0, (Date.now() - now.at) / 1000);
    const timed = Number(now.seconds) > 0;
    const late = timed && elapsed >= Number(now.seconds);
    const fill = timed && !late ? { style: `animation-duration:${Number(now.seconds)}s;animation-delay:-${elapsed.toFixed(2)}s` } : null;
    return h(
      "div",
      { class: `msg-progress${late ? " late" : ""}${timed ? "" : " untimed"}`, role: "status" },
      h("span", { class: "progress-text" }, going(now.text), !late && now.about ? h("span", { class: "progress-about" }, ` ${now.about}`) : null),
      h("span", { class: `progress-bar${timed && !late ? "" : " busy"}`, "aria-hidden": "true" }, h("i", fill))
    );
  }

  /* What is said when the model takes longer than it should, under whatever there is of the answer (waiting.js). */
  const waitingEl = (turn) => (turn.pending && turn.waiting ? h("p", { class: "msg-waiting", role: "status" }, turn.waiting) : null);

  /* A model that reasons before it answers: its reasoning as it streams, in a small box showing the last few lines,
     which closes when the answer starts and stays there as "Thought for 40 s" (click to read it). Model output:
     set as text, never as HTML. */
  function thinkingEl(turn) {
    const thought = turn.thinking;
    if (!thought || !thought.text) return null;
    const live = turn.pending && !thought.ended;
    const seconds = Math.max(1, Math.round(((thought.spent || 0) + (thought.ended || Date.now()) - thought.started) / 1000));
    const body = h("div", { class: "think-text" }, thought.text);
    const summary = h("summary", null, live ? "Thinking…" : `Thought for ${seconds} s`);
    const box = h("details", { class: `msg-thinking${live ? " live" : ""}` }, summary, body);
    box.open = thought.open === undefined ? live : thought.open;
    // Only the user's own click is kept: a box drawn open says so with a "toggle" a moment later, which can come
    // after the thinking ended and would open the box again at the next repaint.
    summary.addEventListener("click", () => (thought.open = !box.open));
    if (live) requestAnimationFrame(() => (body.scrollTop = body.scrollHeight));
    return box;
  }

  function readingEl(reading) {
    if (!reading || !reading.label) return null;
    if (reading.state === "vision")
      return h("p", { class: "msg-reading vision", title: reading.text }, icon("eye", 13), h("span", null, reading.label));
    return h("div", { class: "msg-reading fallback", role: "note" }, h("b", null, icon("alert", 13), h("span", null, reading.label)), h("span", null, reading.text));
  }

  /* An answer about a scanned file can offer to read its pages with the vision model too: a read of minutes runs
     as the background job, and when it finishes the question can be asked again with both readings. */
  function visionEl(turn) {
    const vision = turn.vision;
    if (!vision || turn.pending) return null;
    if (vision.state === "done") {
      // A file added to the conversation is read with the conversation; an email's file, about that email.
      const about = String(vision.email_id || "").startsWith("chat-") ? undefined : vision.email_id;
      return h(
        "div",
        { class: "msg-vision" },
        h("p", null, vision.message),
        h("button", { type: "button", class: "btn btn-sm", onclick: () => ask(vision.question, about) }, icon("refresh", 14), h("span", null, "Ask again"))
      );
    }
    if (vision.state === "reading") return h("div", { class: "msg-vision" }, h("p", { class: "muted" }, vision.message));
    const read = async (event) => {
      if (!claim(event.currentTarget)) return;
      const result = visionRead ? await visionRead(vision.email_id, vision.n) : null;
      if (result && result.started) {
        vision.state = "reading";
        vision.message = `Reading ${plural(result.pages.length, "page")} of ${vision.file} with the vision model. Ask again when it's done.`;
      } else {
        vision.message = result ? result.message : "It didn't start. Try again in a moment.";
      }
      repaint(turn);
    };
    return h(
      "div",
      { class: "msg-vision" },
      h("p", null, vision.text),
      vision.message ? h("p", { class: "muted" }, vision.message) : null,
      h("button", { type: "button", class: "btn btn-sm", onclick: read }, icon("eye", 14), h("span", null, "Read with the vision model"))
    );
  }

  /* The model ran out of time: how long it was given and how long it likely needs (prefilled, in minutes). Save and
     ask again keeps that wait for the model and asks the same question again in this conversation. */
  const BUSY_AGAIN = "Another answer is being written. Once it is done, save and ask again.";

  function moreTimeEl(turn) {
    const offer = turn.more_time;
    if (!offer) return null;
    const minutes = h("input", { type: "number", class: "more-time-minutes", min: "2", max: "120", step: "1", inputmode: "numeric", value: String(offer.suggest || ""), "aria-label": "Minutes to wait" });
    const said = h("p", { class: `more-time-status${offer.failed ? " error" : ""}`, role: "status", "aria-live": "polite" }, offer.failed && offer.message ? icon("alert", 13) : null, offer.message || "");
    const button = h("button", { type: "submit", class: "btn btn-sm btn-primary", "aria-disabled": offer.saved ? "true" : null }, icon("refresh", 14), h("span", null, "Save and ask again"));
    const save = async (event) => {
      event.preventDefault();
      if (button.getAttribute("aria-disabled") === "true") return; // saved, or being saved
      if (busy) {
        // The chat asks one question at a time: nothing is saved, so the button still works once the answer is done.
        offer.failed = true;
        offer.message = BUSY_AGAIN;
        offer.suggest = minutes.value;
        repaint(turn);
        return;
      }
      claim(button);
      try {
        const reply = await postJSON("/chat/wait", { model: offer.model, minutes: minutes.value.trim() });
        offer.saved = true;
        offer.failed = false;
        offer.message = reply.message || "Saved.";
        offer.suggest = Number(minutes.value);
        repaint(turn);
        // The same question about the same email, or about all mail (null) if it was: not whatever is open now.
        ask(offer.question, offer.email_id || null);
      } catch (error) {
        offer.failed = true;
        offer.message = error.message;
        offer.suggest = minutes.value;
        repaint(turn);
      }
    };
    return h(
      "form",
      { class: "msg-more-time", novalidate: true, onsubmit: save },
      h("p", null, offer.text),
      h("div", { class: "more-time-row" }, h("label", null, minutes, h("span", null, "minutes")), button),
      said
    );
  }

  /* The model ran out of memory with the context CloseDesk gave it: nothing is reloaded until the user says so.
     Reload and ask again loads it with the smaller context offered and asks the same question again in this
     conversation; Keep as is puts the offer away and changes nothing. */
  function stepBackEl(turn) {
    const offer = turn.step_back;
    // Closed: answered before (reloaded, or kept as is), and saved so with the conversation.
    if (!offer || offer.dismissed || offer.closed || turn.pending) return null;
    const said = h("p", { class: `step-back-status${offer.failed ? " error" : ""}`, role: "status", "aria-live": "polite" }, offer.failed && offer.message ? icon("alert", 13) : null, offer.message || "");
    const reload = async (event) => {
      if (event.currentTarget.getAttribute("aria-disabled") === "true") return; // reloading already
      if (busy) {
        offer.failed = true;
        offer.message = "Another answer is being written. Once it is done, reload and ask again.";
        repaint(turn);
        return;
      }
      claim(event.currentTarget);
      offer.failed = false;
      offer.message = `Reloading ${offer.model} in LM Studio with ${Number(offer.size).toLocaleString("en-US")} tokens…`;
      repaint(turn);
      // No other question while it reloads: it would go to the model mid-reload, and this one wouldn't be asked again.
      busy = true;
      send.disabled = true;
      const free = () => {
        busy = false;
        send.disabled = false;
        hint.textContent = HINT;
      };
      try {
        const reply = await postJSON("/chat/step-back", { model: offer.model, size: offer.size, chat_id: chatId });
        offer.done = true;
        offer.message = reply.message || "Reloaded.";
        repaint(turn);
        free();
        // The same question about the same email, or about all mail (null) if it was: not whatever is open now.
        ask(offer.question, offer.email_id || null);
      } catch (error) {
        free();
        offer.failed = true;
        offer.message = error.message;
        repaint(turn);
      }
    };
    const keep = (event) => {
      if (event.currentTarget.getAttribute("aria-disabled") === "true") return;
      offer.dismissed = true;
      repaint(turn);
      // Kept for good: not offered again when the conversation is opened again.
      if (chatId) postJSON(`/chats/${encodeURIComponent(chatId)}/step-back-closed`, {}).catch(() => {});
    };
    const working = !offer.failed && Boolean(offer.message) && !offer.done;
    return h(
      "div",
      { class: "msg-step-back" },
      h("p", null, offer.text),
      offer.done
        ? null
        : h(
            "div",
            { class: "more-time-row" },
            h("button", { type: "button", class: "btn btn-sm btn-primary", "aria-disabled": working ? "true" : null, onclick: reload }, icon("refresh", 14), h("span", null, "Reload and ask again")),
            h("button", { type: "button", class: "btn btn-sm", "aria-disabled": working ? "true" : null, onclick: keep }, "Keep as is")
          ),
      said
    );
  }

  // A read finished (or stopped, or failed): the offers for that file say so. Nothing read: offer it again.
  window.addEventListener("closedesk:vision", (event) => {
    const done = event.detail || {};
    for (const turn of turns) {
      const vision = turn.vision;
      if (vision && vision.state !== "done" && vision.email_id === done.email_id && Number(vision.n) === Number(done.n)) {
        vision.state = done.pages ? "done" : "offered";
        vision.message = done.message;
        repaint(turn);
      }
    }
  });

  // Each turn's element, so one turn can be redrawn without rebuilding the log under an answer still streaming.
  const elements = new WeakMap();

  function repaint(turn) {
    const el = elements.get(turn);
    if (!el || !el.isConnected) return;
    // The keys stay on what they were on, though it is drawn again; when that is gone, they go to the question box.
    const at = el.contains(document.activeElement) ? document.activeElement : null;
    const name = (node) => node.getAttribute("href") || node.getAttribute("aria-label") || node.textContent;
    const wanted = at && name(at);
    turnEl(turn, el);
    if (!at || at.isConnected) return;
    const again = [...el.querySelectorAll(at.tagName)].find((node) => name(node) === wanted);
    (again || input).focus({ preventScroll: true });
  }

  /** The answer's checks, each marked by the server as a warning or not (answer_check.check_items): a correction made
   * has the tick, a figure to check before relying on it the warning sign, and the box is amber when any is a warning. */
  function checksEl(checks) {
    if (!checks || !checks.length) return null;
    const warned = checks.some((item) => item.warning);
    return h(
      "ul",
      { class: `msg-check${warned ? " warn" : ""}` },
      checks.map((item) => h("li", { class: item.warning ? "warn" : "ok" }, icon(item.warning ? "alert" : "ok", 13), h("span", null, item.text)))
    );
  }

  function turnEl(turn, el) {
    el = el || h("div");
    el.className = `msg ${turn.role === "user" ? "user" : "bot"}${turn.pending ? " pending" : ""}`;
    if (turn.role === "user") {
      replace(el, h("p", null, turn.text));
      return el;
    }
    const answer = h("div", { class: "msg-text" });
    const reading = turn.pending && !turn.text ? turn.readingNow : null;
    if (turn.text) answer.innerHTML = formatAnswer(turn.text, turn.sources); // escaped first, see format.js
    else if (!reading && turn.pending) {
      // Still working (an answer stopped before its first words has no working line: "Stopped." says it all).
      const steps = turn.steps || [];
      const working = progressEl(turn);
      const thinking = turn.thinking && turn.thinking.text && !turn.thinking.ended; // the box above says it
      if (!thinking) append(answer, working || h("span", { class: "typing" }, steps.length ? going(steps[steps.length - 1]) : "Thinking…"));
    }
    const cited = turn.mode === "model" && !turn.pending ? (turn.sources || []).filter((s) => turn.text.includes(`[${s.n}]`)) : [];
    replace(
      el,
      turn.warning ? h("p", { class: "msg-warn" }, icon("alert", 14), h("span", null, turn.warning)) : null,
      turn.note ? h("p", { class: "msg-note" }, turn.note) : null,
      reading ? readingNowEl(reading) : readingEl(turn.reading),
      stepsEl(turn),
      thinkingEl(turn),
      answer,
      waitingEl(turn),
      laterEl(turn),
      checksEl(turn.checks),
      turn.context ? h("p", { class: "msg-context" }, turn.context, " ", h("a", { href: "/app/settings", dataset: { nav: "" } }, "Settings")) : null,
      visionEl(turn),
      moreTimeEl(turn),
      stepBackEl(turn),
      cited.length
        ? h(
            "ul",
            { class: "msg-cited" },
            cited.map((s) =>
              h(
                "li",
                null,
                h("a", { class: "cite", href: mailHref(s), dataset: s.chat ? {} : { nav: "" } }, `[${s.n}] ${s.subject}`),
                (s.files || [])
                  .filter((file) => turn.text.toLowerCase().includes(file.name.toLowerCase()))
                  .map((file) => h("a", { class: "cite-file", href: fileHref(s, file, ""), target: "_blank", rel: "noopener" }, icon("file", 12), file.name))
              )
            )
          )
        : null,
      turn.stopped ? h("p", { class: "msg-stopped" }, "Stopped.") : null,
      turn.pending ? null : sourcesEl(turn),
      answerToolsEl(turn)
    );
    return el;
  }

  /* ---------- The local model, and the answers that wait for it ---------- */

  const theModel = watchModel({
    open: () => isOpen(),
    waits: () => waitingAll > 0 || waits(),
    changed: () => {
      renderStatus();
      for (const turn of turns) if (turn.later) drawLater(turn);
      if (onModel) onModel(theModel.now() && modelDot(theModel.now()));
    },
  });

  /** The line under the chat's name: where the model stands, one button, and more when it is opened. Its parts stay
   * the same elements, so the keys and what was opened stay as they were while it changes. */
  function modelStrip() {
    const dot = h("span", { class: "model-dot", "aria-hidden": "true" });
    const line = h("span", { class: "model-line" });
    const summary = h("summary", null, dot, line);
    const more = h("div", { class: "model-said" });
    const button = h("button", { type: "button", class: "btn btn-sm", hidden: true, onclick: () => theModel.act(button.dataset.do) });
    const link = h("a", { class: "btn btn-sm", dataset: { nav: "" }, hidden: true });
    const problem = h("p", { class: "model-problem", role: "alert" });
    const spoken = h("p", { class: "sr-only", role: "status" });
    const el = h("div", { class: "chat-model", hidden: true }, h("details", null, summary, more), button, link, problem, spoken);
    let before = "";

    function draw(now) {
      el.hidden = !now;
      if (!now) return;
      dot.className = `model-dot ${modelDot(now).dot}`;
      line.textContent = modelLine(now);
      replace(more, modelDetails(now).map((text) => h("p", null, text)));
      const next = modelButton(now);
      const keys = document.activeElement === button || document.activeElement === link;
      button.hidden = !next || Boolean(next.href);
      link.hidden = !next || !next.href;
      if (next) {
        const shown = next.href ? link : button;
        shown.textContent = next.label;
        if (next.href) link.href = next.href;
        else button.dataset.do = next.id;
      }
      if (theModel.doing()) button.setAttribute("aria-disabled", "true");
      else button.removeAttribute("aria-disabled");
      if (keys) (!button.hidden ? button : !link.hidden ? link : summary).focus({ preventScroll: true }); // the button may be gone
      problem.textContent = theModel.problem();
      const said = modelLine(now, { percent: false });
      if (before && before !== said) spoken.textContent = said; // not the first time, and not each percent
      before = said;
    }
    return { el, draw };
  }

  /** A saved turn as it is shown. ``later``: { id, state } while its full answer is still to come. */
  function fromSaved(turn) {
    const later = turn.waiting && typeof turn.waiting === "object" && !letGo.has(turn.waiting.id) ? turn.waiting : null;
    return { ...turn, pending: false, waiting: "", later };
  }

  /** A full answer is still to come in the conversation shown. */
  const waits = () => turns.some((turn) => turn.later && turn.later.state !== "over");

  const laterBoxes = new WeakMap();
  const lookedFor = new Set(); // the full answers this conversation was looked at again for

  /* Under the answer looked up: why there is no more yet, and that it comes by itself. */
  function laterEl(turn) {
    if (!turn.later) return null;
    const box = h("div", { class: "msg-later" });
    laterBoxes.set(turn, { box, as: "" });
    drawLater(turn);
    return box;
  }

  function drawLater(turn) {
    const kept = laterBoxes.get(turn);
    if (!kept) return;
    const { id, state } = turn.later;
    const now = theModel.now();
    const line = waitingLine(state, now);
    const next = state === "waiting" && notRunning(now) ? modelButton(now) : null;
    const doing = theModel.doing();
    const as = JSON.stringify([id, state, line, next, doing]);
    if (as === kept.as) return; // nothing else to say: what is being read or pressed stays
    kept.as = as;
    const held = kept.box.contains(document.activeElement) ? document.activeElement.textContent : "";
    replace(
      kept.box,
      h("p", null, line),
      h(
        "div",
        { class: "later-row" },
        next && next.href ? h("a", { class: "btn btn-sm", href: next.href, dataset: { nav: "" } }, next.label) : null,
        next && !next.href ? h("button", { type: "button", class: "btn btn-sm", "aria-disabled": doing ? "true" : null, onclick: () => theModel.act(next.id) }, next.label) : null,
        state === "over"
          ? h("button", { type: "button", class: "btn btn-sm", onclick: (event) => event.detail > 1 || askLater(turn) }, icon("refresh", 14), h("span", null, "Ask again"))
          : h("button", { type: "button", class: "btn btn-sm", onclick: (event) => dontWait(turn, event.currentTarget) }, "Don't wait")
      )
    );
    if (held) ([...kept.box.querySelectorAll(".btn")].find((each) => each.textContent === held) || input).focus({ preventScroll: true });
  }

  /** The question that waited too long, asked again: about the email it was about, when that is known. */
  function askLater(turn) {
    const question = turns[turns.indexOf(turn) - 1];
    if (question) ask(question.text, turn.later.email_id);
  }

  async function dontWait(turn, button) {
    if (!claim(button)) return;
    const id = chatId;
    const token = turn.later.id;
    try {
      const reply = await postJSON("/chat/waiting/stop", { id: token });
      if (reply && reply.stopped) {
        letGo.add(token);
        if (turn.later && turn.later.id === token) {
          turn.later = null;
          inPlace(() => repaint(turn));
        }
        news(id);
      }
    } catch (error) {
      release(button);
      return toast(inSentence(error, () => "CloseDesk is still waiting with this question. Try again in a moment."), { tone: "error" });
    }
    // Not stopped: its full answer was there already, or it was given up.
    if (id === chatId && loaded) await look(id);
    if (button.isConnected) release(button);
    theModel.soon();
  }

  /** Change something in the log, and leave what is being read where it is. */
  function inPlace(change) {
    const { top, bottom } = log.getBoundingClientRect();
    const at = (el) => el.getBoundingClientRect();
    const all = [...log.children];
    const mark = all.find((el) => at(el).top >= top && at(el).top < bottom) || all.find((el) => at(el).bottom > top);
    const was = mark && at(mark).top;
    change();
    if (mark && mark.isConnected) log.scrollTop += at(mark).top - was;
  }

  /** The saved turn that answers the same question as the one shown at ``i``: at the same place, or a little before
   * it when a question shown here never got to CloseDesk. */
  function savedFor(saved, i) {
    const now = turns[i];
    const same = (a, b) => Boolean(a && b) && a.role === "user" && b.role === "user" && a.text.trim() === b.text.trim();
    if (now.later) {
      const waiting = saved.turns.find((turn) => turn.waiting && turn.waiting.id === now.later.id);
      if (waiting) return waiting;
      for (let j = i; j > 0; j -= 1) if (saved.turns[j] && saved.turns[j].role === "assistant" && same(saved.turns[j - 1], turns[i - 1])) return saved.turns[j];
      return null;
    }
    // Nothing waits here, but it does in the saved one: asked for in another window.
    const there = saved.turns[i];
    return there && there.role === "assistant" && (there.waiting || (there.late && !now.late)) && same(saved.turns[i - 1], turns[i - 1]) ? there : null;
  }

  /** Put what became of the waiting answers in their place, one by one: the rest of the conversation, an answer being
   * written below included, isn't drawn again. */
  function takeLater(saved) {
    turns.forEach((turn, i) => {
      if (turn.role !== "assistant" || turn.pending) return;
      const there = savedFor(saved, i);
      if (!there) return;
      const next = fromSaved(there);
      const was = turn.later;
      const hidden = there.mode === "safety" && turn.mode !== "safety"; // what it drew on is held since
      if (next.later && was && next.later.id === was.id && !hidden) {
        if (next.later.state !== was.state) {
          turn.later = { ...was, ...next.later };
          inPlace(() => drawLater(turn));
        }
        return;
      }
      if (!next.later && !was && !next.late) return;
      for (const key of Object.keys(turn)) delete turn[key];
      Object.assign(turn, next);
      inPlace(() => repaint(turn));
      if (was && !next.later && isOpen() && !document.hidden) markTold(was.id); // seen here: no window says it came
    });
  }

  /** What /api/state says of the waiting questions: a full answer that came where nobody saw it is said, once. */
  function tellAnswered(chat) {
    const { waiting = 0, answered = [] } = chat || {};
    waitingAll = waiting;
    theModel.soon();
    if (document.hidden) return; // nobody would see it: said when the page is looked at again
    for (const item of answered) {
      if (wasTold(item.id)) continue;
      if (isOpen() && item.chat_id === chatId) {
        if (!loaded) return;
        if (!turns.some((turn) => turn.late === item.id) && !lookedFor.has(item.id)) {
          lookedFor.add(item.id); // once: its conversation may have been changed since
          return void look(chatId);
        }
        markTold(item.id);
        continue;
      }
      // One at a time, and never in the place of an Undo: the next look around says it.
      if (document.querySelector("#toasts .toast-action")) return;
      firstToTell(item.id).then((first) => {
        if (!first) return;
        const question = (item.question || "").replace(/\s+/g, " ").trim();
        const cut = question.length > 60 ? `${question.slice(0, 59).trimEnd()}…` : question;
        toast(`Your question has its full answer: ${cut}`, { action: "Show", onAction: () => showAnswer(item), ms: 12000 });
      });
      return;
    }
  }

  /** Open the chat at a full answer: its question at the top, the keys on the answer. */
  async function showAnswer(item) {
    closeHistory();
    if (item.chat_id !== chatId) load(item.chat_id);
    open(false);
    await ready();
    if (item.chat_id === chatId && turns.some((turn) => turn.later && turn.later.id === item.id)) await look(chatId);
    if (!isOpen()) return;
    const asks = (i) => i > 0 && turns[i - 1].text.trim() === (item.question || "").trim();
    const last = (fits) => turns.reduce((at, turn, i) => (fits(turn, i) ? i : at), -1);
    let at = -1;
    if (item.chat_id === chatId) {
      at = last((turn) => turn.late === item.id);
      if (at < 0) at = last((turn, i) => turn.late && asks(i));
      if (at < 0) at = last((turn, i) => turn.role === "assistant" && asks(i));
    }
    const el = at < 0 ? null : elements.get(turns[at]);
    if (!el || !el.isConnected) return input.focus({ preventScroll: true }); // the conversation was deleted since
    const first = elements.get(turns[at - 1]) || el;
    log.scrollTop += first.getBoundingClientRect().top - log.getBoundingClientRect().top - 14;
    el.tabIndex = -1;
    el.focus({ preventScroll: true });
  }

  /* ---------- Under a finished answer: Copy and Try again ---------- */

  /** The question an answer is to, and the email it was about ("" for all mail): kept with a saved conversation too.
   * Null when that isn't known (a conversation from an older version): then it isn't asked again about another one. */
  function askedFor(turn) {
    const question = turns[turns.indexOf(turn) - 1];
    return question && question.role === "user" && question.email_id !== undefined ? question : null;
  }

  function answerToolsEl(turn) {
    if (turn.pending || turn.unasked) return null;
    const question = askedFor(turn);
    if (!turn.text && !question) return null;
    const said = h("span", { class: "msg-tools-said", role: "status" }, turn.againSaid || "");
    const copy = async (event) => {
      const button = event.currentTarget;
      const done = await copyText(plainAnswer(turn.text, turn.warning));
      button.textContent = done ? "Copied" : "Couldn't copy: select the words instead";
      setTimeout(() => (button.textContent = "Copy"), 2000);
    };
    const again = () => {
      if (busy) {
        // One question at a time, as for "Save and ask again": it can be pressed again once that answer is done.
        said.textContent = turn.againSaid = "Another answer is being written. Once it is done, try again.";
        return;
      }
      turn.againSaid = "";
      said.textContent = "";
      // About the same email, or about all mail (null) if it was: not whatever is open now.
      ask(question.text, question.email_id || null);
      input.focus({ preventScroll: true });
    };
    return h(
      "div",
      { class: "msg-tools" },
      turn.text ? h("button", { type: "button", class: "msg-tool", onclick: copy }, "Copy") : null,
      question && !turn.later ? h("button", { type: "button", class: "msg-tool", onclick: again }, "Try again") : null,
      said
    );
  }

  const nearBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 80;

  function renderLog(problem = "") {
    renderFiles();
    if (problem) return replace(log, h("div", { class: "chat-empty" }, h("p", null, problem)));
    if (!turns.length) {
      replace(
        log,
        h(
          "div",
          { class: "chat-empty" },
          h("p", { class: "chat-empty-title" }, "Ask about your mail, files and bills."),
          h("p", null, "It works on every page: press ", h("kbd", null, "c"), " to open it.")
        )
      );
      return;
    }
    let day = ""; // a line says the day above the first question of each
    replace(
      log,
      turns.flatMap((turn) => {
        const el = turnEl(turn);
        elements.set(turn, el);
        if (turn.role !== "user" || !turn.at || dayWord(turn.at) === day) return [el];
        day = dayWord(turn.at);
        return [h("p", { class: "msg-day", dataset: { at: turn.at } }, chatWhen(turn.at)), el];
      })
    );
    log.scrollTop = log.scrollHeight;
  }

  /** The page is left open over midnight: "Today" above yesterday's question becomes "Yesterday". */
  function sayDays() {
    for (const line of log.querySelectorAll(".msg-day")) {
      const said = chatWhen(line.dataset.at);
      if (line.textContent !== said) line.textContent = said;
    }
  }

  function renderScope() {
    const current = scope && !scopeOff ? scope : null;
    replace(
      scopeBox,
      current
        ? h(
            "span",
            { class: "scope-chip", title: "Questions are about this email" },
            icon("mail", 13),
            h("span", { class: "scope-text" }, current.subject || "(no subject)"),
            h("button", { type: "button", "aria-label": "Ask about all mail instead", title: "Ask about all mail instead", onclick: () => { scopeOff = true; renderScope(); } }, icon("x", 12))
          )
        : h("span", { class: "scope-all" }, "Asking about all your mail")
    );
    drawStarters(current);
    input.placeholder = current ? "Ask about this email…" : "Ask about your mail…";
  }

  /* ---------- First questions ---------- */

  // Shown until CloseDesk has said which fit the page and the mail (starters.py), and when it doesn't.
  const ALWAYS = [["What's urgent today?", "What's urgent today?"], ["Needs a reply", "What needs a reply from me?"], ["Approvals", "Anything waiting for my approval?"]];
  const ALWAYS_EMAIL = [["Summarize this email", "Summarize this email and its attachments"], ["What does it need from me?", "What does this email need from me?"]];
  let startersFor = null; // the page or email the questions shown are for
  let startersRound = 0;

  function showStarters(asks) {
    // Drawn again only when they differ, and the keys stay on the one they were on.
    if ([...suggest.children].map((button) => button.textContent).join("\n") === asks.map(([label]) => label).join("\n")) return;
    const held = suggest.contains(document.activeElement);
    const was = held && document.activeElement.textContent;
    replace(
      suggest,
      asks.map(([label, question]) => h("button", { type: "button", class: "chip-btn", onclick: () => ask(question) }, label))
    );
    if (held) ([...suggest.children].find((button) => button.textContent === was) || suggest.firstElementChild || input).focus({ preventScroll: true });
  }

  /** The questions for the email in scope, or else the page on screen; asked for only while the chat is open. */
  async function drawStarters(email) {
    const view = location.pathname.split("/")[2] || "today";
    const place = email ? `email ${email.id}` : `page ${view}`;
    if (place !== startersFor) showStarters(email ? ALWAYS_EMAIL : ALWAYS);
    startersFor = place;
    const mine = ++startersRound;
    if (root.hidden) return;
    try {
      const found = await getJSON(`/api/chat/starters?view=${encodeURIComponent(view)}&email_id=${encodeURIComponent(email ? email.id : "")}`);
      if (mine === startersRound && found.length) showStarters(found.map((each) => [each.label, each.question]));
    } catch (error) {
      /* those shown stay */
    }
  }

  /* The files added to this conversation (in the classic chat): every answer here reads them, so they are named. */
  // Files taken out of a conversation while this page is open, each with the word its Undo asks with.
  let takenOut = [];

  function renderFiles() {
    const gone = takenOut.filter((each) => each.id === chatId && !files.some((file) => file.name === each.name));
    filesBox.hidden = !files.length && !gone.length;
    replace(
      filesBox,
      [...files.map((file) =>
        h(
          "li",
          { class: file.text ? "" : "no-text", title: file.text ? null : "No readable text found" },
          icon("file", 13),
          h("a", { href: file.href, target: "_blank", rel: "noopener" }, file.name),
          h("button", { type: "button", title: "Remove from this conversation", "aria-label": `Remove ${file.name}`, onclick: () => removeFile(file) }, icon("x", 12))
        )
      ),
      ...gone.map((each) =>
        h("li", { class: "removed" }, `Removed ${each.name}`, h("button", { type: "button", class: "file-back", "aria-label": `Undo removing ${each.name}`, dataset: { undo: each.undo }, onclick: (event) => event.detail > 1 || putFileBack(each) }, "Undo"))
      )]
    );
  }

  /* Answers link to a file by its place in the list, which changed. */
  function renumber(list, id, now) {
    for (const turn of list)
      for (const source of turn.sources || [])
        if (source.id === `chat-${id}`) for (const file of source.files || []) file.n = now.find((each) => each.name === file.name)?.n || 0;
  }

  async function removeFile(file) {
    const id = chatId;
    try {
      const reply = await postJSON(`/chats/${encodeURIComponent(id)}/files/${Number(file.n)}/delete`);
      takenOut.push({ id, name: file.name, undo: reply.undo });
      if (id !== chatId) return;
      filesChanged(id, reply.files || []);
      // The × went with the file: the keys go to its Undo.
      if (!document.activeElement || document.activeElement === document.body) filesBox.querySelector(`[data-undo="${reply.undo}"]`)?.focus();
    } catch (error) {
      toast(inSentence(error, () => "That file couldn't be removed."), { tone: "error" });
    }
  }

  async function putFileBack(gone) {
    try {
      const reply = await postJSON(`/chats/${encodeURIComponent(gone.id)}/files/restore`, { undo: gone.undo });
      takenOut = takenOut.filter((each) => each !== gone);
      if (gone.id !== chatId) return;
      filesChanged(gone.id, reply.files || []);
      filesBox.querySelector(`[aria-label="Remove ${CSS.escape(gone.name)}"]`)?.focus();
    } catch (error) {
      toast(inSentence(error, () => "That file couldn't be put back."), { tone: "error" });
    }
  }

  function filesChanged(id, now) {
    files = now;
    renumber(turns, id, files);
    renderLog();
    if (live && live.turns === turns) live.files = files;
    renderFiles();
    news(id);
  }

  function renderStatus() {
    const now = theModel.now();
    strip.draw(now);
    status.hidden = Boolean(now); // the line below the name says it
    status.textContent = model.active ? `Answers from ${model.name} ${model.where || "on this computer"}` : "No local model: answers come from looking things up";
  }

  function setBusy(value) {
    busy = value;
    replace(send, icon(value ? "stop" : "send"));
    send.title = value ? "Stop" : "Send (Enter)";
    send.setAttribute("aria-label", value ? "Stop answering" : "Send");
    send.classList.toggle("stop", value);
    root.classList.toggle("busy", value);
    hint.textContent = HINT;
    sayTooLong();
  }

  /** Enter while an answer is written: the question stays in the box, and the line below it says why. */
  function notYet() {
    const why = send.disabled ? "the model is being reloaded" : live && live.turns !== turns ? "an answer in another conversation is still being written" : "the answer above is still being written";
    hint.textContent = `Not sent yet: ${why}. Press Enter again once it is done${send.disabled ? "" : ", or Stop to end it"}.`;
  }

  /** Said below the box while the question is too long to be sent, until it isn't. */
  function sayTooLong() {
    const why = tooLong(input.value);
    if (why || hint.classList.contains("over")) hint.textContent = why || HINT;
    hint.classList.toggle("over", Boolean(why));
    return Boolean(why);
  }

  /* ---------- Conversations ---------- */

  /* Words typed and not sent belong to the conversation they were typed in ("" is a new one). The box shows the
     words of the conversation shown; the others wait here, in this tab only. */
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
      if (input.value.trim()) kept[boxOf || ""] = { text: input.value, about: put ? { lead: put } : null };
      else delete kept[boxOf || ""];
    });

  function takeOut() {
    const typed = drafts()[boxOf || ""];
    drafts((kept) => delete kept[boxOf || ""]);
    input.value = typed?.text || "";
    put = typed?.about?.lead || "";
    requestAnimationFrame(grow); // the box is as tall as the words in it
  }

  function boxFor(id) {
    if ((id || "") === (boxOf || "")) return;
    putAway();
    boxOf = id;
    takeOut();
  }

  /** A question that didn't get there goes back to its conversation's box, in front of what was typed since. */
  function giveBack(id, question) {
    const joined = (typed) => (typed?.trim() ? `${question}\n${typed}` : question);
    if ((id || "") !== (boxOf || "")) return drafts((kept) => (kept[id || ""] = { text: joined(kept[id || ""]?.text), about: null }));
    input.value = joined(input.value);
    grow();
  }

  /** ``same``: the conversation shown has only now got its number. */
  function remember(id, { same = false } = {}) {
    if (same) boxOf = id;
    else boxFor(id);
    chatId = id;
    store.set(CHAT_KEY, id || null);
  }

  /** Tell CloseDesk's other windows that conversation ``id`` has something new. */
  const news = (id) => id && store.set(NEWS_KEY, `${id} ${Date.now()}`);

  /** An answer to a saved conversation's last question is still being written: by another window, or by this page
   * before it was reloaded. */
  const stillAnswering = (saved) => Boolean(saved.answering && saved.turns.length && saved.turns[saved.turns.length - 1].role === "user");

  /** Put a saved conversation on screen. An answer still being written elsewhere has a line saying so, and the
   * conversation is looked at again until the answer is there. */
  function show(saved) {
    remember(saved.id);
    turns = saved.turns.map(fromSaved);
    files = saved.files || [];
    title.textContent = saved.title || "Ask CloseDesk";
    if (stillAnswering(saved)) turns.push({ role: "assistant", text: "", pending: true, elsewhere: true, progress: { state: "elsewhere" } });
    if (saved.answering || waits()) lookLater(saved.id, LOOK_AGAIN_MS);
    if (waits()) theModel.soon();
    if (!saved.answering && asked.get() === saved.id) asked.set(null); // the answer this tab asked for, before the page was loaded again
  }

  /** Stop the answer being written in the conversation shown, asked in another window or before the page was loaded
   * again. */
  async function stopElsewhere(event) {
    const button = event && event.currentTarget;
    if (button && !claim(button)) return;
    const keys = button && document.activeElement === button;
    const id = chatId;
    await stopWriting({ chatId: id });
    news(id);
    await look(id);
    // The conversation is drawn again: the keys go to its Stop while there is one, else to the question box.
    if (keys && document.activeElement === document.body) (log.querySelector(".msg-elsewhere button") || input).focus({ preventScroll: true });
  }

  function lookLater(id, wait) {
    clearTimeout(lookTimer);
    lookTimer = setTimeout(() => look(id), wait);
  }

  /** This page writes an answer in the conversation shown, or reloads the model for it: nothing is drawn over it. */
  const atWork = () => busy && (!live || live.turns === turns);

  /** Look at the conversation shown again, and draw it when something was added to it elsewhere. A full answer that
   * was waited for is put in its place, also while the next one is being written. */
  async function look(id) {
    const waited = waits();
    if (id !== chatId || (atWork() && !waited)) return;
    if (waited && !isOpen() && !turns.some((turn) => turn.elsewhere)) return; // looked at again when the chat is opened
    const mine = ++loadRound;
    clearTimeout(lookTimer);
    let saved = null;
    try {
      saved = await getJSON(`/chats/${encodeURIComponent(id)}`);
    } catch (error) {
      if (mine === loadRound && (unanswered(error) || (waited && error.status !== 404))) lookLater(id, LOOK_AGAIN_MS * 4);
      return;
    }
    if (mine !== loadRound || id !== chatId) return;
    if (waited) takeLater(saved);
    if (atWork()) {
      if (waits()) lookLater(id, LOOK_AGAIN_MS);
      return;
    }
    const own = turns.filter((turn) => !turn.elsewhere).length;
    const same = own === saved.turns.length && files.length === saved.files.length && stillAnswering(saved) === own < turns.length;
    if (same && saved.answering) return lookLater(id, LOOK_AGAIN_MS); // nothing new yet
    // What waited is in its place already. More here than saved: a question that didn't get there, and says so.
    if (waited && (same || own > saved.turns.length)) return waits() ? lookLater(id, LOOK_AGAIN_MS) : undefined;
    const top = nearBottom() ? null : log.scrollTop;
    // "Not sent yet: the answer above is still being written": not any more.
    if (!stillAnswering(saved) && turns.some((turn) => turn.elsewhere)) hint.textContent = HINT;
    show(saved);
    renderLog();
    if (top !== null) log.scrollTop = top;
  }

  /** Show conversation ``id``. The one an answer is being written in is put back as it stands, the answer still
   * coming; another leaves that answer going on behind it. */
  function load(id) {
    const mine = ++loadRound;
    clearTimeout(lookTimer);
    boxFor(id); // at once: what is typed while it loads is this conversation's
    loaded = false;
    const done = (async () => {
      let problem = "";
      if (!id) {
        turns = [];
        files = [];
        title.textContent = "Ask CloseDesk";
      } else if (live && live.id === id) {
        turns = live.turns;
        files = live.files;
        remember(id);
        title.textContent = live.title;
        if (waits()) lookLater(id, 0);
      } else {
        try {
          const saved = await getJSON(`/chats/${encodeURIComponent(id)}`);
          if (mine !== loadRound) return;
          show(saved);
        } catch (error) {
          if (mine !== loadRound) return;
          // Only a conversation that is gone is forgotten: when CloseDesk isn't answering, it is still there.
          if (unanswered(error)) problem = error.message;
          remember(problem ? id : null);
          missed = Boolean(problem);
          turns = [];
          files = [];
          title.textContent = "Ask CloseDesk";
        }
      }
      loaded = true;
      renderLog(problem);
    })();
    loading = done;
    done.finally(() => {
      if (loading === done) loading = null;
    });
    return done;
  }

  /** Wait for the conversation to be on screen: a question asked while it loads goes after its earlier turns. */
  async function ready() {
    while (!loaded) await (loading || load(chatId));
  }

  /** An empty conversation. The answer being written ends, unless ``keepAnswer``. */
  function newChat({ keepAnswer = false } = {}) {
    if (!keepAnswer) {
      stop();
      // Asked in this tab before its page was loaded again: ended too, or the new question would wait behind it.
      if (chatId && asked.get() === chatId && turns.some((turn) => turn.elsewhere)) stopWriting({ chatId });
      asked.set(null);
    }
    remember(null);
    closeHistory();
    load(null);
    input.focus();
  }

  /* ---------- Asking ---------- */

  /** The question waits in the box, with a line below it that says why. */
  function hold(question, why = "") {
    open();
    input.value = input.value.trim() ? `${input.value}\n${question}` : question;
    grow();
    if (why) hint.textContent = `Not sent yet. ${why}`;
    else notYet();
  }

  async function ask(question, emailId) {
    question = (question || "").trim();
    if (!question) return;
    if (busy) return hold(question); // asked from somewhere else in CloseDesk meanwhile (Quick find, an email)
    open(false);
    closeHistory();
    setBusy(true);
    await ready();
    if (turns.some((turn) => turn.elsewhere)) {
      // An answer another window asked for, or this one before it was loaded again: one at a time in a conversation.
      setBusy(false);
      await look(chatId);
      if (busy || turns.some((turn) => turn.elsewhere)) return hold(question);
      setBusy(true);
    }
    clearTimeout(lookTimer);
    // null: about all mail, whatever is open; none given: the email in scope.
    const about = emailId === null ? null : emailId || (scope && !scopeOff ? scope.id : null);
    turns.push({ role: "user", text: question, email_id: about || "", at: new Date().toISOString() });
    const answer = { role: "assistant", text: "", sources: [], steps: [], notes: [], pending: true };
    turns.push(answer);
    const talk = (live = { id: chatId, title: title.textContent, turns, files });
    if (waits()) lookLater(chatId, LOOK_AGAIN_MS); // an earlier question's full answer can come meanwhile
    const onScreen = () => talk.turns === turns; // not while another conversation is looked at: the answer goes on
    renderLog();
    let frame = 0;
    const paint = () => {
      if (frame || !onScreen()) return;
      const pinned = nearBottom();
      frame = requestAnimationFrame(() => {
        frame = 0;
        if (!onScreen()) return;
        repaint(answer);
        if (pinned) log.scrollTop = log.scrollHeight;
      });
    };
    controller = new AbortController();
    questionNo = questionId();
    const watch = watchAnswer(answer, paint);
    let refused = "";
    let taken = false; // CloseDesk has the question
    let failed = false;
    let lost = false; // the page is being left, or CloseDesk stopped: the answer may still be on its way
    try {
      await postStream(
        "/chat",
        { message: question, chat_id: chatId, email_id: about, ask: questionNo },
        (event) => {
          switch (event.type) {
            case "chat":
              taken = true;
              talk.id = event.id;
              asked.set(event.id);
              if (event.title) talk.title = event.title;
              if (onScreen()) {
                remember(event.id, { same: true });
                title.textContent = talk.title;
              }
              news(event.id);
              break;
            case "sources":
              answer.sources = event.sources || [];
              if (event.warning) answer.warning = event.warning;
              answer.mode = event.mode;
              // The line at the top says whether a model answers: this answer knows better.
              if (modelChanged && ["model", "lookup"].includes(event.mode) && (event.mode === "model") !== Boolean(model.active)) modelChanged();
              break;
            case "warning":
              answer.warning = event.text;
              break;
            case "step":
              answer.steps.push(event.text);
              break;
            case "note":
              answer.notes.push(event.text);
              break;
            case "delta":
              endThinking(answer);
              answer.text += event.text;
              break;
            case "revise":
              answer.text = event.text;
              break;
            case "check":
              answer.checks = event.items || [];
              break;
            case "context":
              answer.context = event.text;
              break;
            case "vision":
              answer.vision = { ...event, state: "offered", message: "" };
              break;
            case "more_time":
              answer.more_time = { ...event };
              break;
            case "step_back":
              answer.step_back = { ...event };
              break;
            case "thinking":
              startThinking(answer);
              answer.thinking.text += event.text || "";
              break;
            case "progress":
              // Writing, or reading again (asked again after the model stopped): the thinking so far has ended.
              if (event.state === "writing" || event.state === "reading") endThinking(answer);
              answer.progress = { ...event, at: Date.now() };
              break;
            case "reading":
              if (event.state === "running") answer.readingNow = event;
              else {
                if (event.label) answer.reading = event;
                answer.readingNow = null;
              }
              break;
            case "mode":
              answer.mode = event.mode;
              answer.note = event.note || "";
              break;
            case "waiting":
              answer.later = { id: event.id, state: "waiting", email_id: about };
              theModel.look();
              break;
            case "error":
              answer.text = (answer.text ? answer.text + "\n\n" : "") + event.text;
              break;
            default:
              return;
          }
          watch.event(event);
          paint();
        },
        { signal: controller.signal }
      );
    } catch (error) {
      lost = error.name !== "AbortError" && !(error.status > 0);
      failed = true;
      if (error.name === "AbortError") answer.stopped = true;
      // Another answer is being written (409), or the database could not take the question (503): nothing was asked.
      else if (error.status === 409 || error.status === 503) refused = error.message;
      else answer.text = (answer.text ? answer.text + "\n\n" : "") + inSentence(error, (why) => `Something went wrong (${why}). Try again.`);
    }
    // Stopped, out of time or failed while it still thought: the box closes and keeps how long it thought, rather
    // than count up to each later repaint.
    endThinking(answer);
    controller = null;
    watch.end();
    if (!lost) asked.set(null);
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    live = null;
    setBusy(false);
    answer.pending = false;
    if (refused) {
      talk.turns.splice(talk.turns.indexOf(answer) - 1, 2);
      if (onScreen()) renderLog();
      hold(question, refused);
      if (chatId) look(chatId);
      return;
    }
    if (failed && !taken) {
      answer.unasked = true; // the question is back in the box: nothing to copy or ask again
      giveBack(talk.id, question);
    }
    if (!answer.text && !answer.stopped && !answer.later) answer.text = "I didn't get an answer. Try asking another way.";
    news(talk.id);
    if (onScreen()) {
      const pinned = nearBottom();
      repaint(answer);
      if (pinned) log.scrollTop = log.scrollHeight;
      if (isOpen()) input.focus({ preventScroll: true });
    }
    if (missed && chatId) {
      missed = false;
      look(chatId);
    } else if (waits()) {
      lookLater(chatId, LOOK_AGAIN_MS);
      theModel.soon();
    }
  }

  /** End the answer being written: leaving the page or its stream alone doesn't. */
  function stop() {
    if (!controller) return;
    stopWriting({ ask: questionNo });
    controller.abort();
  }

  // The answer started: the thinking box closes, and says how long the model thought.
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

  function endThinking(answer) {
    if (answer.thinking && !answer.thinking.ended) {
      answer.thinking.ended = Date.now();
      answer.thinking.open = false;
    }
  }

  /* ---------- Past conversations ---------- */

  // The list from before shows while the new one is on its way: keys already on one of its buttons stay on that
  // button, or go to the search box when it isn't listed any more.
  function drawHistory(...rows) {
    const held = historyList.contains(document.activeElement) ? document.activeElement : null;
    const id = held?.closest(".chat-history-item")?.dataset.id;
    const at = held?.classList.contains("chat-history-open") ? 0 : 1;
    replace(historyList, ...rows);
    if (!held) return;
    const row = id && [...historyList.querySelectorAll(".chat-history-item")].find((item) => item.dataset.id === id);
    ((row && row.querySelectorAll("button")[at]) || historySearch).focus({ preventScroll: true });
  }

  async function showHistory(limit = 100) {
    const query = historySearch.value.trim();
    let saved = [];
    let total = 0;
    try {
      const got = await getJSON(`/chats?q=${encodeURIComponent(query)}&limit=${limit}`);
      saved = got.chats || [];
      total = got.total || 0;
    } catch (error) {
      const why = inSentence(error, (said) => `Past conversations couldn't be loaded (${said}).`);
      drawHistory(h("li", { class: "chat-history-empty", role: "status" }, why));
      return;
    }
    if (!saved.length) {
      drawHistory(h("li", { class: "chat-history-empty" }, query ? "No conversation mentions that." : "Your conversations will show up here."));
      return;
    }
    drawHistory(
      saved.map((item) =>
        h(
          "li",
          { class: `chat-history-item${item.id === chatId ? " current" : ""}`, dataset: { id: item.id } },
          h(
            "button",
            { type: "button", class: "chat-history-open", onclick: () => { closeHistory(); input.focus({ preventScroll: true }); load(item.id); } },
            h("b", null, item.title || "Files only"),
            h("small", null, `${chatWhen(item.updated_at)} · ${plural(item.questions, "question")}${item.files ? ` · ${plural(item.files, "file")}` : ""}`)
          ),
          h("button", { type: "button", class: "icon-btn", title: "Delete this conversation", "aria-label": `Delete conversation: ${item.title || "Files only"}`, onclick: () => remove(item.id) }, icon("x", 14))
        )
      ),
      total > saved.length
        ? h("li", { class: "chat-history-empty" }, `The newest ${saved.length} of ${total}. `, h("button", { type: "button", class: "btn btn-sm", onclick: () => showMore(limit) }, "Show more"))
        : null
    );
  }

  // A conversation deleted: the keys go to the one that took its place, else to the search box.
  function focusRow(at) {
    if (history.hidden) return;
    const rows = historyList.querySelectorAll(".chat-history-open");
    (rows[Math.min(Math.max(at, 0), rows.length - 1)] || historySearch).focus();
  }

  // The first conversation it brings has the focus, as the button pressed is gone.
  async function showMore(limit) {
    await showHistory(limit + 100);
    const next = historyList.querySelectorAll(".chat-history-open")[limit];
    if (next) next.focus();
  }

  async function remove(id) {
    if (!(await confirmAfterKeys("Delete this conversation and the files added to it?"))) return;
    try {
      await postJSON(`/chats/${encodeURIComponent(id)}/delete`);
    } catch (error) {
      // Not there any more (deleted in another window): it comes off this list too.
      if (error.status !== 404) return toast("That conversation couldn't be deleted.", { tone: "error" });
      toast("That conversation was already deleted.");
    }
    // An answer being written in another conversation goes on.
    const other = Boolean(live && live.id !== id);
    if (live && !other) stop();
    const at = [...historyList.querySelectorAll(".chat-history-item")].findIndex((row) => row.dataset.id === id);
    // Its words go with it.
    drafts((kept) => delete kept[id]);
    if (id === boxOf) {
      input.value = "";
      grow();
    }
    if (id === chatId) newChat({ keepAnswer: other });
    await showHistory();
    focusRow(at);
  }

  function toggleHistory() {
    history.hidden = !history.hidden;
    historyBtn.classList.toggle("on", !history.hidden);
    historyBtn.setAttribute("aria-expanded", String(!history.hidden));
    if (!history.hidden) {
      showHistory();
      historySearch.focus();
    }
  }

  function closeHistory() {
    if (history.hidden) return false;
    const inside = history.contains(document.activeElement);
    history.hidden = true;
    historyBtn.classList.remove("on");
    historyBtn.setAttribute("aria-expanded", "false");
    if (inside) historyBtn.focus(); // not left on something out of sight
    return true;
  }

  /* ---------- Open and close ---------- */

  function isOpen() {
    return !root.hidden;
  }

  function open(focus = true) {
    if (!loaded && !loading) load(chatId);
    if (root.hidden) {
      root.hidden = false;
      theModel.look();
      if (loaded && waits()) look(chatId);
      document.documentElement.dataset.chat = "open";
      store.set(OPEN_KEY, "open");
      if (!reducedMotion()) {
        root.classList.add("entering");
        setTimeout(() => root.classList.remove("entering"), 200);
      }
      onToggle(true);
      grow(); // out of sight, the box had no height to go by
      drawStarters(scope && !scopeOff ? scope : null);
    }
    if (focus) input.focus({ preventScroll: true });
  }

  function close() {
    if (root.hidden) return false;
    closeHistory();
    root.hidden = true;
    delete document.documentElement.dataset.chat;
    store.set(OPEN_KEY, null);
    onToggle(false);
    return true;
  }

  /* ---------- Wiring ---------- */

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    // Only a click on Stop stops an answer: Enter on the next question keeps the question, and the answer.
    if (busy) return event.submitter === send ? stop() : input.value.trim() ? notYet() : undefined;
    if (sayTooLong()) return;
    const question = input.value;
    input.value = "";
    grow();
    ask(question);
  });
  // Send is Stop once it is pressed: the second click of a double-click doesn't end the answer.
  send.addEventListener("click", (event) => event.detail > 1 && event.preventDefault());
  const grow = () => {
    input.style.height = "auto";
    if (!input.scrollHeight) return; // out of sight: the height it has by itself
    input.style.height = `${Math.min(input.scrollHeight, 160)}px`;
  };
  input.addEventListener("input", () => {
    grow();
    sayTooLong();
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  let searchTimer = 0;
  historySearch.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => showHistory(), 200);
  });
  // Another window (the classic pop-out or a second tab) switched conversations: follow it when idle. When it asked
  // something in this one, or its answer is there, look at the conversation again.
  window.addEventListener("storage", (event) => {
    if (event.key === CHAT_KEY && !busy && event.newValue !== chatId) {
      chatId = event.newValue;
      if (isOpen()) load(chatId);
      else loaded = false;
    }
    if (event.key === NEWS_KEY && event.newValue && event.newValue.split(" ")[0] === chatId) {
      if (atWork()) missed = true;
      else if (!isOpen()) loaded = false;
      else if (loaded) look(chatId);
    }
  });

  takeOut();
  window.addEventListener("pagehide", putAway);

  renderScope();
  renderStatus();
  if (document.documentElement.dataset.chat === "open") {
    root.hidden = false;
    load(chatId);
    onToggle(true); // its button says it's open
    drawStarters(null);
  }

  return {
    open,
    close,
    isOpen,
    toggle: () => (isOpen() ? close() : open()),
    ask,
    stop,
    closeHistory,
    busy: () => busy,
    setScope(email) {
      const next = email ? { id: email.id, subject: email.subject } : null;
      if ((next && next.id) !== (scope && scope.id)) scopeOff = false;
      scope = next;
      renderScope();
    },
    setModel(next) {
      model = next || model;
      renderStatus();
    },
    lookAtModel: () => theModel.look(),
    modelKnown: () => theModel.now() && { ...modelDot(theModel.now()), line: modelLine(theModel.now()) },
    tellAnswered,
    sayDays,
    /** ``text`` goes in front of what is typed already, in place of what was put there before. */
    prefill(text) {
      open();
      const typed = input.value.startsWith(put) ? input.value.slice(put.length) : input.value;
      put = text;
      input.value = text + typed.trimStart();
      grow();
      input.setSelectionRange(input.value.length, input.value.length);
    },
  };
}

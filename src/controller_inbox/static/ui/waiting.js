/* Waiting for an answer, in both chats (chat.js, and static/app.js through classic.js): what is said when the model
   takes longer than it should, why it does, how long it thought, and Stop; and which full answers that came later were
   said already. */

import { getJSON, postJSON } from "./api.js";

// The model has sent nothing for this long while it writes: said, rather than half a sentence left as it is.
const QUIET_MS = 15000;
const LOOK_AGAIN_MS = 5000;
// The steps of Process new mail in which the model reads mail: a question waits for the email it is on.
const READING_MAIL = ["reading", "summarizing", "linking"];
const LONGER = "Taking longer than usual…";
const MAIL_FIRST = "The model is also reading new mail; your answer comes after the email it is on.";

// The characters a question can have, with what is pasted into it (assistant.py's MAX_QUESTION).
const MAX_QUESTION = 4000;
/** What is said under a question too long to be sent, or "": it stays in the box whole, never cut without a word. */
export function tooLong(text) {
  const size = text.trim().length;
  if (size <= MAX_QUESTION) return "";
  const said = (n) => n.toLocaleString("en-US");
  return `Too long to send: this is ${said(size)} characters, and a question can have ${said(MAX_QUESTION)}. Take out ${said(size - MAX_QUESTION)}.`;
}

// The conversation this tab asked in, while its answer is written: kept over a page load, as the answer goes on.
const ASKED_KEY = "closedesk-chat-asked";
export const asked = {
  get() {
    try {
      return sessionStorage.getItem(ASKED_KEY);
    } catch (error) {
      return null;
    }
  },
  set(id) {
    try {
      if (id) sessionStorage.setItem(ASKED_KEY, id);
      else sessionStorage.removeItem(ASKED_KEY);
    } catch (error) {
      /* private mode: the answer still goes on, and the conversation has it */
    }
  },
};

/** The page's own number for a question, to stop it by before CloseDesk has said which conversation it is in. */
export const questionId = () => `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;

/** Stop the answer to this page's question ``ask``, or the one being written in conversation ``chatId``. */
export const stopWriting = ({ ask = "", chatId = "" }) => postJSON("/chat/stop", { ask, chat_id: chatId || "" }).catch(() => null);

/** Follows an answer being written: ``event`` with each event of its stream, ``end`` once it is over. ``answer.waiting``
    is the line to show under what there is so far ("" when all is well), and ``paint`` draws it. */
export function watchAnswer(answer, paint) {
  let timer = 0;
  let round = 0;
  const say = (text) => {
    if (answer.waiting === text) return;
    answer.waiting = text;
    paint();
  };
  const writing = () => Boolean(answer.text) || ["writing", "thinking"].includes((answer.progress || {}).state);

  async function late() {
    const mine = ++round;
    if (!answer.pending) return;
    // A step after the first words (the check of a draft) is reading again, whatever was written before.
    if (writing() && (answer.progress || {}).state !== "reading") {
      return say(`The model has paused${answer.waits ? `; waiting up to ${answer.waits}` : ""}.`);
    }
    const timed = Number((answer.progress || {}).seconds) > 0;
    if (!answer.waiting && timed) say(LONGER);
    let job = null;
    try {
      job = await getJSON("/process/status");
    } catch (error) {
      /* the line stays as it is */
    }
    if (mine !== round || !answer.pending) return;
    if (job) say(job.state === "running" && READING_MAIL.includes(job.stage) ? MAIL_FIRST : timed ? LONGER : "");
    timer = setTimeout(late, LOOK_AGAIN_MS);
  }

  return {
    event(event) {
      round += 1;
      clearTimeout(timer);
      answer.waiting = "";
      if (event.type === "progress" && event.waits) answer.waits = event.waits;
      const now = answer.progress || {};
      const reading = now.state === "reading" && Number(now.seconds) > 0;
      timer = setTimeout(late, reading ? Math.max(0, now.at + Number(now.seconds) * 1000 - Date.now()) + 50 : QUIET_MS);
    },
    end() {
      round += 1;
      clearTimeout(timer);
      answer.waiting = "";
    },
  };
}

/** The model thinks: a new box, or after it was asked again, the same box going on below a blank line. "Thought for
    N s" then counts the thinking of both, not the reading between. */
export function startThinking(answer) {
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

/** The thinking has ended: the box closes (the user can open it again) and keeps how long it took. */
export function endThinking(answer) {
  if (answer.thinking && !answer.thinking.ended) {
    answer.thinking.ended = Date.now();
    answer.thinking.open = false;
  }
}

// The full answers that came while the person was elsewhere, and were said or seen: once in all of the browser's windows.
const TOLD_KEY = "closedesk-chat-told";
const toldHere = new Set(); // no storage: once in this window
function toldList() {
  try {
    return JSON.parse(localStorage.getItem(TOLD_KEY)) || [];
  } catch (error) {
    return [];
  }
}

/* CloseDesk keeps a full answer as not told yet until a page says that it was, however long nobody looks and also over a
   restart. Said a moment later: a page left just then told nobody (forgetTold). */
const TOLD_AFTER_MS = 1600;
const saying = new Map();
const sayTold = (id) => postJSON("/chat/waiting/told", { id }).catch(() => null);
function sayToldSoon(id) {
  clearTimeout(saying.get(id));
  saying.set(id, setTimeout(() => (saying.delete(id), sayTold(id)), TOLD_AFTER_MS));
}

/** One of the browser's windows told it already, and CloseDesk hasn't heard. */
export function toldAlready(id) {
  if (!wasTold(id)) return false;
  if (!saying.has(id)) sayTold(id);
  return true;
}

/** Whether a good part of ``el`` can be seen in the chat's ``log``: an answer above it that changed was seen by nobody. */
export function inSight(log, el) {
  if (!el || !el.isConnected) return false;
  const seen = log.getBoundingClientRect();
  const at = el.getBoundingClientRect();
  return Math.min(seen.bottom, at.bottom) - Math.max(seen.top, at.top) >= Math.min(40, at.height);
}

const wasTold = (id) => toldHere.has(id) || toldList().includes(id);

export function markTold(id) {
  sayToldSoon(id);
  if (wasTold(id)) return;
  toldHere.add(id);
  try {
    localStorage.setItem(TOLD_KEY, JSON.stringify([...toldList(), id].slice(-100)));
  } catch (error) {
    /* private mode */
  }
}

/** It wasn't on screen long enough to be read: another page is to say it. */
export function forgetTold(id) {
  clearTimeout(saying.get(id));
  saying.delete(id);
  toldHere.delete(id);
  try {
    localStorage.setItem(TOLD_KEY, JSON.stringify(toldList().filter((each) => each !== id)));
  } catch (error) {
    /* private mode */
  }
}

/** True for the one window that is to say it: two may see the same answer at the same moment. */
export async function firstToTell(id) {
  const first = () => !wasTold(id) && (markTold(id), true);
  return navigator.locks ? navigator.locks.request(TOLD_KEY, first) : first();
}

/** What is said of a full answer that came while the person was elsewhere. */
export function answerCame({ question }) {
  const text = (question || "").replace(/\s+/g, " ").trim();
  return `Your question has its full answer: ${text.length > 60 ? `${text.slice(0, 59).trimEnd()}…` : text}`;
}

/** Where that answer is in its conversation's ``turns``: -1 when it isn't there any more. */
export function answerAt(turns, item) {
  const asks = (i) => i > 0 && turns[i - 1].text.trim() === (item.question || "").trim();
  const last = (fits) => turns.reduce((at, turn, i) => (fits(turn, i) ? i : at), -1);
  let at = last((turn) => turn.late === item.id);
  if (at < 0) at = last((turn, i) => turn.late && asks(i));
  if (at < 0) at = last((turn, i) => turn.role === "assistant" && asks(i));
  return at;
}

/** The saved turn that answers the same question as the one shown at ``i`` of ``turns``: at the same place, or a
    little before it when a question shown here never got to CloseDesk. */
export function savedFor(saved, turns, i) {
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

/** The place in the saved conversation of the question ``answer`` is to: one that didn't get there isn't in it. */
export function placeOf(turns, answer) {
  const at = turns.indexOf(answer) - 1;
  if (at < 0) return null;
  return turns.slice(0, at).filter((turn, n) => !turn.unasked && !(turns[n + 1] && turns[n + 1].unasked)).length;
}

/** Change something in the chat's ``log``, and leave what is being read where it is. */
export function keepPlace(log, change) {
  const { top, bottom } = log.getBoundingClientRect();
  const at = (el) => el.getBoundingClientRect();
  const all = [...log.children];
  const mark = all.find((el) => at(el).top >= top && at(el).top < bottom) || all.find((el) => at(el).bottom > top);
  const was = mark && at(mark).top;
  change();
  if (mark && mark.isConnected) log.scrollTop += at(mark).top - was;
}

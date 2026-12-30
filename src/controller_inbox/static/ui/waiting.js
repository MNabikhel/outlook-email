/* Waiting for an answer, in both chats (chat.js, and static/app.js through classic.js): what is said when the model
   takes longer than it should, why it does, and Stop; and which full answers that came later were said already. */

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

export const wasTold = (id) => toldHere.has(id) || toldList().includes(id);

export function markTold(id) {
  if (wasTold(id)) return;
  toldHere.add(id);
  try {
    localStorage.setItem(TOLD_KEY, JSON.stringify([...toldList(), id].slice(-100)));
  } catch (error) {
    /* private mode */
  }
}

/** True for the one window that is to say it: two may see the same answer at the same moment. */
export async function firstToTell(id) {
  const first = () => !wasTold(id) && (markTold(id), true);
  return navigator.locks ? navigator.locks.request(TOLD_KEY, first) : first();
}

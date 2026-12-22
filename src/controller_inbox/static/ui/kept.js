/* What was typed about an email and not saved yet (a reply, a correction, ticked cost codes, a note for the fraud log),
   and the page a file was left on. An email is drawn again when a task is ticked or a run has read it, and goes from the
   screen when a file or another email is opened: what was typed comes back from here. It is in the tab's own storage too,
   so loading the page again (after an update, say) loses nothing. It goes when it is saved, or with the tab; but a reply
   with words of yours in it (``typed``) stays until you close it, for a month: closing CloseDesk for the night isn't
   throwing it away. The classic pages keep theirs in the same places (static/app.js). */

const STORE = "closedesk-kept";
const REPLIES = "closedesk-replies"; // [["reply:<email>", { at, text, ... }]], the last typed in at the end
const REPLY_DAYS = 30;
const REPLIES_KEPT = 50;
let all = null;

function replies() {
  try {
    return new Map(JSON.parse(localStorage.getItem(REPLIES) || "[]").filter(([, one]) => Date.now() - one.at < REPLY_DAYS * 86400000));
  } catch (error) {
    return new Map();
  }
}

function keepReply(name, value) {
  const notes = replies();
  if (!notes.delete(name) && !value) return;
  if (value) notes.set(name, { ...value, at: Date.now() });
  try {
    localStorage.setItem(REPLIES, JSON.stringify([...notes].slice(-REPLIES_KEPT)));
  } catch (error) {
    /* kept with the tab only */
  }
}

function load() {
  if (all) return all;
  try {
    all = new Map(JSON.parse(sessionStorage.getItem(STORE) || "[]"));
  } catch (error) {
    all = new Map(); // no storage, or not ours: kept in memory only
  }
  return all;
}

/** What was kept of an email under this name, or null. A reply typed in another tab since is the newer one. */
export const kept = (emailId, name) => (name.endsWith("reply") ? replies().get(`${name}:${emailId}`) : null) ?? load().get(`${name}:${emailId}`) ?? null;

/** Keep this for the email, or forget it (null). */
export function keep(emailId, name, value) {
  const notes = load();
  if (value === null) notes.delete(`${name}:${emailId}`);
  else notes.set(`${name}:${emailId}`, value);
  try {
    sessionStorage.setItem(STORE, JSON.stringify([...notes]));
  } catch (error) {
    /* kept in memory only */
  }
  // Emptied, there are no words of yours left to stay.
  if (name.endsWith("reply") && (value === null || value.typed)) keepReply(`${name}:${emailId}`, value && (value.text.trim() || value.ask.trim()) ? value : null);
}

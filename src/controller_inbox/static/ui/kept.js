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

// The month-long copy of each reply as this tab last saw or wrote it: one that reads otherwise was written somewhere
// else, and isn't written over.
const seen = new Map();
const words = (one) => (one && (one.text.trim() || one.ask.trim()) ? JSON.stringify([one.text, one.ask]) : "");

/** A reply is put in its box: ``left`` is what it is filled with. */
export function saw(emailId, name, left) {
  seen.set(`${name}:${emailId}`, left?.apart ? null : words(replies().get(`${name}:${emailId}`)));
}

/** True when the reply kept for a month holds other words than this tab has seen, and than ``value``'s. */
function elsewhere(key, value) {
  const theirs = words(replies().get(key));
  return Boolean(theirs) && theirs !== seen.get(key) && theirs !== words(value);
}

/** This tab's reply takes the place of the one written elsewhere, which it has been told of. */
export function keepThisOne(emailId, name, value) {
  seen.set(`${name}:${emailId}`, words(replies().get(`${name}:${emailId}`)));
  return keep(emailId, name, value);
}

/** What was kept of an email under this name, or null. A reply typed in another tab since is the newer one, unless this
    tab's own was kept apart from it. */
export function kept(emailId, name) {
  const own = load().get(`${name}:${emailId}`);
  if (name.endsWith("reply") && !own?.apart) return replies().get(`${name}:${emailId}`) ?? own ?? null;
  return own ?? null;
}

/** The words typed about an email and not saved, each with what they were: for an email that is gone, so they can
    still be read and copied. A draft nobody typed in isn't one of them. */
export function typedAbout(emailId) {
  const tail = `:${emailId}`;
  const names = [...new Set([...load().keys(), ...replies().keys()])].filter((key) => key.endsWith(tail)).map((key) => key.slice(0, -tail.length));
  return names.flatMap((name) => {
    const one = kept(emailId, name);
    if (!one) return [];
    let fields = [];
    if (name.endsWith("reply") && one.typed) fields = [["Your reply", one.text], ["What you asked the reply to say", one.ask]];
    else if (name === "correction") fields = [["Why the category was wrong", one.reason]];
    else if (name === "fraud") fields = [["Note for the fraud log", one.note]];
    else if (name.startsWith("pay:")) fields = [["Who said OK", one.who], ["Note on a bill", one.reason]];
    return fields.filter(([, words]) => words && words.trim());
  });
}

/** Keep this for the email, or forget it (null). True when it is a reply kept in this tab only, as it was written
    somewhere else meanwhile. */
export function keep(emailId, name, value) {
  const notes = load();
  const key = `${name}:${emailId}`;
  const reply = name.endsWith("reply");
  const apart = reply && Boolean(value?.typed) && elsewhere(key, value);
  // Closed here: the other tab's words aren't thrown away with this tab's.
  const theirs = reply && value === null && elsewhere(key, null);
  if (value === null) notes.delete(key);
  else notes.set(key, apart ? { ...value, apart } : value);
  try {
    sessionStorage.setItem(STORE, JSON.stringify([...notes]));
  } catch (error) {
    /* kept in memory only */
  }
  // Emptied, there are no words of yours left to stay.
  if (reply && !apart && !theirs && (value === null || value.typed)) {
    seen.set(key, words(value));
    keepReply(key, words(value) ? value : null);
  }
  return apart;
}

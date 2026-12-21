/* What was typed about an email and not saved yet (a reply, a correction, ticked cost codes, a note for the fraud log),
   and the page a file was left on. An email is drawn again when a task is ticked or a run has read it, and goes from the
   screen when a file or another email is opened: what was typed comes back from here. It is in the tab's own storage too,
   so loading the page again (after an update, say) loses nothing. It goes when it is saved, or with the tab. */

const STORE = "closedesk-kept";
let all = null;

function load() {
  if (all) return all;
  try {
    all = new Map(JSON.parse(sessionStorage.getItem(STORE) || "[]"));
  } catch (error) {
    all = new Map(); // no storage, or not ours: kept in memory only
  }
  return all;
}

/** What was kept of an email under this name, or null. */
export const kept = (emailId, name) => load().get(`${name}:${emailId}`) ?? null;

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
}

/* Mail files dropped anywhere on the page, or picked with an "Add mail files" button ([data-action="add-mail-files"]):
   sent to CloseDesk, which saves them into the drop folder and reads them. Loaded by both UIs: the workspace (main.js)
   and the classic pages (classic.js), whose chat takes files dropped on it for itself.

   What a browser is handed depends on where the drag began. Files on the computer always come, and so do emails
   dragged from classic Outlook in Chrome and Edge. The new Outlook and Outlook on the web hand over no file: then the
   page says what to do instead. */

import { postFiles } from "./api.js";

// As mail_drop.py has them: said here before anything is sent.
const MAX_FILES = 500;
const MAX_ONE = 200e6;
const MAX_ALL = 1e9;

export const SAVE_FIRST =
  "No file came with that. In the new Outlook, right-click the email and choose Save as; on the web, choose Download. Then drop the saved file here, or click Add mail files.";
export const A_FOLDER = "A folder can't be added here. Open it, select the files in it and drop those.";

let takes = null; // who adds the files in place of ``send``: the first set-up, while it is on the page (setup.js)
let page = null; // what the page does with the outcome: { say(text, { wrong }), added(reply, text), ownDrop }
let cover = null;
let hideLater = 0;
let fromHere = false; // the drag began on this page: a picture or a link of its own

const carriesFiles = (event) => Array.from((event.dataTransfer && event.dataTransfer.types) || []).includes("Files");
const element = (event) => (event.target instanceof Element ? event.target : event.target && event.target.parentElement);
// Where a drop is somebody else's: the classic chat, a file box, and text dropped where one types.
function notOurs(event) {
  const at = element(event);
  if (!at || fromHere) return true;
  if (at.closest('input[type="file"]') || (page.ownDrop && at.closest(page.ownDrop))) return true;
  return !carriesFiles(event) && Boolean(at.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"]'));
}

function hide() {
  clearTimeout(hideLater);
  if (cover) cover.hidden = true;
}

function show() {
  if (!cover) {
    cover = document.createElement("div");
    cover.className = "mail-drop-cover";
    cover.setAttribute("aria-hidden", "true"); // the button does the same for the keys and a screen reader
    const words = document.createElement("strong");
    words.textContent = "Drop mail here";
    const more = document.createElement("span");
    more.textContent = "Saved emails, calendar files, zips and documents";
    cover.append(words, more);
    document.body.append(cover);
  }
  cover.hidden = false;
  // A drag that leaves the window, or is given up with Esc, isn't always told to the page: it only stops being heard of.
  clearTimeout(hideLater);
  hideLater = setTimeout(hide, 900);
}

/** The files of a drop, and whether folders were among them. Asked during the drop: afterwards the browser forgets. */
function filesOf(transfer) {
  let folders = 0;
  const files = [];
  const items = Array.from(transfer.items || []).filter((item) => item.kind === "file");
  for (const item of items) {
    const entry = item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
    if (entry && entry.isDirectory) folders += 1;
    else {
      const file = item.getAsFile();
      if (file) files.push(file);
    }
  }
  return { files: items.length ? files : Array.from(transfer.files || []), folders };
}

/** Why the file can't be added, or "": too big, or not to be read at all (one dragged out of another program may be gone
    again by now). */
export async function whyNot(file) {
  if (file.size > MAX_ONE) return `${file.name} wasn't added: it is over 200 MB.`;
  try {
    await file.slice(0, 1).arrayBuffer();
    return "";
  } catch (error) {
    return `${file.name} couldn't be read from where it is. Save it on this computer first, then add it.`;
  }
}

async function send(files, folders = 0) {
  if (takes && takes(files, folders)) return;
  const problems = folders ? [A_FOLDER] : [];
  if (!files.length) return page.say(problems[0] || SAVE_FIRST, { wrong: true });
  if (files.length > MAX_FILES || files.reduce((sum, file) => sum + file.size, 0) > MAX_ALL) {
    return page.say(`That is too much at once: add up to ${MAX_FILES} files and 1 GB at a time. Nothing was added.`, { wrong: true });
  }
  page.say(files.length === 1 ? "Adding 1 file…" : `Adding ${files.length} files…`, { busy: true });
  const body = new FormData();
  let sent = 0;
  for (const file of files) {
    const why = await whyNot(file);
    if (why) problems.push(why);
    else {
      body.append("files", file, file.name);
      sent += 1;
    }
  }
  try {
    const reply = sent ? await postFiles("/api/mail/drop", body) : { ok: false, message: "Nothing was added.", problems: [] };
    problems.push(...reply.problems);
    const shown = problems.slice(0, 3).join(" ") + (problems.length > 3 ? ` And ${problems.length - 3} more.` : "");
    const text = [reply.message, shown].filter(Boolean).join(" ");
    if (reply.ok) page.added(reply, text, { wrong: problems.length > 0 });
    else page.say(text, { wrong: true });
  } catch (error) {
    page.say(error.message, { wrong: true });
  }
}

/** While the first set-up is on the page, files dropped or picked go to it: ``take(files, folders)``, which says whether it
    took them. Returns how to end that. */
export function setUpTakes(take) {
  takes = take;
  return () => {
    if (takes === take) takes = null;
  };
}

/** The file chooser, as the Add mail files button opens it. */
export function chooseMail() {
  const input = document.createElement("input");
  input.type = "file";
  input.multiple = true;
  input.hidden = true;
  input.id = "add-mail-input";
  document.getElementById(input.id)?.remove();
  document.body.append(input); // Safari opens no chooser for one that isn't on the page
  input.addEventListener("change", () => {
    const files = Array.from(input.files);
    input.remove();
    if (files.length) send(files);
  });
  input.click();
}

/** ``does``: what this page does with the outcome (above). */
export function setUpMailDrop(does) {
  page = does;
  window.addEventListener("dragstart", () => (fromHere = true), true);
  window.addEventListener("dragend", () => (fromHere = false), true);
  window.addEventListener("dragover", (event) => {
    if (event.defaultPrevented || notOurs(event)) return hide();
    // Taken either way: refused, a file would open in place of CloseDesk, and mail without a file would do nothing.
    event.preventDefault();
    event.dataTransfer.dropEffect = event.dataTransfer.effectAllowed === "move" ? "move" : "copy";
    if (carriesFiles(event)) show();
  });
  window.addEventListener("dragleave", (event) => !event.relatedTarget && hide());
  window.addEventListener("drop", (event) => {
    hide();
    const theirs = event.defaultPrevented || notOurs(event);
    fromHere = false;
    if (theirs) return;
    event.preventDefault();
    const { files, folders } = filesOf(event.dataTransfer);
    send(files, folders);
  });
  document.addEventListener("click", (event) => {
    if (element(event)?.closest('[data-action="add-mail-files"]') && event.detail < 2) chooseMail();
  });
}

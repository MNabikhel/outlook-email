/* What the classic pages' chat (static/app.js, a plain script) uses from the workspace's modules, so an answer
   is formatted and its citations linked by the same code in both, and the answer's stream read the same way.
   Loaded as a module before app.js, which finds it as window.CloseDeskShared. Also what the CloseDesk window does
   with links that leave CloseDesk (in_window.js), as in the workspace. */

import { calendarHref, clockTime, fileHref, formatAnswer } from "./format.js";
import { getJSON, postStream } from "./api.js";
import { copyText, plainAnswer } from "./copy_answer.js";
import * as waiting from "./waiting.js";
import * as model from "./model_state.js";
import { confirmAfterKeys, icon, isTyping } from "./dom.js";
// In the CloseDesk window, what leaves CloseDesk opens where it would from a browser.
import { pageLoaded } from "./in_window.js";
import { setUpMailDrop } from "./drop_mail.js";

window.CloseDeskShared = { calendarHref, clockTime, fileHref, formatAnswer, postStream, confirmAfterKeys, isTyping, copyText, plainAnswer, ...waiting, ...model };
pageLoaded();

// Mail files dropped on a page, or picked with its button. Today shows how far reading them is, and what went wrong with
// some of them is said there; a page in use stays as it is.
if (document.querySelector(".shell")) {
  const SAID = "closedesk-mail-added";
  const box = document.getElementById("toast");
  let timer = 0;
  const say = (text, { wrong = false, busy = false } = {}) => {
    const words = document.createElement("span");
    words.textContent = words.title = text;
    box.replaceChildren(words);
    box.hidden = false;
    clearTimeout(timer);
    timer = setTimeout(() => (box.hidden = true), busy ? 120000 : wrong ? 15000 : 7000);
  };
  setUpMailDrop({
    ownDrop: "#chat",
    say,
    added(reply, text, { wrong }) {
      if (window.CloseDeskPage && window.CloseDeskPage.inUse()) return say(`${text} Today shows them.`, { wrong });
      try {
        if (wrong) sessionStorage.setItem(SAID, text);
      } catch (error) {
        return say(text, { wrong });
      }
      location.assign("/");
    },
  });
  try {
    const text = sessionStorage.getItem(SAID);
    sessionStorage.removeItem(SAID);
    if (text) say(text, { wrong: true });
  } catch (error) {
    /* nothing was kept */
  }
}

// Share the workspace icons. Navigation stays available if scripts are disabled.
for (const el of document.querySelectorAll("[data-icon]")) {
  el.prepend(icon(el.dataset.icon, 17));
}

const currentPage = document.querySelector(".rail nav a.on");
if (currentPage) currentPage.setAttribute("aria-current", "page");

const toggle = document.querySelector(".menu-toggle");
if (toggle) {
  const rail = toggle.closest(".rail");
  toggle.hidden = false;
  function expand(open) {
    toggle.setAttribute("aria-expanded", String(open));
    rail.classList.toggle("collapsed", !open);
  }
  expand(false);
  toggle.addEventListener("click", () => expand(rail.classList.contains("collapsed")));
  rail.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && toggle.offsetWidth && !rail.classList.contains("collapsed")) {
      expand(false);
      toggle.focus();
      event.stopPropagation();
    }
  });
}

// A workbook, Word document, deck, zip or TIFF as it looks, as on the workspace's Preview tab. Its text is folded away under it,
// and open again when the file can't be drawn.
const look = document.querySelector("[data-look]");
if (look) {
  const text = document.querySelector(".file-text");
  const { id, n } = look.dataset;
  const pages = look.dataset.look === "pages";
  const file = pages ? getJSON(`/api/mail/${encodeURIComponent(id)}/files/${n}`).then((data) => data.file) : { n };
  Promise.all([import("/static/ui/preview.js"), file]).then(([{ sheetPane, pagesPane }, known]) => {
    look.hidden = false;
    if (text && !location.hash) text.open = false;
    look.append((pages ? pagesPane : sheetPane)(id, known, () => text && (text.open = true), "download the original to see them"));
  });
}

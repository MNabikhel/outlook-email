/* What the classic pages' chat (static/app.js, a plain script) uses from the workspace's modules, so an answer
   is formatted and its citations linked by the same code in both, and the answer's stream read the same way.
   Loaded as a module before app.js, which finds it as window.CloseDeskShared. Also what the CloseDesk window does
   with links that leave CloseDesk (in_window.js), as in the workspace. */

import { clockTime, fileHref, formatAnswer } from "./format.js";
import { postStream } from "./api.js";
import { asked, questionId, stopWriting, tooLong, watchAnswer } from "./waiting.js";
import { icon, isTyping } from "./dom.js";
// In the CloseDesk window, what leaves CloseDesk opens where it would from a browser.
import { pageLoaded } from "./in_window.js";

window.CloseDeskShared = { clockTime, fileHref, formatAnswer, postStream, isTyping, asked, questionId, stopWriting, tooLong, watchAnswer };
pageLoaded();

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

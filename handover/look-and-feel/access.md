# Accessibility, both views (commit 55e0e4c, sample mailbox, own servers on 8140/8141, Chromium)
Paths are under src/controller_inbox/. "Lost" = document.activeElement is <body> after the key. Everything was seen by running it, except where marked *not tested*. The fixes are suggestions; none was tried.

## High
1. **Classic, every page: no way past the menu, and the place is lost after every Done.** The first control in the page is Tab stop 24 on /, /inbox, /bills, /settings and /attachments. Done, Undo, Later, Not a bill, Not fraud and Settings > Colors Save load the page again with focus on body. On /actions the first Done is Tab 28, and after pressing it the next Done is Tab 28 again: 28 presses a task.
   Fix: (a) a "Skip to the page" link and `<main id="main" tabindex="-1">` in place of `<div class="main">` (this also clears axe landmark-one-main and region); (b) extend the KEYS_AT memory, which already does this for holds and OKs, to the Done/Later/Not a bill forms: focus the next row's button. templates/base.html:29 (shell) and 76 (.main); static/app.js:1936-1960.
2. **Workspace, Bills: "Not a bill" can't be reached by keyboard after moving with the arrows.** It is drawn on the chosen row but its tabindex stays -1; Tab goes Mark done -> week tiles. The open email doesn't offer it either.
   Fix: set tabIndex on both `.item-done, .item-off`. ui/main.js:716-717.
3. **Workspace, held email: "This is fraud" goes blank under the mouse.** 1.14:1 light, 1.31:1 dark, same in both color-blind looks (picture: scratchpad/access/fraudhover.png). `.btn:hover` puts light grey behind the button's white (dark look: near-black) words.
   Fix: `.btn-danger:hover { background: var(--danger); filter: brightness(.92); }` ui/app.css:386.
4. **Workspace, email: Next / Previous email loses focus.** Enter on Next opens the next email, focus goes to body, and a second Enter does nothing. The person has to tab back each time.
   Fix: after the new email is drawn, focus the same-named button (keysIn already finds one by its label). ui/main.js:931-945 (setReader, `keys = same`), 1023 (step).

## Medium
5. **Workspace: focus lost on moving around or acting.** Each confirmed: g+letter from the list or a page; Tasks Open/Done/All; opening an attachment, and Esc back to the email; Whole matter; Calendar Next week and Month; Not fraud; Process new mail (the button disables itself); Load sample mailbox; Undo pressed inside the message; Esc in a reply draft; a quick filter when a mail refresh lands. A screen reader says nothing, or only a count. In practice Tab often carries on from nearby in Chromium, so sighted keyboard users are hurt less.
   Fix, one place each: renderList notes whether the list pane had focus before replacing it and focuses the new list (ui/main.js:531-538); setReader, if focus was in the old page and is now on body, restores the same-named control, else focuses the heading (931); Process uses aria-disabled rather than disabled (259).
6. **Workspace, attachment "More" menu: Esc closes the whole email**, not the menu.
   Fix: in the Esc branch, close an open `details.file-more` first and focus its summary. ui/main.js:2588; ui/reader.js:416.
7. **Focus ring can't be seen on dark strips.** Classic message (Undo, x) and classic chat header buttons: navy on navy, 1.28:1. Workspace message: 2.2:1 light, 2.0:1 dark.
   Fix: classic `.toast :focus-visible, .chat-head :focus-visible { outline-color: #fff }` beside static/app.css:65; workspace `.toast :focus-visible { outline-color: currentColor }` near ui/app.css:1506.
8. **Classic: Importance and Category filters have no name** on /inbox and /folder/*: a screen reader says only "All importance, combo box". Fix: aria-label on each. templates/inbox.html:9, 15.
9. **Classic: Done buttons all sound the same.** 15 x "Done" on /actions, 11 on /folder/important, 3 x "Mark done" on /inbox/demo-pbc. Today and Bills already name theirs. Fix: the same aria-label there. templates/actions.html:35, inbox.html:98.
10. **Field edges are nearly invisible, both views.** Workspace search 1.26:1, notes and category 1.26, time zone 1.55, task and done circles 1.55; dark 1.27-1.69. Classic 1.2-1.35. (Target 3:1.) Fix: one new token for field and circle edges only (e.g. #858f9d light, #66748a dark; check with tests/test_palette.py), leaving card lines alone. ui/app.css:496, 570, 717, 1250; static/app.css:133.
11. **Placeholders too faint in the workspace**: "Filter this list" 4.34 light, 3.56 dark; note and "Why was this wrong?" 3.8 dark. Fix: `::placeholder { color: var(--faint); opacity: 1 }` in ui/app.css.

## Low
12. Workspace, reduced motion: Draft reply still asks for a smooth scroll (ui/reader.js:1116; use reducedMotion() as main.js:2003 does). Classic: the drawer and chat history still slide, 160 ms (static/app.css:414, 481).
13. Workspace: the side-bar button says "Collapse the side bar" when it is already collapsed (templates/app.html:24, ui/main.js:200); Tasks Open/Done/All don't say which is on (ui/main.js:495; the coding links do, with aria-current).
14. Workspace messages: a role=status sits inside an aria-live box, so each change reaches two live regions and may be read twice. *Not tested with a real screen reader.* Fix: drop role="status" from the item. ui/dom.js (toast).
15. Classic headings jump h1 -> h3 on Settings, Coding, Bills and Fraud. Fix: h2, same look.
16. Classic Bills "Paying this bill" is 14 px high and crowded by the invoice link (needs padding); classic attachment "More" is 57x20 and crowded. Workspace task circle is 20x20 but has room round it.
17. Workspace "Mark a table" works only by dragging. Optional feature; note it.

## axe reports: what matters
- select-name: yes (8). landmark-one-main / region: yes, with the skip link (1). heading-order: minor (15).
- link-in-text-block: real but small. Links in muted text differ by color only (1.03-1.64:1). Fix: underline links inside `.muted`/`.pvw-note` and classic `.main p`.
- empty-table-header: minor; visually hidden "Actions" in actions.html:18, inbox.html:41, bills.html:20, digests.html:16, later.html:10.
- nested-interactive: leave it. The row's button is reached by Tab, `e` does the same, and Chromium exposes its name. Only (2) is a real fault.
- scrollable-region-focusable: leave it, or tabindex=0 on `.cal-body`; not checked outside Chromium.

## Already good
- Dialogs: Later, search/jump and the shortcuts sheet take focus, keep it and give it back. The classic drawer makes the page behind inert and returns to the link that opened it; the phone menu and Later menu close on Esc and return to their button. The chat covering a phone keeps Tab inside.
- List: arrows, j/k, Enter, e, l and z all keep focus in the list; Done from the open email moves to the list; ticking a task, hold and OK keep the place; workspace Settings keeps focus when saving.
- Live messages speak Done, Undo, put away, holds, counts, chat answers and settings results.
- Text contrast: no fault from my check or axe in light, dark and both color-blind looks beyond 3 and 11 (disabled week tiles 3.17, exempt). Classic has no dark look.
- Focus ring clearly visible on every other control walked. No sideways page scroll at 200% with "larger" text on the pages tried in either view.
- Workspace reduced motion is otherwise complete.

## Not covered
No real screen reader. No local model, so an answer being written word by word was not heard. Update dialog, Outlook connect dialog and overnight page not opened. Hover was not checked on every page.

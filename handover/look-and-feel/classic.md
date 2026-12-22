# Classic view: faults seen (worst first)
Pictures: S=SCRATCH/shots ; mine are in S/classic. Code paths are under REPO/src/controller_inbox/.

## High
1. **Folder lists (Important, Informational, Reference): the Done / Review warning column is off the right edge.** Text size Larger on a 1366 laptop, or a 1100 px wide window (about what 125% browser zoom leaves of 1366). No Done button in sight, only a sideways scroll inside the table. Table wider than its box by 25 px (Large, 1366), 179 px (Larger, 1366), 137 px (Normal, 1100), 445 px (Larger, 1100).
   Evidence: S/classic/k-important-larger.png, k-important-1100.png. Fix: put the button column first, as Action items already does (templates/actions.html:18); it is last at templates/inbox.html:41 and :88. Attachments and AP coding also overflow (95 and 90 px at Larger, 1366) but lose only text or status there (min widths: static/app.css:150-152).
2. **Fraud check: what is flagged comes last.** Sample, laptop: a 9-line paragraph and two cards of empty forms, then the flagged table's first line at 713 of 768 px; phone 1321 of 800; 200% zoom 949 of 384. "Fraud flags 1" leads here, and the flagged email is not in sight.
   Evidence: S/before/sample-c-fraud-{laptop,phone}-light.png, S/classic/i-fraud-tall.png. Fix: move the "Flagged now" section (templates/fraud.html:78) above the lede and the first .split (:5-13); move only, no new text.

## Medium
3. **Settings opens with a tall card beside a mostly empty one.** Laptop: both 927 px high; Sync inbox's words end at 263 px. "Running it every morning" beside "Teaching it" is milder (230 of 359).
   Evidence: S/classic/i-settings-tall.png. Fix: take `split` off the first section (templates/settings.html:22) so the two stack at full width, Sync inbox first (it is the easier way in). They then need the gap of no. 4.
4. **Settings: the cards below touch.** Gap measured 0 px between all eight neighbours from AP cost codes down; 12 px between the ones above and everywhere else.
   Evidence: S/classic/i-settings-tall.png. Fix: one rule beside `.detail > .panel + .panel { margin-top: 12px }` (static/app.css:999): `.main > .panel + .panel` too (check Today and digest, whose panels set their own margins).
5. **"Same bill: close this copy" has no Undo in its message.** A yellow line says "Closed as another copy."; the box then says "You closed this one", with no way back in it. A small "Undo done" further down does take it back fully (tried: the question returns).
   Evidence: S/classic/i-copy.png, i-copy-said.png. Fix: in static/app.js:126 let doneBy know `/copy`, and for the answers same and other show the toast with the Undo that Done has (`/inbox/ID/done?undo=1`), when the notice is `copy-closed`. No server change. NOT for "this one holds": that closes the OTHER emails, which this Undo would not reopen. (Read in same_bill.py:109-117, not clicked.) The workspace has no Undo here either (static/ui/reader.js:142).
6. **Loading the sample: nothing happens on the page after the press.** Button unchanged and still pressable; after 3 s only "CloseDesk is still working on that". Seen by holding the page's request back; here the load itself took 0.3 to 0.4 s, so it matters only on a slow computer.
   Evidence: S/classic/k-wait1.png, k-wait4.png. Fix: `data-loading="Loading the sample…"` on both buttons (templates/empty.html:34, templates/settings.html:107), and move the handler that already does this (settings.html:293-295, now only there when a model can be chosen) to static/app.js. _job.html's bar is more than so short a wait needs.
7. **Later's menu opens below the window's edge.** Today, laptop: for 4 of the first 6 rows its bottom is at 844 to 983 of 768 px, so "Another day" (and for some the choices) are cut off until you scroll.
   Evidence: S/classic/i-later-menu.png. Fix: when it opens, `scrollIntoView({block: "nearest"})` on .later-pop, beside closeMenus (static/app.js:1962).
8. **An email's page has two "Mark done" buttons.** A small one for the email, a bigger one for its task just under it: the lesser action looks like the main one.
   Evidence: S/before/sample-c-mail-laptop-light.png, S/classic/k-files1366.png. Fix: templates/detail.html:48 to `class="tiny"` and "Done", as the preview has it (templates/_preview.html).
9. **Digest: one long column beside two mostly empty ones.** Laptop, sample: all 1282 px high, words end at 1265, 362 and 172.
   Evidence: S/classic/j-s-digest-tall.png. Fix: `align-items: start` on `.split.three` (static/app.css:344), so the short cards end where their words do.

## Low
10. **Square and rounded side by side.** Export actions CSV, Download CSV, Back up now, Printable page and all tabs have square corners; Filter, Rebuild and Save beside them 8 px. Evidence: S/before/sample-c-important-laptop-light.png, sample-c-actions-laptop-light.png. Fix: `border-radius: 8px` in static/app.css:137 and :139.
11. **"Search subject, sender, text, at" is cut off** in every list and at every size; it stands under "Search all mail". Evidence: S/before/sample-c-inbox-laptop-light.png. Fix: placeholder "Search this mail" is wrong (it searches all mail): use "Words to find" (templates/inbox.html:8). Name the two selects there too (:9, :15).
12. **"Script Draft" on nearly every row** when no model runs: means nothing to an accountant, costs a line per row. Evidence: same picture. Fix: take that one tag away (templates/inbox.html:75-76); the email's page says it in words.
13. **Process new mail running: said twice, Stop adrift.** "Processing started. This page updates as it goes." right above the bar that shows it; Stop floats mid-row. Evidence: S/classic/j-run1.png. Fix: leave the `processing` notice out while the bar is shown (templates/base.html, the notice line; web_common.py:20); `margin-left: auto` on .job-stop (static/app.css:363).
14. **Empty mailbox says untrue things.** Important and All mail: "No mail matches this filter." with no filter set; AP coding: "Nothing waiting: every AP invoice is confirmed." with no mail. Evidence: S/before-states/empty-c-{important,inbox,coding}-laptop-light.png. Fix: "No mail here." when nothing is filtered (templates/inbox.html:105); "No AP invoices waiting." (templates/coding.html:74).
15. **"Settings → Sync inbox" is offered on the Settings page itself**, next to that card, and leads to the workspace. Evidence: S/before/sample-c-settings-laptop-light.png. Fix: leave that first line of templates/_export_help.html out on Settings.
16. **AP coding: two cards of explanation before the list.** List starts at 580 of 768 px (laptop), 1213 of 800 (phone). Evidence: S/before/sample-c-coding-{laptop,phone}-light.png. Fix: fold "How codes are matched" into a `details` under the list (templates/coding.html).

## Good: leave alone
Today (sample, one email), Bills to pay, Action items, Later (list, empty, phone), Past digests, the preview drawer (normal and held), a held email's page, an email with 14 files (laptop, phone), the chat, the phone menu, the error pages (not found, no such file, no such digest, refused form), the run's progress and its result line. Done, Later and Not a bill each say what they did with an Undo, and each Undo worked. Color-blind colors: fine on every page looked at.

## Not faults of the app
The test sample (serve.py) is sorted by the real date: "Overdue" on bills due in October, tasks due Dec 22, and "No digest yet" are its doing. Loaded with the button, none of that shows. Pictures S/before/sample-* have it.

## Not looked at closely
Large text on phone and zoom; the digest and Settings with a model running; "this one holds" (no such pair in the sample).

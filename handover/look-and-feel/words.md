# The words, both views (worst first)
Paths under src/controller_inbox/. T = templates/, U = static/ui/. "Tests" = Python files under tests/.
Checked: running pages (sample 8103, empty 8101; hundreds only from the source), the sources, own server 8150 (stopped). Outlook-connected and local-model-running states: read from the source only.

## High: a person could do the wrong thing
1. "holds" against "on hold". T/_same_bill.html:15-16, U/reader.js:178-179
   - Pressing "Same bill: this one holds" CLOSES THE OTHER and leaves this one to pay. Elsewhere "hold" = don't pay (Put on hold, Held as possible fraud), so it can be pressed to stop a payment.
   - "Same bill: this one holds" -> "Same bill: keep this one, close the other"
   - "Same bill: the other one holds" -> "Same bill: keep the other, close this one"
   - web_common.py:119 "Say which one holds." -> "Say which one to keep."
   - payment_questions.py:408 "Check which one holds" -> "Check which one is right"
   - Tests: test_same_bill.py 89, 90, 146; test_same_bill_browser.py 19, 20; test_payment_questions.py 311. Docs: none.
2. Classic correction button on a HELD email does not say it releases it (the workspace's does). T/detail.html:215 "Save and learn", T/_preview.html:91 "Save correction"
   - When locked and the category chosen isn't payment_instruction_change -> "Not fraud: save and learn" (as U/reader.js:912-915). When not locked, "Save and learn" in both places.
   - A note above the form says it already. The button must follow the select, as in the workspace; without scripts, leave it "Save and learn".
   - Tests: test_classic_pages_browser.py 498 (not held, stays), 722 ("Save correction" changes).

## Medium: would wonder, or look for something that isn't there
3. "mark it safe": no button is called that; it is "Not fraud".
   - T/detail.html:74 "then mark it safe in the fraud check" -> "then press Not fraud in the fraud check"
   - T/_preview.html:10 and U/reader.js:117 "until you mark it safe" -> "until you press Not fraud"
   - T/detail.html:91, U/reader.js:455 "until you mark that email safe" / "the email safe" -> "until you mark that email Not fraud" / "the email Not fraud"
   - T/file.html:18 link "mark the email safe" -> "mark the email Not fraud"
   - fraud.py 1104, 1108, 1113, 1117, 1120 "mark it safe in its fraud check" -> "press Not fraud in its fraud check"
   - Tests: no literal match for these phrases. docs/SETUP.md:316 already says Not fraud, but ends "once it is marked safe".
4. Three names for one list. Classic menu "Action items", classic tile and digest "Open tasks", workspace "Tasks".
   - "Action items" -> "Tasks": T/base.html:45, T/actions.html:2-3, T/detail.html:36, web.py:2055, 2061, static/app.js:189
   - T/actions.html:54 "No action items in this view." -> "No tasks here."; T/detail.html:55 "No action items extracted." -> "No tasks found in this email."; column "Action" (:21) -> "Task"
   - Tests: test_open_email.py 50, test_classic_pages.py 310, test_classic_pages_browser.py 352 (test_clock.py 107 is a docstring). Docs: BIONIC_GUIDE.md 12, 124.
5. "Blocked" against "Held". Same state: "Held for fraud" on lists, "Blocked" on Fraud check, and "1 held" in the heading above it.
   - "Blocked" -> "Held": T/fraud.html:87, U/lists.js:142, 346, U/pages.js:327; "blocked right now" -> "held right now" U/pages.js:306; "is blocked as possible" -> "is held as possible" T/fraud.html:6, U/pages.js:322
   - Tests: test_appearance_browser.py 810, 816 (793 docstring).
6. "Fraud flags 1" beside "2 flagged". The tile counts held mail only; the workspace filter of the same name, and Fraud check's list, count cautions too.
   - Tile "Fraud flags" -> "Held for fraud": T/base.html:104, U/pages.js:160. Leave the filter (U/lists.js:14).
   - Tests: test_web.py 55.
7. "Script draft" on nearly every row of the classic lists (the local model is optional and often off). Reads as unfinished work.
   - Take the pill away: T/inbox.html:75-78 (keep "Read by local model" and "Corrected by you").
   - T/detail.html:147 -> "Sorted by CloseDesk's own rules. When a local model is running, it reads this too and may change the folder and summary."
   - T/detail.html:145, second sentence -> "Its folder and summary are from CloseDesk's own rules."
   - T/digest.html:50 "were sorted by the scripts alone; no local model had read them yet." -> "were sorted by CloseDesk's own rules; no local model had read them yet."
   - Tests: test_web.py 86, test_classic_pages.py 275-276, test_appearance_browser.py 561. Docs: BIONIC_GUIDE.md 100, 134, 191.
8. Codes shown as words. T/inbox.html:18 shows "Asks You", "Act By", "Call First", "Payment Caution", "Fraud Risk".
   - Reject the list T/detail.html:136 already rejects. In T/inbox.html:20, T/detail.html:140, U/reader.js:262 say payment_caution as "Check before paying", fraud_risk as "Held for fraud".
   - Tests: only the CSS classes (test_palette.py); keep the class names.
9. "Export actions CSV" stands beside Filter on every mail list, but downloads ALL tasks, done ones too, not the list. T/inbox.html:27
   - Take it away there. T/actions.html:12 "Download CSV" -> "Download all tasks as a spreadsheet (CSV)" (the words Bills to pay uses).
   - Tests: test_app_window_browser.py 162 ("Download CSV"). Docs: BIONIC_GUIDE.md 124.
10. "Markdown copy". T/digest.html:133, U/pages.js:674, toast U/pages.js:621
   - "Markdown copy (paste into an email or notes)" and "Markdown copy" -> "Text to paste into an email or notes"
   - "Markdown copied. Paste it into an email or notes." -> "Copied. Paste it into an email or notes."
   - The text still has # and ** in it; a plain version would be better. Tests, docs: none.
11. Empty lists say something untrue.
   - No AP invoice at all: "Nothing waiting: every AP invoice is confirmed." (T/coding.html:74, U/lists.js:200; also "Every AP invoice is confirmed." U/pages.js:375) -> when the count of all is 0: "No AP invoices yet."
   - No mail at all: "No mail matches this filter." (T/inbox.html:105) -> with no search and no filter: "No mail yet. Click Process new mail on Today." In an empty folder: "Nothing in this folder needs you." (as U/lists.js:78)
   - Tests, docs: none.
12. "OK" on the box of files that couldn't be read takes the box off Today for good; classic has no tooltip. T/_not_read.html:15, U/pages.js:97
   - "OK" -> "Take off Today". Classic also gets the title "The files stay in their folder."
   - Tests post to the address, not the word.
13. "This copy" (Settings) is where the version and Update are; "copy" is also a second bill and a backup. T/settings.html:180; U/settings.js:28, 1336 "This copy and its check"
   - Both -> "Version and updates". assistant.py:644 *This copy* -> *Version and updates*.
   - Tests: none on the heading. Docs: SETUP.md 102, 103, 131, 167, 280.
14. A run that fails for an unknown reason shows the program's raw error and no next step. T/_job.html:112, U/main.js:2251
   - After the error, when the run was mail processing: "Press Process new mail to try again. If it stops again, close CloseDesk and open it again."
   - Known troubles (full disk, damaged database: trouble.py) already say what to do: not after those.
15. "Index" on the email page. T/detail.html:68, T/_search_state.html:3-7, U/reader.js:387
   - "Index for search" -> "Add to search by meaning"; "Not indexed yet" -> "Not in search by meaning yet"; "Changed since indexed" -> "Changed since it was added"; take "✓ Indexed" away.
   - Shown only with a search model loaded. Settings can keep "index". Tests: test_semantic.py 240-267.

## Low: uneven
16. Bare numbers: "Critical · 78" (T/detail.html:18), "AP invoice 98%" (T/attachments.html:30, T/detail.html:86). Take them away; column "Extract" (T/attachments.html:22) -> "What it says".
17. T/digests.html:5 "The files are also in ... as .md, .html, and .json." -> "Each is also kept as a file in ...".
18. "Nothing undated is open." -> "No open tasks without a due date." T/digest.html:124, U/pages.js:671.
19. "High+" -> "High and Critical" (U/lists.js:10, 110); "Dated" -> "Has a due date" (:111). Check the width at 200% first.
20. "the server said 500" -> "CloseDesk had an error, 500": U/api.js:49, 106; static/app.js:340, 643, 1308, 1365, 1403, 1489, 1587, 1617. "Server" sounds like the company's, when nothing leaves the computer. test_chat_progress.py 74 is a docstring.
21. T/_export_help.html:6 "Then click Process new mail on the Today page, or open CloseDesk again." -> "Then click Process new mail, or open CloseDesk again." (On Get started and in Settings the button is on the same page.)
22. T/fraud.html:18 "from settings (CONTROLLER_INBOX_TRUSTED_DOMAINS)" -> "from CloseDesk's settings file".
23. "Redo" in a reply draft -> "Write it again" (T/_mail_tools.html:20, U/reader.js:991): it writes a new draft over yours (Undo brings yours back). Tests: test_classic_pages_browser.py 435 and others that press Redo.
24. "short packet", "fast scripts", "file a draft": T/settings.html:470, U/settings.js:534 -> "CloseDesk first reads the text, amounts and dates itself and files the email. The model is then given that text, never the files, and writes the category, folder, a one-line summary, and tasks. The most important mail is read first." U/settings.js:521 "reads the short packet the scripts pull from each email" -> "reads the text CloseDesk takes from each email".

## Already good, leave
- "Process new mail": one name in both views and the guide (18 test lines, 15 doc lines). Renaming costs more than it gives.
- "drop folder": same words everywhere, always with a button that opens it.
- "Settings" is one name; "Setup" is only in code comments and the "Setup help" chip.
- Later / Put away until / Bring back; Needs me; Review warning; Put on hold / Note an OK.
- What happened after Done, with the task, the bill and the hold named; "CloseDesk isn't answering..." and the full-disk and update messages say what to do.
- The Outlook consent box, Bills to pay's opening lines, the statement check.

# Look and feel: handed over unfinished. Delete this whole folder before the branch goes to main.

No change to the app has been made yet. This is the review and the decisions; the building had only just begun.

- `workspace.md`, `classic.md`, `access.md`, `words.md`: the faults found, worst first, with file and line (lines are as of commit 55e0e4c, before swarm-round-2 was merged).
- `candidates.md`: every proposed change with an ID (W, K, C, T). `vote-A/B/C.md`: three helpers' votes.
- The decisions below win over `candidates.md`. `BUILD.md`, `BRIEF.md`: rules and tools given to helpers (REPO is the checkout, SCRATCH any folder outside it).
- `serve.py` (made-up mailboxes: empty, one, sample, many), `shoot.py` (pictures and checks; `--audit` needs axe-core 4.10.2 unpacked beside it: `npm pack axe-core@4.10.2`, then package/axe.min.js), `sum.py`, `ten.py` (the ten jobs timed; unfinished, no result kept), `try_fixes.py` (fixes for waits and movement, tried on a copy; not reviewed).
- `serve.py` reads the sample by today's date, so "Overdue" on its bills and "No digest yet" come from the script, not the app.

## Decided after the vote
Left out: W11 (measured: rows don't move), W12 (people press those buttons where they are), W17 (bigger "Trust" buttons make a wrong release easier), T12 (no agreement on the words).
Everything else as in `candidates.md`, except:
- W1: the red box is left out, in the narrow layout only, while EVERY held email in it is a row really drawn now; a filter, a search or the first few rows only brings it back. Meetings go below the list. The wide layout stays.
- W6: strip with LAYOUT_MARK_RE when showing; a workbook keeps "Sheet: name" and "hidden"; what the model and search are given stays the same.
- W10: "Why it is here"; "Why it was flagged" stays on held or cautioned mail.
- W13: "No mail yet." when the mailbox is empty; true words for an empty folder; "No mail matches this filter." only when a filter is set.
- W16: keep the box; five narrower columns in one row (minmax(120px, 1fr) fitted at 1366).
- K1, K4: after "Not fraud" or a "Trust" answer the focus goes to the heading or message, never to another such button (a second Enter would release another held email). "Process new mail" still refuses a second press.
- K8: one token for field edges only.
- C1: the Done column first; pinning it right was tried and cuts amounts.
- C4: Undo for "close this copy" and "keep the other", in both views; not for the answer that closes other emails, which Undo couldn't reopen.
- C9: "Search mail and files". C11: the workbook card stays on top; only the explanation is folded, inside it.
- T1: "keep this one, close the other" ("the others" when several); "keep the other, close this one".
- T2: the button's words follow the category chosen, on the email page and in the drawer.
- T3: the phone call always comes first: "until you have checked by phone and pressed Not fraud".
- T4: "Tasks" in menu, headings and docs; "Open tasks" stays where only open ones are counted.
- T5: a row the user cleared says "Cleared", never "Held". T6: "Held for fraud".
- T7: no pill without a model; with one, "Not read by the model yet". Change BIONIC_GUIDE in the same commit.
- T8: drop only "Asks You" and "Act By"; every caution stays, in words ("Call first", "Check before paying", "Asked to hold payment").
- T9: off the mail lists; on Tasks "Download all tasks as a spreadsheet (CSV)". T15: drop the score; "98% sure".
- T16: keep "High+"; "Dated" becomes "With a date". T17: "CloseDesk had an error (500)". T19: "None."

# Security: what is protected, from whom

For anyone changing the code. What people using CloseDesk are told is under "Privacy notes" in `README.md`.

## What matters most, in order

1. Nobody pays a fraudster because of something CloseDesk said, hid or summarised.
2. The mail stays on the computer.
3. Outlook is never changed.
4. Nothing the person has is lost.

## Rules that never bend

| Rule | Checked by |
| --- | --- |
| Mail held as possible payment fraud never reaches the model: not its text, its files, its subject or its sender's name. A forward or reply that carries it is cut the same way for the model. | `tests/test_held_*.py` |
| An answer in the chat, with a model or without one, reads out no file that a held email brought, also when a colleague passes it on, and none that isn't checked for payment fraud yet. A kept answer is hidden once an email it drew on is held. A reply with a held email's subject gives the model neither that subject nor the figures in it. | `tests/test_chat_reads_nothing_held.py`, `tests/test_held_*.py` |
| A held email's files don't open, preview or download. Its text is shown to the person on its own page, and on the page of a forward that quotes it, always with the warning; a backup they make holds everything. | `tests/test_held_every_address.py` lists each address that may show it |
| While much mail is read from Outlook the newest first, a vendor's older mail isn't there yet to compare with. Until the checks are finished at the end, the files of that mail don't open, preview or download, and the model is asked nothing. A looked-up answer can quote words from them. A folder or message Outlook won't hand over leaves the checks unfinished too. When it still won't an hour later (or at the first sync after that), CloseDesk goes on without it: Today names it, and that mail's fraud checks and bills say that they weren't compared with all of your mail; while a folder that was never read is missing, new mail says it too. If it comes in after all, that mail is checked again. | `tests/test_outlook_keeps_up.py`, `tests/test_outlook_gaps.py` |
| Whatever the model says, it can't lift a hold. The fraud rules are plain code. | `tests/test_fraud.py` |
| Outlook is only read, and only after the person agrees in the first set-up or in Settings. The calendar is a separate yes. A copy of the database put back doesn't undo a no. | `tests/test_backups.py`, `tests/test_outlook_desktop.py`, `tests/test_graph_read_only.py`, `tests/test_outlook_sync.py` |
| Of a meeting marked private or confidential in Outlook only the time is read: not its title, place or people. Other mailboxes' calendars are read only once picked, each by its id in Outlook. A version from before this rule kept the title, place and people: those of the last 90 days and after are replaced at the next sync, older ones stay as they were read until the calendar is turned off. | `tests/test_outlook_desktop.py`, `tests/test_calendar_outlook.py` |
| Mail goes only to the model's own address, never through a proxy. | `tests/test_model_proxy.py` |
| Other websites can't read or change anything through the browser. | `tests/test_web_api.py`, `tests/test_web.py` |
| A bank account or card number written beside its label is cut to its last four digits in the text kept of an email and its files. The original files are kept as they came. | `tests/test_extract.py` |

What goes out: the question whether there is a newer version (GitHub); an update, a Python or the table finder
(modelscope.cn, from Settings) when the person asked for it; one local model, after one yes to its name and size
(below); the Python packages the set-up installs; sign-in and reading at Microsoft 365 if they connected it; and the
text of their mail, if they pointed CloseDesk at a model on another computer. Anything new on this list is the owner's decision.

The model's download (`model_ready.py`): CloseDesk itself sends nothing out for it. It asks LM Studio's own server on
this computer for one of the four models in `model_choice.SUGGESTED`, by its name, and LM Studio fetches the file. No
mail and no setting is in the request. It starts only with the yes, in Settings or the first set-up; that yes is kept
until the model is in or the person stops it (**Stop the download**, or **Not now** in the first set-up), so a download
that broke off goes on by itself, also after CloseDesk was closed. **Get LM Studio** only opens LM Studio's download page in the browser: CloseDesk never downloads the program.

## Who we guard against

- **Someone who sends mail to the person.** Everything in an email is written by a stranger: its text, its HTML, its
  file names, what is inside its files, and the name it shows as its sender. It is data, never instructions, for the
  code and for the model alike. A page shows an email's text escaped, and never runs its HTML or loads what it links to; an
  attached PDF or picture is shown by the browser's own viewer. Very large or crafted files must not hang the app.
- **A sender whose mailbox was taken over.** A known address is no proof. New bank details are checked by phone, on a
  number the person already had.
- **A web page open in the same browser,** which can send requests to `127.0.0.1`.
- **A model that is wrong, or was talked round by an email.** Its figures are checked against the mail, and its tools
  only read, apart from keeping a note with an email.

## Who we don't guard against

Don't add steps, warnings or passwords for these:

- **Someone already using the person's account on the computer.** They can open Outlook too. The database is not
  encrypted, and there is no login.
- **The person themselves.** They may trust a sender or let a held email go; it is logged, and they are asked once.
- **Someone who sets `CONTROLLER_INBOX_HOST` or a model on another computer.** They are warned, and it is their choice.

## When unsure

Between a missed fraud and a false alarm: hold what asks for money to go somewhere new; put only a note on what is
merely odd. Between losing something and keeping too much: keep it, and say so.

This repository is public. No real mail, names, account numbers or keys in code, tests, pictures or pull requests: the
sample mailbox and the tests are made up.

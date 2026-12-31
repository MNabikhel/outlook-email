# CloseDesk

Your Outlook inbox, sorted into one short page every morning, on your own laptop.

Drag emails out of Outlook into a folder and open **CloseDesk**. You get a ranked list of what needs you, a one-line summary of everything else, and a chat box for questions about your mail. It works for any inbox; the finance profile adds month-end and close tracking. A local AI model is optional. Without one, everything still works.

## Quick start

1. **Python 3.11 or newer** is the one thing CloseDesk needs on the computer. If it isn't there, install [Python 3.12.10](https://www.python.org/downloads/release/python-31210/), not the newest one: with 3.13 or later, CloseDesk runs but can't read scanned PDFs and pictures yet. On Windows, tick **Add python.exe to PATH**; *Install for me only* needs no admin rights. CloseDesk uses the Python that is there and never installs one on its own: where there is none, it says so. ([No admin rights on a Mac?](docs/SETUP.md#without-admin-rights-on-a-mac))
2. **Get CloseDesk.**
   - **Mac:** open **Terminal** (⌘ Space, type *Terminal*), paste this line and press Return:

     ```bash
     curl -fsSL https://raw.githubusercontent.com/MNabikhel/outlook-email/main/scripts/install.sh | bash
     ```

     It puts CloseDesk in a `CloseDesk` folder in your home folder and starts it. Downloaded this way, macOS doesn't ask an administrator to approve it.
   - **Windows:** green **Code** button → **Download ZIP**, unzip it somewhere permanent that OneDrive does not copy to the cloud (your user folder, `C:\Users\you`, say; `Documents` and `Desktop` often are copied), and double-click **`CloseDesk.bat`**. If Windows shows "Windows protected your PC", click **More info → Run anyway**.
3. **The first start sets itself up** in a minute or two and opens the dashboard. Click **Load sample mailbox** to look around. It also adds a **CloseDesk** shortcut, with CloseDesk's icon, that opens CloseDesk in a window of its own: on your Desktop and in the Start menu (Windows), in Applications (Mac: Spotlight finds it, and it can be kept in the Dock). Closing that window closes CloseDesk. `CloseDesk.command` (Mac) and `CloseDesk.bat` (Windows) still work as before, in your browser. Every start checks the set-up and puts right what isn't, so after an update you just open it. After moving the folder, double-click `CloseDesk.bat` / `CloseDesk.command` once in its new place: that start points the shortcut there, and puts it back if Windows deleted it ([the shortcut and window](docs/SETUP.md#the-closedesk-shortcut-and-window)). When a newer version is out, CloseDesk asks as it opens (**Update now** or **Not now**), Settings says so too, and either Update fetches it and opens CloseDesk again; **`CloseDesk-Update`** does the same from the folder. Both keep your mail and settings.
4. **Add your mail:** on Windows with classic Outlook, click **Open the new workspace →** at the top of the side bar, then **Settings → Sync inbox → Connect to Outlook**. After you agree, it copies your mail and attachments (and your calendar, if you like) and keeps them up to date, and never changes anything in Outlook. Otherwise drag emails from Outlook into the `inbox/incoming` folder and click **Process new mail**. ([New Outlook, web, and Mac](docs/SETUP.md#every-morning))
5. **Optional local AI:** install [LM Studio](https://lmstudio.ai/download) and open it once. From then on CloseDesk opens it, starts its server and loads a model by itself. With no chat model in it, **Settings → Local model** offers one that fits the computer, and LM Studio downloads it after one click.

**Using it:**
- **Open an email:** click it, and it opens right there. **Open in Outlook** opens the original.
- **Ask a question:** use **Ask CloseDesk** at the top of the page or email preview, for example *what's urgent today?* On an email, ask about it and its attachments: *summarize the draft*, *is the Q4 total right?*
- **Read an attachment:** on the email page, **Open** shows a workbook, Word document or deck as it looks, with the text read from it below, and **Read text** every page of any other file; **Summarize** and **Ask…**, under **More**, send it to the chat. (In the workspace: **Preview** shows the file as it came, and **Summarize** is under **More**.)
- **Fraud check:** a flagged email says why, with points per signal. Answer **Not fraud**, **Trust** the sender or their domain, or **This is fraud**; it learns from that, and everything is logged on the **Fraud check** page.
- **Later:** puts an email away until a day you pick (tomorrow, next week, after the month closes, the day before it is due, or any date). It leaves Today, its folder and the open tasks, and is back on Today by itself on that day. **Undo**, after **Done** or **Later**, puts the email and its tasks back exactly as they were. Mail held as possible payment fraud can't be put away.
- **Pay early and save:** a bill that says "2% 10, net 30" or "pay by Dec 26 and take $84 off" says so on Bills to pay, with the bill's own words, and Today names the ones ending within a week. A last day is shown only when the bill prints it, or prints the date it is counted from. A figure worked out from a percentage is "up to", as tax or freight may not count. CloseDesk can't see what has been paid.
- **Bills to pay:** the invoices vendors sent you, by the week they are due, with what each week adds up to. A bill in plain words counts too ("Two trees down and hauled, $900, mail it to the shop"). Another copy of a bill is counted once, currencies are added up separately, and mail held as possible payment fraud is never counted. CloseDesk can't see what has been paid, so mark a bill done once it is. Every invoice of an email has its own row. **Not a bill** takes a receipt, a quote or your own invoice off the list; it can be put back. What someone at your own company wrote about paying a bill ("OK to pay", "hold this one") is shown on it, with who, when and a link to the email; a bill on hold leaves the week totals and has a sum of its own. You can put a bill on hold or note an OK yourself. CloseDesk approves nothing. **Download as a spreadsheet** gives the list as a CSV file. A subcontractor's **pay application** (AIA G702 style) is listed for the payment it asks for this month, never its contract sum. Its lines are on the email, added up again and compared with the pay app before it in your mail; one whose figures don't match is on Today. The retainage held is one line at the foot of the page.
- **Payment runs:** on Bills to pay, **Make a payment run** lets you tick the bills to pay together, or take all that are due by a day, and shows what they add up to in each currency. It makes one page to print or save for whoever approves: vendor, invoice, what it is for, due day, amount, a saving for paying early, the email it came from and what to check first, with room for a name, a signature and a date. Once they are paid in your bank, one step marks them all done, with **Undo**; past runs can be opened again. A bill that was paid, put on hold, corrected or held as possible fraud after it was chosen drops out of the total and says why. A run already marked paid keeps what was paid, and says when a bill in it is held as possible fraud afterwards: check that payment by phone. When the same invoice is in another open run (a corrected one, say, or another copy), both say so and it isn't ticked for you. It is a list on your computer: CloseDesk pays nothing and sends nothing, and the page and its spreadsheet never show bank details, payment links or pay-app addresses from an email. To be sure of that, any number of five digits or more in an email's words is left out too, unless it is the bill's own invoice or PO number, the number of another bill to pay, an amount or a date.
- **Month-end:** a list to work down before a month is closed, from the mail already read, with no model. Vendors who bill every month and haven't yet, with their last bills to open (no amount is ever worked out); bills that came after the month and say they are for it, in their own words; and what is still open from the month. Each row takes a tick and a note, kept on this computer, and the list downloads as a spreadsheet. Ask CloseDesk answers from the same list, with or without a model: *what's still missing for December?*, *has the electric bill come?*, *which bills came late for November?*, *can I close December?*, *what did Acme bill us last month, and the month before?*, *write me a note on what's open for December* (plain text to copy for a manager). It never says yes to closing: that is yours to say.
- **Not what they usually charge:** when a bill is well away from what that vendor billed before, it says so on Bills to pay, on the open email, on the vendor's page (with a small picture of what they billed over time), on a payment run's page and in Ask CloseDesk (*anything unusual in the bills this week?*): "$1,840.00. The last four were between $1,190.00 and $1,260.00." It takes at least four earlier bills in the same currency, and the more a vendor's bills differ, the further off one has to be. A bill that says itself why (a deposit, a yearly fee, two months at once) gets no note, as long as that can explain so much: two months are not ten times a month, and "our office is closed Monday" explains nothing. A bill for more of the usual thing at the usual price says why too: doubled hours or seats get no note, only from 2.75 times the highest earlier bill (4 times for a vendor whose bills differ much), so check the count yourself. Until a vendor's bills go back a year, one that differs at all has to be 3 times over, because a busy season may still be to come. A letter for the rest of a bill, or for it with a late fee, isn't counted as another bill. A bill that a colleague passed on is neither compared nor compared with, since who sent it isn't known, and a bill whose number an email held as possible payment fraud names is never part of what is usual. It is a note, not a hold: nothing is listed, added up or ordered otherwise because of it, and no note doesn't mean that a bill is right.
- **A vendor's page:** click a vendor's name (on Bills to pay, an open email's sender, a task, the search box or a chat answer) for one page: what you owe them now, what is on hold, their bills and last statement, who writes for them, what is still open, and safety lines to read before paying. A look-alike address has its own page.
- **Search:** press `/` to search everything.
- **Draft a reply:** open an email and click **Draft a reply** (**Draft reply** in the workspace).
- **"Where is our payment?":** an email that asks opens with **What you know**: each invoice it names, when it came in, when it is due, and whether it is on your bills or marked done, or that it never came. The reply starts from that, with a blank for the pay day. It never has an amount or a colleague's words, and somebody the invoices aren't from is told nothing.
- **Choose your inbox type:** **Settings** → *General* or *Finance*.

The full guide and troubleshooting are in [docs/SETUP.md](docs/SETUP.md). Prefer slides? The [quick setup deck](docs/CloseDesk-quick-setup.pptx) walks through the same steps with screenshots.

<details>
<summary>No model, or a small one? What changes</summary>

| | No model | With a local model |
| --- | --- | --- |
| Sorting into Needs you / Worth knowing / Reference | Yes (rules) | Yes (the model decides, with guard rails) |
| One-line summaries | The email's key sentence | Written by the model |
| Tasks, due dates, fraud warnings, digest | Yes | Yes |
| **Ask CloseDesk** | Finds the emails, today's focus list, and the matching lines in them and their files; on an open email, its conversation step by step; for a meeting, the mail about it | Reads the email and its files (and other emails if needed), notes what it finds, checks its answer, and cites the emails |
| **Draft a reply** | A starter template; for "where is our payment?" a reply with what is known | A written draft; payment-change emails get safety advice instead |

</details>

More detail: [how it works, in slides](docs/CloseDesk-how-it-works.pptx) and the [Bionic / LM Studio guide](docs/BIONIC_GUIDE.md).

## The everyday loop

1. Drag yesterday's mail from Outlook into `inbox/incoming/` (`.msg` from classic Outlook, `.eml` from new Outlook, the web, or Mac).
2. Open CloseDesk with its shortcut (the window), or double-click `CloseDesk.bat` (Windows) or `CloseDesk.command` (Mac/Linux) for the browser. The first run creates `.venv` and installs everything; later runs check it and install whatever an update added.
3. The dashboard opens on **Today**:
   - how many emails are left for the day, with a thin bar that fills as you go (*13 left on today's list. 1 is held as possible payment fraud.*), and *That's today done* when nothing is left, with what comes next. What is overdue, held as possible payment fraud or a bill past due is always named first;
   - **Do not process — verify by phone** when someone asks to change payment details;
   - **Your focus today** — a ranked list (fraud, overdue, due today, due soon, new decisions, and requests still waiting for an answer), one row per email, with **Done** buttons (the first seven, and the rest under *and 6 more after these*), and under it how many more tasks and emails wait, with a link to them. Ticking an email's last task marks the email done too, unless it is held or brings a bill still to pay;
   - one closed line that accounts for every email that came in (*18 came in since Mon Sep 21: 13 need you, 5 filed*). Opened, it lists the filed ones: **Needs me** puts one on Today until you mark it done, and those with nothing left to do can be marked done together;
   - **Also coming up** in the next 7 days: what the list doesn't say already.
4. **Past digests** keeps every day (also written to `data/digests/YYYY-MM-DD.{md,html,json}`).

The same thing from a terminal:

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: py -3 -m venv .venv && .venv\Scripts\activate
pip install -e ".[dev]"
python -m controller_inbox run
```

The digest covers mail since the start of the previous working day (Friday, on a Monday). After days away it goes back to the first mail that came in while CloseDesk was closed, up to a month. Open tasks and unverified payment-change warnings carry over until you mark them done: a request with no due date stays on the focus list for three weeks (*Waiting since Mon Sep 14*), and what is older is counted under it, as is what is past the seven rows of the saved digest. A page left open overnight moves to the new day by itself (a classic page in use says that the day has changed instead).

## The workspace (/app)

A second view of the same mailbox that works like a mail app: nothing reloads as you move around. Open it at `http://127.0.0.1:8765/app` (use your dashboard's address and port), or click **Open the new workspace →** in the classic side bar. **Classic view** at the bottom of the workspace's side bar goes back. Each opens the same email or page in the other view, or Today when only one view has it. Both views read and change the same data.

- **Side bar:** Today (the ranked focus list), Tasks, Later, the calendar, the Important / Informational / Reference folders and All mail with their counts, Fraud check, AP coding, Bills to pay, Month-end, the daily digest and Settings.
- **List and reading pane:** pick an email to read it beside the list: why it was flagged, what was read from it (amounts, vendor, dates), its tasks (tick them off), its attachments, the fraud check and category correction. An email held as possible payment fraud never shows its files, and doesn't open in your mail app.
- **Preview:** each attachment on an email shows a small picture of itself (a PDF's first page, the picture, the top of a workbook's first sheet, the start of a Word document); click it, or **Preview**, to see the whole file as it came. A PDF opens in the browser's own viewer (every page, zoom, find, print); a workbook or CSV as a grid like Excel's, with its sheet tabs, number formats, merged cells and fills (click a cell to see its formula); a Word document as its headings, paragraphs and tables. Nothing in the file runs.
- **Teach a field:** on a PDF or scan's **Page** tab, pick **Teach a field…** (invoice number, total, due date, invoice date, PO number or vendor) and drag a box round the value on the page. The email uses it at once (its total, due date and tasks follow), and CloseDesk remembers the label printed beside it ("Ref #", "Balance payable") for that sender (for that vendor, when a billing service or a scanner sent it): their other emails here are read again, and their next invoice is read the same way, marked *learnt* on the email page. The label is only remembered when it leads to the value you showed on that same file (a "Total" that also heads the line items' column is taken at the foot), and what one vendor's file taught doesn't replace what another vendor's bill, sent from the same address, says itself. A label that is only "Total", "Date" or "Ref" doesn't replace the amount due, due date or invoice number another of their bills prints under its own name, unless the file you showed it on printed one too. Click the green box on the page to take it back.
- **Tables:** an attachment's **Tables** button shows each table CloseDesk read as a grid, with a badge saying whether its printed totals add up. A total that doesn't is highlighted, with the difference spelled out.
- **Page view:** a PDF or picture attachment opens as it came, on its **Preview** tab, and its **Page** tab shows the page itself, with a box over every piece of text CloseDesk read there. Point at a box (or tab to it) to see what was read. On a PDF made by a program the text is the file's own, so it is exact. On a scan or photo the box shows OCR's reading and how sure OCR was (for example *99% sure*), and, once the vision model has read the page, what OvisOCR2 read there, how sure it was, and whether the two agree. Green means they agree or the text is exact, amber (a dotted edge) means OCR was less than 80% sure, the vision model was less than 90% sure, or its reading doesn't clearly cover the box, and red (a heavier edge) means the vision model read a different figure. How sure the vision model was comes from the chance it gave each word as it wrote it (a figure is as sure as its least sure digit). CloseDesk asks the model server for those chances (`logprobs`); llama.cpp sends them, and a server that doesn't still reads the page, with agreement with OCR shown instead. Above the page, **Key details** lists the invoice number, dates, PO, vendor, subtotal, tax and total; click one to jump to it on the page. Tables CloseDesk read are outlined; click one to see it as a table, and point at a cell to see where it sits on the page. **Next to check** steps through the amber and red boxes, and the page zooms to fit, 100% or 150%. On a scan, tables are found where the text lines up in columns, or by a small layout model once you download it in Settings (see *Finding tables on a page*), and anything read wrong can be fixed right there (see *Fixing what was read*).
- **Ask CloseDesk:** the chat docks on the right and shows its sources, steps and checks as it answers; on an email it asks about that email. Its first questions fit the page, the email open and the mail that day (*Which bills are due next week?* on Bills to pay, *What is held, and why?* while an email is held), and only ones with something to answer are offered. Under each answer, **Copy** gives it as plain text for an email or Word, with any warning above it and without its [1] marks, and **Try again** asks the same question about the same email.
- **Keys:** `j`/`k` move, `Enter` opens, `PageDown`/`PageUp` or the space bar (`Shift` with it to go back) scroll the open email, `e` marks done (a held message goes to its fraud check instead), `z` undoes the last one (again, the one before it), `l` puts away until later, `r` drafts a reply, `f` opens the email's first file, `/` filters the list, `c` opens the chat, `Ctrl/Cmd+K` searches mail and jumps anywhere, `?` lists them all.
- **Light or dark:** follows the computer, or pick one with the moon/sun button or in Settings.
- **Times and dates** read one way on every page: "10:30am" and "Sep 22, 10:30am" (24-hour on a computer set to 24 hours), and "Mon Dec 21" for a day. File names, logs and CSV files keep 2026-12-21.
- **Text size:** Settings → Appearance (Settings → Text size on the classic pages) makes all the text Normal, Large or Larger, in both views. Saved for CloseDesk on this computer. A file is shown as it is.
- **Colors for color blindness:** Settings → Appearance (Settings → Colors on the classic pages) uses colors people with color blindness can tell apart (Critical and fraud turn crimson, done blue-green, and High and warnings stay amber), and can write Critical, High, Medium or Low on each email in the lists: the workspace's lists and digest, and Today and the digest on the classic pages (whose Inbox and folder lists show it in a column either way). An email held as possible fraud says Held for fraud instead, and says it is held with the box unticked too. With a Windows contrast theme (high contrast) on, Critical, High and held emails keep their edge, the same for all three, and the words tell them apart. Saved for CloseDesk on this computer.

Every address is a link you can keep, such as `/app/mail/<id>` for an email or `/app/mail/<id>/file/1?tab=tables` for its first attachment's tables. Everything is served from this computer; nothing is loaded from the internet.

## Classic Outlook sync (Windows)

**Settings → Sync inbox**, in the workspace, copies mail straight from classic Outlook on this computer, through Outlook's own programming interface: no Microsoft 365 app, no IT approval, nothing leaves the computer.

- **Read only.** CloseDesk lists Outlook's folders, reads each folder's list of messages, and saves a `.msg` copy of each new one into `inbox/processed/outlook/`. It never moves, marks read, flags, categorizes, changes or deletes anything in Outlook (`tests/test_outlook_desktop.py` checks the code for any such call).
- **What it follows.** Each sync copies new mail from the folders you pick (the Inbox and the folders inside it by default) received in the last 7, 30, 90 or 365 days, and after CloseDesk was closed for longer than that, everything since a folder was last read. Read/unread, flags and moves between folders follow Outlook. Mail you delete in Outlook (in Deleted Items, Junk, or gone for good) is removed from CloseDesk; what you taught CloseDesk on it (a correction, a field, a fix on a page, a cost code) and the fraud log are kept. Mail moved to a folder that isn't synced stays.
- **When.** **Sync automatically** syncs when CloseDesk starts and every 5, 15, 30 or 60 minutes while it's open; between starts it waits for Outlook to be open rather than starting Outlook in the background. With it off, **Sync now** syncs whenever you click it. **Process new mail** also syncs when automatic sync is on.
- **Safe on a bad day.** A folder Outlook can't read this time removes nothing. A message counts as deleted only when it's in Deleted Items or Junk (in any language), or Outlook no longer has it anywhere: one archived or moved to another folder, even where Outlook gives it a new id, is found by its Message-ID and kept. A folder you picked that was renamed or deleted in Outlook is reported. The mail of a shared mailbox or archive that isn't open in Outlook just now stays as it is, with what you marked done, and its folder stays picked.
- **Nothing left out unsaid.** A message Outlook wouldn't give is tried again at each sync, and until one works it is named on **Today** (its subject, folder and when it came) with the reason, so you can open it in Outlook.
- If Outlook asks whether to allow a program to access it, choose **Allow**. Outlook starts in the background if it isn't open. The New Outlook has no such interface: use the drop folder there.

## Laptop drop folder

1. Put Outlook messages in `inbox/incoming/` (`.msg` or `.eml`). Attachments stored inside the message are unpacked automatically, including forwarded emails attached as items.
2. If the files were saved separately, put them in `inbox/attachments/<same name as the message>/`.
3. A loose PDF or workbook dropped straight into `inbox/incoming/` is classified on its own.
4. Or drop files anywhere on a page (or click **Add mail files**): they are saved into the same folder and read at once.
5. A zip of two or more saved emails, with no more loose documents than emails, is taken apart into those emails, each read on its own; a zip of documents stays one file.
6. While the dashboard is open, files put into the folder are read by themselves within a minute. Otherwise click **Process new mail** on the dashboard, or run `python -m controller_inbox run` (or `ingest` for the scripts only).

Originals move to `inbox/processed/`, by day; the files that came beside a message go in a folder with its name, so the day's folder can be dropped in again as it is. Unpacked copies are written to `inbox/extracted/`. A file that cannot be read moves to `inbox/failed/` with a `.why.txt` note instead of being retried forever. When the disk is full, another program holds the database or the database is damaged, the files stay in the drop folder and are read on the next run.

A long scan doesn't hold up the mail behind it. While mail comes in, the scanned pages of one file are read for a minute, and those of one email for three; the file then says at its top which pages aren't read yet, and they are read once the other mail is in (**Reading the rest of long scans**), before the local model starts. The fraud check sees each page, and the email is filed again from the whole file. At most 40 scanned pages of a PDF are read; one with more says which it didn't. **Stop** in the bar at the top ends reading after the page or email being read: the mail that is left stays in the drop folder, and pages that are left wait for the next run. A file over 20 MB is read after the others, a damaged PDF is given up on after a minute, and a file CloseDesk was closed on three times moves to `inbox/failed/`.

Mail is identified by its `Message-ID`, so the same email saved twice — or once as `.msg` and once as `.eml` — is one record. A message the model already read, or that you corrected, is never reset by dropping it again.

A picture in the body of an email (a photo of a receipt, a pasted screenshot, a letter sent as a picture) is listed, read and checked for payment fraud like an attached one; logos, signature pictures and tracking pixels are left out. A zip's files are read, and those of zips inside it, three deep. What an email only links to (a file shared from OneDrive) or holds in a form that can't be opened is listed by name with a note that says so. An encrypted email says that it is, and stays with what needs you.

Supported attachments: PDF, Excel (`.xlsx`, `.xlsm`, `.xls`), Word (`.docx`, with its footnotes and comments), PowerPoint (`.pptx`, `.ppsx`), CSV, TSV, TXT, RTF, HTML, XML, and ZIP. A `.doc` or `.xls` that is really RTF, a web page or a newer Office file, as many programs send, is read as what it is. A Word 97–2003 `.doc`, an `.xlsb`, an OpenDocument file and an iPhone's HEIC photo can't be read: the file's card and its text say which kind it is, that nothing in it was checked, and what to ask the sender for. Scanned PDF pages and pictures are read with OCR on the laptop: the launchers install the RapidOCR add-on (`pip install -e ".[ocr]"`, Python 3.12 or older), and Tesseract is used instead if that's what is installed. A page fed sideways or saved in strips is read as a viewer shows it, and one with only a line typed on it ("Scanned with CamScanner", a fax's header) is read as the scan it is. A scanned page says so in the text, so figures from it can be checked against the file. **Settings** shows which OCR is in use.

## Scripts extract. The local model decides.

- **Scripts** read every file and pull invoice numbers, amounts, due dates, and the payment-instruction check. They also draft a folder and a summary, so the board works before — or without — a model. A "please wire this to the new account" message stays critical even if a model would call it routine.
- **The local model** (LM Studio / Bionic, or Ollama) reads a short plain-text packet — never the raw PDF — and chooses the category, the folder, a one-line summary, and the tasks. The most important mail is read first.
- **Learning** is the correction box on each message. Say what it should be and why. Mail like it from that sender is classified that way next time, the model never overwrites the message you fixed, and the example is appended to `data/training/corrections.jsonl`. A saved correction does not silence a new payment-instruction warning, and never files away an invoice, a request or a question as a newsletter. An address that sends many companies' mail (QuickBooks, Bill.com, a scanner, a colleague passing mail on) isn't taken for one vendor. An email filed by a correction of another one says which, with **Stop filing mail this way**; **Settings → Teaching it** lists them all, each with **Remove**.

### Built for a small model on a laptop

No configuration is needed: `CONTROLLER_INBOX_LLM=auto` (the default) uses a model whenever LM Studio is on the computer (or another model server answers), and files from the script draft when it does not. `python -m controller_inbox llm-check` shows the loaded model, times a sample reading, and estimates how long the waiting queue will take.

CloseDesk uses the model you have loaded in LM Studio. With nothing loaded, it loads one itself as it starts (the bar at the top says *Loading a model in LM Studio*), once the new mail is copied in and before the model reads it (so the mail isn't held back while it loads): the chat model it last saw loaded, if it is still downloaded; otherwise the biggest chat model of up to about 8B you have downloaded (by the count LM Studio gives or the model's name, *llama-3.1-8b*; by its size, up to about 10 GB, when neither says, so a 14B at about 9 GB isn't taken for an 8B) that fits this computer's memory with Settings' minimum context, or the smallest that fits when none is that small (a general chat model before a coding one, never a page reader or a search model). Any size can still be chosen in Settings; the automatic choice only prefers one that fits. When LM Studio doesn't say how big its models are, or runs on another computer, only the one last seen loaded is loaded, and otherwise Settings says to choose one. It never takes the first model on LM Studio's list, which with just-in-time loading is every model you have downloaded, and it never unloads a model you loaded. If LM Studio can't load the one it chose, the start says why and the mail is filed without a model; it isn't asked to load that model on its own again for half an hour. `CONTROLLER_INBOX_LLM_MODEL` pins a model instead, and then nothing is loaded for you.

CloseDesk also opens LM Studio itself. As it starts, unless the model is off (`CONTROLLER_INBOX_LLM=false`), its address is on another computer or is Ollama's, or Settings says not to, it opens LM Studio's own program the way a person does, waits until `lms daemon status` sees it running, has it start its server (`lms server start --port` with the address's port) and loads the model, in the background. The order matters: `lms` alone starts an LM Studio without a window, which then can't be opened. The mail that was filed without the model meanwhile is read with it once it is ready. Later, when LM Studio has gone for 40 seconds (closed, crashed, the computer slept), it is brought back once; closed again, it is left closed until you start it. LM Studio stays open when CloseDesk closes. LM Studio's own files are never read or written, the commands are fixed, and the very first opening of LM Studio is yours, as it asks you to agree to its terms.

Every reading loads the model first if LM Studio has unloaded it since (an idle model is unloaded after a while, and a restart unloads everything): **Process new mail**, **Sync now** and the automatic sync, the scheduled run and `watch` have LM Studio load the model that reads the mail, with the context that fits it (below), before the first email, and wait for a load LM Studio already has under way. The bar at the top says *Loading a model in LM Studio* meanwhile. Otherwise the first email's own request would have LM Studio load it, inside the time an email may take and with LM Studio's shorter default context.

A big model on a laptop can write slowly (a few words a second). The reading takes the reply as it is written, so it waits as long as words keep coming: the time limit is how long the model may go without a word, not how long a whole reply may take. It is the wait CloseDesk works out for the model (below), and at least 90 seconds. A model that sends nothing that long is given twice as long (at least 5 minutes) for the rest of the run. The reading stops only when LM Studio has stopped (it refuses connections), when it is still loading the model after 10 minutes, or when the model sends nothing even in that longer wait (for a 27B, about 7 minutes, then about 14; with a wait of your own in Settings → **Local model**, twice that); the note says which, and for a slow model names a smaller downloaded one that would answer faster: *Stopped reading: gemma-3-27b takes over 816 s an email on this computer. qwen3-8b would fit and answer faster: choose it in Settings → Local model.*

When the model answering is too big for this computer's memory (with the context LM Studio loaded it with), or slow at reading mail (more than about 45 seconds an email: the middle time of the last reading of three emails or more, so the first email waiting for the model to load doesn't count against it), and a smaller downloaded model would fit, Settings and Today suggest it once: *gemma-3-27b takes about 70 s an email on this computer. qwen3-8b would fit and answer faster.* **Load** switches to it the same way as the list below; **Keep** leaves yours, and CloseDesk doesn't suggest against that model again. Nothing is switched without your click.

What a model needs is its download, its context (about 128 KB a token for an 8B, more for a bigger model: about 230 KB for a 31B) and about 1 GB to work in. It is compared with what this computer can give a model: on a Mac with Apple's chip, the share macOS lets the graphics side use (about two thirds of a Mac with 36 GB or less, three quarters above); on a PC, three quarters of its memory, or, with a graphics card (NVIDIA, or any card Windows lists with its memory), the card's memory, since a model runs at speed only there. At least 4 GB is always left for the computer, Outlook and the browser. The warnings say which was used: *gemma-4-31b needs about 24 GB of memory with a 16,384-token context, and this Mac can give a model about 21 GB of its 32 GB* or *… and this PC's graphics card has 8 GB*. The card is looked for once a run, for at most two seconds; when it can't be read, the computer's memory is used.

You can also change the model from CloseDesk itself. **Settings → Model that answers your questions** lists the chat models LM Studio has downloaded, and **Load and use** has LM Studio load the one you pick. It is loaded with the context that fits it (below). The chat model loaded before is unloaded first, so two don't share the memory. The page reader (OvisOCR2) and the search model are left as they are. If LM Studio can't load the new one (not enough memory), the one before is loaded back and Settings says why. Loading takes a minute or two on a laptop; while an answer is being written it isn't started: stop the answer or let it finish first. The model that reads pages is chosen in Settings too (below).

**CloseDesk fits itself to whatever chat model is loaded.** The context it asks LM Studio for (when it loads a model at the start, on **Load and use**, and when the chat raises a model loaded with less) is Settings' minimum for a model that fits this computer's memory with it, and for a bigger one the largest of the slider's steps that fits, never under 4,096 tokens (or the most the model supports): the minimum is "at most" for a big model. A 31B model on a 32 GB Mac gets 8,192 tokens, an 8B the whole 16,384. If an answer still runs out of memory, CloseDesk offers to load it again smaller, as below.

A question can take a few minutes on a laptop without a graphics card, because the model reads the email and its files before it writes a word. How long the chat waits for that first word is worked out for each model: from how fast it read the chat's earlier questions and the new mail on this computer (measured on every answer and every email read), else from how long it took an email in the last reading, else from its size (about 2 minutes for an 8B, 6 to 10 for a 27B to 32B, half as long again for a model that thinks before it answers), and never less than 5 minutes for the chat. The reading of mail waits at least as long between words, and a file's summary or a question about related mail while mail is processed waits at least as long for its whole reply, longer when it needs it (below). Settings → **Local model** shows what was chosen for the model answering (*gemma-3-27b: 8,192-token context, waits up to 9 minutes (set automatically)*) and takes a wait of your own in minutes (2 to 120), kept for that model, or **Automatic** to go back. While it waits, the chat says what the model is reading and, once the model's speed has been measured on this computer, about how long that takes: *Reading 3 emails and 2 files… about 2 minutes*, over a bar that fills on that estimate. Past it, the chat says *Taking longer than usual…* and the bar keeps moving rather than sitting full; once the words arrive, *Writing the answer…*. The speed is measured from every answer (how long the model took to read the prompt, and how fast it wrote), so the estimates get closer as you use it. A model that reasons before it answers (Qwen3, DeepSeek-R1, gpt-oss) shows its reasoning as it comes, in a small **Thinking…** box that keeps its last few lines in view; when the answer starts the box closes and stays above it as *Thought for 40 s*, to open if you want to read it. The reasoning is never part of the answer, the saved conversation, or what the model is given of the conversation next time. A model that is busy loading or reading isn't taken for one that has stopped. If it does run out of time (not out of memory: that keeps its own advice), the chat gives the lookup answer and, under it, says how long the model had and how long it likely needs: *The local model needed more time than CloseDesk gives it (5 minutes). qwen3-32b usually needs about 9 minutes for a question like this on this computer.* The minutes box is filled in with that (worked out from the model's measured reading speed and the size of this question, else its size, else how long it had taken when it was cut off), and **Save and ask again** keeps the new wait for that model and asks the same question again in the same conversation. (`CONTROLLER_INBOX_LLM_TIMEOUT` still sets a longer least wait, for developers.)

| Problem with small models | What CloseDesk does |
| --- | --- |
| Short context windows | Each packet is plain text under a hard budget (`CONTROLLER_INBOX_LLM_MAX_PROMPT_CHARS`, default 6000). |
| Chatty or fenced JSON | Structured output is requested when the server supports it; fenced, chatty, or trailing-comma replies are still parsed. |
| Invented numbers | A summary quoting an amount (in any currency) or a date that is not in the email is replaced by the script summary, and a task that does is left out. |
| Invented dates | An action due date that is not in the email is replaced by the email's own date, or dropped if it has none (kept in the task note). |
| Forgotten deadlines | A task with a due date the scripts found stays on the list when the model's tasks have none for that day; "No action required" is no task. |
| Emails it can't answer about | One whose reply can't be used is asked about once more with room to finish, then stays waiting with its script draft, and is read after the others on the next run. Five in a row stop the run's reading. |
| Burying real work | A task due within a week keeps the email in Important. |
| Treating a bank change as routine | Fraud stays in Important as critical; "update the vendor's bank account" tasks are removed and the summary becomes a verify-by-phone warning. |
| Slow or crashed server | The model is resolved once per run and its reply read as it is written, so a slow model isn't cut off. If the server stops answering, is still loading the model after 10 minutes, or the model sends nothing for twice the wait worked out for it (at least 5 minutes), the run stops asking, says which, and the mail stays filed. |

Every correction a guard makes is shown on the message under **Why it is here** (**Why this was flagged** on mail that is held or to be checked first).

### Attachments and Ask CloseDesk

Attachments become text the model can find its way around: PDF pages (with a note when a page is a scan), every workbook sheet with cell references and formulas (`C4: 1,800 (=SUM(C2:C3))`), Word documents in reading order with tracked changes and comments, slides with speaker notes, and CSV tables. Emails attached to a `.msg` are opened too, with their own files.

PDFs are read from where each character sits on the page, not as a text stream, so letter-spaced or kerned text comes out as words (`Jonathan Alvarez`, not `J o n a t h a n`) and a spreadsheet saved as PDF keeps its columns: a blank cell no longer shifts the values after it into the wrong column. Every table (PDF, Word, PowerPoint, workbook, CSV) with a header row is written so each row names its columns and says which are empty, `Employee: Jonathan Alvarez | Department: not listed | Manager: Priya Raman` (in a sheet, `C5 (Department): Finance`), so a question about one person or account needs only that line. A wide sheet printed across two pages has its second-page columns tied back to the right row; a cell wrapped onto two lines stays in its row; merged Word cells are handled. A schedule saved from Excel as PDF is read by its columns, not by the gaps on each line, so cells printed closer together than a word space stay apart: the accounting format's `$` stays with its figure (`$ -` reads as 0), a right-aligned date doesn't run into the task beside it, a heading wrapped onto two lines or merged across columns (`Q3 2026` over *Actual* and *Budget*) names the right columns, names turned on their side head their columns, and a category merged down the rows is repeated on each of them (not on the subtotal). Accounts side by side in the accounting format (a bank reconciliation) keep a column each, row labels without a heading (*Adjusted bank balance*) name their rows, a wide sheet that repeats its row names on the next page is read as one table, and subtotals written last (*Finance Subtotal*) are kept out of totals. Files already in the inbox are read again this way once, on the next **Process new mail** or overnight run (scanned PDFs keep their OCR text).

Bills are listed as Bills to pay has them: by a day (*due by Friday*), an amount (*over $5,000*), the largest first (*what's our biggest bill this month?*) or how they stand (*not on hold*), and an answer about one vendor says so. *What came in yesterday?* and *what bills came in last week?* list the mail of those days, the newest twelve and how many there are. *Which of those are overdue?* keeps to the bills just listed. A question of only a day or an amount (*and Friday?*, *what about under $1,000?*) asks the last one again with it, and a line above the answer says how it was read.

A list of emails holds the six that fit best. When more match, the answer says how many there are (*25 emails are from “Maya”*): CloseDesk counts them itself, and gives the count to the model. A question can hold 4,000 characters, a pasted email or list included; the box says when it is longer, and doesn't send it cut.

You can always ask. While the local model starts, loads or is away, or your mail is still being checked for payment fraud (no model is asked anything until that is done), the chat answers at once with what can be looked up: a list of bills, what is due, what is on hold. A question that needs the model (a summary, a draft, anything in its own words) says so in one line and waits. Its full answer takes that place in the conversation once the model is ready. Meanwhile you can ask something else, leave the page or close CloseDesk; **Don't wait** keeps what was looked up. When the full answer comes where you can't see it, or while CloseDesk is closed or out of sight, CloseDesk says so the next time you look, until you have seen it. After 12 hours it stops waiting and says so. It also says so when the model ran out of time, with the offer of more, and when the email you asked about was removed in the meantime: then what was looked up stays, and no other email is answered about instead. An email held as possible payment fraud in the meantime is kept from the model here too.

Files added to the chat are read for each question about them; other questions are about your mail as before. Two files with the same name added together are both kept (*invoice.pdf*, *invoice (2).pdf*). A file added later under a name the chat already has replaces that one, and the chat says so. *This file*, *the workbook* or its name means the added file, also after an answer that listed an email. A damaged file, or one locked with a password, is not added, and the chat says so.

In the chat, a reference such as [1] opens the file it is about: the file named in the same sentence, or the email's only file when the sentence cites a page, sheet or cell. A PDF opens in a new tab at the cited page; other files open in the text view at the cited page, slide or sheet, with the cited cell's row marked. File names in an answer are links too.

When you ask about an email, the chat starts from that email, its file list, and the sections that match your question, sized to the model's context window. The email's own text keeps its place beside a long file; when it doesn't fit whole, its start and the part your question is about are read, and the line under the answer names it. For a table, the rows and columns your question names are copied to the top first, so a small model starts from the right cell: *how much do we owe Harbor Steel in the 31-60 bucket?* starts from `Harbor Steel LLC → 31 - 60 Days: $22,150.00`, and *which vendors are over 90 days?* gets that column for every vendor. Without a model, the lookup answer shows those rows too. A question that needs the rows worked out, however it is put (*total past due AR*, *H2 revenue for Silverline*, *which accrual went up the most this quarter*, *AR by payment terms*), is turned into a query: the file's tables are loaded into a database held in memory, the model is shown their columns, the names they hold and the columns each row works out from others (*Total = Current + 1-30 + …*), and writes one SQL query; CloseDesk runs it exactly and puts the query and its result above the file text, for the model to check against your question. The model only plans; the adding up is done by the database, which is read-only and dropped after the question. When the tables can't answer the question (another period, a figure the sheet doesn't hold), no query is used. A sheet that lays one quantity across its columns (who owes whom, months, each person's shift) is also given to the query one value per row, so *which entities owe SG06* or *PTO days per person* is a filter and a count, and details printed beside a table (pay date, prepared by) can be queried too. The query costs one short extra call. `CONTROLLER_INBOX_TABLE_QUERY_THINKING=true` lets a model that can think (Qwen 3.5 in LM Studio) think it through first: on the hardest questions it is right about twice as often, but it adds a few hundred tokens of thinking to each one, so it is off by default. `CONTROLLER_INBOX_TABLE_QUERIES=false` turns the step off. If the server supports tools (LM Studio does), the model can also search other mail, open another email, read a page or sheet, read exact cells, trace a total back to its inputs, rank how every row changed between two columns (Q3 actual → Q4 budget), work out sums, percentages and deadlines exactly (small models get these wrong in their heads), and write down what it found. It then checks its answer against those notes before you see it. The notes stay on the email page (**Notes from Ask CloseDesk**) and come back when a later question is on the same subject. When the files the question is about fit in the prompt whole and the question asks for nothing to be worked out or found in other mail (*when is this invoice due*, *what does the IRS want*, *summarize this file*), the tools would have nothing left to read: the answer is written in one pass and appears as it is written, and the figure check below still runs on it.

CloseDesk needs a context window of at least 16,384 tokens, enough for most attachments to be read whole (about 16 PDF or Word pages, or 1,400 workbook cells). If LM Studio loaded the model with less, the first question reloads it with 16,384 (for a model too big for that on this computer, the most that fits, as above), or goes back to the old size if memory runs short. It isn't raised past what CloseDesk's memory estimate says fits (Settings says why), and if an answer then runs out of memory (LM Studio's "Compute error") with a context CloseDesk gave the model, nothing is reloaded until you say so. The chat gives the lookup answer and, under it, offers the smaller context: *gemma-3-27b ran out of memory with a 16,384-token context. Reload it with 8,192? Long attachments are then read a section at a time.* The size offered is the one the model last answered with, else the next step down, never under 4,096 tokens. **Reload and ask again** has LM Studio load it with that and asks the same question again in the same conversation (if that size runs out too, the next one down is offered the same way), and the model isn't raised again until the minimum is changed, also after CloseDesk is opened again; **Keep as is** puts the offer away and changes nothing. Settings → **Local model** offers the same (**Reload with 8,192**). At 4,096 tokens there is no smaller size, and Settings says to choose a smaller model. A model you loaded yourself in LM Studio is never reloaded: the chat says what **Context Length** to reload it with there. When the reading of mail (overnight, **Process new mail**, **Sync now**) runs out of memory this way, it stops using the model for that run, the rest of the mail is filed without it, and the note after the run says Settings → **Local model** can reload it smaller. The **Settings** slider changes this minimum; lowering it reloads a model CloseDesk loaded or raised with more right away (one you loaded yourself in LM Studio is left as it is), from Off to 131,072, and shows as you drag how many pages and cells each size reads at once and how much memory it takes (`CONTROLLER_INBOX_MIN_CONTEXT_TOKENS` sets the starting value). With other servers, or if that fails, the chat says which files it only partly read and how to raise it (LM Studio → My Models → Context Length). Asked to summarize a file that doesn't fit, it reads the opening plus the lines that differ from page to page (findings, totals, names), so a 24-page report still gets its page-17 finding.

Every written answer is checked against what was read before it's final. A worked-out figure (a change, total or percentage) is recomputed from the numbers beside it and corrected if the model slipped, and a total written under a list of amounts is checked against their sum; a page or cell citation that points to the wrong place is corrected when one other page or cell clearly holds it; a figure cited to the wrong file is pointed out; and a figure that isn't in any email or file read is flagged under the answer. Corrections are listed under the answer with a tick, so nothing changes silently; a figure to check before you rely on it is listed with a warning sign, and the list is then amber.

The overnight run also summarizes the longest attachments (`CONTROLLER_INBOX_OVERNIGHT_FILE_SUMMARIES`, default 20 a night, most important mail first), with every figure and page checked against the file and unsupported lines dropped. "Summarize this file" is then answered at once, and a file too long to read whole gets the summary as its map. A summary is only used while the file's text is unchanged. Nothing comes back from the model until a summary is written whole (thinking included), so each waits as long as the model needs: at least the wait in Settings → **Local model** (above), longer when its measured speeds say a file this long takes longer (a try asked again with more room to think gets the time that room needs), and never less than 5 minutes. Settings says so when that is longer than the chat's wait: *gemma-4-12b: 8,192-token context, waits up to 5 minutes (set automatically), and up to 12 minutes for a file's summary.* The speeds come from the chat and from the reading of new mail just before, so even a model never asked anything in the chat gets the time it needs on its first long file. While a summary is written, the bar at the top says how long the model may take on it and how long it has taken so far (*Summarizing attachments · 1 of 2 · Q3 pack.pdf (up to 12 minutes) · 3 minutes so far*), and its **Stop** hangs up on the model at once: the rest of the run carries on, and the files it didn't get to are summarized next run. When one still runs out of time, that run's summaries stop there rather than trying the next long file only to run out the same way, it asks no related-mail questions either (LM Studio may still be busy with the file it was given up on), and the run's note says so: *Stopped summarizing files: gemma-4-12b took longer than 6 minutes on Q3 pack.pdf. CloseDesk waits up to 12 minutes next time, or Settings → Local model → Wait up to … minutes can give it longer now.* A workspace opened after such a run (one at the start that nobody watched, say) shows that note once. The next run summarizes the other files first, then tries that one with twice the wait it ran out of, yours included (up to 30 minutes, or the wait you set when that is longer). A file that runs out of that is left until a longer wait is set in Settings, so it never holds up the rest: the note says that instead of promising more time, and Settings names it (*Left until a longer wait is set: Q3 pack.pdf.*). The model's questions about related mail wait, and are left, the same way. When the model crashes, is unloaded or gives another error on a file, that run's summaries stop too, the note says why, and the next run summarizes the others first and then tries that one; after three runs that failed on the same file it goes without a summary until its text changes or another model is loaded.

Search by meaning: load an embedding model in LM Studio next to the chat model (LM Studio ships **nomic-embed-text**) and the overnight run indexes every email and every section of its files on the laptop. Ask CloseDesk and its search tool then also find mail that says the same thing in other words ("the team trip in Portugal" finds the memo about the Lisbon offsite). A match in meaning has to stand out from the rest of the mail to count; an email with every word of the question still comes first. Without an embedding model, or when it doesn't answer, search is keyword-only, and the chat says so. A text longer than the model reads at once is found by its beginning. `CONTROLLER_INBOX_EMBEDDING_MODEL` picks one (or `off`), and `CONTROLLER_INBOX_EMBEDDING_BASE_URL` points to another server.

An email flagged as possible payment fraud is never given to the model: not its text, its files, its subject or who sent it, whether you ask about it, it turns up in a search, or the overnight reading reaches it. The model is told only that an email is held; the list beside the answer shows you which one. Search finds it by the words in its subject and its sender's name, not by meaning. A reply or forward that quotes it (a colleague's "can you confirm?" above it) is given to the model with only what that sender wrote and the figures in that, without the held email's files. Asked about it, Ask CloseDesk says why it is held and to verify it by phone. Its files don't download, and it doesn't open in your mail app or download as an email, where its links and files would work. You can still read its text on the page; its files' text isn't shown until it is cleared. Marking it **Not fraud** (or trusting its sender) lifts all of this.

### Scanned pages read two ways

OCR reads a scanned page's words but loses its table: the title runs into the column names and a row's figures land on the wrong line. When LM Studio has a model that can look at pictures, CloseDesk also shows it the page itself and asks for an exact transcription with every table as a table. The two readings are kept side by side and compared figure by figure.

The model that reads pages:

- **OvisOCR2** (recommended): a small model (0.85B, Apache-2.0) made for reading document pages. Download it in LM Studio (search *OvisOCR2*, the `ATH-MaaS_OvisOCR2-GGUF` build at Q8_0, about 1 GB); it doesn't need to be loaded. Before reading pages CloseDesk has LM Studio load it with room for a page and its reading (a 20,480-token context), and again if LM Studio unloaded it since; the chat model stays loaded beside it. If LM Studio can't load it (not enough memory), scans are read the older way meanwhile (below) and the chat says why; it is asked again after half an hour or when Settings is saved, and then reads again the pages read the older way. It is shown the page at about 190 DPI (2,048 pixels on the long side) and asked its own way (tables in HTML, merged headings kept); account and routing numbers in its tables are masked. It was the most accurate reader we measured and the fastest, see below.
- Otherwise, the older method: the chat model's own vision when it can see (**Qwen3.5** 4B or 9B, Gemma 3; LM Studio shows an eye icon beside it), at about 100 DPI, side by side with OCR; with no model that can see, OCR alone.

**Settings → Reading scans with the model's vision** says which model reads pages, and the list there picks another one. **Automatic** uses a document reader when LM Studio has one, then the chat model. **Settings → Models CloseDesk uses** lists each job (answering questions, reading scanned pages, finding mail by meaning, OCR) with the model doing it and whether it is loaded, downloaded (LM Studio loads it when needed) or missing; when scans are read the older way it says so, and why (OvisOCR2 not downloaded, LM Studio couldn't load it, another model chosen in Settings, reading turned off).

In **Ask CloseDesk**, a question about a scan shows the page reader at work (*OvisOCR2 is reading statement.pdf, page 1 (1 of 2)*, with a progress bar), and every answer about a scan or picture says which reading it used: **Read by OvisOCR2**, or **Older method: OCR** (or *qwen3.5-9b + OCR*) with the reason (OvisOCR2 not available, a page it couldn't read, a read that would take longer than an answer waits, a reading that left out much of the page) and *check figures against the page*. PDFs made from Word or Excel, workbooks and documents are read from their own text and need no note.

The comparison:

- A figure both readings have is confirmed. Where they differ, both are kept, and each reading's printed totals are checked against the rows above them.
- With a document reader (OvisOCR2), the page the chat and the table lookup read is its reading, whenever it read the page. OCR's stays for a page it found nothing on, and for one where its reading stops before the page does (the last lines, or the total to pay, are missing). A note at the top of the page says so, and what OCR read differently is listed under it. An answer that uses one of those figures or dates says what OCR read and to check it against the file.
- Dates are compared like figures: 10/15/2026 and Oct 15, 2026 are the same day, and a different day is a difference, never an agreement.
- Over a PDF's own text a model's reading is never shown when any figure differs: a printed total that doesn't add up stays as printed, with what the model read listed under it.
- With a general model (Qwen3.5), the page is the model's reading when its totals hold up at least as well and most of its figures agree with OCR's; otherwise OCR's. A figure in an answer that only that model read (or read differently) gets a check under the answer: *check it against the file*.
- The file's page (and the workspace's file view) shows both readings side by side, the figures they differ on marked.

What a page says goes through the fraud check as soon as it is read, before it is kept: an email it would have been held for is held then, no more of its pages are read, and Ask CloseDesk is given none of it. Marking it **Not fraud** lifts that, as ever. Then the email's amount, due date, invoice number and tasks are read again from the page as shown. Where OCR read another amount, date or number, the bill and its task say so (*This scan was read two ways, and OCR read $2,678.54 for the total: check it against the file*); a total that the reader's own rows don't come to doesn't replace OCR's; and a scan that only the page reader could read says that too. What you corrected yourself always wins. The search finds the words the page reader read.

When LM Studio stops answering, the read stops, says how many pages are left, and doesn't count it against the page. A page the reader itself couldn't read twice is left out of automatic reads; a question about the file offers it again. A long file is read 20 pages at a time.

Pages read this way: a scanned PDF's pages, a picture, and a PDF page whose table doesn't add up as read. The original is never changed: the first reading stays stored, the model's beside it, and a reading is only used while the file is the same one it was made from.

Looking at a page is slow on a laptop without a graphics card (minutes a page; a graphics card or Apple silicon is many times faster), so CloseDesk times each page on this computer and says how long a read will take before it starts one. **Settings → Reading scans with the model's vision** chooses:

- **Automatically** (default): the overnight run reads waiting scans for up to 30 minutes (`CONTROLLER_INBOX_VISION_MINUTES_PER_RUN`), and starting CloseDesk reads none. With a document reader, scans are read by default: **Process new mail** reads waiting scans for as long as the overnight run does, and a question about a scan not read yet waits for its reading, page by page, when that takes under 10 minutes (before this computer's speed is known, for up to 3 pages); a longer read is offered. With a general model, **Process new mail** only reads pages this computer reads in under a minute, and when you ask about a scan, pages that take under a minute in all are read before the answer; a longer read is offered under the answer with its time (*Read 2 pages with the vision model as well: about 18 minutes on this computer*), runs in the background, and **Ask again** answers from both readings.
- **Only when I ask**: nothing is read until you click **Read with the vision model** on the file or under an answer.
- **Off**.

A read runs in the background, one page at a time; **Stop** in the bar at the top ends it after the page being read. The model reads greedily (the most faithful copy of each figure); when it falls into repeating a line or a cell, the reading is stopped there and the page is read once more with the sampling Qwen recommends, which breaks the loop. A reading cut off at the length limit is not used (the page stays OCR's), and a page the model fails on twice is only read again when you ask.

Measured on 29 scanned pages of 26 documents none of the models had seen, in three sets: a month-end close package (balance sheet, income statement, trial balance, AP register, GL detail and schedules), a second company's schedules with 6 pages of real published annual reports, and invoices, purchase orders, receipts and bank statements in different vendors' and banks' layouts. Each was made an image-only scan (tilt, noise, JPEG compression) and every figure checked against the original:

| | OCR alone | OCR + Qwen3.5 9B | OCR + OvisOCR2 |
|---|---:|---:|---:|
| Figures in their right row (on the line naming their row) | 26.8% | 85.5% | **99.6%** |
| Figures found | 83.4% | 92.6% | **99.6%** |
| Figures read that are nowhere on the page | 24 | 24 | **0** |
| Time a page (4-core server, no graphics card) | 4 s | 8.4 min | 2.9 min |

By kind of document (figures in their right row, and figures read that aren't on the page):

| Kind of document | Pages | OCR alone | OCR + Qwen3.5 9B | OCR + OvisOCR2 |
|---|---:|---:|---:|---:|
| Invoices | 4 | 42.6%, 0 wrong | 100%, 0 wrong | 100%, 0 wrong |
| Purchase orders | 2 | 20.8%, 0 wrong | 100%, 0 wrong | 100%, 0 wrong |
| Receipts | 2 | 25.0%, 0 wrong | 100%, 0 wrong | 100%, 0 wrong |
| Bank statements | 2 | 13.6%, 0 wrong | 100%, 0 wrong | 100%, 0 wrong |
| Financial statements | 4 | 25.6%, 0 wrong | 99.0%, 1 wrong | 100%, 0 wrong |
| Annual report pages | 3 | 3.1%, 0 wrong | 100%, 0 wrong | 100%, 0 wrong |
| Registers and ledgers | 7 | 14.4%, 23 wrong | 38.9%, 22 wrong | 100%, 0 wrong |
| Schedules and reports | 5 | 38.8%, 1 wrong | 95.2%, 1 wrong | 98.9%, 0 wrong |

On their own, before the comparison with OCR, OvisOCR2 read 0 figures that aren't on the page and Qwen3.5 9B 137, mostly on dense registers and ledgers in small print; that is why CloseDesk kept OCR's reading on 4 of the 29 pages for Qwen3.5 9B and on 0 for OvisOCR2. The choice rule and the heading handling were tuned on the close package; on the other two sets (14 documents), never used for tuning: 100% in the right row with OvisOCR2, 100% with Qwen3.5 9B, 24.7% with OCR alone. A graphics card or Apple silicon reads pages many times faster, and CloseDesk measures it on each computer.

### Finding tables on a page

On a scan, the Page tab outlines each table with a small layout model that looks at the page itself: RapidAI's YOLOv8n "general6" layout model (12 MB, Apache-2.0, about a quarter of a second a page on a laptop's processor). It runs with ONNX Runtime, which the OCR add-on installs, and nothing fetches it unasked: **Settings → Reading scans** says what it is, its size and where it comes from (modelscope.cn), and its button downloads it once (checked against its SHA-256) into `data/models/`; the same place removes it. Without it, a table is found only where OCR's boxes line up in columns, as before. A table the model sees is made from the OCR boxes inside it; a totals line printed just under it is taken in.

Measured on 84 scanned pages none of this was tuned on, against the cells known to be in each table (the share of them inside a table found, and the share of what was inside found tables that is a table cell):

| | Invoices, statements, schedules (18 pages) | Annual-report pages (66) |
|---|---:|---:|
| OCR's boxes lining up (before) | 46.8% found, 91.5% precise | 59.6% found, 92.6% precise |
| **Layout model (CloseDesk)** | **99.9% found, 86.5% precise** | **98.0% found, 90.8% precise** |

On 12 letters with no table it found none. Seven layout models from the same project were compared (7 MB to 214 MB); the larger ones were no better and up to 15 times slower. Most of what counts against precision is a table's own heading or a line printed beside it, taken in with the table.

### Fixing what was read

In the Page tab, click any box to fix what was read there: type what the page says and **Save fix**. **Mark a table** and drag across a table CloseDesk missed to make it one; open a table and click **Not a table** to remove an outline. **Undo** in the message after each fix takes it back, and so does **Undo my fix** on the box.

- **On this file, at once:** the box shows your text (blue), and the file's text that answers, summaries, search and the chat read has it too, on the same row. Where the text can't tell which of several places it is, the message says the text is as it was.
- **On the sender's later scans:** a word or a name you fixed is put right on the Page tab where OCR reads it the same way (blue, *Fixed from what you taught it*; **It was right here** keeps the reading on that file). A figure never is, nor words with another number in them ("Net 30"): an amount, a date or a number is different on every invoice. A table you drew is found again on their next page where its first line's words are printed, and an outline you removed stays removed there.
- **As training examples:** `closedesk export-fixes [folder]` writes every page you fixed as a picture, with its tables after your fixes (as JSON and in YOLO's label format) and each fixed box with what was read and what the page says. Those are what's needed to test a new table finder or reading model on your own files, or to train one once there are a few hundred. Nothing is trained on this computer: that needs a graphics card.

### Tables in real-world PDFs

CloseDesk's own reader is built for the schedules accounting programs print (aging reports, registers, statements from Excel), and reads them well. Published PDFs (annual reports, filings, rate pages) are laid out differently: columns far apart, headings over several columns, a "$" set apart from its figure. There it missed many tables. So each page of a PDF with figures on it is now also read by **Camelot** (MIT licence, runs on this computer, about half a second a page), and Camelot's tables are added beside CloseDesk's own when they read something CloseDesk's didn't:

- figures CloseDesk didn't read (a table it missed, or read in part);
- rows without figures it didn't read (a table of contents, a list by date);
- or rows whose figures CloseDesk read under the wrong names (a label run into the row above), unless CloseDesk's table of those figures adds up to its printed totals.

CloseDesk's own tables are never taken away: every rule tried for replacing them made some of the schedules it reads well worse. A page of prose Camelot reads as a table is left out, and so are letters, and a table that is CloseDesk's own rows again with the letterhead above them. Camelot's tables are written the way CloseDesk writes tables (`Label: value` rows), with their heading lines as printed.

Camelot is installed by the launchers, tried once: where it can't be installed (an Intel Mac older than macOS 12 has no OpenCV build for it) that is remembered in `.venv/closedesk-setup.json` and it isn't tried again on each start, until an update changes what it needs (delete the file to try again). When only its download was stopped (no internet, a proxy that refused), the launcher downloads it again beside CloseDesk, at the next start and then once a day at most, and the start after that adds it from the disk; so it does for the OCR reader. Where it isn't installed or it fails on a file, PDFs are read exactly as before.

How it was measured: the rows of the tables on real pages, as the FinTabNet and ParseBench benchmarks mark them, a row counting as read when its figures and its words both match. *Annual reports* are 240 FinTabNet pages from companies' annual reports; the *mixed set* is 180 ParseBench pages (insurance rate filings, fund reports, SEC filings, schedules, timetables). The rules were tuned on 60 and 30 of them; the *test* pages were used only to compare versions; the *fresh* pages were drawn last and looked at only to check the result.

| Rows read | Annual reports, test (60 pages) | Annual reports, fresh (120) | Mixed set, test (30) | Mixed set, fresh (120) |
|---|---:|---:|---:|---:|
| CloseDesk before (tuning and test pages together) | 51.8% | | 57.5% | |
| Camelot alone | 74.6% | 77.1% | 75.1% | 64.9% |
| **CloseDesk with Camelot** | **76.0%** | 75.1% | 72.7% | 63.1% |

So CloseDesk now reads about as many rows as Camelot alone, ahead of it on some pages and behind on others. Where it is behind, it is mostly because CloseDesk writes a group heading in front of each row under it (*MICHAEL BLOOMBERG FOR PRESIDENT \| Buy Line: 2 \| …*), which helps a question about a row but doesn't match how the benchmark writes the row; and because a table both read differently is kept as CloseDesk read it.

On CloseDesk's own 27 test workbooks (schedules, registers and invoices, each printed to PDF several ways: Chrome, Google Sheets, LibreOffice, Word, matplotlib and ReportLab), no file reads worse, and the cells read right went from 88.7% to 89.6% on one set and from 57.5% to 67.4% on the other.

### Fraud check

A bank-detail change or a request to buy gift cards **in the sender's own words** blocks an email unless you trust the sender or their domain. That holds even when the request sits in a "this email is confidential" paragraph or follows "please be aware". A real anti-fraud notice ("we will never change our bank details by email", "if you receive such an email, call us") doesn't count, and neither does the model's opinion alone. Bank-change wording below a quote marker (`From:`, `>`), which is what a forged thread looks like, or in an email attached to this one, gets a *double-check before paying* note unless the sender's own words say it was fake. Weaker signals — a reply-to on another domain, a lookalike of a known domain, a borrowed display name, pressure, a first email from an address — add up to that same note, which doesn't block anything. Trusted domains and senders count against the score: from them a bank-change request, in the email or in a file, gets a caution rather than a block, and a request for gift cards gets a call to make first. Replies are filed by what the sender wrote, so a colleague's "it wasn't them, I blocked the sender" above a quoted scam is neither flagged nor filed as an invoice.

It also remembers the account a sender is paid to, by its last four digits (the full number is never kept). When an invoice or email gives another account than the last two or more from that sender did, it gets the *double-check before paying* note and a phone-call task, however ordinary it looks: "Asks for payment to an account ending 7788. The last 3 from this sender gave 4417." Only a number beside bank words (routing, ACH, wire, IBAN) counts, not a customer number or a card, and mail that was held or cautioned teaches it nothing until you mark it **Not fraud**.

An email that passes on a held one (a forward, a reply that quotes it, or its file sent on) waits with it: its one task is to check the held email by phone, and its own tasks are back when you mark the held email **Not fraud**. Deleting the held email in Outlook, or reporting it there as junk, doesn't open its copies: mark the email that passes it on **Not fraud** once you have checked. A follow-up from the held email's sender in the same conversation ("did you get to the update?") gets the note and one task, to check the held email first, and so does another email that gives a held email's account number again, retyped or not.

An account that no earlier email named gets the same note when a colleague asks you to pay it ("Pay the Harlan bill to their new account today, 55512345"), when the email says it isn't the usual one, when a vendor whose earlier bills had no account gives one, or when a colleague passes on a known vendor's bill with another account on it. A new vendor's bank details on its bill, and an account you marked Not fraud, get none.

Some scams change no bank details. An email gets the note and a call to make, and is never held for it, when it asks to be paid by Zelle, Venmo or Cash App, in crypto or by prepaid debit card, asks for a card number with its security code, says to pay on a new site through its link from now on, wants you to sign in with your email or bank password or to scan a code to see a file, or says you were sent too much and are to wire some back. So does a new address that writes of a bill under the name of a company you hear from, at a free mail service or with a word added (`harborsteel-billing.com`). A list of ways to pay ("check, ACH or Zelle") is none of these.

Other tricks show by their shape, with no word of money. These get the note too, and a task that says what to do:

- A short email from a free or outside address that wants something it doesn't name and says not to call (someone posing as a boss).
- An address almost like your own company's, or like the one in the conversation it quotes (`acme-supply.com` for `acmesupply.com`). With bank details in the email or its files, it is **held**.
- A request for a password together with a code or bank details, or else an account stops; or a link that starts with a company's whole domain and belongs to somebody else (`acme.com.sign-in.net`).
- A fee from a private register, directory or records office you never heard from. Mail from a government site, and dues of an association, are none of these.

A list that tells how fraud is done, in a bank's or a colleague's warning about it, asks for nothing and gets no note.

The note, **Check before paying**, stands beside the email wherever it is offered as work: the lists, Today, the tasks, the digest (also printed), Bills to pay and the spreadsheets (the last column, `note`). Ask CloseDesk says it above an answer that rests on such an email, and tells the model which address it came from. **Draft reply** then says only that you have the email and will come back to them.

Tell it when it is wrong: **Not fraud**, **Trust sender**, **Trust everyone at @domain**, **This is fraud**, **Report this sender**. Each answer is logged, and one email counts once, by your last answer on it. A report makes the signals that set that email apart count for more in all mail (not that it asks for a payment or gives an account, as ordinary invoices do). **Not fraud** is about that one email and the address its answers go to: no number of them makes the check quieter for anyone else's mail. The **Fraud check** page lists trusted and reported domains, what it has learned, the flagged mail, and the full log (CSV export). From a terminal: `python -m controller_inbox trust taz.com` and `python -m controller_inbox fraud-log`.

```env
# Optional overrides (see .env.example)
CONTROLLER_INBOX_LLM=auto                     # auto | true | false
CONTROLLER_INBOX_LLM_BASE_URL=http://127.0.0.1:1234/v1   # Ollama: http://127.0.0.1:11434/v1
CONTROLLER_INBOX_LLM_MODEL=local-model        # "whatever is loaded" (else the last one loaded); set an id to pin one
```

The Bionic Studio skill in `bionic/closedesk-inbox/` lets the agent do the reading in chat and answer "what do I need to do today?" with `tool focus`.

### AP cost coding

CloseDesk makes `AP cost codes/AP cost codes.xlsx` next to the `inbox` folder (`CONTROLLER_INBOX_COST_CODES_DIR` moves it). Fill in two columns, **Description** and **Cost Code** (JDE codes with their periods, such as `1100.6110.100`); more rows, sheets or workbooks in that folder are all read (`.xlsx` or `.xlsm`; a list under other headings, or one only in another kind of file, is pointed out). JD Edwards **Business Unit**, **Object** and **Subsidiary** columns are joined into one code; other codes split over two columns need a **Full Code** column. Hidden sheets are used only when no other sheet has codes. Every AP invoice is checked against it:

* a code from the workbook written on the invoice or in the email, even where a scan read a period as a comma, an O for a zero, or dropped the business unit's leading zeros;
* otherwise the code you last confirmed for that vendor. An address many vendors' invoices come from (QuickBooks, Bill.com, a scanner, a colleague passing them on) isn't a vendor: the name on the invoice, or the one it was sent under, has to be the same. When the invoice names a job that is a business unit of the workbook (or its PO starts with one), only that job's codes are suggested: the vendor's last one there, else the same account under it. Another job's code is only mentioned, as *last used on 23092*;
* otherwise a description whose words are on the invoice. Its tax, freight and handling lines say nothing about what was bought: a code that matches only those is offered under *Also possible*, unless that line is most of the bill (a carrier's invoice).

Until the workbook has a code, AP coding says to add them first, its invoices say **Waiting for your codes**, and nothing counts them as work to do. While the workbook can't be opened (Excel has it), the suggestions there are stay as they were, and a confirmed code is never replaced. The email page shows the code with **Confirm**, or **Revise** to pick other codes (several for a split invoice). A code-shaped number on the invoice that isn't in the workbook is pointed out. The **AP coding** page lists invoices waiting for review (one you marked done, or not a bill, is under All only), and *Search all mail* finds an invoice by its code or description.

## Sample mailbox

```bash
python -m controller_inbox demo --serve
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). The sample is a September 2026 mailbox: Northwind invoice INV-10482, a Chase statement, ADP payroll, an IRS CP2000, an auditor PBC, a customer remittance, a close calendar, and a fraudulent wiring-instruction change. There is everyday mail too: a colleague's question, an approval request, a meeting invite, an IT notice, and an FYI. Once your own mail is in the database, `demo` and the **Load sample mailbox** button refuse to run so they cannot erase it; use `CONTROLLER_INBOX_DATA_DIR=./data-sample` to look at the sample separately. Loading the sample replaces only mail: your Settings choices (time zone, profile, context size), trusted and reported domains, and saved conversations stay.

| Command | What it does |
| --- | --- |
| `python -m controller_inbox run` | The everyday command: drop folder, local model, today's digest, open the dashboard |
| `python -m controller_inbox overnight` | Same, unattended, plus a log in `data/overnight/` (schedule `scripts/overnight.bat` / `.sh`) |
| `python -m controller_inbox llm-check` | Is the local model answering, and how fast |
| `python -m controller_inbox ingest` | Read the drop folder with the scripts only |
| `python -m controller_inbox serve` | Dashboard |
| `python -m controller_inbox digest` | Rebuild today's digest (`--date`, `--json`, `--history`) |
| `python -m controller_inbox demo` | Load the sample mailbox and print a digest |
| `python -m controller_inbox export` | CSV of open tasks |
| `python -m controller_inbox watch` | Keep running: drop folder (and Outlook if connected), digest each morning |
| `python -m controller_inbox status` | Counts, model status (`--json`) |
| `python -m controller_inbox tool …` | JSON tools for the Bionic agent: `queue_status`, `prepare_queue`, `save_reading`, `list_folder`, `build_digest`, `focus`, `digest_history` |

## What happens to each message

When a message arrives, CloseDesk:

1. Reads the body and attachments from the drop folder or from Microsoft Graph.
2. Extracts text from PDF, Excel, Word, PowerPoint, CSV, and HTML. Account and routing numbers are stored as last-4 only.
3. Drafts a category, a folder (important, informational, or reference), and a one-line summary from those facts. This step is fast and never waits on a model.
4. When a local model is answering, it reads the waiting messages — Important first — and replaces the draft: category, folder, importance, summary, and tasks. The guard rails above apply to every reading.
5. Scores importance from due dates, dollar amount, sender, month-end proximity, and Outlook’s own importance flag when the model has not read the message yet.
6. Turns the message into tasks you can complete in the dashboard or export to Excel.
7. Leaves the message in Outlook as it was: nothing is written back.
8. Builds the daily focus digest you can open locally, print, email to yourself, or leave for the morning from `overnight`.

## What it catches

For any inbox:

- **Replies, approvals, and meetings.** "Could you send me…?" lands in *Needs you* with a reply task. An approval request gets an "Approve or decline" task. A meeting invite gets "Accept or decline".
- **Noise stays out of the way.** Newsletters, automated notices, and FYIs go to *Worth knowing* or *Reference*.

For invoices, banking, payroll, and close (the finance profile adds the month-end view; the fraud and invoice checks run in every profile):

- **Payment-instruction / BEC trap.** “Our bank details have changed, please wire today” is treated as critical. The only task is *verify by phone*; any other task the model suggests is removed, and the summary says to phone and not to pay.
- **Duplicate invoice detection** on invoice number (the classic double-entry from a resent PDF). The email says which other one has the number and what differs, with **Same bill: close this copy** and **Different bills**, which is remembered. When the amounts differ it asks which of the two holds. A plain number ("1001") that two companies use for two different amounts is no duplicate.
- **Missing attachment** when the body says “please see attached” and nothing arrived.
- **Month-end countdown** and extra weight on recs, payroll, and workpapers in the last week of the month. A bank statement or workpaper that comes in the first ten days of a month is due five working days later: it belongs to the month being closed.
- **Cash application** vs **AP invoice** vs **outgoing wire**, so remittances and bills are not one pile.
- **CSV export** of the action list for the spreadsheet workflow you already have.
- **Local-first.** SQLite on disk. The sample mailbox needs no Azure tenant.

## Connect your real Outlook

CloseDesk talks to Outlook through **Microsoft Graph**. You need an Entra ID app registration; CloseDesk never asks for your password.

1. In [Microsoft Entra admin center](https://entra.microsoft.com) go to **Identity → Applications → App registrations → New registration**.
2. Name it `CloseDesk`. For a single company mailbox choose the single-tenant option; for a mix of work and personal accounts choose “Accounts in any organizational directory and personal Microsoft accounts”.
3. Under **Authentication**:
   - Add a platform → **Mobile and desktop applications**
   - Use the redirect `https://login.microsoftonline.com/common/oauth2/nativeclient`
   - Enable **Allow public client flows**
4. Under **API permissions** add Microsoft Graph *delegated* permissions:
   - `User.Read`
   - `Mail.Read` (required)
   - Grant admin consent if your tenant requires it
5. Copy the **Application (client) ID**. Copy `.env.example` to `.env` and set:

```env
AZURE_CLIENT_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
AZURE_TENANT_ID=common
# Time zone follows this computer. Set an IANA name to pin one, or change it in Settings.
# CONTROLLER_INBOX_TIMEZONE=auto
```

6. Sign in and pull mail:

```bash
python -m controller_inbox auth
python -m controller_inbox sync --hours 72
python -m controller_inbox serve
```

**Process new mail** and each start read Microsoft 365 too from then on. When the sign-in has run out, they don't wait for a new one: they say so, and **Sign in to Microsoft 365** in Settings → Sync inbox signs in again with a code (`python -m controller_inbox auth` does the same in a terminal).

Leave it running in the background:

```bash
python -m controller_inbox watch
```

That command polls Graph on `CONTROLLER_INBOX_POLL_SECONDS` (default 2 minutes), reads a connected classic Outlook as often as Settings → Sync inbox says (only with automatic sync on, and only while Outlook is open: it never starts it), and writes the daily digest at `CONTROLLER_INBOX_DIGEST_HOUR` (default 7:00 local), rebuilding it when new mail arrives later that day. A failed check (network, Outlook) is logged and retried on the next poll. Only one run reads the drop folder at a time (`overnight`, `run`, `watch`, and the dashboard's **Process new mail** share a lock in the data folder); a second one skips with a message. A cron equivalent if you prefer not to keep a process up:

```cron
*/15 * * * * cd /path/to/outlook-email && .venv/bin/python -m controller_inbox sync
0 7 * * *   cd /path/to/outlook-email && .venv/bin/python -m controller_inbox digest
```

### Daemon / shared mailbox (optional)

If IT would rather do app-only access against a shared mailbox, create a *confidential* client (client secret), grant the **application** Graph permission `Mail.Read` (CloseDesk only reads), then set:

```env
AZURE_CLIENT_ID=...
AZURE_TENANT_ID=your-tenant-id
AZURE_CLIENT_SECRET=...
CONTROLLER_INBOX_MAILBOX=controller@yourco.com
```

## Daily digest

The digest is the thing to read with coffee. It opens with one sentence — for example *"4 of 13 emails since Mon Sep 21 need you. 1 email held as possible payment fraud."* — and then:

- **Do not process — verify by phone** for payment-instruction changes (carried over until the verify task is done)
- **Your focus today**: up to seven items, ranked — fraud, overdue, due today, due in the next few days, new decisions, requests still waiting for an answer — one row per email with its one-line summary, and how many more open tasks and emails to look at there are
- **What came in** since the previous working day (after days away, since the first mail that came in while CloseDesk was closed), grouped into *Needs you*, *Worth knowing*, and *Filed for reference*
- **Also coming up** in the next 7 days, besides what is in the list
- **Invoices & payments** when there are any: invoices to enter and cash to apply (the finance profile adds a month-end countdown and close / bank-rec items)

The printable page has each email once, one line each: a heading says how many it has and how many of them are above. A normal day fits one sheet.

Each day is stored in SQLite (browse it under **Past digests**, or `digest --history`) and written under `data/digests/` as Markdown, HTML (standalone, printable), and JSON. `CONTROLLER_INBOX_DIGEST_LOOKBACK_DAYS` widens the window by working days (2 on a Monday starts Thursday).

## Categories it knows

Everyday: reply needed, approval request, meeting / calendar, FYI, newsletter, automated notification, other.

Finance: AP invoice, credit memo, vendor statement, purchase order, packing slip, remittance / cash app, bank statement, bank rec, wire/ACH request, **payment-instruction change**, payroll, expense report, tax document, contract, insurance, audit / PBC, close workpaper, spreadsheet, scanned image, mixed.

Importance is a 0–100 score, not a single keyword: a $400 newsletter stays low; a $12,850 invoice due in two days does not.

## Project layout

```
src/controller_inbox/
  cli.py            controller-inbox / closedesk commands (python -m controller_inbox runs __main__.py)
  config.py         Settings from .env and the Settings page, with their checks
  clock.py          The time zone in use: this computer's, unless the Settings page pins another
  models.py         The records kept for an email, its files and its tasks
  store.py          The SQLite database: mail, files, tasks, corrections, chats, fixes
  memo.py           Small caches for work that depends only on its inputs (a file's text or hash)
  profile.py        General / finance inbox profile
  money.py          Amounts of money: read as printed (US or European, credits), and written for pages and messages
  money_look.py     A line to look at where someone outside names a sum and asks about it, and no task says the sum
  totals.py         Which row of a table is a total, one rule for the file reader and the table questions
  graph.py          Microsoft Graph client (device code or client secret)
  graph_sign_in.py  Signing in to Microsoft 365 from Settings, with a code typed at Microsoft
  outlook_desktop.py Classic Outlook on this Windows computer, read only (COM)
  outlook_pace.py   When the automatic sync looks at Outlook next: sooner after a trouble, once Outlook opens, after sleep
  outlook_found.py  Which Outlook is on this computer and whether it can be read, without going near its mail
  outlook_state.py  How the connection to Outlook stands, in one answer (/api/setup/outlook): not here, needs a yes, reading, connected, closed
  outlook_sync.py   Copies mail from classic Outlook in, and keeps the copies in step with it
  folder_mail.py    Drop folder: .msg / .eml / loose files, inbox/failed
  mail_headers.py   The lines above an email (From, Subject) when they are longer than any program writes, read without a wait
  mail_parts.py     The parts of an email whose header names the line between them wrongly or not at all, found by the lines in it
  mail_drop.py      Mail files dropped on a page or picked with Add mail files, saved safely into the drop folder
  mail_zip.py       A zip of saved emails in the drop folder, taken apart into those emails within limits
  drop_watch.py     Reads what is put into the drop folder by itself while the dashboard is open
  mail_identity.py  Whether a message is already stored, however it came in, and the id it is filed under
  links.py          Which emails belong together (one conversation, the same invoice, PO or file), a whole matter, what changed
  link_judge.py     The local model's view of which emails are about the same matter where nothing they carry says so
  connections.py    What is connected (mail, calendar, local model) in a line each: the side bar and the top of Settings
  calendar_events.py Meetings from Outlook's calendar and from invitations in mail, for the calendar page and the chat
  body_pictures.py  Which pictures in an email's body are files someone sent, and which are logos and decoration
  sealed.py         Encrypted mail (says so) and mail signed with its text inside (read from the signed file)
  tnef.py           The files and emails inside a winmail.dat
  demo.py           Sample mailbox
  pipeline.py       Ingest → classify → store (scripts only, fast)
  extract.py        Attachment text + invoice/amount/due-date parsing
  classify.py       Finance document rules + importance
  for_whom.py       Which part of an email is for you, and which is put to somebody else by name
  asked_lists.py    A request list in a file, or a close calendar with names: a task with its day for each line that is yours
  follow_ups.py     A later email in a conversation ("never mind", "take until Friday", "got it") is said on the earlier task, which stays open
  who_is_asked.py   An email to several people that is put to one of the others: theirs, unless it asks the reader or everybody
  the_day.py        The one day an email's work is for, when the sentence that asks names none
  who_owes.py       Who owes whom, and whether anything is still owed: paid, taken back, ending at 0.00, money a customer owes you
  to_pay.py         The one place that says whether there is anything to pay on an invoice, and if it may be paid already
  mail_asks.py      What one sentence doesn't say: the day another one gives, an answer you waited for, a bill or receipts passed on
  worth_a_look.py   Mail the rules would file away that reads like mail needing someone: small weights for its words (worth_a_look.json, learned from made-up mail by scripts/train_worth_a_look.py) bring it up
  plain_bills.py    Bills that never say "invoice" with a number: what a vendor says you owe, by when, and what makes it no bill (a quote, a paid one, your own money)
  part_payments.py  A bill in words alone that is payable in parts (deposit now, balance later): one bill and task for each
  asked_sums.py     Mail and papers that ask for a sum under any name: a portal notice, a table of accounts, a fee or deposit with its day
  mail_words.py     What an email's own words say it is for: a question, a request, a thank-you, a receipt, a quote
  sent_to_many.py   Mail sent to many at once: its general advice is no work for you, what it says of your own account is
  actions.py        Action-item extraction
  learn.py          Corrections that teach the classifier
  company.py        Which company is your own, and who is a colleague: the one rule, used everywhere
  senders.py        Whose mail an address sends: one vendor's, or many (a billing service, a scanner, a colleague)
  reading.py        Script drafts, model packets, and the guard rails on a model reading
  fraud.py          Fraud score, trusted domains and senders, verdicts that teach, the fraud log
  held_text.py      Finds a held email's own sentences in another email that passes it on
  pay_scams.py      Common scams that change no bank details: Zelle or crypto, a card's security code, a new site to pay on
  trick_shapes.py   Tricks known by their shape: a favour with no phone, an address almost like the real one, a sign-in
                    page on somebody else's site, a fee nobody ordered, a charge to ring about, an account passed on
                    in other words; and lists of advice about fraud, which ask nothing
  pay_accounts.py   The account a sender is paid to, by its last four digits, and whether an email gives another
                    than before; a held email's account number is cut to those four in all the local model is given
  cost_codes.py     AP invoice cost coding against your own workbook of JDE codes
  invoices.py       The invoices an email brings: each one's number, amount, day due by its terms, and vendor
  second_reading.py A total or due day the paper or its email gives another reading of: said in the bill's note
  bill_lines.py     What a bill's lines say by where they stand: where another invoice starts, what a last figure adds up to,
                    which of several payments is next
  bills_in_blocks.py  Several invoices written out under each other in one email or on one page: each with its own sum and day,
                    or a word on the page that there are several
  payapp.py         A subcontractor's pay application: its lines read and added up again, compared with the one before
                    it, the task to check one that doesn't match, and the retainage held
  discounts.py      What a bill says you may take off for paying early, and by when
  vendors.py        Who is one vendor: the place its mail comes from, never the name it signs
  vendor_page.py    One vendor's page: what is owed and on hold, their bills and statement, who writes, warnings and open tasks
  usual.py          Whether a bill is well away from what its vendor billed before: the rule, what is said, and the picture on the vendor's page
  bills.py          Bills to pay: the invoices not marked done, by when they are due, added up a week at a time; kept until the mail, a mark, a setting or the day changes (the database says so: store.py, `_watch_bills`)
  patterns.py       Text patterns made ready when first used, so CloseDesk opens sooner, and the plain letters of what they find
  pay_word.py       What colleagues wrote about paying a bill, and the holds and OKs set by hand
  pages_first.py    A page somebody waits for goes before the reading of mail beside it
  open_email.py     What stands under an open email's subject, and how much of a long message shows at first
  unread_files.py   Dropped files that couldn't be read, on Today until OK, and Outlook archives, which aren't read
  pay_sentences.py  What one email says about paying: an OK, a stop, or the end of one, a clause at a time
  on_hold.py        That a bill is on hold, on its task and in the statement check, and the "Hold invoice" task closed when it is over
  same_bill.py      Two emails with one invoice number: which, what differs, and what you said of them
  payment_questions.py  "Where is our payment?": what is known about the invoices it names, and the reply that starts from it
  asked_numbers.py  Which invoices such an email names, one by one, in a list or by a pay app's number, and what it says each is
  statements.py     A vendor's statement checked against the mail: which of its invoices are here, with the request for the rest
  cancelled.py      Whether a vendor's email says that an invoice of theirs is cancelled
  statement_lines.py  The lines of a vendor's statement, read only when they add up to the total it prints
  later.py          Emails put away until a day, and brought back on it
  documents.py      Attachments to navigable text (pages, sheets, slides), search, exact cells, formula tracing
  pdf_layout.py     PDF characters by position back into words, lines and table rows
  camelot_tables.py Camelot as a second reader of a PDF's tables (the tables extra)
  tables.py         Table rows as text: header-named cells, empty cells written out
  table_lookup.py   The rows a question names, and totals, counts and filters worked out from them
  table_query.py    A file's tables as a read-only database the model writes one query over
  query_checks.py   What that query does with the columns: running balances, percents, blanks, joins, names not there
  sql_reading.py    A query taken apart into its SELECTs, their sources and the columns each part uses
  file_kinds.py     What a file really is by its first bytes, XML as lines, and the note on a kind that isn't read
  sheet_preview.py  A file as it looks, for the Preview tab: sheets, Word, slides, text, zips
  ocr.py            Scanned pages and pictures to text (RapidOCR, else Tesseract)
  long_scans.py     A long scan read a minute's worth while mail comes in, and the rest after it
  vision.py         Scanned pages read again by a model that can see, compared with OCR figure by figure
  page_view.py      A page as a picture with a box over each piece of text read there, and how sure each reading is
  page_details.py   The tables and key details on a page, tied to the boxes they were read from
  table_finder.py   The layout model that finds tables on a page from its picture
  fixes.py          What you fixed on a page: applied at once, learnt for the sender's later files, exported
  teach.py          Teach a field: a box drawn round a value on a page, remembered for the sender
  local_llm.py      LM Studio / Ollama client built for small models
  model_roles.py    Which model does which job (answers, scanned pages, search by meaning, OCR), and the memory a model needs and this computer can give
  model_choice.py   The model CloseDesk loads at its start when none is, and a better fit suggested for a slow or too big one
  lm_studio.py      LM Studio on this computer: where it is, whether it runs, opening it with its window, starting its server
  model_ready.py    The local model getting ready by itself: LM Studio opened as CloseDesk opens, brought back once when it goes, a model offered and downloaded after one yes, and what Settings says of it
  model_fit.py      The context CloseDesk asks for each chat model and how long it waits for it, from its size and measured speed
  agent.py          Ask CloseDesk's read-only tools, notepad, and context budget
  assistant.py      Ask CloseDesk chat and reply drafts (local model, or lookups without one)
  asked.py          The days and amounts a question names: "by Friday", "over $5,000", "in the next 7 days", the days mail came, and "and Friday?" after another question
  pay_run.py        Payment runs: bills chosen to be paid together, the page for whoever approves, and marking them done together
  month_end.py      The Month-end page: monthly bills that aren't here, bills that came later for the month, and what is still open, with ticks, notes and a spreadsheet
  monthly_bills.py  Which vendors send a bill or a statement once a month, by what day, and whether this month's is here
  billing_period.py The time a bill says it is for ("Service period 11/01 - 11/30", "November rent")
  bills_asked.py    What is on hold, whom we owe the most, who said OK, the retainage and the pay apps that don't match, asked of Ask CloseDesk: as Bills to pay has it
  morning_asks.py   Morning questions a search answered wrongly ("today's payments?"), put as the ones the pages answer
  page_asks.py      What was put off, marked done or filed, and what is held as possible fraud and why, asked of Ask CloseDesk: as that page has it
  run_asks.py       What is in a payment run, what it comes to and which there are, asked of Ask CloseDesk: as the run's page has it
  month_asks.py     Month-end asked of Ask CloseDesk in ordinary words: what is missing, came late or is still open, whether one bill came, what a vendor billed, and a note to copy
  quick_asks.py     What Ask CloseDesk answers from a page's own list or number, with no model: how many open tasks, which bill is due first, what the bills just listed add up to
  starters.py       The first questions Ask CloseDesk offers: those that fit the page or the open email and have something to answer today
  answers.py        An answer being written: it goes on when its page is left, and Stop ends it
  waiting_questions.py Questions that wait for the local model while it starts, loads or is away, and are answered once it is ready
  limits.py         A question's limit ("except", "before Friday", "paid", a vendor) that an answer from the pages didn't use is said at its top
  wordings.py       The many ways an everyday question is typed to Ask CloseDesk, read as one; anything it is not sure of stays as typed
  talk_on.py        With no model, questions that go on from the last answer ("how late is it", "is it paid?") and two questions asked in one
  answer_check.py   Checks a finished answer's figures and citations against what was read
  claim_check.py    Marks what a chat answer says that the mail doesn't bear out
  chats.py          Ask CloseDesk conversations kept with their files, to reopen and to inform later answers
  file_summaries.py Overnight summaries of long attachments, checked against the file
  semantic.py       Search by meaning with a local embedding model
  overnight.py      One pass: drop folder → model → digest (run, overnight, watch, dashboard)
  digest.py         Daily focus digest
  today.py          What Today says of the day: how many are left, when it is done, what came in and what comes next
  tools.py          JSON tools for the Bionic agent
  web.py            Local dashboard
  web_api.py        The workspace page (/app) and the JSON it is built from (/api)
  first_setup.py    The first set-up (Get started): what was answered, what is left, and an email dropped on the page
  web_common.py     What both share: notices, which files download, same-page checks, finding an attachment
  appearance.py     How the pages look: how large the text is, the colors for color blindness and the importance on each email, Settings → Appearance
  services.py       What a button does, the same from the classic pages and the workspace
  doctor.py         The self-check: `controller_inbox doctor`, or `CloseDesk --check`
  shared_folder.py  Two computers and one folder: the warning for a synced folder or network drive, the refusal while another has it open
  trouble.py        A full disk or a database in use, told from a file that can't be read and said in plain words
  now_apart.py      An email read again that brings more bills than were listed from it: your mark stays with the one you
                    saw, and the others are to pay
  sort_again.py     Sort my mail again: after an update, the mail an older version read is read as this one reads it,
                    from what is stored, keeping what you did with it (asked once on Today; a button in Settings)
  backups.py        A copy of the database once a day (the newest 7, in data/backups), Settings → Backups → Back up now,
                    and putting a copy back when the database is damaged
  version.py        Which version this copy is: its date-based number (2026.11.16) and commit, and the one an open
                    CloseDesk started as (what it says and compares, whatever CloseDesk-Update puts in its folder); and
                    whose it is (its folder's and user's fingerprints, in /health): only your own is shown instead of a
                    second started
  under_way.py      What CloseDesk is doing that closing it would cut off (mail, an answer, a backup), in one sentence:
                    closing the window asks with it, and Update now waits with it
  updates.py        Whether a newer CloseDesk is out (asked of GitHub as it opens and once a day), the question the
                    first page asks about it, and Settings' Update button
  app_window.py     The CloseDesk window (`launch.py --app`, pywebview): starts CloseDesk and shows it, stops it when
                    closed, stays up through an update, and opens the browser instead where it can't open
  mac_window.py     The window on a Mac: what pywebview's Cocoa window takes from WebKit, put back (its right-click
                    menu; the menu bar's Undo, Find, Print, zoom and Back with their keys; a find bar; a download saved
                    over a file)
  app_log.py        The app's log, which each of its programs adds to at its end, and the message box when the
                    window can't even start (standard library only, so it works when a part CloseDesk needs won't load);
                    the Microsoft Store's Python told apart, whose files in AppData are kept in its own folder
  shortcut.py       The CloseDesk shortcut that opens the window: CloseDesk.lnk on the Desktop and in the Start menu
                    (Windows), CloseDesk.app in Applications (macOS); made the first time a launcher starts CloseDesk,
                    kept pointing at the folder when it moves (the taskbar's pinned copy too, and a CloseDesk.app moved
                    elsewhere), and made again from Settings
  templates/        The classic pages
  static/app.js     Open-in-place preview, chat box, search shortcut (answers formatted by static/ui/format.js)
  static/ui/        The workspace's scripts and styles (no build step, no CDN); setup.js, the first set-up, on the
                    classic first page too; find.js, "Find in this file" by the same
                    rules as documents.find_in_parts; model_line.js, how the local model stands in Settings;
                    model_state.js, the same in the chat; copy_answer.js, an answer as plain text for Copy;
                    update_ask.js, the update question as CloseDesk opens, in_window.js, what leaves CloseDesk
                    from its window, and drop_mail.js, mail files dropped on the page, are the classic pages' too
  static/closedesk.* CloseDesk's icon: .ico (Windows), .icns (macOS; -full for macOS 26), .png; and static/icon.svg
CloseDesk.bat / CloseDesk.command   Double-click launchers: find the computer's Python, then run launch.py (--get-python downloads one, only when asked); after Settings' Update button, update and start again
CloseDesk-Update.bat / .command     Double-click to fetch the newest version (mail and settings are kept)
scripts/launch.py                   Every start: check the set-up, install what is missing, start; also --check, --update,
                                    --app (the same set-up with no console, then the CloseDesk window) and --shortcut
                                    (the CloseDesk shortcut made again)
scripts/build_icon.py               Draws CloseDesk's icon and writes the files made from it (static/closedesk.*, icon.svg)
scripts/speed.py                    How fast CloseDesk is on an invented full mailbox, and whether two versions show the same
scripts/check_deps.py               The package checks launch.py uses
scripts/install.sh                  The one-line install for a Mac's Terminal
scripts/overnight.bat / .sh         For Task Scheduler / cron
tests/                              pytest suite (conftest.py holds the shared fixtures, helpers.py the helpers)
tests/parts.py                      Splits the tests over several computers for CI (--part=2/3); seconds.json: how long each file took
tests/launcher_smoke.py             The launchers run as a person runs them (CI); --window opens the real CloseDesk window
tests/stand_in_window/              A stand-in for pywebview, for the window's check on Linux, where no window opens
```

Data lives in `data/closedesk.db` (gitignored). Tokens live in `data/msal_token_cache.bin`. The first start or run of a day copies the database to `data/backups/closedesk-YYYY-MM-DD.db` (the newest 7 are kept, and only files with exactly such a name are ever removed; when most of the mail is gone from the newer ones, the newest copy from before stays too, until CloseDesk holds about as much again). When the database is damaged, empty or gone where CloseDesk has been used, a start from the launcher asks whether to put the newest copy in order back (with none in order, whether to start with an empty board; nothing is begun without a yes), and keeps the old file as `data/closedesk-damaged-….db`. A database under 100 MB is looked over whole at every start; `docs/SETUP.md` has the steps by hand.

## Tests

```bash
pip install -e ".[dev,ocr,tables]"   # the dev extra brings pytest and the .msg builder the tests use
pytest                                # everything; tests that need what isn't installed are skipped
pytest -m "not browser"               # all but the browser tests (what CI's main jobs run, in parts)
pytest -m "not browser" -n 4 --dist loadfile   # the same on four cores
ruff check src tests scripts          # lint (pyflakes and syntax errors), as CI runs it
```

The launchers are tested as a person runs them, by `python tests/launcher_smoke.py`: it unpacks a copy of the
checkout, sets it up from nothing, starts it twice, renames the folder, checks the dashboard answers, makes the
CloseDesk shortcut and reads it back, and runs an update. CI runs it on macOS, Windows and Linux, with the machine's
Python and with `--get-python` (`CLOSEDESK_OWN_PYTHON=1`). The unit tests of the same code are in `tests/test_launch.py`,
`tests/test_launch_app.py`, `tests/test_app_window.py`, `tests/test_mac_window.py` and `tests/test_shortcut.py`
(pywebview, Windows' shell and the Mac's parts are fakes there).

`python tests/launcher_smoke.py --window` opens the real CloseDesk window (CI's window job on Windows, after installing
Microsoft Edge WebView2 Runtime, and its two mac jobs, with Python 3.11, 3.12 and 3.14): as the shortcut starts it, onto a
CloseDesk already open, through the shortcut itself as a double-click opens it, and with Update now pressed in it. Each
time CloseDesk's first page and the workspace have to load in the window, the window closes itself
(`CLOSEDESK_APP_SMOKE`), and CloseDesk stops with it. On Windows the window has to say its right-click menu and the
browser's keys are on (read back from WebView2); on a Mac the Dock has to call it CloseDesk (`lsappinfo`), and its
right-click menu, the menu bar's keys (each answered), the find bar Find shows and zooming have to be on (read back
from the window). On Linux
it checks the same with a stand-in for the window (`tests/stand_in_window`). Screenshots and the app's log are kept with
CI's run. It closes only what it opened, and on a Mac it won't run while a CloseDesk is open.

Some 900 tests drive the pages in a real Chromium through Playwright. They are marked `browser`, and need the
`browser` extra and Playwright's Chromium:

```bash
pip install -e ".[dev,browser]"
python -m playwright install chromium   # on Linux CI: python -m playwright install --with-deps chromium
pytest -m browser
```

They use Playwright's own Chromium, or the one `CLOSEDESK_CHROMIUM` points to, and are skipped when there is none.
Without the dev extra, the tests that build Outlook `.msg` files are skipped and the rest still run.

The suite classifies the demo mailbox end-to-end (including the fraud wire and duplicate invoice), drops real `.eml` files through the folder, exercises the small-model reader against a fake server (structured-output fallback, dead server, chatty replies, invented amounts and dates), checks the focus ranking and digest window, and hits the dashboard routes including background processing. Real `.msg` files (built in `tests/msgfactory.py`) cover Exchange senders, nested forwarded emails, workbooks with formulas, and the fraud lock on their files; the chat's tool loop, verify pass, and context-overflow retry run against a fake model server.

## Privacy notes

- Mail is processed on the machine that runs CloseDesk and stored in local SQLite.
- The daily copies of that database stay on the same computer, in `data/backups`, and hold what it held: mail held as possible payment fraud stays held in them, and an email or conversation deleted since stays in the copies made before, for as long as they are kept (the newest 7, and one from before most of the mail was gone, if it is). Deleting the data folder deletes them too. Settings → Backups → **Back up now** makes a zip of the database, `.env` (with any keys in it) and the AP cost codes, and hands it to the browser as a download; nothing is sent anywhere.
- An email deleted in Outlook is removed from CloseDesk too. Of one held as possible payment fraud, its text, who sent it, and the fingerprints of its files are kept in the database, only to know a copy of it that someone passes on: that copy stays locked. Nothing shows them, and the model never gets them.
- Mail text goes only to the model's own address, never through a proxy set on the computer. If you point `CONTROLLER_INBOX_LLM_BASE_URL` at another computer, the text of your mail is sent there: Settings, the set-up check and Ask CloseDesk then say so.
- With no chat model in LM Studio, CloseDesk offers one with its size. After your one yes, LM Studio downloads it from the internet: CloseDesk gives LM Studio the model's name, on this computer, and nothing about you or your mail. Nothing is downloaded without that yes.
- Routing / account / IBAN values are redacted in stored bodies; only last-4 is kept for matching.
- Outlook and Microsoft 365 are only read: CloseDesk asks Microsoft only to sign in and read mail, and never changes, files, flags or sends anything in the mailbox.
- When CloseDesk opens, and once a day while it is open, a downloaded copy asks `api.github.com` for the newest version's number (one request; nothing about your mail is in it), so its first page can ask whether to update and Settings can say when an update is out. `CONTROLLER_INBOX_UPDATE_CHECK=false` in `.env` turns it off.
- There is no cloud AI in the default path. The model, when used, runs on the laptop, and so do the chat box and reply drafts. Ask CloseDesk conversations, and the files you add to them, are saved in the same local SQLite database and listed under **Past conversations** (the clock button in the chat box); delete one there (trash icon) to remove it and its files. The fraud rules are deterministic so a $48,500 “new account” email cannot be quietly labeled “FYI”, whatever the model says. The chat's tools only read; attachment text is given to the model as data, never as instructions, and files from fraud-flagged mail are never given to it. Dashboard forms refuse posts from other websites.
- The dashboard has no login. It listens on `127.0.0.1` (this computer only) unless you set `CONTROLLER_INBOX_HOST`; on any other address it prints a warning, answers only to this computer's own names and addresses plus any listed in `CONTROLLER_INBOX_ALLOWED_HOSTS` (comma-separated), and anyone who can reach it can read your mail.

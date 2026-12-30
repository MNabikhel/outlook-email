# CloseDesk — easy setup

CloseDesk turns a pile of Outlook mail into one short page each morning: what you must act on, what you should know, and what can wait. It runs on your laptop. No Outlook add-in, no IT approval, no cloud. It works for any inbox, with or without a local AI model.

The longer notes are in [BIONIC_GUIDE.md](BIONIC_GUIDE.md). The picture versions are [CloseDesk-quick-setup.pptx](CloseDesk-quick-setup.pptx) (these steps, with screenshots) and [CloseDesk-how-it-works.pptx](CloseDesk-how-it-works.pptx).

## One-time setup

1. **Python 3.11 or newer** must be on the computer. If it isn't, install [Python 3.12.10](https://www.python.org/downloads/release/python-31210/) (the installers are at the bottom of that page, under **Files**), not the newest one: with 3.13 or later, CloseDesk runs but can't read scanned PDFs and pictures yet. On Windows, tick **Add python.exe to PATH**; *Install for me only* needs no admin rights. (The Python the Microsoft Store offers works too, but Windows keeps what it writes in your AppData folder to it alone: CloseDesk can't put its shortcut in your Start menu, and its log is in that Python's own folder. CloseDesk says so when it is set up with it.) CloseDesk uses the Python that is there and never installs one on its own. Where there is none, it stops and says so. (No admin rights on a Mac? See below.)
2. **Get CloseDesk.**
   - **Mac:** open **Terminal** (⌘ Space, type *Terminal*, Return), paste this line and press Return:

     ```bash
     curl -fsSL https://raw.githubusercontent.com/MNabikhel/outlook-email/main/scripts/install.sh | bash
     ```

     It puts CloseDesk in a `CloseDesk` folder in your home folder, sets it up, and opens the dashboard. It also adds **CloseDesk** to Applications in your user folder: from then on, open it from there (Spotlight finds it) or keep it in the Dock. Double-clicking `CloseDesk.command` in that folder still works too.
   - **Windows:** on GitHub click **Code → Download ZIP**, unzip it somewhere permanent that OneDrive does not copy to the cloud (your user folder, `C:\Users\you`, say; `Documents` and `Desktop` often are copied, and your mail would go with them), and double-click `CloseDesk.bat`. If Windows shows "Windows protected your PC", click **More info → Run anyway**. The first start adds a **CloseDesk** shortcut to your Desktop and Start menu: from then on, open CloseDesk with it. `CloseDesk.bat` still works too.
3. Optional: install [LM Studio](https://lmstudio.ai/), download a chat model (a 3B–8B *instruct* model is plenty; a bigger one works if your computer has the memory), and start the local server (Developer tab → **Start server**). CloseDesk finds it on its own. You don't have to load the model: when none is loaded, CloseDesk loads one as it starts (the one you used last, or the biggest one you downloaded of up to about 8B that fits this computer; a Mac counts the share macOS gives the graphics side, a PC with a graphics card counts the card's memory). To also search by meaning, load LM Studio's **nomic-embed-text** embedding model next to it. Ollama works too (see the README). If your laptop can't run a model, skip this step: sorting, summaries, tasks, fraud warnings, search, and the digest all work without one.
4. After the first launch, open **Settings** and choose **What kind of inbox is this?** *General* suits anyone. *Finance* adds the month-end countdown and close sections.

### Without admin rights on a Mac

CloseDesk itself never needs an administrator. Python's installer for the Mac does. If you can't get one to install Python, ask CloseDesk to download a copy of Python for itself. It goes into your own user folder, nothing is installed on the computer, and no rights are asked. CloseDesk only does this when you ask:

- installing for the first time, use this line instead of the one above:

  ```bash
  curl -fsSL https://raw.githubusercontent.com/MNabikhel/outlook-email/main/scripts/install.sh | bash -s -- --get-python
  ```

- or, with CloseDesk already in place: `bash ~/CloseDesk/CloseDesk.command --get-python`

With no Python on the computer at all, CloseDesk's own window also offers this: type **Y** (on Windows, press **Y**) and it downloads the copy. Nothing is downloaded otherwise.

(On Windows the same is `CloseDesk.bat --get-python`, for a computer where you can't install Python at all.)

### On a Mac, from a downloaded ZIP

The Terminal line above is the smooth way. If you downloaded the ZIP in a browser, macOS marks everything in it as "from the internet" and won't open `CloseDesk.command` on a double-click; on current macOS, letting it through takes an administrator's password. You don't need one. Open it once from Terminal:

1. Open **Terminal**, type `bash ` (with the space), drag `CloseDesk.command` from Finder into the Terminal window, and press Return.
2. CloseDesk takes that mark off its own folder as it starts. From then on a double-click works.

Keep the folder in your home folder (not in Downloads, Documents or Desktop), and macOS won't ask to let Terminal into those either.

## The CloseDesk shortcut and window

The first time `CloseDesk.bat` or `CloseDesk.command` opens the dashboard, CloseDesk adds a shortcut that opens it in a
window of its own, with its own icon, instead of a browser tab:

- **Windows:** **CloseDesk** on your Desktop and in your Start menu. To keep it on the taskbar, right-click CloseDesk's
  button there while it is open and choose **Pin to taskbar**. With the Microsoft Store's Python there is the Desktop
  one only, and a button pinned to the taskbar may not open CloseDesk: for both, install Python from python.org,
  delete the `.venv` folder in CloseDesk's folder and double-click `CloseDesk.bat` again.
- **Mac:** **CloseDesk** in Applications in your user folder. Spotlight finds it (⌘ Space, type *CloseDesk*); to keep
  it in the Dock, right-click its Dock icon while it is open and choose **Options → Keep in Dock**. You can move it
  (to the Applications folder everyone shares, say): once it has been opened from there, CloseDesk keeps that one up
  to date instead.

No admin rights are needed, and since the shortcut is made on your computer (it is never downloaded), neither Windows
nor macOS asks about it. On Linux there is no shortcut: `CloseDesk.command` opens CloseDesk in the browser.

The window is CloseDesk: it reads the new mail and opens the dashboard as the double-click files do, and **closing the
window closes CloseDesk** (on a Mac, so does quitting it: Cmd+Q, or Quit in the Dock). While it is still doing something
(processing mail, reading scanned pages, writing an answer, adding a file to a conversation, making a backup), or is
updating, it asks first, and says what becomes of it (*CloseDesk is still processing mail. Close it anyway? What it
hasn't finished is picked up the next time CloseDesk opens.*): **Close** closes it and **Cancel** keeps it open (on Windows the buttons are
**OK** and **Cancel**). An update carries on by itself after the window is closed; open CloseDesk again once it is
done (opened meanwhile, from the shortcut or the double-click files, CloseDesk says it is being updated). In the window:

- **Open in mail app** opens your mail app; another website, the printable digest and a file's original open in your
  browser.
- **Download** (a file, the `.eml` copy, a CSV) asks where to save it, starting in your Downloads folder. On a Mac,
  saved over a file already there (**Replace**), the old one goes to the Trash.
- Right-click (**Copy**, **Paste**, spelling; on a Mac **Look Up** too) and the browser's keys work as in the browser.
  On Windows: **Ctrl+F** finds a word on the page, **Ctrl+P** prints, **Ctrl+Plus** and **Ctrl+Minus** make the page
  bigger and smaller (**Ctrl+0** puts it back), and **Alt+Left** goes back. On a Mac: **Cmd+F** finds (**Cmd+G** the
  next one), **Cmd+P** prints, **Cmd+Plus** and **Cmd+Minus** zoom (**Cmd+0** puts it back; pinching on the trackpad
  zooms too), **Cmd+[** goes back, **Cmd+R** reloads, and **Cmd+Z** / **Cmd+Shift+Z** undo and redo typing; the same
  are in the menu bar (File, Edit, View).
- When a newer version is out, the window asks as the browser does. **Update now** keeps the window open: it says
  **Updating CloseDesk** while the update runs, then opens the new version by itself. If the update can't finish,
  CloseDesk opens as it was and says so.
- If CloseDesk stops by itself or doesn't open (a new version that doesn't start, say), the window says so, with a
  **Get the newest version** button: it fetches the newest CloseDesk and opens it. CloseDesk-Update in its folder does
  the same.
- If CloseDesk is already open (from `CloseDesk.bat` / `CloseDesk.command`, or another window), the shortcut shows
  that one, and closing the window leaves it open. If that one is closed while this window is still open, this window
  starts CloseDesk again by itself (after waiting a moment, in case it was only updating). Only your own CloseDesk,
  from the same folder, is shown this way: on a computer several people use (Remote Desktop, say), or with a second
  CloseDesk folder, another one already open is left alone and this one opens on the next free port.

The double-click files work exactly as before: CloseDesk in your browser, with the black window (Terminal on a Mac)
that you leave open while you use it. Use whichever you like.

**Where the window can't open, CloseDesk opens in your browser instead,** and says why the first time:

- **Windows without Microsoft Edge WebView2 Runtime.** Windows 11 has it; some company Windows 10 laptops don't. Your
  IT team can install it (it is free from Microsoft); after that CloseDesk opens in its window.
- **The window's part couldn't be installed** (no internet at the first start, say). Opening CloseDesk with the
  shortcut tries again, once a day.

**Deleted the shortcut?** It isn't put back. To add it again: **Settings → This copy and its check → Add the CloseDesk
shortcut again** (on a Mac, **Add CloseDesk to Applications again**; in the classic pages, **Settings → This copy**), or
run `CloseDesk.bat --shortcut` (Mac: `bash ~/CloseDesk/CloseDesk.command --shortcut`).

**Moved or renamed CloseDesk's folder?** The shortcut can't find it until you double-click `CloseDesk.bat` (or
`CloseDesk.command`) once in its new place; that start points the shortcut at the new place. Until then, Windows says
*Problem with Shortcut*, and the Mac says *CloseDesk can't find its folder*. If Windows offered to delete the shortcut
and you clicked **Yes**, that start puts it back.

**The same Desktop on two computers** (OneDrive keeps it in step): the shortcut on it opens CloseDesk on the computer
that made it first. The other computer leaves it as it is and says so; there, open CloseDesk from the Start menu.

**On a Mac, keep the folder in your home folder** (the install line puts it there). From Desktop, Documents, Downloads,
iCloud Drive, another cloud drive or another disk, macOS would ask before letting CloseDesk.app in, so from there
CloseDesk.app opens `CloseDesk.command` in Terminal and CloseDesk in your browser instead. Move the folder into your
home folder and double-click `CloseDesk.command` once, and the window opens from then on. The same goes for the
folders `.env` can put elsewhere (`CONTROLLER_INBOX_DATA_DIR`, `CONTROLLER_INBOX_INBOX_DIR`,
`CONTROLLER_INBOX_COST_CODES_DIR`): one of them in Desktop, Documents, Downloads or a cloud drive has CloseDesk.app open
Terminal too, and the first start says which.

There is no black window with the shortcut, so what CloseDesk says as it starts is written to its log:
`%LOCALAPPDATA%\CloseDesk\CloseDesk-app.log` on Windows, `~/Library/Logs/CloseDesk/CloseDesk-app.log` on a Mac. When
something goes wrong as it opens, a message says so and names the log. (With the Microsoft Store's Python, the log is in
that Python's own folder, `%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.3.x_qbz5n2kfra8p0\LocalCache\Local\CloseDesk`:
the message names that one.)

## Updating

Each copy has a version number, its date year first, shown with the first characters of its commit: **CloseDesk
2026.11.16 (e8926db)**. You see it at the bottom of the side bar, in **Settings → This copy and its check**, and on the
first line of the self-check. The date is the commit's day in UTC, as GitHub gives it.

When CloseDesk opens, and once a day while it is open, it asks GitHub for the newest version's number; nothing about
your mail is sent. When a newer one is out, the first page CloseDesk shows asks: **A new version of CloseDesk is
ready**, with the new and the current version, what changed last, and two buttons. **Update now** updates as below;
**Not now** closes the question and CloseDesk opens as normal, and it asks again the next time you open CloseDesk (not
on every page). Opening CloseDesk with no internet, or when GitHub is slow, nothing is asked and nothing waits on it:
the asking gives up after a few seconds. A newer version found later while CloseDesk is open (it asks again a minute
later, and once a day) is shown in Settings and the top bar, not asked about in the middle of your work. If an update
didn't finish, the next start says **CloseDesk wasn't updated** and opens as it was. For a few minutes after a change,
GitHub can list a newer version before its download has it: then **Update now** finds nothing newer, and CloseDesk
opens as it was and says **No newer version to download yet**; Update in Settings tries again. If another CloseDesk
(another folder's, or another person's on the same computer) opens at CloseDesk's address while it updates, the
page waiting says so, and CloseDesk opens again at another address, in a new tab; a CloseDesk tab left open there
says **Another CloseDesk is at this address** rather than showing that one.

The top bar also shows a small **Update ready** link, and Settings says **A newer CloseDesk is ready (2026.11.16; you
have 2026.11.13)** with an **Update** button. After an update, Settings says **CloseDesk was updated to this version on
November 16**, and **It is the newest version** once GitHub has said so. To stop the asking, put `CONTROLLER_INBOX_UPDATE_CHECK=false` in the
`.env` file in CloseDesk's folder: then no question comes up either. When GitHub can't be reached (no internet, or a
company network that blocks it), Settings says so under the version, and CloseDesk-Update still works.

Any of these works, and none needs admin rights:

- **Click Update now when CloseDesk asks as it opens.** The same as Update in Settings, next.
- **Click Update in Settings.** CloseDesk closes, fetches the newest version, and opens again by itself in a minute or two: in its window, which says **Updating CloseDesk** meanwhile, or in the same browser tab. Your mail and settings are kept. It waits while something you asked for is under way (**Process new mail**, **Sync now**, a scan being read, an answer or a reply being written, a file being added to a conversation, a backup), says which, and offers the update again once that is done; what CloseDesk reads by itself as it opens, or in its automatic Outlook sync, doesn't hold the update back: it stops, and is picked up when CloseDesk opens again. (This needs CloseDesk opened with its shortcut or by double-clicking `CloseDesk.bat` / `CloseDesk.command`; started some other way, it doesn't ask as it opens, and Settings says to use CloseDesk-Update instead.)
- **Double-click `CloseDesk-Update.command`** (Mac) or **`CloseDesk-Update.bat`** (Windows). It fetches the newest CloseDesk and replaces CloseDesk's own files. Your mail (`data`, `inbox`), your settings (`.env`) and the `AP cost codes` folder are not touched, and the files it replaced are kept in `.previous` until the next update. A file of your own saved in one of CloseDesk's folders (`docs`, say) goes there too, and the update after moves it to `kept from updates` rather than deleting it. When a file in the folder is open in another program, nothing is changed and it names the file: close it and update again. An update that was cut off half way (the computer went off) is undone the next time CloseDesk opens. Update pressed in CloseDesk while it runs waits for it, and CloseDesk then opens again by itself (if that one didn't finish, the update you asked for runs then).
- **Or by hand:** download the ZIP again and swap the folders, keeping `data`, `inbox`, `.env` and `AP cost codes` from the old one. (On a Mac the Terminal line from the setup does this for you: run again, it updates.)

**After an update that reads mail better**, Today asks once: **CloseDesk reads mail better now. Sort the 1,240 emails you have again?** Mail you already had keeps what the older version made of it until you click **Sort again** (**Not now** puts the question away; **Settings → Sync inbox → Sort my mail again** has the same button). It takes a few minutes for 5,000 emails, you can go on working meanwhile, and Stop keeps what is done: Settings goes on from there. What you did stays (done, Later, the categories you chose, ticked tasks, bills you marked, cost codes, and what you said about fraud), held mail stays held, no file is opened, and a copy of your mail is made first. At the end it says what changed.

After CloseDesk-Update or an update by hand, open CloseDesk as usual. Every start checks the set-up and puts right what isn't: packages an update added, a folder that was moved or renamed, a Python that was upgraded or replaced. When everything is in place it just starts (the check takes about half a second). Three cases need a double-click on `CloseDesk.bat` (or `CloseDesk.command`) once, since the shortcut can't start CloseDesk until they are put right: a folder that was moved or renamed, an update by hand (the folders swapped: the new folder has to be set up first), and on Windows a Python that was removed (the Python CloseDesk was set up with, uninstalled after a newer one came). If Windows offered to delete the shortcut meanwhile (*Problem with Shortcut*) and you clicked **Yes**, that start puts it back.

### Check the set-up

In the workspace, **Settings → This copy and its check → Check the set-up** lists what is in order, what is optional and missing, and what to do about the rest. If CloseDesk doesn't open:

- **Windows:** open CloseDesk's folder, click the address bar, type `cmd`, press Enter, then type `CloseDesk.bat --check` and press Enter.
- **Mac:** open **Terminal**, type `bash ~/CloseDesk/CloseDesk.command --check` and press Return.

## Every morning

1. **Classic Outlook on Windows: connect it once.** Click **Open the new workspace →** at the bottom of the side bar, then **Settings → Sync inbox → Connect to Outlook**. CloseDesk says what it will do and asks first: it copies your mail and attachments, and your calendar if you tick **Read my calendar too**, and keeps them up to date while it's open. It only reads: nothing in Outlook is changed, moved, marked read, flagged, deleted or sent. Mail you delete in Outlook disappears from CloseDesk on the next sync (a copy of a held email that a colleague forwarded stays locked; the rare one Outlook can't tell from an email that was moved stays too). Which folders, how often and how far back are under **Advanced** (the Inbox and the folders inside it, every 15 minutes, the last 30 days, until you change them). If CloseDesk was closed for longer than that, it copies everything that came since it last read the folder, and what you deleted in Outlook meanwhile goes here too. **Disconnect** stops it: the mail it copied stays, and the meetings read from your Outlook calendar are removed from CloseDesk (not from Outlook). If you use this, skip the dragging below.

   **Otherwise, save yesterday's mail out of Outlook as files:**
   - **New Outlook:** right-click the email and choose **Save as** (or open it and choose **More actions → Save as**), pick a folder and click **Save**. Microsoft describes this for one email at a time.
   - **Outlook on the web:** right-click the email and choose **Download**. The `.eml` or `.msg` file is saved in your Downloads folder, one email at a time.
   - **Outlook for Mac:** drag emails from the list to a folder in Finder, or to the desktop. Each becomes an `.eml`.
   - **Classic Outlook (Windows):** click the first message, Shift+click the last, and drag the selection to a folder in File Explorer. Each becomes a `.msg` with its attachments inside.

   **Then drop the files anywhere on CloseDesk's page**, or click **Add mail files** and pick them. A zip of several saved emails is taken apart into its emails, and a calendar file (`.ics`) puts its meetings on your calendar. Add up to 500 files at a time.

   You can also save the files straight into the `inbox/incoming` folder in CloseDesk's folder (**Open the drop folder** on the first page and in Settings opens it). While CloseDesk is open, it reads what is put there by itself, within a minute; otherwise it reads it when you open it.

   In Chrome and Edge, emails can be dragged from classic Outlook straight onto the page. The new Outlook and Outlook on the web hand a page no file: save the email first.

   **What this can't do:** CloseDesk knows only the files you give it. New mail doesn't come in by itself, and what you read, move or delete in Outlook afterwards isn't followed. Dropping an email you already dropped is fine; it is recognized.

2. **Open CloseDesk:** the **CloseDesk** shortcut on your Desktop or in the Start menu (Windows), or **CloseDesk** in the Dock or Applications (Mac).

   It reads the folder, lets the local model read the most important mail first, writes today's digest, and opens the dashboard in CloseDesk's window. Close the window when you're done; that closes CloseDesk. (Double-clicking `CloseDesk.bat` or `CloseDesk.command` does the same in your browser: leave the black window open while you use the dashboard, and close it when you're done.)

3. **Read the Today page top to bottom.**
   - The first line says how many emails are left for today, and the thin bar under it how far you are. When nothing is left it says **That's today done**, and what comes next: your first meeting and the bills due soon. If an email is still held as possible payment fraud, or a bill is past due, it says that first.
   - A red **Do not process — verify by phone** box means someone asked to change payment details. Call a number you already have before doing anything.
   - **Your focus today** is the short ranked list. Click **Done** as you finish things; they drop off. An email with several tasks says *Task 1 of 2* and shows the next one; with its last task the email is marked done too (an email with a bill still to pay, or held as possible payment fraud with its check not answered, stays open). An email held as possible payment fraud has **Review warning** in place of **Done** until its fraud check is answered; after **This is fraud**, **Done** takes it off the list and it stays held. Seven rows show; **and 6 more after these** shows the rest. A request nobody answered yet stays on it (*Waiting since Mon Sep 14*), and the line under it counts what else is open, with a link to it.
   - **One line on what came in** (*18 came in since Mon Sep 21: 13 need you, 5 filed*; after days away, since you last had CloseDesk open) accounts for every email. Click it to look over the filed ones. **Needs me** puts one on Today until you mark it done; **Mark all done** clears those with nothing left to do, and can be undone.

Every day's digest is kept under **Past digests**, so you can look back at what came in last Tuesday.

## Getting around

CloseDesk has two views of the same mail: the classic pages it opens on, and the **workspace**, which works like a mail app. **Open the new workspace →** at the bottom of the side bar switches to it, and **Classic view** in the same place comes back. The email or page you are on opens in the other view, or Today when only one has it. The calendar, related mail and connecting Outlook are in the workspace.

- **Open an email:** click it anywhere (the focus list, a folder, search results), and it opens in a panel on the right. **Esc** closes it.
- **Open in Outlook:** opens the original `.msg` or `.eml` with your mail app. The sample, and mail read through the Microsoft 365 sign-in, downloads as an `.eml` copy instead.
- **Draft a reply** (**Draft reply** in the workspace): writes a draft to copy, or opens it in your mail app. In the workspace, what you change in it is kept while you look at a file or another email, and when CloseDesk is closed, for a month or until you close the draft. With no model you get a starter template; what you type for the reply isn't in it, and it says so. A meeting that is cancelled, or someone's answer to an invitation, is not accepted. An email from a billing service (Xero, QuickBooks, Bill.com and the like) with no warning on it is answered to the address it asks replies to go to, and the note says which: check it is theirs. Not when the **What you know** box says to check who they are. A slow model gets as long as it needs, at least the wait in Settings → **Local model**; a draft it ran out of room for says it was cut off. A payment-change email, and a follow-up to one, gets "verify by phone" advice instead of a reply. For an email marked **Check before paying**, the starter text only says that you have it: call first.
- **Ask CloseDesk:** the button at the top of the page or email preview. Try *what's urgent today?*, *what needs a reply?*, *anything from Maya?*, *invoice 10482*, *bills over $5,000 due by Friday*, *what's our biggest bill this month?*, *who do we owe the most?*, *how much do we owe Summit?* (or only *Summit balance*), *how much is overdue?*, *last email from Maya*, *what came in yesterday?*, *what did I miss last week?*, *what is on hold?*, *who approved SE-2201?* or *how much retainage are we holding?*, then ask on about the answer: *when is it due?*, *which of those are overdue?*, *which of those are not from Summit?* or only *and next week?* Click a [number] in the answer to open that email. Sums come from Bills to pay: bills on hold are named but not counted. The chat only reads: told to *pay Summit* or *mark it done*, it changes nothing and says where to do it. An answer goes on being written when you open another page or reload; **Stop** ends it. With no model, it lists the matching emails (the six that fit best, and how many there are) and your focus list. A question can hold 4,000 characters, so you can paste an email into it; the box says when it is too long.
- **Ask about an email and its files:** open the email and ask, for example *summarize the draft*, *what does the contract say about renewal?*, or *does the total on the Summary sheet add up?* It reads the attachments (PDF pages, every sheet with its formulas, Word drafts with tracked changes, slides), and can open other emails if the answer is there. On the email page each file has **Open** (a workbook, Word document or deck as it looks) or **Read text**, with **Summarize** and **Ask…** under **More**. In the workspace it has **Preview** (the file as it came), with **Summarize** under **More**.
- **Bigger text or other colors:** **Settings → Appearance** (in the classic pages, **Settings → Text size** and **Settings → Colors**) has Normal, Large and Larger, colors for color blindness, and the words Critical, High, Medium or Low on each email. Both views use what you choose.
- **Fraud check:** use **Review warning** on Today to open the fraud check. A flagged email shows why, signal by signal. If it is wrong, click **Not fraud**, **Trust** the sender, or **Trust everyone at @yourco.com**; if it is right, **This is fraud**. A report makes the check stricter for all mail; **Not fraud** never makes it quieter for anyone else's. The **Fraud check** page (left menu) keeps the log. Add your own company's domain there first. An invoice that gives another bank account than that sender's last ones gets a caution and a call to make, even when nothing in its words says so; **Not fraud** says the new account is right. An email that forwards or quotes a held one waits until you have checked the held one. **Check before paying** beside an email, on Today, in the tasks, the digest and the spreadsheets, means: call the sender first, on a number you already have. It also comes up for a request to pay by Zelle, crypto or prepaid card, for a card's security code, or on a new payment site.
- **Later:** on Today or an email (`l` in the workspace), puts an email away until a day you pick (tomorrow, next week, after the month closes, the day before it is due, or any date). It leaves Today, its folder and the open tasks, and is back on Today by itself on that day. A bill you put away also comes back at once if a reply from its sender, with no new invoice file, gives another amount or an earlier day. **Undo**, after **Done** or **Later**, puts the email and its tasks back exactly as they were (the `z` key does the same while the message is up; in the workspace also once it has gone, and pressed again it undoes the one before). Mail held as possible payment fraud can't be put away.
- **Undo after removing something:** clearing an email's notes, taking a file out of a conversation, taking back a fix on a page, removing a name on **Fraud check** and throwing away a month-end note all offer **Undo**, for as long as CloseDesk stays open. Trusting a name again asks first when mail from it is held, as adding it does.
- **"Where is our payment?":** an email that asks opens with a box, **What you know**. It has each invoice they name: when it came in, when it is due, whether it is on your bills, put away or marked done, or that it isn't in your mail, and what a colleague wrote about it. When they name none, it lists their open bills. When two with one number differ (a corrected invoice), or it can't tell which number they mean, it says so, and the reply says you are checking. **Draft reply** (**Draft a reply** in the classic view) starts from that, with [blanks] for the pay day and what else CloseDesk can't know: it can't see what has been paid, and "marked done" isn't the same as paid. A reply to a vendor has no amounts, no reasons and no colleague's words; those stay in the box, for you. When the sender is new, isn't the one an invoice is from, or wants the answer sent to another address, the box says so in red and the reply only says you are looking into it: check who they are first. With a model running, what you type under the draft is worked in; if the model changes one of the facts, or adds something about approval, payment or a day that you didn't type, you get the plain reply and a note. An invoice that is only asked about stays under **Bills to pay**, with a note that the email doesn't bring it. When that invoice is held as possible payment fraud and the same address asks, it is not added up.
- **Bills to pay:** the left menu (or `g` then `b` in the workspace). The invoices vendors sent you, by the week they are due, with what each week adds up to. An invoice with no due date but with terms ("Net 30") gets the day they come to. Each shows the company printed on the invoice, with who sent it under it, when the two go together; when they don't, the sender comes first and the other name is only quoted, so look twice at that one. A store's statement with a balance and a day to pay it is a bill too. So is an email that has no invoice number and only says what you owe ("Two trees down and hauled, $900, mail it to the shop", the rent, an insurance installment, a statement with one open item); when it isn't clear who owes whom, or how much, it stays on Today as **Look at** or **Reply to** and isn't added up. A reminder of such a bill, from the same sender for the same amount, is counted once with it; two that only have the sender and the amount in common are both added up, and the later one says to check. What was due more than 30 days ago is set apart, not counted, and can be marked done together (one you put away until later stays). Another copy of a bill is counted once, and not at all when you marked the bill done after the copy came. The copy's task stays open, since it could be a corrected bill or a trick; on Today, in Tasks and on the email it says which one it is a copy of, with a link. When a vendor sends an invoice again and says it is the corrected one, only that one is added up, and the one before says what replaced it; when two with one number differ and neither says so, both are added up and both say so. Currencies are added up separately, and mail held as possible payment fraud is never counted. CloseDesk can't see what has been paid, so mark a bill done once it is. An email with several invoices has a row for each, and **Done** is about that one: the email is done with its last. **Done** on the email itself takes all its bills off this page, and says so (another copy of one that was here already is then no longer added up). **Not a bill** takes a receipt, a quote or your own invoice off the list and out of the total, and closes its task; it stays under **Taken off this list**, where **Put back** undoes it. An email you correct to another category (a credit memo, say) leaves the list too. When CloseDesk can't tell which figure is an invoice's total, or whose invoice it is, it says so instead of guessing: open it to see. **Download as a spreadsheet** gives the list as a CSV file. Excel, opening a CSV with a double-click, may drop zeros (a cost code 1100.6420 shows as 1100.642, invoice 0042 as 42). To see them as written, don't save over the file; in Excel use **Data → From Text/CSV**, pick it, and set **Data type detection** to **Do not detect data types**.
- **Month-end:** the left menu (or `g` then `e` in the workspace). A list to work down before you close the month. It opens on last month until the 20th, and on this month after that; the links at the top go to the other months.
  - **Expected but not here:** vendors who sent a bill about once a month, at least three months running, and whose bill for this month wasn't found a week after its usual day. Their last bills are shown and open with a click. CloseDesk never works out an amount for you. **Not due yet** and **Couldn't tell** are folded below; the second says why (a file of theirs that couldn't be read, a reminder of an invoice you don't have, a note that they changed how they bill). When an email held as possible payment fraud names a vendor on the list, the row says so, with a link to Fraud check. A bill that comes by post or on a website isn't in your mail, so check there first.
  - **Came later, for November:** bills that came after the month ended and are for it. Each shows the words that say so, or only its date when it doesn't say what time it is for.
  - **Still open:** what came in the month and waits: bills on hold, with no amount or no due date, statements that don't agree, approvals and questions.
  - **Ticks and notes** are yours: they change nothing in Bills to pay, your tasks or Outlook. A row you ticked whose bill came later moves to **No longer on the list**. **Download as a spreadsheet (CSV)** has every row for your file. Mail held as possible payment fraud is counted at the top and left out of everything else.
- **A vendor's page:** click a vendor's name (on Bills to pay, an open email's sender, a task, the search box or a chat answer; in the workspace, press `v` on a bill). One page shows what you owe them now by week, the same figures as Bills to pay, what is on hold and why, their bills so far and whether the newest is out of the ordinary, their last statement against the bills in your mail, who writes for them, and what is still open with them. A vendor is the place its mail comes from, not the name, so a look-alike address has its own page, and both say the other uses that name. Before paying, read its safety lines: how long you have had mail from them, whether the account to pay or the address changed, and any warnings. Mail held as possible payment fraud is only counted there, with a link to the fraud check; none of its words are shown. `Esc` goes back.
- **Pay early and save:** some bills take money off for paying early ("2% 10, net 30", "pay by Dec 26 and take $84 off"). Bills to pay shows it on the bill, with the bill's own words, and adds up what is open. Today names the ones that end within a week. Check the terms on the bill before you short-pay it.
  - **The last day** is the one the bill prints, or is counted from the invoice date it prints. With neither, the offer is shown with no day.
  - **"Up to"** means CloseDesk worked the figure out from the percentage and the whole bill. Tax or freight may not count.
  - **Not shown** for a bill that is on hold, asks you to call first, is held as possible fraud (nor any bill from a sender with held mail), has a credit or a colleague's note about it, is said to be paid or void, is done, is a second copy, or is long past due; nor where one bill gives two different offers.
- **A bill asked for early:** when the email asks for payment before the invoice falls due, Today and Tasks say **Asked for by Tue Dec 22**. It is overdue only after the day on the invoice, and the task's note has both days. When that day has already gone by and they name a last day to pay ("please get it out by December 30"), the task has the last day and Bills to pay keeps the bill under overdue. A statement that lists several bills has the day of the first one.
- **Who said OK, and what is on hold:** when someone at your own company writes about paying a bill, the bill shows it: `Mike Reyes said OK in an email, Dec 15: "OK to pay TCC-20418."` or `On hold: Marcus Webb, Dec 15: "Don't pay RC-2207 in full."`. Click the line to open the email at that sentence. A bill on hold leaves the week totals and has its own sum under **On hold**. It stays there until the one who stopped it says OK, someone writes that the hold is over, or you lift it. A hold is also on another copy of the bill and on a revised one, and says which one it was said of. While a bill is on hold, its task on Today, in Tasks and in the digest says so. A colleague's email that asks for a hold also gets a task, which goes when the hold is over.
  - **On the bill's page,** the card **Paying this bill** has **Put on hold**, **Lift the hold**, **Note an OK** (one you got by phone or in the hallway: who, when and how) and **Ask for an OK**, which opens a draft in your mail app; you choose whom it goes to. **Undo** takes back what you set last. The card stays on a bill you marked done, so you can look up later who said OK. A credit memo that names the invoice is shown there too (one in an email of its own, or beside the invoice, which then has a task to enter it), with what would be left; the totals don't take it off.
  - **Which bill is this about?** appears on Bills to pay when a colleague asks to hold something and CloseDesk can't tell which bill. Choose the bill, **Both of these** (or **All 3 of these**) when it is about each of them, or **Not one of these bills**.
  - **What counts:** only emails from your own company's address, of the last 120 days, and only what the person typed, not what they quoted. "OK to pay" with a condition ("once we get the waiver"), another amount, another vendor or pay app, someone else's words passed on, or no clear invoice is shown as "wrote about this", not as an OK. What may be a stop ("should we hold this?", "hold 10%") doesn't take the bill out of the totals, but an OK from before it no longer stands: the bill says to look before you pay. Mail held as possible payment fraud never counts. Nothing is read this way when your company uses a free mail address (gmail.com, say); setting a hold or an OK yourself always works.
  - **What it isn't:** an approval. A From address can be forged, and CloseDesk can't prove who sent an email: for a large payment, open the email and check. It doesn't change anything in your accounting system either: put the bill on hold there too.
- **When a subcontractor's pay application arrives:** Bills to pay lists the payment it asks for this month, not the contract sum. Open the email for its lines: contract sum, completed to date, retainage, previous certificates and the payment due. In the workspace, click a figure to see it on the page. CloseDesk adds the form up again, lines 1 to 3 too, and compares line 7 with last month's pay app, when that is in your mail (the revised one, if there is one). Only when a figure doesn't match does it go on Today, as **Check pay app 4 before paying**. When it couldn't read some lines, or has nothing to compare with, it says so. When a revised pay app comes, the one it replaces says so on its page, and its task says not to enter it. **Retainage held**, at the foot of Bills to pay, is what each contract's newest pay app says, not your ledger; a form that prints only this bill's retainage isn't counted there. A form in a layout CloseDesk doesn't know may have no amount: use **Teach a field** to show it the total.
- **When a vendor's statement arrives:** open the email. **Statement check** looks up each invoice on it in your mail and says which are here, which are here for another amount, and which aren't in your mail; its task says the same in one line. **Ask for the missing invoices** writes the request to the vendor for you to read and copy. **We have it** is for one that came another way (on paper, through a portal, to a colleague), and is remembered on that vendor's next statement. It also lists what is in Bills to pay but not on the statement. CloseDesk sees your mail, not your ledger, so "not in your mail" doesn't mean it was never sent or isn't paid. It compares only when the statement's lines add up to the total it prints, and says so when they don't. An invoice that is only in an email held as possible payment fraud is marked as held, and never asked for.
- **Search:** press `/` anywhere and type a name, company, invoice number, or a phrase from an attachment. Put quotation marks around words that belong together (`"change order"`); accents and capitals don't matter.
- **Related mail** (in the workspace): each email shows its conversation, oldest first, and the other emails that share an invoice number, a PO, a file, or another version of a file with it, each with why. **Whole matter** shows everything linked to it on one page, with what changed between versions of its files. With a local model, **Look for more** has it suggest emails about the same matter that nothing else ties together, with its reason, and says so when the model gave no answer that could be used. Mail held as possible fraud is marked and its files link to nothing.
- **Calendar** (in the workspace): the left menu (or `g` then `m`). Day, week and month; `t` today, `d`/`w`/`m` to switch, ←/→ to move. Click a meeting to see where, who, and the mail about it. Meetings come from your Outlook calendar when it is connected with the calendar ticked, and from meeting invitations in your mail either way. Your Outlook calendar is read from three months back to six months ahead; the two weeks ahead are read again with every sync, all of it once an hour. The calendar of another mailbox open in Outlook is read only if you tick it under **Settings → Sync inbox**, and its meetings are shown as that calendar's. A meeting you decline in Outlook goes at the next read, and an invitation Outlook's calendar doesn't have says so. Ask CloseDesk *what's on tomorrow?*, *am I free Thursday or Friday?* or *what do I have between Oct 5 and Oct 9?* Asked about a day it hasn't read, it says so. A meeting marked private or confidential in Outlook is only its time here: *Private meeting*. A calendar you saved from Outlook or exported from Google can be dropped in as a file; a newer one of the same calendar takes its place.
- **Backups:** CloseDesk copies its database once a day and keeps the newest 7 copies in `data/backups` (and one older one, when it holds much more mail than those). **Settings → Backups → Back up now** downloads one zip with the database, your settings file and your AP cost codes, to keep somewhere else, or to move to a new computer. It holds your mail, so keep it where you would keep your mail; the messages and attachments themselves stay in the `inbox` folder.

## Find more tables on scans (optional)

On a scan's **Page** tab, CloseDesk marks a table where its text lines up in columns. An extra file, the table finder,
also finds the tables whose columns don't line up, from the picture of the page. CloseDesk doesn't have it and never
downloads it by itself. To add it: **Settings → Reading scans → Finding tables on scans → Download it** (in the classic
pages, **Settings → Finding tables on scans**). It is one download of 12 MB from modelscope.cn, a download site in China.
None of your mail is sent; the site sees your computer's internet address, as any website does. CloseDesk checks that
the file is the one it expects, and afterwards it works without the internet. **Remove it from this computer**, in the
same place, takes it off again.

## Try it first with sample mail

Click **Load sample mailbox** on the Get started page, the first one CloseDesk shows. The first time your own mail is read, the sample is removed, and CloseDesk says so. What you did on the sample's emails goes with them, and so do the files CloseDesk kept for it (its attachments and daily digests); senders or domains you trusted or reported while trying it stay (**Fraud check** lists them). Once your own mail is loaded, the sample button is switched off so it can never erase your mail.

## Run it before you wake up (optional)

Windows Task Scheduler, weekdays at 6:30. Change the path to where CloseDesk's folder is (unzipped from GitHub it is usually named `outlook-email-main`):

```bat
schtasks /Create /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 06:30 /TN "CloseDesk morning" /TR "\"C:\Users\you\outlook-email-main\scripts\overnight.bat\""
```

Mac / Linux (`crontab -e`; change `you` to your user name):

```cron
30 6 * * 1-5  /Users/you/CloseDesk/scripts/overnight.sh
```

To see that it worked, look the next morning at **Last run** in Settings → **Running it every morning**.

Leave LM Studio's server running overnight. In the morning, double-click CloseDesk as usual — the night's reading is already done, so it only picks up anything new and opens the digest. With classic Outlook connected, the morning run copies your mail only if Outlook is open; it never starts Outlook itself, and CloseDesk syncs when you start it.

## You are ready when

1. The CloseDesk shortcut (or double-clicking `CloseDesk.bat` / `CloseDesk.command`) opens the dashboard.
2. A message dragged into `inbox/incoming` shows up on the Today page within a minute while CloseDesk is open, or after **Process new mail**.
3. The rail at the bottom-left says **Local model** with a green dot and the model's name (or you are happy with script-only filing).

## If something is off

| What you see | What to do |
| --- | --- |
| The Mac asks for an administrator's name and password | CloseDesk never needs one. It is macOS asking, for one of three things. Opening a file downloaded in a browser: use the Terminal line in the setup, or the steps under "On a Mac, from a downloaded ZIP". Python's own installer: see "Without admin rights on a Mac". "Install the command line developer tools": click **Cancel**; an older CloseDesk set that off, this one doesn't. |
| Windows: "No runtime installed that matches 3.12" | An older CloseDesk took the Python install manager's `py` for a Python it could use. Update CloseDesk (`CloseDesk-Update.bat`); this one moves on to the Python you have. |
| "CloseDesk's other files aren't beside this one" | The file was opened inside the downloaded ZIP. Right-click the ZIP, choose **Extract All** (on a Mac, double-click it), and open CloseDesk from the extracted folder. |
| "CloseDesk can't write in its folder" | The folder is somewhere only an administrator can change (Program Files), or on a read-only share. Move the whole CloseDesk folder to your home folder and open it there. |
| "Settings: .env can't be read, because it wasn't saved as UTF-8" | Open `.env` in Notepad, choose **File → Save As**, set **Encoding** to **UTF-8**, and save it over the same file. |
| "CloseDesk needs Python 3.11 or newer" | The computer has no Python CloseDesk can use. Install [Python 3.12.10](https://www.python.org/downloads/release/python-31210/) and open CloseDesk again; the message also gives the line to run if you can't install it. |
| Something is off after an update or after moving the folder | Open CloseDesk again: every start checks the set-up and repairs it. [Check the set-up](#check-the-set-up) lists what is and isn't in order. Deleting the `.venv` folder makes the next start set everything up afresh; your mail isn't in it. |
| "Database: … is damaged" | Double-click `CloseDesk.bat` (or `CloseDesk.command`) in CloseDesk's folder. It names the newest copy that is in order and asks whether to put it back: type **Y** and press Enter. The damaged file is kept beside it (`closedesk-damaged-…`). To do it by hand: close CloseDesk, open the `data` folder in CloseDesk's folder, move `closedesk.db` out of it (and `closedesk.db-wal` and `closedesk.db-shm`, if they are there), copy the newest file from `data/backups` into `data`, and name that copy `closedesk.db`. What came in since the copy was made isn't in it. Mail that is still in the Outlook folders CloseDesk reads comes back with the next sync. The rest is kept as files, to drop into `inbox/incoming` again: mail you have since moved or deleted in Outlook is in `inbox/processed/outlook`; what you dropped in is in `inbox/processed`, by day (drop in the day's whole folder, so each message keeps its files); what couldn't be read is in `inbox/failed`. Mail that is in CloseDesk already isn't added twice. |
| "Database: there is no mail in CloseDesk …, but a copy from … holds some" | The database is empty or not there any more. Double-click `CloseDesk.bat` (or `CloseDesk.command`): type **Y** and press Enter to put the copy back, or just press Enter to start with an empty board. |
| "Database: … there is no copy of it in … that is in order" | Nothing is changed yet. If you have a zip from **Settings → Backups → Back up now**, or your computer keeps backups, put that back (the zip holds its own steps). Otherwise double-click `CloseDesk.bat` (or `CloseDesk.command`): type **Y** and press Enter to start with an empty board, or just press Enter to leave everything as it is. The old database is kept as `closedesk-damaged-…`. |
| A page says CloseDesk's database is damaged, or empty or gone | Close CloseDesk and open it with `CloseDesk.bat` (or `CloseDesk.command`), as in the row about "Database: … is damaged". Files in the drop folder stay there until then. |
| "CloseDesk in this folder is set up for another person" (a shared folder) | Each person needs a CloseDesk folder of their own: download the ZIP again (step 1) and unzip it into your own home folder. The other person's set-up and mail are left as they are. |
| "Another program is using port 8765", or "Port 8765 can't be opened" | CloseDesk says so and uses the next free port that time. If the other program is LM Studio's server, set that back to its own port (1234). "Another CloseDesk" there is another person's (on a shared computer) or another folder's: to keep this one on a port of its own, set `CONTROLLER_INBOX_PORT` in `.env`. |
| "CloseDesk is open on another computer" | Two computers are using the same CloseDesk folder, and only one can have it open at a time. Close CloseDesk on the computer named, then open it again. If that computer is off or asleep, just open it again: nothing stays locked. |
| A warning that CloseDesk's folder "is in OneDrive" (Dropbox, iCloud, Google Drive) or "is on a network drive" | Its database can lose mail or be damaged there. Close CloseDesk, move the whole CloseDesk folder to one that stays on this computer (such as `C:\CloseDesk`, or your home folder), and open it from there. |
| The page does not open | The CloseDesk window (or the black window, with the double-click files) must still be open. Go to [http://127.0.0.1:8765](http://127.0.0.1:8765). |
| The CloseDesk shortcut opens CloseDesk in the browser, not a window | The window can't open on this computer, and the first time CloseDesk said why: usually Windows without Microsoft Edge WebView2 Runtime, which IT can install (free from Microsoft), or the window's part not installed yet (opening CloseDesk with the shortcut tries again, once a day). See "The CloseDesk shortcut and window". |
| Windows: *Problem with Shortcut*, or the Mac: *CloseDesk can't find its folder* | CloseDesk's folder was moved or renamed. Double-click `CloseDesk.bat` (or `CloseDesk.command`) once in its new place: the shortcut follows it (and is put back if you let Windows delete it). |
| Windows: *Python venv launcher is sorry to say ... did not find executable* | The Python CloseDesk was set up with is gone (uninstalled, often after a newer one was installed). Double-click `CloseDesk.bat` once: it sets CloseDesk up again with the Python that is there, and the shortcut works again. |
| The CloseDesk shortcut says *CloseDesk couldn't open*, or does nothing | What went wrong is in its log, the one the message names: `%LOCALAPPDATA%\CloseDesk\CloseDesk-app.log` (Windows; with the Microsoft Store's Python, in `%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.3.x_qbz5n2kfra8p0\LocalCache\Local\CloseDesk`) or `~/Library/Logs/CloseDesk/CloseDesk-app.log` (Mac). Double-clicking `CloseDesk.bat` / `CloseDesk.command` shows the same start in its window, and [Check the set-up](#check-the-set-up) says what isn't in order. |
| The CloseDesk shortcut or the Mac's CloseDesk is gone | It isn't put back once deleted. **Settings → This copy and its check → Add the CloseDesk shortcut again** (Mac: **Add CloseDesk to Applications again**), or see "The CloseDesk shortcut and window". |
| Mac: CloseDesk.app opens Terminal and the browser, not a window | CloseDesk's folder, or a folder `.env` puts elsewhere (the data, the mail drop, the AP cost codes), is in Desktop, Documents, Downloads, iCloud Drive, another cloud drive or on another disk, where macOS would ask first. Move it into your home folder (and change its line in `.env`), then double-click `CloseDesk.command` once. |
| Local model: **not running** | Open LM Studio and start the server. CloseDesk loads a model the next time it starts; or choose one in Settings → **Model that answers your questions**. Then click **Process new mail** again. Settings → **Local model** → **Check again** says whether it answers now. |
| "CloseDesk couldn't load … in LM Studio" when it starts | LM Studio couldn't load the model CloseDesk chose (usually not enough memory). The mail is filed without a model meanwhile. Close other apps, or choose a smaller model in Settings → **Model that answers your questions**. |
| CloseDesk loaded a model I didn't want | It loads one only when none is loaded. Choose another in Settings → **Model that answers your questions** (it is used from then on), or load yours in LM Studio before you start CloseDesk. |
| The overnight note says *Stopped reading: … takes over 816 s an email on this computer* | The model sent nothing for twice the wait CloseDesk gives it between words (Settings → **Local model** shows that wait), so it is too big to read mail at a useful speed here. Choose the smaller model the note names (or any 3B–8B one) in Settings → **Local model**. A model that writes slowly but steadily is not stopped. |
| The note says *LM Studio was still loading …* | LM Studio took more than 10 minutes to load the model. Check LM Studio shows it loaded (or choose a smaller one), then **Process new mail** again. |
| Settings or Today suggests another model | The one answering is slow on this computer (more than about 45 seconds an email) or too big for its memory, and a smaller one you downloaded fits. **Load** switches to it; **Keep** leaves yours, and you aren't asked about that model again. |
| The note says the model's answers *for five emails in a row couldn't be used*, or that it *couldn't read* the emails waiting | The model answered, but not in a way that files an email. Those emails stay as CloseDesk's own rules filed them, with their tasks, and the next run reads the others first. A very small model may not manage it: choose another in Settings → **Local model**. |
| Which LM Studio address? | CloseDesk uses the OpenAI-compatible one, `http://localhost:1234/v1`, and adds `/chat/completions` itself. Pasting `…/v1/chat/completions` or `…/api/v1/chat` into `CONTROLLER_INBOX_LLM_BASE_URL` works too. |
| The note says *Stopped summarizing files: … took longer than 6 minutes on …* (or *Stopped looking for related mail*), or LM Studio's log shows *client disconnected, stopping generation* | The model was still reading or writing a long file's summary when CloseDesk's wait for it ran out, so the rest of that run's summaries, and its related-mail questions, were left for the next run. The next run summarizes the other files first, then tries that one again with twice the wait (the note says how long), up to 30 minutes, or the wait you set when that is longer. If it already had that long, it is left until a longer wait is set (Settings names it: *Left until a longer wait is set: …*): type more minutes in Settings → **Local model** → **Wait up to … minutes** and click **Save**. That wait is for the chat's answers and reading new mail; file summaries wait at least as long. While a summary is written, the bar at the top says how long it has taken, and **Stop** there ends it at once. A smaller model (3B to 8B) writes a summary in a fraction of the time. |
| Summaries look generic | Those came from CloseDesk's own rules. Start the model and process again; the model reads everything that is still waiting. |
| **Sync inbox** says Outlook is set to open the new one | Both Outlooks are on this computer, and CloseDesk reads the classic one. In the new Outlook, turn off the **New Outlook** switch at the top right; or open **Outlook (classic)** from the Start menu. Sign in there once, then click **Connect to Outlook**. |
| **Sync inbox** says classic Outlook hasn't been set up yet | Open **Outlook (classic)** from the Start menu and sign in to your email, then open Settings again. |
| **Sync inbox** says IT blocks it | A rule set by your IT team stops every program from copying mail out of Outlook. Ask them to allow it; until then use the drop folder. |
| **Sync inbox** says classic Outlook isn't on this computer | It works on Windows with classic Outlook only. On New Outlook or a Mac, use the drop folder; meeting invitations in that mail still show in the calendar. |
| The calendar shows only some meetings | Without Outlook connected, it shows the meetings from invitations in your mail. Connect Outlook in **Settings → Sync inbox** with **Read my calendar too** on for the whole calendar; the two weeks ahead are read with every sync, the rest once an hour. |
| **Sync inbox** says "Last sync didn't work" | The reason follows it (Outlook wasn't open, or couldn't be read). Open classic Outlook and click **Sync now**; the line goes once a sync works. Mail already copied stays. |
| **Today** says "… emails in Outlook couldn't be read" | Those messages aren't in CloseDesk: open them in Outlook. Each is named with the reason, and tried again at every sync; it goes from the list once it is read. |
| An email says it is encrypted | Only Outlook, with your keys, can open it. CloseDesk keeps it with what needs you, with a task to read it in Outlook. |
| Outlook asks "A program is trying to access…" | Choose **Allow**. If IT blocks programs from reading Outlook, the sync says so; use the drop folder instead. |
| "This computer's disk is full" | Free some space (empty the Recycle Bin or the Trash, say) and try again. The mail already in CloseDesk is safe, and files in the drop folder stay there and are read on the next run. |
| "Microsoft 365 needs you to sign in again" | Only where your IT team set up the Microsoft 365 sign-in: it runs out now and then. In **Settings → Sync inbox**, click **Sign in to Microsoft 365**, open the address it shows, type the code there and sign in with your work account. The page says when it is done; then click **Process new mail**. |
| "CloseDesk isn't answering" | CloseDesk was closed while its page stayed open. Nothing on the page is lost: double-click CloseDesk to open it again, and press the button again. |
| "Another program is using CloseDesk's database" | Something else on the computer (a backup or a virus scanner, say) has it for a moment. Try again shortly; files in the drop folder stay there meanwhile. |
| "… couldn't move it out of the drop folder" | The window names the files and the folders. Make sure they aren't set to read-only, close any program that has the files open, and see that security software isn't blocking CloseDesk. It tries again on the next run. A file it read is in CloseDesk already and isn't added twice. |
| "… couldn't be read" | Today names the file and says what to do: usually open it in Outlook, save it again and drop in the new copy. **Open the folder** shows where it is kept (`inbox/failed`, with a `.why.txt` next to it), and **Take off Today** takes it off. |
| A file says "CloseDesk hasn't read scanned pages … yet" | It is a long scan, and your other mail was read first. The pages are read once that is in; if you clicked **Stop** or closed CloseDesk meanwhile, the next time new mail is processed. Until then, open the file to see them: what they say isn't in the amounts, tasks or answers yet. |
| "CloseDesk was closed 3 times while it was reading this file" | The file was moved to `inbox/failed` so your other mail is read without it. Open it in its own program to see what it says. To have CloseDesk try again, put it back in the drop folder. |
| "No file came with that" when you drag an email onto the page | The new Outlook and Outlook on the web don't hand the page a file. Save the email first (**Save as**, or **Download** on the web), then drop the saved file or click **Add mail files**. |
| A file in the drop folder isn't read by itself | CloseDesk has to be open, and it waits until the file has finished copying or downloading. If it says it couldn't read or move a file, it doesn't try that one again by itself: click **Process new mail** once it is put right. |
| "CloseDesk took this zip apart, but … stayed in it" | Those files have a password, are damaged or are too large. Open the zip yourself, take them out and add them without the zip. The zip is kept in `inbox/failed`; the other emails in it are in CloseDesk. |
| "This is a whole Outlook archive" | A `.pst` or `.ost` file holds a whole mailbox, and CloseDesk reads single emails. Open the archive in Outlook and drag the emails themselves into the drop folder. |
| A category is wrong | Open the message, use **Wrong category?**, and write one sentence on why. Mail like it from that sender follows; what you say about an email with no invoice never takes the task off one that brings an invoice (unless you say it is a sales invoice or a credit memo). On an email held as possible payment fraud this also marks it **Not fraud**, so its files open: call the sender first. Say **FYI** or **Newsletter** and the email leaves Today, with no task to reply. An email filed that way says so and has **Stop filing mail this way**; **Settings → Teaching it** lists what you taught, with **Remove**. |
| An email's only task is *Look at: …* | No rule saw anything to do in it, but it reads like mail that needs someone, so it is brought up rather than filed. When it needs nothing, mark it done; **Wrong category?** files mail like it from that sender the way you say. |
| **Ask CloseDesk** says the model isn't running | That's fine: it still finds emails. Start LM Studio's server for written answers. |
| **Ask CloseDesk** says the model didn't answer | The model is running but sent no answer; LM Studio's own reason is in brackets when it gave one. Try again, or load a non-reasoning *instruct* model. *LM Studio isn't answering* or *stopped answering* means its server was closed: start it (**Developer** tab → **Start**) and ask again. |
| The chat or the reading says a model "thinks before every answer and can't be told not to" | Some reasoning models (DeepSeek-R1 distills, QwQ) always think, and LM Studio can't turn that off. CloseDesk gives them twice the usual room and waits longer for them; when even that runs out, it stops and says so. Choose a model that doesn't have to think first (like Gemma 3, or a Qwen3 that isn't a "Thinking" build), or a smaller one, in Settings → **Model that answers your questions**. |
| Mac says CloseDesk.command "can't be opened" | It was downloaded in a browser. Open it once from Terminal (see "On a Mac, from a downloaded ZIP"); after that, double-click works. |
| **Open in Outlook** downloads a file instead | That email has no original file (sample mail, or mail read through the Microsoft 365 sign-in). Open the downloaded `.eml`. |
| A payment-change email is not in the red box | It should be. Please report it — the fraud rule forces Important and "verify by phone". |
| Colleagues' emails get fraud warnings | Open **Fraud check** in the left menu and trust your company's domain (for example `taz.com`), or click **Trust everyone at @…** on one of their emails. If your company has a second mail domain, trust that one too: once others write to you there, its people count as colleagues. The flagged mail is checked again straight away. With a lot of mail from that domain it goes on in the background, with its progress shown, and you can carry on; if CloseDesk is closed before it is done, it finishes the next time mail is processed. |
| A forward of an invoice only says to check a held email by phone | The email it passes on is held as possible payment fraud. Open that one, verify by phone, and click **Not fraud** on it: the forward's own tasks come back. If you deleted that email in Outlook, click **Not fraud** on the forward instead. |
| An attachment's files are "locked" | The email is flagged as possible payment fraud, so its files don't download, it doesn't open in your mail app, and the model doesn't read it or its files. Verify by phone, then click **Not fraud** on the email. You can read the email's text either way; its files' text shows once you have pressed Not fraud. |
| **Ask CloseDesk** says the model ran out of memory (LM Studio's "Compute error", "llama_decode returned -3", "Insufficient Memory", or a crash with a very long exit code) | The model is too big for this computer. CloseDesk only needs a small one: a 3B to 8B model is plenty and answers faster. Pick one under **Model that answers your questions** in Settings (a model too big for this computer is marked there), or do what the chat's note says about the context: for a model CloseDesk loaded, move **Minimum context** down (to 8k, say) and Save, and it is reloaded with it straight away (the note leaves this out when the model already has the shortest context CloseDesk gives it here); for one you loaded yourself, reload it in LM Studio with the **Context Length** the note names, the most that fits this computer. When CloseDesk itself gave the model its context, the chat asks before it changes anything: **Reload and ask again** loads it with the smaller size offered and asks your question again, **Keep as is** leaves it as it is. Settings → **Local model** offers the same button. If the overnight reading or **Process new mail** ran out of memory, it says so after the run and the mail is filed without the model; reload it smaller in Settings → **Local model**. |
| **Ask CloseDesk** says it only read part of a file or an email | The model's context window is small. CloseDesk reloads LM Studio models with 16,384 tokens on its own (the **Minimum context** slider in Settings changes this and shows what each size can read), or for a model too big for that on your computer, the most that fits: Settings → **Local model** shows what it chose, and a smaller model reads whole files; if the chat says that failed, the computer is short of memory: close other apps or pick a smaller model, then in LM Studio set My Models → the model's settings → **Context Length** 16,384 and reload. Settings shows the current size. |
| **Ask CloseDesk** says the model needed more time | A big model on a laptop reads a long question and its files slowly. Under the answer, the minutes box is filled in with about how long it needs: click **Save and ask again**. The wait is kept for that model; change it any time in Settings → **Local model** (or click **Automatic** there to let CloseDesk work it out again). A smaller model (3B to 8B) answers in a fraction of the time. |
| **Ask CloseDesk** gets a spreadsheet comparison wrong | Name the columns: "which line went up most from Q3 actual to Q4 budget on the Detail sheet?" Small models (3B) still slip on row-by-row arithmetic; a 7B+ model is steadier. |
| **Ask CloseDesk** gets an attachment wrong | Ask it to name the page or sheet; its notes are on the email page under **Notes from Ask CloseDesk** (clear them there to start fresh). A picture or scanned PDF is read with OCR; if **Settings** says scans can't be read yet, it says why and what to do. |

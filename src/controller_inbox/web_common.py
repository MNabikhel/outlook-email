"""What the classic pages (web.py) and the workspace's API (web_api.py) share: the notices that say what a
button did, which files download, the checks that a request came from CloseDesk's own page, and finding an
email's attachment."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException, Request

from controller_inbox import agent, chats, fraud, under_way
from controller_inbox.extract import extraction_failed

NOTICES = {
    "sample-blocked": "The sample mailbox was not loaded: your own mail is here, and the sample would replace it. "
    "Nothing was changed.",
    "sample-busy": "The sample mailbox was not loaded: mail is being processed right now. Try again when it finishes.",
    "processing": "Processing started. This page updates as it goes.",
    "sorting": "Sorting your mail again. This page updates as it goes, and you can go on working.",
    "sort-later": "All right: your mail stays as it is. “Sort my mail again” is in Settings when you want it.",
    "sorted-already": "Your mail was all read by this version.",
    "stopping-sort": "Stopping after this email. What is sorted stays so, and it goes on from there when you click “Go on sorting” in Settings.",
    "busy": "Already processing. This page updates as it goes.",
    "busy-vision": "The vision model is reading pages of a scan. Stop it from the bar at the top, or try again when it's done.",
    "stopping": "Stopping after the page being read now.",
    # Stop while a file's summary or a related-mail question was being written: the model is hung up on at once.
    "stopping-mail": "Stopping after the page or email being read now. The mail that is left stays in the drop folder and is read the next time new mail is processed. The local model reads nothing more in this run.",
    "stopping-scans": "Stopping after the page being read now. The pages that are left are read the next time new mail is processed. The local model reads nothing more in this run.",
    "stopping-files": "Stopping after this file. The rest of the run carries on without the local model, and the next one reads the files that are left.",
    "stopping-model": "Stopped the local model. The rest of the run carries on; what it didn't get to is done next run.",
    "profile": "Saved. The digest and Today page now use this profile; new mail is sorted with it.",
    "timezone": "Saved. Times and “today” now use this time zone.",
    "colors": "Saved. The workspace and the classic pages on this computer now look this way.",
    # Not the classic Inbox and folder lists: they show the importance in a column either way.
    "text-size": "Saved. The workspace and the classic pages on this computer now have text of this size.",
    "importance-words": "Saved. The workspace's lists and digest on this computer, and Today and the digest on the classic pages, now look this way.",
    "lm-studio": "Saved. It counts from the next time LM Studio is started.",
    "context": "Saved. If the model in LM Studio is loaded with less, the next question reloads it with this context.",
    "context-off": "Saved. CloseDesk now uses the model as LM Studio loaded it.",
    "context-reloaded": "Saved.",
    # The same verdicts when there is much mail to check again: it goes on in the background.
    "fraud-safe-going": "Saved as not fraud. The other mail it covers is being checked again now; you can carry on meanwhile.",
    "fraud-reported-going": "Reported as fraud. The other mail it covers is held already and is being filed again now; you can carry on meanwhile.",
    "trust-added-going": "Domain saved. Its mail is being checked again now; you can carry on meanwhile.",
    "trust-reported-going": "Domain reported. Its mail is held already and is being filed again now; you can carry on meanwhile.",
    "trust-removed-going": "Removed. Its mail is being checked again now; you can carry on meanwhile.",
    "fraud-safe": "Saved as not fraud. Mail it covers was checked again.",
    "fraud-reported": "Reported as fraud. Its files stay locked, and the fraud check learns from it.",
    "fraud-freemail": "That is a free email service anyone can sign up for, so it can't be trusted as a whole. "
    "Trust the sender's address instead.",
    "fraud-invalid": "That didn't save. Use the buttons in the email's fraud check.",
    "domain-invalid": "That didn't save: enter a domain such as taz.com.",
    "trust-added": "Domain saved. Its mail was checked again.",
    "trust-reported": "Domain reported. Its mail was checked again.",
    "trust-removed": "Removed. Its mail was checked again.",
    "trust-back": "Put back on the list. Its mail was checked again.",
    "trust-back-going": "Put back on the list. Its mail is being checked again now; you can carry on meanwhile.",
    "trust-there": "That name is on the list again already.",
    "needs-me": "It is on Today until you mark it done.",
    "needs-me-back": "Put back: it is filed as it was.",
    "digest-written": "Today's digest is written again.",
    "files-seen": "Taken off Today. The files stay in their folder.",
    "sample-loaded": "The sample mailbox is loaded.",
    "filed-done": "Marked done: the filed emails you looked over. Undo is on the line they came from, until tomorrow.",
    "filed-none": "Nothing was marked done: those emails changed since the page was opened. They are as they are now.",
    "filed-gone": "Nothing was put back: those emails aren't marked done any more, or it was more than a day ago. Look for them in Done.",
    "filed-back": "Put back: the filed emails you had marked done.",
    "later-away": "Put away until the day you picked. Until then it is under Later; on that day it is back on Today.",
    "later-past-due": "Put away until the day you picked, which is after it is due. It is under Later until then.",
    "later-back": "It is back: on Today, and in its folder.",
    "done-changed": "This email isn't marked done any more (it was changed since), so there was nothing to undo. Its tasks stay as they are.",
    "later-done": "It has been marked done, so it stays done.",
    "later-again": "Not done after all, so it is put away again until the day you had picked. It is under Later until then.",
    "later-day": "Pick a day after today, within a year.",
    "bill-marked": "You marked this one's email as fraud, so there is nothing to pay or mark on it.",
    "copy-marked": "You marked this email as fraud, so nothing was changed.",
    "correct-marked": "The category wasn't changed: you marked this email as fraud, and that category would release it. "
    "To undo your answer, press Not fraud in its fraud check.",
    "later-marked": "You marked this email as fraud, so it stays in sight.",
    "later-held": "This email is held as possible payment fraud, so it stays in sight. Check it by phone first.",
    "bill-done": "Marked done.",
    "bill-off": "Taken off: not a bill. It is at the end of this page, where you can put it back.",
    "bill-back": "Put back with the bills to pay.",
    "bill-held": "This one is held as possible payment fraud. Open its warning and check it by phone first.",
    "bill-on-hold": "On hold. It is out of the week totals on Bills to pay.",
    "bill-lifted": "The hold is lifted.",
    "bill-ok": "The OK is noted.",
    "bill-undone": "Undone.",
    "bill-all-on-hold": "On hold, each of them. They are out of the week totals on Bills to pay.",
    "bill-none": "Taken off: that email is about none of these bills.",
    "bill-nothing": "There was nothing to undo.",
    "bill-who": "Nothing was saved: say who gave the OK.",
    "bill-day": "Nothing was saved: pick the day the OK was given, today or before.",
    "bill-asked": "Nothing was saved: that email isn't asked about any more. The bills are as they are now.",
    "bill-changed": "This email was read again since the page was opened. Its bills are as they are now: try again.",
    "month-ticked": "Ticked. It is your own note: nothing else changed.",
    "month-unticked": "The tick is off.",
    "month-noted": "Note saved.",
    "month-note-taken": "Not saved: this note was changed somewhere else (another tab, say) while you were writing. What you typed is still in the box. Save again to put it in place of the note shown.",
    "month-changed": "Nothing was saved: its amount changed since this page was drawn. The page is as it is now.",
    "month-gone": "Nothing was saved: that row isn't on the page any more. The page is as it is now.",
    "bills-cleared": "Marked done: the bills due more than 30 days ago. They are in their folder under Done. Any you put away until later stay.",
    "bills-uncleared": "Put back: the old bills you had marked done.",
    "bills-nothing-back": "Nothing was changed: those bills were put back already, or are no longer here.",
    "corrected-safe": "Category corrected, and marked Not fraud: it is no longer held and its files open. If you haven't called the sender yet, do before you pay. "
    "To hold it again, choose This is fraud in its fraud check.",
    "corrected": "Category corrected. Mail like it from this sender follows it, and the example is saved for the local model.",
    "lesson-forgotten": "Forgotten. The email you corrected stays as you filed it; the others it had filed were filed again.",
    "findings-cleared": "Notes cleared. Ask CloseDesk reads the files fresh next time.",
    "findings-back": "The notes are back.",
    "undo-gone": "That can't be put back any more: CloseDesk has been closed or restarted since.",
    "indexing": "Indexing started. This page updates as it goes.",
    "indexed": "Indexed for search. Ask CloseDesk can now find these files by meaning.",
    "vision-saved": "Saved. Scans are read the way you chose.",
    "table-finder-on": "The table finder is on this computer now. It looks at each scan's page the next time you open it.",
    "table-finder-off": "The table finder was removed from this computer. Tables on scans are found where the text lines up in columns.",
    "table-finder-failed": "The table finder couldn't be downloaded, so nothing changed. Check that this computer is online and that "
    "your network allows modelscope.cn, then try again.",
    "table-finder-wrong": "What came from modelscope.cn isn't the file CloseDesk expects, so it was thrown away. Nothing changed.",
    "table-finder-no-ocr": "The table finder needs the scan reader (OCR), which isn't installed. Open CloseDesk again (double-click it) to add it.",
    "table-finder-kept": "The table finder's file is in use, so it wasn't removed. Close CloseDesk, open it again, and try once more.",
    "chat-model": "Loaded in LM Studio. It answers your questions now.",
    "chat-model-failed": "The model that answers wasn't changed.",
    "chat-model-busy": "Mail is being processed or a scan read with the model right now. Change the model when it finishes.",
    "chat-model-kept": "Kept. CloseDesk won't suggest another model in its place again.",
    "model-wait": "Saved. CloseDesk waits at least this long for this model from now on.",
    "model-wait-auto": "Saved. CloseDesk works out how long to wait for this model again.",
    "model-wait-refused": "The wait wasn't changed.",
    "step-back": "Reloaded.",
    "step-back-refused": "The model wasn't reloaded.",
    "index-failed": "The embedding model didn't answer, so nothing was indexed. Load one in LM Studio and try again.",
    "index-off": "No embedding model found. Load one in LM Studio (for example nomic-embed-text) and try again.",
    "coding-confirmed": "Cost code confirmed. The next invoice from this sender is suggested the same code.",
    "coding-revised": "Cost code changed and confirmed. The next invoice from this sender is suggested this code.",
    # A form sent with nothing picked, or from a page that was open while its email or task went: said on the page it
    # goes back to, which may be a list.
    "statement-have": "Saved. The next statement from this vendor remembers it.",
    "statement-have-not": "Put back: it isn't counted as one you have any more.",
    "statement-refused": "Nothing was saved: that invoice isn't on this statement.",
    "copy-closed": "Closed as another copy. The bill itself stays as it was.",
    "copy-this": "The other one is closed: this is the bill to pay.",
    "copy-since": "Nothing was changed: this was answered somewhere else since this page was opened. Reload it to see how it stands.",
    "copy-which": "The two have different amounts, so nothing was closed. Say which one to keep.",
    "copy-others": "The other email brings other bills too, so it wasn't closed. Mark that one done in Bills to pay.",
    "copy-different": "Saved as a different bill. It is no longer flagged because of the other one, and both count in Bills to pay.",
    "copy-held": "This email is held as possible payment fraud: verify by phone first.",
    "copy-none": "No other email has this invoice number any more, so nothing was changed.",
    "copy-several": "This email brings other bills too, so it wasn't closed. Mark this one done in Bills to pay.",
    "coding-none": "Nothing was saved: no cost code was ticked. Tick one on the invoice, then press Save and confirm.",
    "coding-unlisted": "Nothing was saved: that code isn't in the cost code workbook any more. Choose another one on the invoice.",
    "coding-already": "Nothing was changed: this invoice's code was already confirmed, in another window perhaps. To change it, use Revise.",
    "coding-held": "Nothing was saved: this mail is held as possible payment fraud. Check it first.",
    "coding-gone": "Nothing was saved: this email isn't waiting for a cost code any more.",
    "coding-nothing": "Nothing was confirmed: that invoice has no cost code yet. Choose one on it first.",
    "correct-why": "The category wasn't changed: say in a few words why it was wrong, so the next message can learn from it.",
    "fraud-held-now": "Nothing was changed: mail this would let go is held as possible payment fraud. It was held since this "
    "page was loaded, or the page didn't ask. Look at it again, check by phone, then answer.",
    "correct-held": "The category wasn't changed: this email is held as possible payment fraud, and that category would release it. "
    "Check by phone first, then press Not fraud in its fraud check.",
    "task-gone": "That task is no longer there. Its email was removed, or read again, since this page was opened.",
    "task-later": "Its email is put away until later, so the task is too: it comes back with its email, on the day shown under Later.",
    "mail-gone": "That email is no longer in CloseDesk, so nothing was changed.",
    "coding-checked": "Every AP invoice was checked against the workbook again. Confirmed codes were left as they are.",
}

# Files that download from the email page. Programs, scripts, and macro-enabled Office files stay in Outlook.
DOWNLOADABLE = {
    ".pdf", ".docx", ".doc", ".rtf", ".xlsx", ".xls", ".csv", ".pptx", ".txt", ".png", ".jpg", ".jpeg",
    ".gif", ".tif", ".tiff", ".bmp", ".msg", ".eml", ".ics", ".webp", ".jfif", ".heic", ".heif", ".ods", ".odt", ".odp", ".tsv",
    ".xml", ".json", ".log", ".md", ".ppsx", ".potx", ".xltx", ".dotx",
}
_NOT_DOWNLOADED = {
    ".zip": "A zip can hold programs, so it only opens from Outlook", ".html": "A web page can run scripts, so it only opens from Outlook",
}
_NOT_DOWNLOADED[".htm"] = _NOT_DOWNLOADED[".html"]


def why_blocked(filename: str) -> str:
    """Why a file has no Download, by its kind, or ""."""
    suffix = Path(filename).suffix.lower()
    if suffix in DOWNLOADABLE:
        return ""
    return _NOT_DOWNLOADED.get(suffix, "Only the usual documents and pictures download; programs, scripts, macro files and other kinds only open from Outlook")


# Only mail files are handed to the OS; anything else dropped in the inbox could be a program.
MAIL_FILES = {".msg", ".eml"}


def original_downloads(path: Path | None) -> bool:
    """Whether an email's original downloads: a rebuilt .eml (no original), or a mail or downloadable file."""
    return path is None or path.suffix.lower() in MAIL_FILES | DOWNLOADABLE


def host_name(header: str) -> str:
    """The host of a Host header or origin, without its port ("[::1]" keeps its brackets)."""
    header = header.strip().lower()
    if header.startswith("["):
        return header[: header.find("]") + 1] if "]" in header else header
    return header.rsplit(":", 1)[0] if header.count(":") == 1 else header


def same_origin(headers: dict[bytes, bytes], host: str, allowed: set[str] | None = None) -> bool:
    """A form another website submits to this server carries that site's Origin; refuse it."""
    origin = headers.get(b"origin", b"").decode("latin-1").strip()
    if origin:
        origin_host = origin.lower().split("://", 1)[-1].rstrip("/")
        if origin_host != host.strip().lower():
            return False
        return allowed is None or "*" in allowed or host_name(origin_host) in allowed
    return headers.get(b"sec-fetch-site", b"").decode("latin-1").lower() not in {"cross-site", "same-site"}


def require_page(request: Request) -> None:
    """The page's own scripts send this header; other sites cannot without the browser blocking them."""
    if request.headers.get("x-closedesk") != "1":
        raise HTTPException(status_code=403, detail="Use the CloseDesk page for this.")


async def json_body(request: Request) -> dict:
    """The request's JSON object, or {} when it sent none (or something else)."""
    try:
        data = await request.json()
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


@contextmanager
def doing(work: under_way.Work, kind: str) -> Iterator[None]:
    """While a request does something that takes a while (``under_way.WORK``'s ``kind``), so that closing CloseDesk asks
    first and Update now waits for it. Refused once CloseDesk stops to update."""
    if not work.begin(kind):
        raise HTTPException(status_code=409, detail=under_way.STOPPING)
    try:
        yield
    finally:
        work.end(kind)


def nearest_step(tokens: int) -> int:
    """The context-size step (``agent.CONTEXT_STEPS``) closest to ``tokens``, as Setup's slider shows it."""
    return min(range(len(agent.CONTEXT_STEPS)), key=lambda i: abs(agent.CONTEXT_STEPS[i] - tokens))


UNREADABLE = "This file couldn't be read: it looks damaged or cut short. Download it to check, or ask the sender for it again."
EMPTY = "This file is empty (0 bytes). Ask the sender to send it again."


def why_unreadable(att) -> str:
    """Why nothing of a file can be shown (it is empty, or damaged), or ""."""
    if not att.size_bytes and not (att.extracted_text or "").strip():
        return EMPTY
    if not extraction_failed(att.extracted_text):
        return ""
    downloads = Path(att.filename or "").suffix.lower() in DOWNLOADABLE
    return UNREADABLE if downloads else UNREADABLE.replace("Download it to check", "Open the original to check")


def no_text_said(att) -> str:
    """What the pages say in place of the text of a file that has none."""
    if why := why_unreadable(att):
        return why
    pictured = agent.file_kind(att).lower() in {"pdf", "picture", "heic", "heif", "webp"}
    return "No readable text (a scan or a picture)." if pictured else "No readable text."


def attachment_or_404(store, email_id: str, n: int, *, allow_locked: bool = False, allow_chat: bool = True, missing: str = "Message not found"):
    """(email, attachment) for file ``n`` (from 1) of an email, or the HTTP error saying why there is none: no such
    email (``missing`` says so), no such file, or (unless ``allow_locked``) it is a file of an email held as
    possible payment fraud, this one or one it passes on. ``allow_chat``: ``email_id`` may name a conversation, whose added files are its attachments."""
    chat_id = chats.chat_id_of(email_id) if allow_chat else ""
    email = chats.chat_mail(store, chat_id) if chat_id else store.get_email(email_id)
    if email is None:
        raise HTTPException(status_code=404, detail=missing)
    if not 1 <= n <= len(email.attachments):
        raise HTTPException(status_code=404, detail="No such file on this email")
    att = email.attachments[n - 1]
    if not allow_locked and (why := fraud.why_file_locked(store, email, att)):
        raise HTTPException(status_code=403, detail=why)
    return email, att

"""How the connection to Outlook stands, in one answer: what the set-up pages and Settings → Sync inbox show.

``now`` puts together what is on this computer (outlook_found.py: looked up without opening Outlook), what the user
agreed to and how the last sync went (outlook_sync.py), and the run in progress. It opens nothing and reads no mail,
so the pages may ask for it every few seconds, before any yes too.

Always one of these, with one sentence that says it and at most one thing to press:

- ``not_windows``, ``no_outlook``, ``new_outlook_only``: classic Outlook isn't here; mail comes in as files;
- ``blocked``: this computer's rules stop programs from copying mail out of Outlook;
- ``needs_yes``: Outlook can be read, once the user agrees;
- ``reading``: the first reading, or one that puts right what went wrong; ``percent`` when it is known;
- ``connected``; ``closed``: Outlook isn't open, so nothing new comes in; ``failed``: what went wrong.

What there is to press (``action``) is what POST /api/setup/outlook does ("connect", "again"), or "drop" for the pages
to show how mail comes in as files.
"""

from __future__ import annotations

from controller_inbox import outlook_desktop, outlook_found, outlook_sync
from controller_inbox.clock import format_when
from controller_inbox.config import Settings
from controller_inbox.store import Store

STATES = ("not_windows", "no_outlook", "new_outlook_only", "closed", "needs_yes", "reading", "connected", "blocked", "failed")
CONNECT = {"id": "connect", "label": "Connect to Outlook"}
AGAIN = {"id": "again", "label": "Try again"}
OPEN = {"id": "again", "label": "Open Outlook and read"}
READ = {"id": "again", "label": "Read now"}
LOOK = {"id": "again", "label": "Look again"}
STUCK_SECONDS = 240  # at one message: Outlook isn't answering (``outlook_sync.note_stuck``)
CUT_OFF = (
    "Your mail wasn't read to the end, so its files stay shut and the local model isn't asked anything. If Outlook won't be read on "
    "this computer any more, press Disconnect in Settings → Sync inbox: CloseDesk then goes on with the mail that is here."
)
DROP = {"id": "drop", "label": "Add mail files"}


def cant_connect(store: Store, found: outlook_found.Found | None = None) -> tuple[str, str]:
    """(state, why, in words) when classic Outlook can't be connected here; ("", "") when it can. What a sync that
    worked shows goes before what was looked up: Outlook that was just read is here, whatever its set-up says."""
    found = found or outlook_found.look()
    why = outlook_desktop.available()
    if not found.windows:  # no Windows to look at: whether the reader works says it
        return ("not_windows", _both(outlook_found.say(found))) if why else ("", "")
    read_before = bool(store.get_state(outlook_sync.LAST_SYNC_KEY)) and not why
    if read_before and not outlook_sync.last_failure(store):
        return "", ""
    said = _both(outlook_found.say(found))
    if not found.classic:
        return ("new_outlook_only" if found.new else "no_outlook"), said
    if read_before:  # it let itself be read once: what is in the way now is what the last sync ran into
        return "", ""
    if found.blocked:
        return "blocked", said
    if found.set_up is False:
        return "failed", said
    return ("failed", why) if why else ("", "")


def now(store: Store, settings: Settings, job: dict, found: outlook_found.Found | None = None) -> dict:
    """The state, as GET /api/setup/outlook answers it. ``job``: the run in progress (``Job.snapshot``)."""
    found = found or outlook_found.look()
    cfg = outlook_sync.config(store)
    agreed = cfg["consent"]
    last = store.get_state(outlook_sync.LAST_SYNC_KEY) or ""
    answer = {
        "state": "",
        "said": "",
        "action": None,
        "percent": None,
        "mail": {"on": agreed, "read": len(store.outlook_items()) if agreed else 0},
        "calendar": _calendar(store, settings, cfg),
        "mailboxes": _mailboxes(store) if agreed else [],
    }

    def is_(state: str, said: str, action: dict | None = None, percent: int | None = None) -> dict:
        return {**answer, "state": state, "said": said, "action": action, "percent": percent}

    busy = job.get("state") == "running"
    copying = busy and job.get("stage") == "outlook"
    syncing = copying or (busy and (job.get("about") or {}).get("kind") == "outlook" and job.get("stage") == "starting")
    missing, why = cant_connect(store, found)
    if missing and not (agreed and copying):
        if agreed and outlook_sync.unsorted_since(store):  # a reading that was cut off, and can't go on
            why = f"{why} {CUT_OFF}"
        return is_(missing, why, LOOK if missing == "failed" else DROP)
    if not agreed:
        # Both Outlooks here, the new one opening by itself: how to have the classic one ready is said with it.
        ready = _both(outlook_found.say(found)) if found.windows and found.uses_new else "Outlook is on this computer. CloseDesk reads it once you say yes, and only reads."
        return is_("needs_yes", ready, CONNECT)

    trouble = outlook_sync.last_failure(store)
    first = outlook_sync.first_reading(store)
    if syncing and trouble and trouble["error"] == outlook_sync.STUCK and int(job.get("step_seconds") or 0) >= STUCK_SECONDS:
        return is_("failed", trouble["error"])
    if syncing and (first or trouble.get("kind") not in (None, "offline")):
        # ``done`` is the message being copied now. Those copied before a reading that was cut off count too, so what
        # is said never goes back.
        here, left = answer["mail"]["read"], int(job.get("total") or 0) - int(job.get("done") or 0) + 1
        at = f" ({int(job.get('done') or 0):,} of {int(job.get('total') or 0):,})" if job.get("total") else ""
        if copying and job.get("note") == outlook_sync.IN_ORDER:
            return is_("reading", f"Your mail is here. CloseDesk is putting it in order{at}, and finishes its checks for payment fraud with it.", percent=100)
        if copying and job.get("note") == outlook_sync.IN_ORDER_SO_FAR:  # cut off: not all of it is here
            of = outlook_sync.reading_of(store)
            some = f" {here:,} of {of:,}" if of > here else ""
            return is_("reading", f"The mail copied so far{some} is being put in order{at}, and checked for payment fraud. The rest is read after it.",
                       percent=min(here * 100 // of, 99) if of else None)
        if copying and job.get("total"):
            return is_("reading", f"Reading your mail, the newest first: {here:,} of {here + left:,}. The checks for payment fraud are finished at the end.", percent=here * 100 // (here + left))
        return is_("reading", "Reading Outlook's folders.")
    since = f" Outlook was last read {format_when(last, settings.tz)}." if last else ""
    if not syncing and found.windows and not found.running:
        return is_("closed", f"Outlook is closed, so no new mail comes in.{since} {'Open Outlook, and CloseDesk goes on by itself.' if cfg['auto'] else 'Open Outlook, then click Sync now.'}", OPEN)
    if trouble and trouble["kind"] in ("closed", "gone") and found.running:
        soon = "New mail is read within a minute or two." if cfg["auto"] else "New mail comes in when you click Sync now."
        return is_("connected" if last else "reading", f"Outlook is open again. {soon}{since}", READ)
    if trouble and trouble["kind"] == "offline":  # what Outlook has was read; it gets nothing new just now
        return is_("connected", f"{trouble['error']}{since}")
    if trouble:
        began = format_when(trouble["since"], settings.tz)
        kind = trouble["kind"]
        return is_(kind if kind in ("closed", "blocked") else "failed", f"{trouble['error']} Since {began}.{since}", OPEN if kind == "closed" else AGAIN)
    if first:
        said = "Your mail is read once CloseDesk has finished what it is doing now." if busy else "The first reading starts in a minute."
        return is_("reading", said if busy or cfg["auto"] else "Your mail hasn't been read yet.", None if busy else READ)
    how = f"New mail comes in by itself every {cfg['interval']} minutes while CloseDesk and Outlook are open." if cfg["auto"] else "New mail comes in when you click Sync now."
    lacked = "" if syncing else outlook_sync.gaps_said(store)
    return is_("connected", f"Connected to Outlook. {'Reading new mail now.' if syncing else how}{since}{f' {lacked}' if lacked else ''}")


def first_read(store: Store, settings: Settings, job: dict) -> str:
    """How the first reading stands, in words, while mail comes in by itself and none has to be added as files. "" when it
    is through, wasn't agreed to, or doesn't work here."""
    if not outlook_sync.first_reading(store):
        return ""
    stands = now(store, settings, job)
    return stands["said"] if stands["state"] in ("reading", "closed", "connected") else ""


def _both(said: tuple[str, str]) -> str:
    return " ".join(filter(None, said))


def _calendar(store: Store, settings: Settings, cfg: dict) -> dict:
    """``on``: they said yes to it; ``read``: Outlook's calendar has been read since, the coming days at least."""
    if not (cfg["consent"] and cfg["calendar"]):
        return {"on": False, "read": False, "said": "Your calendar isn't read."}
    read = outlook_sync.calendar_seen(store)
    failed = outlook_sync.calendar_failure(store).get("error", "")
    was = f"Your calendar was {'last ' if failed else ''}read {format_when(read.isoformat(), settings.tz)}." if read else "It hasn't been read yet." if failed else "Your calendar is read with the next mail."
    return {"on": True, "read": bool(read), "said": f"{failed} {was}".strip()}


def _mailboxes(store: Store) -> list[str]:
    """The mailboxes Outlook has open, by name, the person's own first."""
    own = store.get_state(outlook_sync.ACCOUNT_KEY) or ""
    others = [row.get("mailbox", "") for row in outlook_sync.folder_list(store) if not row.get("away")]
    return list(dict.fromkeys(name for name in (own, *others) if name))

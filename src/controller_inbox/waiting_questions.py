"""Questions to Ask CloseDesk that wait for the local model. While it starts, loads or is away, a question is answered at
once with what can be looked up; one that needs the model waits, in the conversation it was asked in, and its full answer
takes that answer's place once the model is ready. The page can be left and other questions asked meanwhile, and closing
CloseDesk loses none: what waits is kept with the conversation, and gone on with the next time it opens.

What is waited with is the question alone. Its full answer is worked out from the start when the model is ready, from the
mail as it is then: an email held as possible payment fraud since is kept from the model as from any other question."""

from __future__ import annotations

import logging
import re
import secrets
import threading
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from controller_inbox import answers, fraud, local_llm
from controller_inbox.config import Settings
from controller_inbox.patterns import when_used
from controller_inbox.store import Store

READY = {"ready", "elsewhere"}
NEVER = {"off", "not_installed"}  # CloseDesk is used without a model: nothing waits for one
WAIT_HOURS = 12
LOOK_SECONDS = 2.0
TRIES = 3  # how often the model may fail with one before the looked-up answer is left as it is
AGAIN_SECONDS = 30.0  # after it failed
TOLD_KEPT = 20  # full answers nobody has been told of yet: said until a page has shown or said them, however long that is

NOT_RUNNING = "The local model isn't running, so this is a straight lookup."
# Said by a lookup when nothing is known of the model but that it doesn't answer. Where the line at the top of the chat
# says how the model is, with its button, an answer starts with what was found.
_SAID_ABOVE = (
    f"{NOT_RUNNING} ", NOT_RUNNING,
    "\nFor a written answer the local model has to run: the line at the top of this chat says how it stands.",
    " With a local model I write fuller answers: the line at the top of this chat says how it stands.",
)

NOT_HERE = "The email this is about isn't in CloseDesk any more, so there is nothing to answer it from."
EMAIL_GONE = "The email this is about isn't in CloseDesk any more, so there is no full answer to this. What was looked up is above."
OUT_OF_TIME = "The local model ran out of time, so there is no full answer to this yet."
OUT_OF_MEMORY = "The local model ran out of memory, so there is no full answer to this yet."

# Asked for something written, which a list of what was found doesn't answer.
_WRITTEN = when_used(
    r"\b(?:summar\w*|sum (?:it |this |that |them )?up|draft\w*|writ(?:e|ing) (?:me |up |a |an |the |back|to |something)|reword\w*|rewrit\w*|rephras\w*|"
    r"short(?:en|er)|friendlier|(?:more|less) (?:formal|friendly)|explain\w*|compar(?:e|ison)|translat\w*|(?:reply|respond) (?:to|for|saying)|key points|tl;?dr|gist|"
    r"recap|in plain (?:words|english)|walk me through)\b",
    re.I,
)


def asks_for_writing(question: str) -> bool:
    return bool(_WRITTEN.search(question))


def model_failed(data: dict[str, Any]) -> bool:
    """Whether the model didn't write this answer to its end (``answers.AnswerLog``). ``part``: it was gone before it
    began, and what was looked up instead doesn't answer the question whole."""
    return bool(data.get("failed")) or (data.get("mode") == "lookup" and bool(data.get("note") or data.get("part")))


def said_plainly(text: str) -> str:
    """A lookup's words without what the line at the top of the chat says already."""
    for said in _SAID_ABOVE:
        text = text.replace(said, "")
    return text


class Waiting:
    """The questions that wait. ``state()``: how the model is, one of the words of ``GET /api/setup/model``, "" when
    that isn't known (then nothing waits, and the chat asks the model or looks things up as it finds it). ``ask(token, turn)``: starts
    writing the full answer and gives it (``answers.Answer``), None when its conversation is gone; raises
    ``answers.Busy`` while others are being written."""

    def __init__(self, store: Store, settings: Settings, state: Callable[[], str], ask: Callable[[str, dict], answers.Answer | None]) -> None:
        self._store, self._settings, self._state, self._ask = store, settings, state, ask
        self._lock = threading.RLock()
        self._turns: dict[str, dict[str, Any]] = {}
        self._writing: dict[str, answers.Answer] = {}
        self._untold: deque[dict[str, str]] = deque(maxlen=TOLD_KEPT)
        self._thread: threading.Thread | None = None
        self._wake = threading.Event()
        self._closed = False

    # ---- Now -----------------------------------------------------------------------------------------------------

    def now(self) -> str:
        """"" (not known: as without this), "ready", "waits" (the model comes, or is away) or "never". Where a model
        answers and is loaded it is ready, whatever else is said: what answers is what counts. While mail isn't checked
        for payment fraud yet no model is asked anything (``fraud.model_waits``), so it is waited for too."""
        state = self._state()
        if not state:
            return ""
        found = local_llm.check_model(self._settings, use_cache=False)
        if found.active and local_llm.loaded_now(found, found.model):
            return "waits" if self.checking() else "ready"
        return "never" if state in NEVER and not found.active else "waits"

    def model_there(self) -> bool:
        """Whether a waiting question can be answered now: the model is loaded, or was used before and nothing else is
        going on with it, so the question has it loaded (which takes minutes, so it isn't waited for on the page).
        Not before the mail is checked for payment fraud."""
        if self.checking():
            return False
        state = self._state()
        found = local_llm.check_model(self._settings, use_cache=False)
        return bool(state) and found.active and (local_llm.loaded_now(found, found.model) or state in READY)

    def checking(self) -> bool:
        """Whether mail is still being checked for payment fraud."""
        return fraud.model_waits(self._store)

    # ---- The questions -------------------------------------------------------------------------------------------

    def new(self, question: str, email_id: str | None, before: list[str], *, day: str, files: list[list[str]]) -> dict[str, Any]:
        """What is kept with the looked-up answer of a question that waits. ``before``: the emails the answer before it
        was about, as the person saw them: "the second one" stays that one, whatever comes in their place. ``day``: the
        day it was asked, whose "tomorrow" it means. ``files``: the conversation's files then (``chats.files_now``)."""
        return {"id": secrets.token_hex(8), "question": question, "email_id": email_id or "", "before": before, "day": day, "files": files,
                "since": datetime.now(timezone.utc).isoformat()}

    def add(self, chat_id: str, waiting: dict[str, Any]) -> None:
        """It is saved in its conversation: wait."""
        with self._lock:
            self._turns[waiting["id"]] = {"chat_id": chat_id, "waiting": waiting}
            self._go()

    def go_on(self) -> None:
        """CloseDesk opened: what waited when it was closed waits on."""
        found = self._store.waiting_turns()
        untold = self._store.untold_answers()[-TOLD_KEPT:]
        with self._lock:
            known = {one["id"] for one in self._untold}
            self._untold.extend(one for one in untold if one["id"] not in known)
            for turn in found:
                if not turn["waiting"].get("over"):
                    self._turns.setdefault(turn["waiting"]["id"], turn)
            if self._turns:
                self._go()

    def state_of(self, token: str) -> str:
        with self._lock:
            return "writing" if token in self._writing else "waiting" if token in self._turns else "over"

    def drop(self, token: str) -> bool:
        """"Don't wait": the looked-up answer stays as it is."""
        dropped = self._store.change_waiting(token, _without)  # first: where this fails, it waits on
        with self._lock:
            known = self._turns.pop(token, None) is not None
            answer = self._writing.pop(token, None)
        if answer is not None:
            answer.keep = False
            answer.hang_up.now()
        return known or dropped

    def forget_chat(self, chat_id: str) -> None:
        """Its conversation is being deleted."""
        with self._lock:
            mine = [token for token, turn in self._turns.items() if turn["chat_id"] == chat_id]
            for one in [one for one in self._untold if one["chat_id"] == chat_id]:
                self._untold.remove(one)
        for token in mine:
            self.drop(token)

    def view(self) -> dict[str, Any]:
        """For every page: how many wait, and the full answers that came and that no page has shown or said yet."""
        with self._lock:
            return {"waiting": len(self._turns), "answered": [dict(one) for one in self._untold]}

    def told(self, token: str) -> bool:
        """A page has shown this full answer, or said that it came."""
        with self._lock:
            one = next((one for one in self._untold if one["id"] == token), None)
            if one is None:
                return False
            self._untold.remove(one)
        self._store.answer_told(token)
        return True

    def give_up(self, token: str, why: str, *, again: bool = True) -> None:
        """There will be no full answer: the looked-up one stays, with why. ``again``: whether asking again can help."""
        self._give_up(token, why=why, again=again)

    def waits(self, token: str) -> bool:
        with self._lock:
            return token in self._turns

    def save(self, token: str, text: str, data: dict[str, Any]) -> None:
        """The full answer is written, or broke off. Only one written to its end takes the looked-up one's place. Where
        CloseDesk is being closed, or the model failed, the question waits on; when it failed ``TRIES`` times, or for
        something only the person can change (more memory, more time), the looked-up answer stays, and says so."""
        with self._lock:
            turn = self._turns.get(token)
            self._writing.pop(token, None)
        if turn is None:
            return
        if text.endswith(answers.STOPPED):
            return  # CloseDesk is closing
        if model_failed(data):
            if self.checking():
                return  # more mail came to be checked meanwhile: the model wasn't asked, so it didn't fail
            turn["tries"] = turn.get("tries", 0) + 1
            if turn["tries"] >= TRIES or data.get("step_back") or data.get("more_time"):
                offers = {key: data[key] for key in ("more_time", "step_back") if data.get(key)}
                self._give_up(token, why=OUT_OF_TIME if "more_time" in offers else OUT_OF_MEMORY if offers else "", offers=offers)
            return
        told = {"id": token, "chat_id": turn["chat_id"], "question": turn["waiting"]["question"]}
        kept = {**data, "late": token, "untold": told["question"]}
        if self._store.change_waiting(token, lambda _text, _data: (text, kept)):
            with self._lock:
                self._untold.append(told)
        with self._lock:
            self._turns.pop(token, None)

    def close(self) -> None:
        """CloseDesk is closing: nothing more is begun."""
        with self._lock:
            self._closed = True
        self._wake.set()

    # ---- The thread that waits -----------------------------------------------------------------------------------

    def _go(self) -> None:
        if self._closed or (self._thread is not None and self._thread.is_alive()):
            self._wake.set()
            return
        self._thread = threading.Thread(target=self._run, name="waiting-questions", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            with self._lock:
                if self._closed or not self._turns:
                    self._thread = None
                    return
            wait = LOOK_SECONDS
            try:
                self._give_up_old()
                with self._lock:
                    token, turn = next(iter(self._turns.items()), ("", {}))
                if not token:
                    wait = 0
                elif self.model_there():
                    wait = 0 if self._write(token, turn) else AGAIN_SECONDS
            except answers.Busy:
                pass
            except Exception as exc:  # the database is busy, say: it is tried again
                logging.getLogger(__name__).warning("A waiting question couldn't be answered yet: %s", type(exc).__name__)
                wait = AGAIN_SECONDS
            if wait and self._wake.wait(wait):
                self._wake.clear()

    def _write(self, token: str, turn: dict[str, Any]) -> bool:
        """Writes one to its end. False when it waits on."""
        answer = self._ask(token, turn)
        if answer is None:  # its conversation is gone
            with self._lock:
                self._turns.pop(token, None)
            return True
        with self._lock:
            if token in self._turns:
                self._writing[token] = answer
            else:  # "Don't wait", a moment ago
                answer.keep = False
                answer.hang_up.now()
        answer.over.wait()
        with self._lock:
            self._writing.pop(token, None)
            return token not in self._turns

    def _give_up_old(self) -> None:
        latest = (datetime.now(timezone.utc) - timedelta(hours=WAIT_HOURS)).isoformat()
        with self._lock:
            old = [token for token, turn in self._turns.items() if str(turn["waiting"].get("since") or "") < latest]
        for token in old:
            self._give_up(token)

    def _give_up(self, token: str, *, why: str = "", again: bool = True, offers: dict[str, Any] | None = None) -> None:
        said = {"over": True, "why": why, "again": again}
        self._store.change_waiting(token, lambda text, data: (text, {**data, **(offers or {}), "waiting": {**data["waiting"], **said}}))
        with self._lock:
            self._turns.pop(token, None)


def _without(text: str, data: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    return text, {key: value for key, value in data.items() if key != "waiting"}

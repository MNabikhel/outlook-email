"""The answers Ask CloseDesk is writing now. Each is written in a thread of its own, not by the page that asked: a page
left or loaded again (a citation opened, a filter clicked) only stops reading, the answer goes on, and the conversation
has it once it is written. Stop ends one at once. One answer at a time in a conversation, and a few in all."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterable
from typing import Any

from controller_inbox import trouble
from controller_inbox.local_llm import HangUp, hanging_up
from controller_inbox.model_fit import MAX_MINUTES
from controller_inbox.under_way import STOPPING, Work

STOPPED = "(Stopped before the answer finished.)"
AT_ONCE = 3  # answers being written, over all conversations
# An answer no page reads any more is given as long as CloseDesk ever waits for the model, then ended.
ALONE_SECONDS = MAX_MINUTES * 60


class Busy(Exception):
    """An answer is being written already; its text says so to the user."""


class AnswerLog:
    """What the chat stream said, kept so the conversation can be shown again as it was."""

    def __init__(self) -> None:
        self.text = ""
        # "whole": ``drew_on`` has every email it is written from. An earlier version left some out (``chats._names_held``).
        self.data: dict = {"sources": [], "steps": [], "notes": [], "drew_on": [], "whole": True}

    def take(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "sources":
            self.data["sources"] = event.get("sources") or []
            self.data["mode"] = event.get("mode", "")
            if event.get("part"):  # looked up, and not the whole answer (waiting_questions.py)
                self.data["part"] = True
            # The emails it is written from beside its sources (``chats._turn_cites_locked_mail``).
            self.data["drew_on"] = list(dict.fromkeys([*self.data["drew_on"], *(event.get("drew_on") or [])]))
            if event.get("warning"):
                self.data["warning"] = event["warning"]
        elif kind == "warning":
            self.data["warning"] = event.get("text", "")
        elif kind in {"step", "note"}:
            self.data[kind + "s"].append(event.get("text", ""))
        elif kind == "delta":
            self.text += event.get("text", "")
            if event.get("cut_off"):  # the model it was, for ``chats.history_for_model``
                self.data["cut_off"] = event["cut_off"]
            if "stopped answering partway" in event.get("text", ""):
                self.data["failed"] = True
        elif kind == "revise":
            self.text = event.get("text", "")
        elif kind == "error":
            self.data["failed"] = True
            self.text = (self.text + "\n\n" if self.text else "") + event.get("text", "")
        elif kind == "check":
            self.data["checks"] = event.get("items") or []
        elif kind == "context":
            self.data["context"] = event.get("text", "")
        elif kind in ("waiting", "asked"):  # the question waits for the model, or would (waiting_questions.py)
            self.data[kind] = event.get("kept") or {}
        elif kind == "mode":
            self.data["mode"] = event.get("mode", "")
            self.data["note"] = event.get("note", "")
        elif kind == "vision":
            self.data["vision"] = {key: event.get(key) for key in ("email_id", "n", "file", "pages", "estimate", "text", "question")}
        elif kind == "step_back":  # the offer to reload the model smaller, shown again with the conversation
            self.data["step_back"] = {key: event.get(key) for key in ("model", "loaded", "size", "text", "question", "email_id")}
        elif kind == "more_time":  # the offer of more time, shown again with the conversation
            self.data["more_time"] = {key: event.get(key) for key in ("model", "minutes", "suggest", "text", "question", "email_id")}
        elif kind == "reading" and event.get("label"):  # which reading of the scans the answer used
            self.data["reading"] = {key: event.get(key) for key in ("state", "reader", "label", "text")}


class Answer:
    """One answer: what it said so far, for the page reading it (``lines``), and the model calls to hang up on."""

    def __init__(self, chat_id: str, ask: str = "") -> None:
        self.chat_id = chat_id
        self.ask = ask  # the page's own number for the question, to stop it by before it knows the conversation's
        self.hang_up = HangUp()
        self.log = AnswerLog()
        self.finished = False  # it was written to its end
        self.ended = False  # nothing more is taken: finished, failed or stopped, and saved
        self.asked = False  # its question is saved, and it is being written
        self.late = False  # to a question that waited for the model: no page reads it as it is written
        self.over = threading.Event()  # set once it has ended
        self.keep = True  # False: its conversation is being deleted, so nothing is saved
        self._lock = threading.RLock()
        self._lines: list[str] = []
        self._readers: set[Callable[[], None]] = set()
        self._alone: threading.Timer | None = None

    def take(self, event: dict) -> bool:
        """Keep an event and pass it to the page. False once the answer was stopped: nothing more is wanted."""
        with self._lock:
            if self.ended or self.hang_up.done:
                return False
            if event.get("type") == "done":  # said once the answer is saved: the next question can follow at once
                self.finished = True
                return True
            self.log.take(event)
            if event.get("type") != "asked":
                self._say({key: value for key, value in event.items() if key != "kept"})
            return True

    def _say(self, event: dict) -> None:
        self._lines.append(json.dumps(event) + "\n")
        self._wake()

    def _wake(self) -> None:
        for wake in list(self._readers):
            wake()

    def end(self, save: Callable[[str, dict], dict | None], forget: Callable[[], None]) -> None:
        """Save what was said, marked when it was stopped partway, and let the page go. Only the first call does
        anything: an answer that was stopped is saved then, not once the model's call breaks off."""
        with self._lock:
            if self.ended:
                return
            try:
                if self.hang_up.done and not self.finished:
                    self.log.data["failed"] = True
                    more = f"\n\n{STOPPED}" if self.log.text else STOPPED
                    self.log.text += more
                    self._say({"type": "delta", "text": more})
                elif not self.log.text:
                    self.log.data["failed"] = True
                if self.keep:
                    try:
                        said = save(self.log.text or "(No answer came.)", self.log.data)
                        if said:  # the rest of it comes later
                            self._say(said)
                    except Exception as exc:  # shown on screen, but not in the conversation: the page is told
                        logging.getLogger(__name__).warning("Couldn't save an answer: %s", exc)
                        why = trouble.said(exc) or f"({type(exc).__name__})"
                        self._say({"type": "delta", "text": f"\n\nThis answer couldn't be saved. {why} Copy it if you want to keep it."})
            finally:
                forget()
                self.ended = True
                self.over.set()
                if self._alone is not None:
                    self._alone.cancel()
                self._say({"type": "done"})

    async def lines(self, stop: Callable[[], None]) -> AsyncIterator[str]:
        """The answer's lines as they come, from its start, until it ends. The page going away only ends this; an
        answer left so for ``ALONE_SECONDS`` is ended with ``stop``."""
        loop = asyncio.get_running_loop()
        news = asyncio.Event()

        def wake() -> None:
            try:
                loop.call_soon_threadsafe(news.set)
            except RuntimeError:
                pass  # CloseDesk is closing: nobody reads any more

        with self._lock:
            self._readers.add(wake)
            if self._alone is not None:
                self._alone.cancel()
        sent = 0
        try:
            while True:
                news.clear()
                with self._lock:
                    new, ended = self._lines[sent:], self.ended
                for line in new:
                    yield line
                sent += len(new)
                if ended:
                    return
                await news.wait()
        finally:
            with self._lock:
                self._readers.discard(wake)
                if not self._readers and not self.ended:
                    self._alone = threading.Timer(ALONE_SECONDS, stop)
                    self._alone.daemon = True
                    self._alone.start()


class Answers:
    """The answers being written, by conversation. ``save(chat_id, text, data)`` keeps a finished or stopped one,
    and gives the page one more event before it ends, or None.
    ``work``: what CloseDesk has under way, which each is part of until it has ended (under_way.py)."""

    def __init__(self, save: Callable[[str, str, dict], dict | None], work: Work | None = None) -> None:
        self._save = save
        self._work = work or Work()
        self._lock = threading.Lock()
        self._running: dict[str, Answer] = {}
        self._stopped: deque[str] = deque(maxlen=50)  # questions stopped before they got here

    def writing(self, chat_id: str) -> bool:
        with self._lock:
            return chat_id in self._running

    def begin(self, chat_id: str, ask: str = "", *, late: bool = False) -> Answer:
        """A place for a new answer in ``chat_id``. Raises ``Busy`` when one is being written there, or a few are
        elsewhere: a small local model writes them one after another. ``late``: to a question that waited for the
        model, whose own word ``chat_id`` is then; it goes behind the answers a page waits for, and is in no one's way."""
        with self._lock:
            if chat_id in self._running:
                raise Busy("The answer to the question before is still being written. Ask again once it is there, or stop it.")
            asked = sum(not one.late for one in self._running.values())
            if asked >= AT_ONCE or (late and self._running):
                raise Busy(f"{asked} answers are still being written in other conversations. Ask again once one is done.")
            if not self._work.begin("late" if late else "answer"):
                raise Busy(STOPPING)
            answer = self._running[chat_id] = Answer(chat_id, ask)
            answer.late = late
            if ask and ask in self._stopped:
                answer.hang_up.now()
        return answer

    def drop(self, answer: Answer) -> None:
        """Give the place back: the question couldn't be taken."""
        with self._lock:
            if self._running.get(answer.chat_id) is answer:
                del self._running[answer.chat_id]
                self._work.end("late" if answer.late else "answer")

    def write(self, answer: Answer, first: dict, events: Callable[[], Iterable[dict[str, Any]]]) -> None:
        """Write the answer from ``events()`` in a thread of its own, ``first`` before them."""

        def work() -> None:
            given = None
            with hanging_up(answer.hang_up):
                try:
                    if answer.take(first):
                        given = events()
                        for event in given:
                            if not answer.take(event) or answer.finished:
                                break
                except Exception as exc:  # the chat box shows a message instead of hanging
                    answer.take({"type": "error", "text": f"Something went wrong answering that ({type(exc).__name__})."})
                finally:
                    try:
                        if hasattr(given, "close"):
                            given.close()  # stops the model writing an answer nobody will read
                    finally:
                        self._end(answer)

        answer.asked = True
        threading.Thread(target=work, name=f"answer-{answer.chat_id}", daemon=True).start()

    def _end(self, answer: Answer) -> None:
        answer.end(lambda text, data: self._save(answer.chat_id, text, data), lambda: self.drop(answer))

    def stop(self, chat_id: str = "", ask: str = "", *, keep: bool = True) -> bool:
        """End the answer in ``chat_id``, or to the page's question ``ask``, at once: the model is hung up on, and what
        was said so far is saved (not with ``keep`` False). Whether there was one. A question not here yet is
        remembered, and stopped as it comes."""
        with self._lock:
            answer = next((one for one in self._running.values() if (ask and one.ask == ask) or (not ask and one.chat_id == chat_id)), None)
            if answer is None:
                if ask:
                    self._stopped.append(ask)
                return False
        answer.keep = answer.keep and keep
        answer.hang_up.now()
        if answer.asked:  # else ``write`` ends it, once its question is saved: never the answer before the question
            self._end(answer)
        return True

    def stop_all(self) -> None:
        """CloseDesk is closing: what was said so far is saved, marked as cut short."""
        with self._lock:
            running = list(self._running)
        for chat_id in running:
            self.stop(chat_id)

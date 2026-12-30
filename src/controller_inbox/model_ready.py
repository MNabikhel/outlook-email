"""The local model getting ready by itself: LM Studio opened, its server started, a model loaded, and all of it said.

When CloseDesk opens and the person uses a model, this opens LM Studio with its window, waits until it runs, has it
start its server and load the model, in the background: no page and no reading of mail waits for it. Later in the day it
notices when LM Studio has gone (closed, crashed, the computer slept) and brings it back once; closed again, it is left
closed. With no model downloaded it offers one that fits this computer, and LM Studio downloads it after one yes.

Never for someone who turned the model off, and only when the model's address is on this computer. Settings turns it off
(``AUTO_KEY``), or has LM Studio start without its window (``WINDOW_KEY``).

``Keeper.view`` is what ``GET /api/setup/model`` answers (Settings, the first set-up and the side bar all show it),
``Keeper.known`` the same for a page that can't wait for a look, and ``Keeper.do`` what a press of its one button does. What
is run on the computer is in ``lm_studio.py``.
"""

from __future__ import annotations

import json
import logging
import math
import subprocess
import threading
import time
import webbrowser
from typing import TYPE_CHECKING, Any, Callable

import httpx

from controller_inbox import lm_studio, local_llm, model_choice
from controller_inbox.local_llm import ModelStatus, check_model

if TYPE_CHECKING:
    from controller_inbox.config import Settings
    from controller_inbox.store import Store

log = logging.getLogger(__name__)

AUTO_KEY = "lm_studio_auto"  # "0": CloseDesk doesn't open LM Studio by itself
WINDOW_KEY = "lm_studio_window"  # "0": LM Studio starts without its window
OTHER_KEY = "model_server_other"  # the model's address, when another program than LM Studio serves it (Ollama)
LM_STUDIO_KEY = "model_server_lm_studio"  # the model's address, once LM Studio has answered there
DOWNLOAD_KEY = "lm_studio_download"  # the download the person said yes to, until it is in or stopped

START_SECONDS = 180.0  # LM Studio can take a minute and a half on a slow computer
FIRST_SECONDS = 900.0  # the first opening waits for the person, who has a welcome to click through
HANDED_OVER_SECONDS = 45.0  # its program ended without a fault: another one may still be coming up
AT_ONCE_SECONDS = 5.0  # a program that ended this soon without a fault handed over; one that lived longer was closed
UNKNOWN_SECONDS = 90.0  # an old lms can't say whether LM Studio runs: asked for its server only after this
REFUSED_SECONDS = 30.0  # lms that LM Studio may be putting in place this moment doesn't run yet: refused after this
SERVER_SECONDS = 15.0  # the least the server is given
WATCH_SECONDS = 10.0
SELDOM_SECONDS = 120.0  # with LM Studio left closed, lms is asked less and less often, down to this
TOLD_SECONDS = 60.0  # between two looks whether a model that was ready is still there
GONE_SECONDS = 40.0  # not answering for this long is gone, not LM Studio opening itself again after an update
SLEPT_SECONDS = 60.0  # a gap this long between two looks: the computer slept
BUSY_SECONDS = 120.0  # a server that never answered for this long isn't only busy
VIEW_SECONDS = 2.0  # pages asking at the same time share one look
KEPT_FREE = 3e9  # disk space a download leaves for the computer
SPARE = 5e8  # with less than this beside what is still to come, the disk is why a download stopped
STILL_SECONDS = 120.0  # a download that hasn't moved for this long is said to stand still
AGAIN_SECONDS = 30.0  # between two tries of a download that broke off
PAUSED_SECONDS = 20.0  # paused for this long, the person did it: LM Studio pauses its downloads as it closes, too
GIVE_UP_SECONDS = 1800.0  # a download that has brought nothing for this long is left for the person to try again


class Keeper:
    """One for each CloseDesk. At most one thing is done to LM Studio at a time (``_worker``)."""

    def __init__(self, settings: Settings, store: Store, *, on_ready: Callable[[], None] | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.time) -> None:
        self.settings, self.store, self.on_ready = settings, store, on_ready
        self._sleep, self._clock = sleep, clock
        self._lock = threading.RLock()  # what is being done
        self._looking = threading.Lock()  # a look, which can take seconds: a press never waits for it
        self._worker: threading.Thread | None = None
        self._busy = False  # the worker is at it
        self._pressed: str | model_choice.Suggested | None = None  # a press it hadn't said anything about yet
        self._phase: dict | None = None  # what is being done now, as the view says it
        self._trouble: dict | None = None  # how the last try ended, when it didn't work
        self._about = ""  # what that was about: "start", "model" or "download"
        self._silent: tuple[float, float] | None = None  # its server gave no answer: since when, and at the last look
        self._opened: subprocess.Popen | None = None  # LM Studio's program, as CloseDesk last opened it
        self._seen: dict | None = None
        self._seen_at = 0.0
        self._was_up = False
        self._told = False  # a model answered since LM Studio came up, and the waiting mail was read with it
        self._tried_with: set[str] | None = None  # the downloaded models when one was last loaded: not over and over
        self._gone_since: float | None = None
        self._brought_back = False
        self._last_tick: float | None = None
        self._place: tuple[str, str] | None = None
        self._lms_said: tuple[float, str] = (0.0, "")  # when lms was last asked whether LM Studio runs, and its answer
        self._lms_refused = False  # this computer doesn't let lms run: not tried again until the person presses
        self._quiet_since: float | None = None  # nothing has changed since, while LM Studio's server doesn't answer
        self._wanted_here = False  # the person pressed the button: LM Studio is what runs at this address
        self._shown: model_choice.Suggested | None = None  # the model last offered: what a yes is a yes to
        self._stop = threading.Event()  # the person stopped the download
        self._go_on = threading.Event()  # the person asked for a download that stands still to go on

    # ---- the settings ----

    @property
    def auto(self) -> bool:
        return self.store.get_state(AUTO_KEY) != "0"

    @property
    def window(self) -> bool:
        return self.store.get_state(WINDOW_KEY) != "0"

    def choose(self, *, auto: bool | None = None, window: bool | None = None) -> None:
        for key, on in ((AUTO_KEY, auto), (WINDOW_KEY, window)):
            if on is not None:
                self.store.set_state(key, "1" if on else "0")

    def choices(self) -> dict[str, Any]:
        """For Settings: ``shown`` when there is something to choose (the model is on, and this computer's)."""
        return {"shown": bool(self._port()), "auto": self.auto, "window": self.window}

    def _port(self) -> int:
        """The port LM Studio's server is to answer on; 0 when the model is off, elsewhere, or another program's."""
        if self.settings.llm_mode == "off" or self.store.get_state(OTHER_KEY) == self.settings.llm_base_url:
            return 0
        return lm_studio.port_here(self.settings.llm_base_url)

    def _ours(self) -> bool:
        """The model's address is LM Studio's: its usual one, one it has answered at, or the person pressed the button.
        At any other, a program that isn't running yet (llama.cpp's server) would find its port taken."""
        url = self.settings.llm_base_url
        return self._wanted_here or lm_studio.port_here(url) == lm_studio.USUAL_PORT or self.store.get_state(LM_STUDIO_KEY) == url

    def _whose(self, status: ModelStatus) -> None:
        """Remember an address another program serves the model at, so LM Studio is never started for it; and one LM
        Studio answers at, so it is started there."""
        if not status.reachable:
            return
        if status.server == "lm_studio" and self.store.get_state(LM_STUDIO_KEY) != self.settings.llm_base_url:
            self.store.set_state(LM_STUDIO_KEY, self.settings.llm_base_url)
        kept = self.store.get_state(OTHER_KEY) or ""
        theirs = status.base_url != "" and status.server != "lm_studio" and status.active and not status.busy
        now = self.settings.llm_base_url if theirs else "" if status.server == "lm_studio" else kept
        if now != kept:
            self.store.set_state(OTHER_KEY, now)

    # ---- what is so, without starting anything ----

    def view(self, *, fresh: bool = False) -> dict[str, Any]:
        """How the model stands: ``state``, ``said`` (a sentence), ``action`` (the one button), ``percent``, ``model``
        and ``suggested``. Asks LM Studio's server at most every ``VIEW_SECONDS``, and with no server there ``lms daemon
        status`` at most every ``WATCH_SECONDS``."""
        if phase := self._phase:
            return dict(phase)
        with self._looking:
            seen = self._seen
            if fresh or not seen or time.monotonic() - self._seen_at > VIEW_SECONDS:
                seen = self._look()
                self._seen, self._seen_at = seen, time.monotonic()
            return dict(self._phase or seen)

    def known(self, status: ModelStatus) -> dict[str, Any]:
        """The same for a page that is being drawn, which waits for no look (one can take seconds): what is being done now,
        else what ``status`` (``check_model``'s) says by itself, else what the last look found, or how the last try ended."""
        if said := self._phase or _plainly(status):
            return dict(said)
        seen = self._seen if time.monotonic() - self._seen_at < SELDOM_SECONDS else None
        if seen and seen["state"] in ("ready", "starting", "loading"):  # over by now, as ``status`` says
            seen = None
        return dict(seen or self._trouble or _view("closed", "The local model isn't running. CloseDesk works without it."))

    def _look(self) -> dict[str, Any]:
        settings = self.settings
        here = ModelStatus(mode=settings.llm_mode, reachable=False, base_url=settings.llm_base_url)
        if here.mode == "off" or here.elsewhere:
            return _plainly(check_model(settings) if here.elsewhere else here)
        if lm_studio.listening(settings.llm_base_url):
            return self._look_at_server(check_model(settings, use_cache=False))
        self._silent = None
        local_llm.forget_if_answering(settings)
        if not self._port():
            name = local_llm.server_called(settings)
            name = "The program that runs your model" if name in ("LM Studio", "your model server") else name
            return _view("closed", f"{name} isn't running. Start it, and CloseDesk finds it by itself.")
        place = lm_studio.look()
        runs = self._ask_lms(place.lms, WATCH_SECONDS) if place.lms else "closed"
        trouble = self._trouble if place.state != "none" and self._about != "model" else None
        if trouble and trouble["said"] == LEFT_OFF and runs == "closed":  # and now LM Studio itself is closed too
            trouble = _view("closed", LEFT, START)
        if runs == "open" and (not trouble or (trouble["state"] == "closed" and trouble["said"] != LEFT_OFF)):
            if self._was_up and self.auto and not self._brought_back:
                return _view("closed", "LM Studio's server stopped. CloseDesk starts it again in a moment.", SERVER)
            return _view("closed", "LM Studio is open, but its server is off, so the model isn't running.", SERVER)
        if place.lms and not place.program and self.window:  # taken off the computer, most likely
            then = f"and {GOES_ON}." if self.auto or self._promised() else "and come back here."
            return _view("not_installed", f"CloseDesk doesn't find LM Studio on this computer. If you have it, open it yourself, {then}", GET)
        if trouble:
            return dict(trouble)
        if place.state == "none":
            if why := lm_studio.cannot_run():
                return _view("not_installed", f"{why} CloseDesk works without a model.")
            return _view("not_installed", "LM Studio, the free program a local model runs in, isn't on this computer. CloseDesk works without it.", GET)
        if place.state == "unopened":
            return _view("never_opened", "LM Studio is installed but hasn't been opened yet. Open it once, and CloseDesk does the rest.", OPEN)
        if not self._ours():
            return _view("closed", f"Nothing answers at your model's address, port {self._port()}. If LM Studio runs your model, start it here. If another program does, start that one.", START)
        if self._was_up and self.auto and not self._brought_back:
            return _view("closed", "LM Studio stopped answering. CloseDesk opens it again in a moment.", START)
        if runs != "closed":  # lms can't say
            return _view("closed", "LM Studio's server is off, so the model isn't running.", START)
        return _view("closed", "LM Studio is closed, so the model isn't running.", START)

    def _look_at_server(self, status: ModelStatus) -> dict[str, Any]:
        """The same, for a server that takes connections."""
        self._whose(status)
        if not status.reachable:
            if "key" in status.error:
                return _view("blocked", "LM Studio's server asks for a key. In LM Studio, open the Developer tab, then Server Settings, and switch off the one that asks for it.", AGAIN)
            if status.error.startswith("something else"):
                return _view("blocked", "Another program answers at LM Studio's address, so the model can't start. Close that program, then try again.", AGAIN)
            now = time.monotonic()
            since = self._silent[0] if self._silent and now - self._silent[1] < BUSY_SECONDS / 2 else now
            self._silent = since, now
            if now - since > BUSY_SECONDS:
                return _view("failed", "LM Studio doesn't answer. Close it, and press the button once it is closed.", AGAIN)
            return _view("starting", BUSY)
        self._silent = None
        if self._about == "start":  # it has started since
            self._trouble = None
        loaded = model_choice.loaded_chat(status)
        if status.active and (loaded or not status.lm_studio or not local_llm.loading_now()):
            self._trouble = None
            return _plainly(status)
        if local_llm.loading_now():
            model = status.model or local_llm.remembered_model(self.settings)
            return _view("loading", _loading(model), model=model)
        if status.lm_studio:  # the model has gone and LM Studio stayed: mail may wait for the next one
            self._told = False
        if self._trouble and not (self._about == "download" and self._trouble["state"] == "failed" and self._another(status)):
            return dict(self._trouble)
        if not status.lm_studio:
            if status.busy:
                return _view("starting", BUSY)
            if status.server == "lm_studio":
                return _view("failed", "This LM Studio is too old for CloseDesk to load a model in it. Update LM Studio, then try again.", AGAIN)
            return _view("no_model", "The model server is running, but it has no model.")
        keys = model_choice._chat_keys(status)
        if model_choice.pinned(self.settings):
            if self.settings.llm_model in status.chat_models:
                return _view("closed", f"CloseDesk's settings file (.env) names the model {self.settings.llm_model}, and it isn't loaded. Load it in LM Studio, and CloseDesk finds it by itself.")
            return _view("failed", f"CloseDesk's settings file (.env) names the model {self.settings.llm_model}, and LM Studio doesn't have it. Download it in LM Studio, or delete that line.", AGAIN)
        if keys and model_choice.can_load(self.settings, status):
            return _view("closed", "LM Studio is running, but no model is loaded.", {"id": "start", "label": "Load the model"})
        return self._offer(bool(keys))

    def _offer(self, has_models: bool) -> dict[str, Any]:
        """No chat model that fits: the one to download, with its size, or why there is none."""
        begins = "None of the models in LM Studio fits this computer's memory." if has_models else "LM Studio has no chat model yet."
        model, why = model_choice.to_download(self.settings, lm_studio.free_space(), KEPT_FREE)
        if not model:
            return _view("no_model", f"{begins} {why}", AGAIN if "disk" in why else None)
        self._shown = model
        return _view(
            "no_model", f"{begins} {model.name} fits this computer: LM Studio downloads about {_gb(model.gb)} from the internet, once.",
            {"id": "download", "label": f"Download {_gb(model.gb)}"}, suggested={"name": model.name, "gb": model.gb},
        )

    # ---- doing it ----

    def do(self, what: str, name: str = "") -> dict[str, Any]:
        """A press of the button: "start", "again", "download", "stop_download", or "get" (LM Studio's own download
        page, in the browser). ``name``: the model the page offered, so that a yes to one never downloads another.
        Answers at once with how the model stands now; the rest goes on behind it."""
        if what == "get":
            if self._port() and not lm_studio.cannot_run():
                webbrowser.open(lm_studio.DOWNLOAD_PAGE)
            return self.view()
        if what == "stop_download":
            self._stop_download()
            return self.view(fresh=True)
        if what not in ("start", "again", "download"):
            raise ValueError("CloseDesk doesn't know that step.")
        if (phase := self._phase) and phase["state"] == "downloading":
            if phase["action"] and phase["action"]["id"] == "download":  # it is paused
                self._go_on.set()
            return self.view()
        if what == "download" and name and (self._shown is None or self._shown.name != name):
            return self.view(fresh=True)  # another one is offered by now: shown first
        if what == "download" and self._paused():
            self._keep_download({**(self._kept_download() or {}), "paused": False})
            self.start(by_person=True)
            return self.view()
        if what in ("again", "start"):
            local_llm.try_loads_again()
        self.start(by_person=True, download=what == "download")
        return self.view()

    def start(self, *, by_person: bool = False, download: bool = False, back: bool = False) -> bool:
        """Get the model ready in the background. False when that is being done already, so that two presses, or a
        press as CloseDesk opens, never open LM Studio twice; or when there is nothing of CloseDesk's to do."""
        with self._lock:
            if self._busy:
                if by_person and (download or self._phase is None):
                    self._pressed = (self._shown if download else None) or self._pressed or "start"
                    self._shown = None if download else self._shown
                    if self._phase is None:
                        self._say("starting", "Getting the model ready.")
                return False
            # A page left open from before the model's address was changed can still press: an LM Studio on another
            # computer isn't CloseDesk's to load a model into, nor to have download one.
            there = ModelStatus(mode=self.settings.llm_mode, reachable=False, base_url=self.settings.llm_base_url).elsewhere
            if not (self._port() or (by_person and not there and lm_studio.listening(self.settings.llm_base_url))):
                return False
            if by_person:
                self._brought_back = self._lms_refused = False  # wanted again
                self._wanted_here = True
            offered = None
            if download:  # one yes, one download
                offered, self._shown = self._shown, None
            if download and offered is None:  # nothing was offered yet, so this is no yes to its name and size
                return False
            if offered and (free := lm_studio.free_space()) is not None and free < offered.gb * 1e9 + KEPT_FREE:
                self._seen = None  # the disk filled up since: said, or a smaller one offered
                return False
            self._trouble = self._seen = None
            self._stop.clear()
            self._go_on.clear()
            if by_person:
                self._say("starting", "Getting the model ready.")
            self._busy = True
            self._worker = threading.Thread(target=self._work, args=(by_person, back, offered), name="lm-studio", daemon=True)
            self._worker.start()
            return True

    def begin(self) -> None:
        """As CloseDesk opens (``cli._serve``): get the model ready, unless Settings says not to, and look after it
        from then on."""
        if self.auto:
            self.start()
        threading.Thread(target=self._watch, name="lm-studio-watch", daemon=True).start()

    def _say(self, state: str, said: str, action: dict | None = None, **more: Any) -> None:
        with self._lock:
            self._phase = _view(state, said, action, **more)

    def _ends(self, state: str, said: str, action: dict | None = None, about: str = "start") -> bool:
        """How a try that didn't work ended, shown until the next one. Returns False, for the caller to."""
        self._trouble, self._about = _view(state, said, action or AGAIN), about
        return False

    def _work(self, by_person: bool, back: bool, offered: model_choice.Suggested | None) -> None:
        ready = False
        try:
            if lm_studio.listening(self.settings.llm_base_url) or self._bring_up(by_person, back):
                ready = self._model(offered)
        except Exception:  # noqa: BLE001 - said on the page, and nothing else of CloseDesk depends on it
            log.exception("Getting the local model ready stopped")
            self._ends("failed", "Something went wrong while CloseDesk got the model ready. Try again, or open LM Studio yourself.")
        finally:
            now = ("here", "open") if ready else self._place_now()  # LM Studio seen open from here on, when it isn't now, is one the person opened
            if self._promised() and now[1] == "open":  # opened just as this ended: seen to at the next look
                now = (now[0], "closed")
            with self._lock:
                self._place, self._quiet_since = now, None
                self._phase = self._seen = None
                if self._stop.is_set():
                    self._keep_download(None)
                self._busy, pressed, self._pressed = False, self._pressed, None
            if pressed and not ready and not self._stop.is_set():
                self._shown = self._shown if pressed == "start" else pressed
                self.start(by_person=True, download=pressed != "start")
        if ready:
            self._tell()

    def _place_now(self, within: float = 0.0) -> tuple[str, str]:
        place = lm_studio.look()
        return place.state, self._ask_lms(place.lms, within) if place.lms else "closed"

    def _ask_lms(self, lms: str, within: float = 0.0) -> str:
        """Whether LM Studio runs (``lm_studio.runs``), as ``lms`` said ``within`` seconds ago or says now. Each time is
        a program started, so one this computer refused isn't tried again until the person presses the button."""
        if self._lms_refused:
            return "refused"
        at, said = self._lms_said
        if not said or time.monotonic() - at >= within:
            said = lm_studio.runs(lms)
            self._lms_said = time.monotonic(), said
            self._lms_refused = said == "refused"
        return said

    def _promised(self) -> bool:
        """The sentence shown asks the person to open LM Studio, and says that CloseDesk goes on then."""
        return bool(self._trouble) and GOES_ON in self._trouble["said"]

    def _tell(self) -> None:
        """A model answers: once for each time LM Studio comes up, the mail that waited for it is read."""
        with self._lock:
            told, self._told = self._told, True
        if not told and self.on_ready:
            threading.Thread(target=self.on_ready, name="read-with-model", daemon=True).start()

    def _bring_up(self, by_person: bool, back: bool) -> bool:
        """Open LM Studio, wait until it runs, and have it start its server. True once the server answers."""
        port, place = self._port(), lm_studio.look()
        if not port or place.state == "none" or (place.state == "unopened" and not by_person):
            return False  # the first opening shows a welcome to click through: only when the person asks
        if not self._ours():
            return False
        self._told, self._silent = False, None  # it was closed: mail may have waited since
        local_llm.loads_gone()
        if not self._phase:
            self._say("starting", "Getting the model ready.")
        first = place.state == "unopened"
        until = time.monotonic() + (FIRST_SECONDS if first else START_SECONDS)
        if first or self.window:
            how = self._open(place, until, back)
            if how != "open":
                return how == "up"
            # Nothing slow from here to the server: closed in between, lms would start it hidden.
            place = lm_studio.look() if first else place
        if not self.window:
            self._say("starting", "Starting LM Studio without its window.")
        elif not self._phase or self._phase["state"] != "starting":
            self._say("starting", "Starting LM Studio's server.")
        asked = lm_studio.start_server(place.lms, port, max(until - time.monotonic(), SERVER_SECONDS))
        for _ in range(20 if asked.ok else 4):
            if lm_studio.listening(self.settings.llm_base_url):
                return True
            self._sleep(0.5)
        if asked.refused:
            return self._refused_tool()
        if asked.late or asked.ok or asked.half:
            return self._late()
        if not place.program and not self.window:
            return self._ends("failed", f"CloseDesk couldn't start LM Studio: it isn't in any of its usual folders. Open LM Studio yourself, and {GOES_ON}.")
        return self._ends("failed", "LM Studio didn't start its server. Open LM Studio, go to its Developer tab and switch the server on.")

    def _open(self, place: lm_studio.Place, until: float, back: bool) -> str:
        """LM Studio's program, open and seen by ``lms`` ("open"), or with its server on already ("up"); "" when that
        didn't work, and why is kept. An LM Studio that runs already is left as it is."""
        runs = self._ask_lms(place.lms) if place.lms else "unknown"
        if runs == "refused":
            return self._refused_tool() or ""
        if runs == "open":
            return "open"
        first = not place.lms
        if self._opened is None or self._opened.poll() is not None:
            if not place.program:  # lms would start it, but hidden
                return self._ends("not_installed", f"CloseDesk doesn't find LM Studio on this computer. If you have it, open it yourself, and {GOES_ON}.", GET) or ""
            try:
                self._opened = lm_studio.open_program(place.program)
            except lm_studio.Refused:
                return self._ends("blocked", f"This computer didn't let CloseDesk open LM Studio: a security setting may block it. Open LM Studio yourself, and {GOES_ON}.") or ""
            except FileNotFoundError:
                return self._ends("failed", "LM Studio was there a moment ago, and now it isn't. It may be updating itself: wait a minute, then try again.") or ""
        self._say("starting", FIRST if first else (BACK if back else "") + OPENING)
        opened, asked_at, ended_at, refused_at = self._opened, time.monotonic(), 0.0, 0.0
        on_mac, lived = place.program.endswith(".app"), 0.0
        while time.monotonic() < until:
            self._sleep(1.0)
            if lm_studio.listening(self.settings.llm_base_url):
                return "up"
            lms = place.lms or lm_studio.look().lms
            runs = lm_studio.runs(lms) if lms else "closed"
            if runs in ("refused", "half"):  # LM Studio puts lms in place at its first opening: it may not be whole yet
                refused_at = refused_at or time.monotonic()
                if (runs == "refused" and not first) or time.monotonic() - refused_at > REFUSED_SECONDS:
                    return self._refused_tool() or ""
                self._sleep(4.0)  # each try is one a security program may write down
                continue
            refused_at = 0.0
            if runs == "open":
                return "open"
            code, waited = opened.poll(), time.monotonic() - asked_at
            if code is None:
                lived = waited
                if runs == "unknown" and waited > UNKNOWN_SECONDS:
                    return "open"
                continue
            if on_mac and code:  # macOS' "open" says no itself
                return self._ends("blocked", f"This Mac didn't open LM Studio. Open LM Studio yourself, and {GOES_ON}.") or ""
            ended_at = ended_at or time.monotonic()
            # It handed over to one that is open or still coming up (as "open" on a Mac does), or the person closed it.
            # An old lms can't tell which, and asked for the server of a closed one it would start it hidden.
            handed_over = runs == "unknown" and not code and lived < AT_ONCE_SECONDS
            if handed_over and waited > UNKNOWN_SECONDS:
                return "open"
            if time.monotonic() - ended_at > (FIRST_SECONDS if on_mac else UNKNOWN_SECONDS if handed_over else HANDED_OVER_SECONDS):
                break
        else:
            return self._late() or ""
        if lived < 10:  # its program ended at once: closed, or one that was coming up already took over
            return self._ends("closed", f"LM Studio didn't open. If it is still starting, {GOES_ON} once it is there.", START) or ""
        return self._ends("closed", "LM Studio was closed before it was ready, so the model isn't running.", START) or ""

    def _refused_tool(self) -> bool:
        self._lms_refused = True
        return self._ends("blocked", "This computer didn't let CloseDesk start LM Studio's server: a security setting may block it. In LM Studio, open the Developer tab and switch the server on.")

    def _late(self) -> bool:
        return self._ends("failed", "LM Studio is taking long to start, and may still be starting. Wait a minute, then try again.")

    # ---- the model in it ----

    def _model(self, offered: model_choice.Suggested | None) -> bool:
        """LM Studio's server answers: download the model the person said yes to, and load one when none is loaded.
        True once a model answers."""
        local_llm._status_cache.clear()
        status = check_model(self.settings, use_cache=False)
        for _ in range(20):  # just started, it can take a moment to list its models
            if status.reachable or not status.error.startswith("it "):
                break
            self._sleep(0.5)
            status = check_model(self.settings, use_cache=False)
        self._whose(status)
        if not status.reachable or not status.lm_studio:
            return status.active
        if isinstance(self._pressed, model_choice.Suggested):
            offered, self._pressed = self._pressed, None
        if offered:
            self._keep_download({"id": offered.id, "name": offered.name, "gb": offered.gb})
        self._was_up, self._tried_with = True, set(status.chat_models)
        wanted = self._kept_download()
        if wanted and not offered and not self._paused() and self._another(status):
            wanted = self._not_needed()  # the person got another one since
        if wanted and not self._download(wanted):
            if self._stop.is_set():
                return False
            status = check_model(self.settings, use_cache=False)
            if self._paused():
                if not status.chat_models:
                    return False
            elif self._another(status):
                wanted = self._not_needed()
            else:
                return False
        for _ in range(6 if wanted else 1):  # it lists a model that just came in a moment later
            status = check_model(self.settings, use_cache=False)
            if status.chat_models:
                break
            self._sleep(0.5)
        self._tried_with = set(status.chat_models)
        if not model_choice.loaded_chat(status) and not model_choice.pinned(self.settings):
            key = model_choice.auto_choice(self.settings, status)
            if not key and wanted and wanted["id"] in status.chat_models and not local_llm.load_failed_lately(wanted["id"]):
                local_llm.remember_model(self.settings, wanted["id"])  # which fits can't be told here: the one just asked for
                key = wanted["id"]
            if not key and model_choice.can_load(self.settings, status):
                if any(local_llm.load_failed_lately(each) for each in status.chat_models):
                    return self._ends("failed", "LM Studio couldn't load the model a moment ago, most often for want of free memory. Close other programs, then try again.", about="model")
                return self._ends("failed", "CloseDesk can't tell which of LM Studio's models fits this computer. Choose one in Settings, under the model that answers your questions.", about="model")
            if key:
                self._say("loading", _loading(key), model=key)
                load = model_choice.load_at_start(self.settings)
                if load.get("failed"):
                    if "no lm runtime" in str(load["message"]).lower():
                        return self._ends("failed", "LM Studio is missing the part that runs a model. In LM Studio, open its settings, then Runtime, and download the one it suggests.", about="model")
                    return self._ends("failed", load["message"], about="model")
        return check_model(self.settings, use_cache=False).active

    # ---- the download, which is LM Studio's ----

    def _kept_download(self) -> dict | None:
        try:
            kept = json.loads(self.store.get_state(DOWNLOAD_KEY) or "null")
        except ValueError:
            return None
        # Only what is offered is ever downloaded, whatever is kept.
        return kept if isinstance(kept, dict) and any(model.id == kept.get("id") for model in model_choice.SUGGESTED) else None

    def _another(self, status: ModelStatus) -> bool:
        """LM Studio has a chat model to use that isn't the one it was asked to download."""
        wanted = (self._kept_download() or {}).get("id", "")
        if wanted in status.chat_models:
            return False
        return bool(model_choice.loaded_chat(status) or model_choice.auto_choice(self.settings, status))

    def _not_needed(self) -> None:
        """The download can't go on, or waits to, and another model is there: it isn't asked for again by itself."""
        self._keep_download(None)
        self._trouble = None

    def _keep_download(self, wanted: dict | None) -> None:
        self.store.set_state(DOWNLOAD_KEY, json.dumps(wanted) if wanted else "")

    def _stop_download(self) -> None:
        with self._lock:
            self._stop.set()
            if not self._busy:
                self._keep_download(None)
                self._trouble = None
            elif self._phase and self._phase["state"] == "downloading":
                self._say("downloading", "Stopping the download.", percent=self._phase["percent"])

    def not_now(self) -> None:
        """The person said "Not now" to the model in the first set-up. That is a no to a download they had said yes to,
        too: one that broke off doesn't go on by itself the next morning, and one under way is stopped."""
        with self._lock:
            if self._busy or self._kept_download():
                self._stop_download()

    def _ask(self, path: str, body: dict | None = None) -> tuple[int, dict]:
        """One request about the download to LM Studio's own server: its answer, or 0 when none came."""
        url = local_llm.lm_studio_root(self.settings.llm_base_url) + "/api/v1/models/download" + path
        headers = local_llm.auth_headers(self.settings)
        try:
            # Asked for one, LM Studio first looks on the internet what belongs to it.
            answer = local_llm.http_method("get")(url, headers=headers, timeout=10) if body is None else local_llm.http_method("post")(url, json=body, headers=headers, timeout=60)
            said = answer.json()
        except httpx.HTTPError:
            return 0, {}
        except ValueError:
            said = {}
        return answer.status_code, said if isinstance(said, dict) else {}

    def _download(self, wanted: dict) -> bool:
        """Have LM Studio download the model, and say how far it is until it is in. True once it is. LM Studio keeps
        what it has when it is closed or the internet goes, and asked again it goes on from there; so does this, for as
        long as the person's yes is kept (``DOWNLOAD_KEY``)."""
        name, job, got, percent = wanted["name"], str(wanted.get("job") or ""), _number(wanted.get("got")) or -1, None
        moved = asked = looked = time.monotonic()
        ask, sent, paused_at = not job, False, None
        if job:  # from before CloseDesk closed: one the person has since stopped in LM Studio isn't started again
            code, answer = self._ask(f"/status/{job}")
            if answer.get("status") == "paused" and wanted.get("paused"):
                return self._ends("downloading", f"The download of {name} is paused in LM Studio.", GO_ON, about="download")
            ask = answer.get("status") in ("paused", "failed")
            if wanted.get("paused"):  # it goes on again, there or here
                wanted = {**wanted, "paused": False}
                self._keep_download(wanted)
            if ask and (short := _no_room(wanted, answer, max(got, 0))):  # tried again, and there is still no room
                return self._ends("failed", short, about="download")
        self._say("downloading", f"Asking LM Studio for {name}.", STOP, percent=percent)
        while True:
            if self._stop.is_set():
                return self._stopped(wanted, job, percent, sent)
            if ask or self._go_on.is_set():
                self._go_on.clear()
                ask, asked, sent = False, time.monotonic(), True
                code, answer = self._ask("", {"model": wanted["id"]})
                if self._stop.is_set():
                    job = str(answer.get("job_id") or job)
                    continue
                if answer.get("status") in ("already_downloaded", "completed"):
                    self._keep_download(None)
                    return True
                if code == 404:
                    self._keep_download(None)
                    return self._ends("failed", f"LM Studio doesn't find {name} any more. Download a chat model in LM Studio itself, and {GOES_ON}.", about="download")
                if answer.get("job_id"):
                    job = str(answer["job_id"])
                    wanted = {**wanted, "job": job, "paused": False}
                    self._keep_download(wanted)
                elif code and not job:
                    return self._ends("failed", "LM Studio couldn't start the download: it may not reach the internet from here. Check the connection, then try again.", about="download")
            code, answer = self._ask(f"/status/{job}") if job else (0, {})
            status = answer.get("status")
            if status == "completed":
                self._keep_download(None)
                return True
            if code == 404:
                self._keep_download(None)
                return True  # it is in and forgotten, or was stopped in LM Studio: what is there is loaded, or it is offered again
            now = time.monotonic()
            if now - looked > SLEPT_SECONDS * 2:  # the computer slept: that was no waiting
                moved = now
            looked = now
            if not code:
                if not lm_studio.listening(self.settings.llm_base_url):
                    on = "the download goes on when LM Studio runs again" if self.auto else "Start LM Studio goes on with it"
                    return self._ends("closed", f"LM Studio was closed during the download. What it has is kept, and {on}.", START)
                if not job:
                    ask = now - asked > AGAIN_SECONDS
            else:
                have = _number(answer.get("downloaded_bytes")) or max(got, 0)  # one that failed may not say it any more
                total = _number(answer.get("total_size_bytes")) or wanted["gb"] * 1e9
                if have != got:
                    got, moved = have, now
                if (now_at := min(99, int(100 * have / total))) != percent:
                    percent = now_at
                    if have:  # kept with it, for a try after this one: LM Studio may not say it then
                        wanted = {**wanted, "got": int(have)}
                        self._keep_download(wanted)
                far = f"{_gb(have / 1e9)[:-3]} of {_gb(total / 1e9)}"
                if status == "paused":
                    moved = now
                    paused_at = now if paused_at is None else paused_at
                    if now - paused_at > PAUSED_SECONDS:  # it stays paused until the person says otherwise, here or there
                        self._keep_download({**wanted, "paused": True})
                        self._ends("downloading", f"The download of {name} is paused in LM Studio, at {far}.", GO_ON, about="download")
                        self._trouble["percent"] = percent
                        return False
                    self._say("downloading", f"The download of {name} is paused in LM Studio, at {far}.", GO_ON, percent=percent)
                elif (status == "failed" or now - moved > STILL_SECONDS) and (short := _no_room(wanted, answer, have)):
                    return self._ends("failed", short, about="download")
                elif status == "failed" or now - moved > STILL_SECONDS:
                    self._say("downloading", f"The download of {name} stands still at {far}. It goes on by itself once the internet is back.", STOP, percent=percent)
                    ask = status == "failed" and now - asked > AGAIN_SECONDS
                else:
                    self._say("downloading", f"LM Studio is downloading {name}: {far}. You can go on working.", STOP, percent=percent)
            if now - moved > GIVE_UP_SECONDS:
                return self._ends("failed", f"The download of {name} doesn't go on. Check the internet connection; at work, it may not be allowed. Then try again.", about="download")
            self._sleep(1.0)

    def _stopped(self, wanted: dict, job: str, percent: int | None, sent: bool) -> bool:
        """The person stopped the download: LM Studio is asked to give it up, and what came of that is said."""
        self._keep_download(None)
        self._shown = None
        if not job and not sent:
            return False
        self._say("downloading", "Stopping the download.", percent=percent)
        code, answer = self._ask(f"/status/{job}") if job else (200, {})
        if not lm_studio.listening(self.settings.llm_base_url):
            return False  # LM Studio is closed, and its downloads with it: asked now, lms would open it
        if code != 404 and answer.get("status") != "completed" and (lms := lm_studio.look().lms):
            lm_studio.stop_download(lms, wanted["id"])
        for _ in range(5 if job else 0):
            code, answer = self._ask(f"/status/{job}")
            if code == 404 or answer.get("status") == "completed":
                return False
            self._sleep(1.0)
        return self._ends("no_model", f"CloseDesk doesn't wait for {wanted['name']} any more, but LM Studio may go on downloading it. To stop it, open LM Studio and stop it in its list of downloads (the arrow at the top right).", about="download")

    # ---- the rest of the day ----

    def _watch(self) -> None:
        while True:
            self._sleep(WATCH_SECONDS)
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the next look tries again
                log.warning("Looking after the local model failed", exc_info=True)

    def tick(self) -> None:
        """One look: LM Studio that has gone is brought back, once; one just installed, or that the person opened, has
        its server started and a model loaded; one a model was just downloaded into has it loaded."""
        now = self._clock()
        slept = self._last_tick is not None and now - self._last_tick > SLEPT_SECONDS
        self._last_tick = now
        if self._busy:
            self._gone_since = None
            return
        if not self._port():
            self._was_up = False
            return
        if not self.auto:  # nothing is opened: only an LM Studio the person opened is seen to
            self._was_up = False
            if not lm_studio.listening(self.settings.llm_base_url):
                self._told = False
                if self._promised():
                    self._look_for_one_opened()
            elif self._goes_on() or self._goes_on_there() or (self._promised() and self._another(check_model(self.settings))):
                self.start()
            elif self._gone_or_new() and self.view()["state"] == "ready":
                self._tell()
            return
        if slept:
            self._quiet_since = None
        if slept and self._was_up:
            self._brought_back, self._gone_since = False, None  # the computer closed it, not the person
        if lm_studio.listening(self.settings.llm_base_url):
            self._up()
            return
        if self._was_up:
            self._gone_since = now if self._gone_since is None else self._gone_since
            if now - self._gone_since < GONE_SECONDS:
                return
            self._was_up = self._told = False
            self._gone_since = self._place = self._tried_with = self._quiet_since = None
            if self._brought_back:  # brought back already: the person closes it on purpose
                runs = self._place_now()[1]
                self._ends("closed", LEFT, START) if runs == "closed" else self._ends("closed", LEFT_OFF, SERVER)
                return
            self._brought_back = True
            self.start(back=True)
            return
        self._look_for_one_opened()

    def _look_for_one_opened(self) -> None:
        """With no server answering: an LM Studio just installed, or that the person opened, gets its server started.
        ``lms`` is asked less and less often while nothing changes; Settings, open on the screen, asks it too."""
        now = time.monotonic()
        self._quiet_since = now if self._quiet_since is None else self._quiet_since
        before, (state, runs) = self._place, self._place_now(min(SELDOM_SECONDS, (now - self._quiet_since) / 10))
        if runs in ("late", "half", "unknown") and (before is None or before[0] == state):
            return  # no answer changes nothing: the last clear one stands
        if before == (state, runs):
            return
        self._place, self._quiet_since = (state, runs), now
        if before and state == "here" and (before[0] != "here" or runs == "open"):
            self.start()

    def _gone_or_new(self) -> bool:
        """No model was ready yet since LM Studio came up, or the one that was has gone (``view`` notices)."""
        if self._told and time.monotonic() - self._seen_at >= TOLD_SECONDS:
            self.view()
        return not self._told

    def _goes_on(self) -> bool:
        """A download the person said yes to waits for LM Studio, and for nothing else (the internet, disk space)."""
        return bool(self._kept_download()) and not (self._trouble and self._about == "download")

    def _paused(self) -> bool:
        """The person paused the download in LM Studio, and nothing goes on with it by itself."""
        return bool((self._kept_download() or {}).get("paused"))

    def _goes_on_there(self) -> bool:
        """A download that was paused in LM Studio isn't any more."""
        kept = self._kept_download() if self._paused() and self._trouble and self._about == "download" else None
        code, answer = self._ask(f"/status/{kept['job']}") if kept else (0, {})
        return bool(code) and answer.get("status") != "paused"

    def _up(self) -> None:
        """LM Studio's server answers."""
        self._was_up, self._gone_since, self._place, self._quiet_since = True, None, None, None
        if not self._gone_or_new():
            return
        if self.view()["state"] == "ready":
            self._tell()
            return
        if self._goes_on() or self._goes_on_there():
            self.start()
            return
        status = check_model(self.settings)
        if status.lm_studio and not status.chat_models:
            self._tried_with = set()  # the same one downloaded again is a new one
        if status.lm_studio and not status.active and self._tried_with != set(status.chat_models) and model_choice.auto_choice(self.settings, status):
            self.start()


GET = {"id": "get", "label": "Get LM Studio"}
OPEN = {"id": "start", "label": "Open LM Studio"}
START = {"id": "start", "label": "Start LM Studio"}
SERVER = {"id": "start", "label": "Start its server"}
AGAIN = {"id": "again", "label": "Try again"}
GO_ON = {"id": "download", "label": "Go on with it"}
STOP = {"id": "stop_download", "label": "Stop the download"}
OPENING = "Opening LM Studio. You can minimise its window, but closing it stops the model."
FIRST = "LM Studio is opening for the first time. Click through its welcome, and CloseDesk does the rest."
BACK = "LM Studio had closed. "
GOES_ON = "CloseDesk goes on by itself"  # where a sentence says so, ``tick`` keeps the promise
BUSY = "LM Studio is busy and hasn't answered yet."
LEFT_OFF = "LM Studio's server was switched off again, so CloseDesk leaves it off. Start it when you want the model."
LEFT = "LM Studio was closed again, so CloseDesk leaves it closed. Start it when you want the model."


def _view(state: str, said: str, action: dict | None = None, *, percent: int | None = None, model: str = "", suggested: dict | None = None) -> dict[str, Any]:
    return {"state": state, "said": said, "action": dict(action) if action else None, "percent": percent, "model": model, "suggested": suggested}


def _plainly(status: ModelStatus) -> dict[str, Any] | None:
    """How the model stands when ``status`` alone says it: turned off, on another computer, or answering here."""
    if status.mode == "off":
        return _view("off", "The local model is turned off in CloseDesk's settings file (.env).")
    if status.elsewhere and not status.active:
        return _view("elsewhere", f"The model is set to run on {status.elsewhere}, which is another computer, and it isn't answering. Start it there.")
    if status.elsewhere:
        return _view("elsewhere", f"{status.model} answers on {status.elsewhere}, which is another computer. The text of your mail is sent there.", model=status.model)
    if not status.active:
        return None
    later = " It loads when you ask something." if status.lm_studio and not model_choice.loaded_chat(status) else ""
    return _view("ready", f"The model is ready: {status.model}.{later}", model=status.model)


def _loading(model: str) -> str:
    return f"Loading {model or 'the model'} in LM Studio. This can take a minute or two."


def _no_room(wanted: dict, answer: dict, last: float) -> str:
    """That the disk has no room for the rest of a download, as LM Studio's ``answer`` says how far it is, or else as it was
    ``last`` seen; "" when it has, or that can't be told. LM Studio itself doesn't say why one failed."""
    if not last and "downloaded_bytes" not in answer:
        return ""  # all of it may be there already
    have, total, free = _number(answer.get("downloaded_bytes")) or last, _number(answer.get("total_size_bytes")) or wanted["gb"] * 1e9, lm_studio.free_space()
    needed = total - have + SPARE
    if free is None or free >= needed:
        return ""
    return (
        f"There isn't enough free disk space for the rest of {wanted['name']}. The download stopped at {_gb(have / 1e9)[:-3]} of {_gb(total / 1e9)}: "
        f"it takes about {_gb(math.ceil(needed / 1e8) / 10)} more, and {_gb(math.floor(free / 1e8) / 10)} is free. Make room, then try again."
    )


def _number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and value > 0 else 0.0


def _gb(size: float) -> str:
    return f"{size:.1f} GB"

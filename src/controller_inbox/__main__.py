"""``python -m controller_inbox``. In the CloseDesk app (the shortcut's window, the CloseDesk it starts), what is said is
added at the end of the app's log first; and when the window's own start can't even load CloseDesk (a part of Python
a company's policy blocks, say), that is said in a message box, since there is no console to show it (app_log.py)."""

import atexit
import gc
import sys

from controller_inbox import app_log

# The exit code, once CloseDesk is done.
_done: list[int] = []


def _end() -> None:
    """The last thing done as CloseDesk ends: end the program here, with its own exit code. Python would go on to stop
    each thread still at work, and one inside a scan's reader then breaks the whole program off (on Linux): an update
    asked for meanwhile never ran."""
    if _done:
        from controller_inbox.cli import leave_now

        leave_now(_done[0])


if __name__ == "__main__":
    atexit.register(_end)  # before any other, so it comes last: what else is put away as CloseDesk ends still is
    app_log.write_at_end()
    gc.disable()  # nothing that is loaded is garbage, and Python looked through it for some a hundred times over
    try:
        from controller_inbox.cli import main
    except Exception:
        if sys.argv[1:2] != ["app"]:
            raise
        raise SystemExit(app_log.cant_open()) from None
    finally:
        gc.enable()
    try:
        code = main()
    except SystemExit as done:
        code = done.code
    except KeyboardInterrupt:  # Ctrl+C before CloseDesk was open, or in one of its other commands
        print("\nCloseDesk stopped.", flush=True)
        code = 130
    # Done: what still runs beside it (a reply a model is still writing, its page gone) doesn't keep CloseDesk open.
    from controller_inbox.cli import exit_code, leave_within

    leave_within(code)
    _done.append(exit_code(code))
    raise SystemExit(code)

"""Text patterns made ready the first time they are used. CloseDesk has more than a thousand, and making them all ready
took most of the time it needs to open; the first page uses few of them."""

from __future__ import annotations

import re
import sys
import time
from typing import Any

_ASKED = ("search", "match", "fullmatch", "finditer", "findall", "sub", "subn", "split", "scanner", "flags", "groups", "groupindex")
# Kept as it was at the start: making a module's own pattern ready is not the work of whoever happens to use it first.
_compile = re.compile


class _Pattern:
    """Used as what ``re.compile`` gives. ``re.sub(this, ...)`` doesn't take it: write ``this.sub(...)``."""

    def __init__(self, pattern: str, flags: int) -> None:
        self.pattern, self._as_given = pattern, flags

    def __getattr__(self, name: str) -> Any:
        # Asked only for what isn't there yet. From then on each is the compiled pattern's own, as quick as before.
        if name not in _ASKED:
            raise AttributeError(name)
        compiled = _compile(self.pattern, self._as_given)
        vars(self).update({each: getattr(compiled, each) for each in _ASKED})
        return getattr(compiled, name)

    def __reduce__(self) -> tuple:
        # Copied and pickled as a compiled one can be. Once used, what it holds couldn't be.
        return when_used, (self.pattern, self._as_given)

    def __repr__(self) -> str:
        return f"when_used({self.pattern!r})"


def make_ready(modules: Any = None, *, pause: float = 0.0005) -> int:
    """Compile now what would be compiled the first time it is needed, so the first question doesn't wait on it: the
    patterns of ``modules``, or of every CloseDesk module loaded, also those kept in lists and tables. Rests between
    each, so a page asked for meanwhile is answered. Returns how many."""
    if modules is None:
        modules = [module for name, module in list(sys.modules.items()) if name.startswith("controller_inbox") and module]
    waiting: list[_Pattern] = []
    look = [value for module in modules for value in list(vars(module).values())]
    seen: set[int] = set()
    while look:
        value = look.pop()
        if isinstance(value, _Pattern):
            if "search" not in vars(value):
                waiting.append(value)
        elif isinstance(value, (list, tuple, set, frozenset, dict)) and id(value) not in seen:
            seen.add(id(value))
            look.extend(value.values() if isinstance(value, dict) else value)
    for pattern in waiting:
        pattern.flags  # asking is what compiles it
        time.sleep(pause)
    return len(waiting)


# Letters that count as an ordinary one where a pattern takes capitals and small letters alike: the Turkish i with no dot
# and I with one, the old long s, and the Kelvin sign. ``lower()`` leaves the first three as something else.
_ODD_LETTERS = str.maketrans({"\u0131": "i", "\u0130": "i", "\u017f": "s", "\u212a": "k"})


def ordinary(said: str) -> str:
    """The words with each of those letters as the ordinary one it counts as. Only for reading a day, a number or a word
    CloseDesk knows: the text itself, a Turkish name in it, stays as it was written."""
    return said if said.isascii() else said.translate(_ODD_LETTERS)


def plain_letters(said: str) -> str:
    """The words a pattern matched, in small ordinary letters, to look them up by. Use this and not ``lower()``: the
    pattern takes "\u017feptember" for "september", and the table it is looked up in doesn't."""
    return ordinary(said).lower()


def when_used(pattern: str, flags: int = 0) -> Any:
    """``re.compile``, put off until the pattern is first used: for those a module makes as it is loaded."""
    return _Pattern(pattern, int(flags))

"""Text patterns made ready the first time they are used. CloseDesk has more than a thousand, and making them all ready
took most of the time it needs to open; the first page uses few of them."""

from __future__ import annotations

import re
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


def when_used(pattern: str, flags: int = 0) -> Any:
    """``re.compile``, put off until the pattern is first used: for those a module makes as it is loaded."""
    return _Pattern(pattern, int(flags))

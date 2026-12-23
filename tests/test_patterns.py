"""Text patterns are made ready when they are first used (patterns.py), so CloseDesk opens sooner, and are all sound."""

from __future__ import annotations

import ast
import copy
import gc
import importlib
import pickle
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import controller_inbox
from controller_inbox.patterns import _Pattern, when_used

SOURCE = Path(controller_inbox.__file__).parent
MODULES = sorted(path.stem for path in SOURCE.glob("*.py") if path.stem not in ("__main__", "__init__"))


def test_a_pattern_does_what_a_compiled_one_does():
    text = "Pay 12 now, pay 7 later"
    ours, compiled = when_used(r"pay (\d+)", re.I), re.compile(r"pay (\d+)", re.I)
    assert "search" not in vars(ours)  # nothing is made ready yet
    assert ours.search(text).span() == compiled.search(text).span()
    assert ours.search(text, 5).span() == compiled.search(text, 5).span()
    assert ours.match(text)[1] == "12" and ours.fullmatch(text) is None
    assert ours.findall(text) == compiled.findall(text)
    assert [found.span() for found in ours.finditer(text)] == [found.span() for found in compiled.finditer(text)]
    assert ours.sub("x", text) == compiled.sub("x", text) and ours.subn("x", text) == compiled.subn("x", text)
    assert ours.split(text) == compiled.split(text)
    assert (ours.pattern, ours.flags, ours.groups) == (compiled.pattern, compiled.flags, compiled.groups)
    with pytest.raises(AttributeError):
        ours.no_such_thing


def test_a_pattern_can_be_copied_and_kept_once_used():
    """As a compiled one can: a record that holds one is copied and pickled."""
    ours = when_used(r"pay (?P<who>\w+)", re.I)
    for used in (False, True):
        for other in (copy.deepcopy(ours), pickle.loads(pickle.dumps(ours))):
            assert other.search("Pay Ann")[1] == "Ann", used
        assert ours.groups == 1


def test_threads_that_first_use_a_pattern_together_all_get_it():
    for turn in range(200):
        ours, start = when_used(rf"a{turn}(b)"), threading.Barrier(4)

        def use(number: int):
            start.wait()  # all four ask at once
            text = f"a{turn}b"
            if number == 0:
                return ours.search(text)[1]
            if number == 1:
                return ours.findall(text)
            return ours.sub("x", text) if number == 2 else ours.groups

        with ThreadPoolExecutor(4) as pool:
            found, every, swapped, groups = pool.map(use, range(4))
        assert (found, every, swapped, groups) == ("b", ["b"], "x", 1)


def _patterns(value, depth: int = 0):
    if isinstance(value, _Pattern):
        yield value
    elif depth < 4 and isinstance(value, dict):
        for item in value.values():
            yield from _patterns(item, depth + 1)
    elif depth < 4 and isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _patterns(item, depth + 1)


@pytest.mark.parametrize("name", MODULES)
def test_every_pattern_can_be_used(name: str):
    """A mistake in one would else be met only by the mail that first needs it."""
    for pattern in _patterns(vars(importlib.import_module(f"controller_inbox.{name}"))):
        assert pattern.groups >= 0  # asked for, so made ready


def test_every_pattern_kept_inside_something_can_be_used():
    """Those in a rule, a class or a tuple's tuple are reached too."""
    for name in MODULES:
        importlib.import_module(f"controller_inbox.{name}")
    wrong = []
    for pattern in [item for item in gc.get_objects() if type(item) is _Pattern]:
        try:
            pattern.groups  # asked for, so made ready
        except re.error as exc:
            wrong.append(f"{pattern!r}: {exc}")
    assert wrong == []


def test_no_module_makes_its_patterns_ready_as_it_loads():
    """They took two of the three seconds CloseDesk needed to open."""
    found = []

    def look(node, path: Path) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            return
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "re.compile":
            found.append(f"{path.name}:{node.lineno}")
        for child in ast.iter_child_nodes(node):
            look(child, path)

    for path in SOURCE.glob("*.py"):
        look(ast.parse(path.read_text(encoding="utf-8")), path)
    assert found == []


def test_opening_uses_few_patterns():
    """Counted, not timed: the pages load with only a few of the patterns made ready."""
    code = (
        "import controller_inbox.web, controller_inbox.patterns as p, gc\n"
        "every = [item for item in gc.get_objects() if isinstance(item, p._Pattern)]\n"
        "print(len(every), sum('search' in vars(item) for item in every))"
    )
    every, ready = map(int, subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split())
    assert every > 500 and ready < 20

"""Splits the tests over several computers, so that GitHub's checks take minutes (.github/workflows/tests.yml).

``pytest --part=2/3`` runs the second of three parts. Every computer works out the same split by itself from the names
of the test files, so nothing keeps a list that could be forgotten: a new file is in exactly one part from the day it is
added. ``seconds.json`` only says how long each file took, so that the parts take about as long as each other; a file it
doesn't know yet counts as an average one, and is begun before the others. A file is never cut in two: its tests may
share a mailbox read once.

    python tests/parts.py                         how long each of the workflow's parts should take
    python tests/parts.py --check                 collects every part as the workflow runs it, and says whether together
                                                  they are exactly the whole (a few minutes)
    pytest -m "not browser" --seconds             measures the files again, for seconds.json (likewise -m browser)
                                                  with CLOSEDESK_TESTS_OPEN_FOR_REAL=1, as Windows runs them
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

HERE = Path(__file__).parent
SECONDS = "seconds.json"
WORKFLOW = HERE.parent / ".github" / "workflows" / "tests.yml"
PART = re.compile(r"([1-9]\d*)/([1-9]\d*)")


def files_in(folder: Path) -> list[str]:
    """Every file pytest looks for tests in, named the same on every system and in the same order."""
    found = {path.relative_to(folder).as_posix() for pattern in ("test_*.py", "*_test.py") for path in folder.rglob(pattern)}
    return sorted(found)


def split(files: list[str], seconds: dict[str, float], count: int) -> list[list[str]]:
    """The files in ``count`` parts that take about as long: the slowest first, each to the part with the least so far.
    Files with the same time go by name, and whole numbers are added, so that every computer gets the same answer."""
    known = [seconds[name] for name in files if name in seconds]
    new = sum(known) / len(known) if known else 1
    # Opening a file to look for tests in it takes a moment too, also when it has none of the kind asked for.
    tenths = {name: 1 + round(10 * seconds.get(name, new)) for name in files}
    parts: list[list[str]] = [[] for _ in range(count)]
    total = [0] * count
    for name in sorted(files, key=lambda name: (-tenths[name], name)):
        least = min(range(count), key=lambda part: (total[part], len(parts[part]), part))
        parts[least].append(name)
        total[least] += tenths[name]
    return parts


def read_seconds(folder: Path, browser: bool) -> dict[str, float]:
    path = folder / SECONDS
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("browser" if browser else "not browser", {})


# What pytest asks (conftest.py takes these in) ------------------------------------------------------------------------


def pytest_addoption(parser):
    group = parser.getgroup("CloseDesk")
    group.addoption("--part", metavar="2/3", help="run only this part of the test files, of so many (tests/parts.py)")
    group.addoption("--seconds", action="store_true", help="write how long each test file took to tests/seconds.json")


def pytest_configure(config):
    config.pluginmanager.register(Parts(config, HERE), "closedesk-parts")


def _in_other_parts(config, folder: Path) -> frozenset[str]:
    part = config.getoption("--part")
    if part is None:
        return frozenset()
    asked = PART.fullmatch(part)
    if not asked or int(asked[1]) > int(asked[2]):
        raise pytest.UsageError(f"--part={part}: say which part of how many, such as --part=2/3")
    number, count = int(asked[1]), int(asked[2])
    seconds = read_seconds(folder, config.getoption("markexpr", "") == "browser")
    parts = split(files_in(folder), seconds, count)
    return frozenset(name for other, names in enumerate(parts, 1) if other != number for name in names)


class Parts:
    """Leaves out the files of the other parts, and nothing else: a file the split doesn't know is run by every part."""

    def __init__(self, config, folder: Path) -> None:
        self.folder = folder
        self.others = _in_other_parts(config, folder)
        self.seconds = read_seconds(folder, config.getoption("markexpr", "") == "browser")
        self.took: Counter[str] = Counter()

    def pytest_ignore_collect(self, collection_path: Path):
        return True if self._name(collection_path) in self.others else None

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config, items):
        """In a part, the slowest files go first (pytest-xdist keeps to that with --no-loadscope-reorder), so that no
        long file is begun when the others are done: nor one nobody has timed, which may be long, so those go before them.
        The tests of a file stay together and in their order."""
        if config.getoption("--part"):
            items.sort(key=lambda item: -self.seconds.get(self._name(item.path), float("inf")))

    def _name(self, path: Path) -> str:
        return path.relative_to(self.folder).as_posix() if path.is_relative_to(self.folder) else ""

    def pytest_runtest_logreport(self, report):
        self.took[report.nodeid.split("::", 1)[0]] += report.duration

    def pytest_sessionfinish(self, session):
        config = session.config
        if not config.getoption("--seconds") or hasattr(config, "workerinput"):
            return
        run = config.getoption("markexpr", "")
        path = self.folder / SECONDS
        kept = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if run not in ("browser", "not browser") or config.getoption("--part"):
            raise pytest.UsageError('--seconds measures all of -m "not browser" or all of -m browser')
        kept[run] = {name: round(self.took[f"{self.folder.name}/{name}"], 1) for name in files_in(self.folder)}
        path.write_text(json.dumps(kept, indent=1, sort_keys=True) + "\n", encoding="utf-8")


# Run by hand ------------------------------------------------------------------------------------------------------------


def workflow_parts(text: str) -> dict[tuple[str, str], list[str]]:
    """The parts the workflow runs, by the job and what the line that names them says besides (the system, the Python)."""
    found: dict[tuple[str, str], list[str]] = {}
    job = ""
    for line in text.splitlines():
        if named := re.fullmatch(r"  ([\w-]+):", line):
            job = named[1]
        elif part := re.search(r"\bpart: *\"?(\d+/\d+)\"?", line):
            found.setdefault((job, re.sub(r"\bpart: *\"?\d+/\d+\"?,? *", "", line).strip(" -{},")), []).append(part[1])
    return found


def _collected(*asked: str) -> list[str]:
    done = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-o", "addopts=", *asked],
                          cwd=HERE.parent, capture_output=True, text=True, encoding="utf-8")
    if done.returncode:
        raise SystemExit(f"pytest {' '.join(asked)} ended with {done.returncode}:\n{done.stdout[-3000:]}{done.stderr[-3000:]}")
    return [line for line in done.stdout.splitlines() if "::" in line]


def main() -> int:
    parser = argparse.ArgumentParser(description="The parts GitHub's checks run the tests in.")
    parser.add_argument("--check", action="store_true", help="collect each part and compare them with the whole")
    args = parser.parse_args()
    wrong = 0
    wholes = {}
    for (job, where), parts in workflow_parts(WORKFLOW.read_text(encoding="utf-8")).items():
        browser = job == "browser"
        seconds = read_seconds(HERE, browser)
        for part, names in zip(parts, split(files_in(HERE), seconds, len(parts))):
            print(f"{job} {where} {part}: {len(names)} files, {sum(seconds.get(name, 0) for name in names) / 60:.1f} minutes of tests")
        if not args.check:
            continue
        marked = ("-m", "browser" if browser else "not browser")
        key = (browser, tuple(parts))
        if key not in wholes:
            whole = Counter(_collected(*marked))
            together = Counter(name for part in parts for name in _collected(*marked, f"--part={part}"))
            wholes[key] = whole == together and len(whole) > 0 and max(whole.values()) == 1
            print(f"  {len(whole)} tests; in the parts together {sum(together.values())}, "
                  f"{len(whole - together)} left out, {len(together - whole)} run twice")
        wrong += not wholes[key]
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())

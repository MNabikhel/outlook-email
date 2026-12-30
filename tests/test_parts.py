"""GitHub's checks run the tests in parts on several computers (parts.py): together they are exactly the whole."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from parts import HERE, WORKFLOW, files_in, read_seconds, split, workflow_parts


@pytest.mark.parametrize("run", ["not browser", "browser"])
@pytest.mark.parametrize("count", [1, 2, 3, 4, 5, 7, 40])
def test_every_file_is_in_exactly_one_part(count, run):
    files = files_in(HERE)
    assert f"{Path(__file__).name}" in files
    parts = split(files, read_seconds(HERE, run == "browser"), count)
    assert len(parts) == count
    assert Counter(name for part in parts for name in part) == Counter(files)


def test_our_own_conftest_splits_them(pytestconfig):
    assert pytestconfig.pluginmanager.has_plugin("closedesk-parts")


def test_a_new_file_nobody_timed_is_in_exactly_one_part_and_counts_as_an_average_one():
    seconds = {"test_a.py": 4.0, "test_b.py": 2.0, "test_gone.py": 90.0}
    assert split(["test_a.py", "test_b.py", "test_new.py"], seconds, 2) == [["test_a.py"], ["test_new.py", "test_b.py"]]
    assert split(["test_new.py", "test_newer.py"], {}, 2) == [["test_new.py"], ["test_newer.py"]]


def test_the_parts_take_about_as_long_as_each_other():
    seconds = read_seconds(HERE, False)
    took = [sum(seconds.get(name, 0) for name in part) for part in split(files_in(HERE), seconds, 4)]
    assert min(took) > 0.8 * max(took)


def test_the_workflow_runs_every_part_on_every_system_and_python():
    text = WORKFLOW.read_text(encoding="utf-8")
    runs = workflow_parts(text)
    systems = {("ubuntu-latest", "3.11"), ("ubuntu-latest", "3.12"), ("ubuntu-latest", "3.13"), ("ubuntu-latest", "3.14"),
               ("windows-latest", "3.12"), ("macos-latest", "3.12")}
    found = {tuple(re.findall(r'(?:os|python): *"?([\w.-]+)', where)) for job, where in runs if job == "pytest"}
    assert found == systems
    assert [job for job, _ in runs if job != "pytest"] == ["browser"]
    for where, parts in runs.items():
        count = len(parts)
        assert parts == [f"{number}/{count}" for number in range(1, count + 1)], where
    # Each job with parts hands its own to pytest, and nothing after pytest can turn its failure into a pass.
    for job, asked in (("pytest", '-m "not browser"'), ("browser", "-m browser")):
        steps = re.search(rf"^  {job}:\n(.*?)(?=^  \S|\Z)", text, re.M | re.S)[1]
        [command] = re.findall(r"^ +run: (pytest .*)$", steps, re.M)
        assert asked in command and "--part=${{ matrix.part }}" in command
        assert not re.search(r"[|;&]|continue-on-error", command) and "continue-on-error" not in steps
        assert not re.search(r"\bif:", steps), "a step that is left out is green too"
    # What only shows when the database is really closed after each question (conftest.py) is looked for on Linux as well.
    real = [where for _, where in runs if 'opens_for_real: "1"' in where]
    assert len(real) == 1 and "ubuntu" in real[0] and text.count("CLOSEDESK_TESTS_OPEN_FOR_REAL:") == 2


SMALL = {
    "test_one.py": "def test_a(): pass\ndef test_b(): pass\n",
    "test_two.py": "import pytest\n@pytest.mark.parametrize('n', range(5))\ndef test_c(n): pass\n",
    "deeper/test_three.py": "def test_d(): pass\n",
    "test_four.py": "def test_e(): pass\n",
    "helpers.py": "",
}


def _run(folder: Path, *asked: str) -> tuple[int, set[str], str]:
    done = subprocess.run([sys.executable, "-m", "pytest", "-v", "-p", "no:cacheprovider", *asked], cwd=folder,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    names = re.findall(r"^\[gw\d+\] \[ *\d+%\] (?:PASSED|FAILED) (\S+)", done.stdout, re.M)
    assert done.returncode not in (0, 1) or len(names) == len(set(names)) > 0, done.stdout
    return done.returncode, set(names), done.stdout + done.stderr


@pytest.fixture
def small(tmp_path):
    """A folder of a few test files, split by the same parts.py taken in by its conftest.py as by ours."""
    tests = tmp_path / "tests"
    for name, text in SMALL.items():
        (tests / name).parent.mkdir(parents=True, exist_ok=True)
        (tests / name).write_text(text, encoding="utf-8")
    shutil.copy(HERE / "parts.py", tests)
    (tests / "conftest.py").write_text("from parts import pytest_addoption, pytest_configure\n", encoding="utf-8")
    (tests / "seconds.json").write_text(json.dumps({"browser": {}, "not browser": {"test_one.py": 9, "test_two.py": 1}}))
    (tmp_path / "pytest.ini").write_text("[pytest]\ntestpaths = tests\n", encoding="utf-8")
    return tmp_path


def test_pytest_runs_each_test_in_exactly_one_part(small):
    # Really run, on the workers the workflow uses, with two files that seconds.json has never heard of.
    code, whole, _ = _run(small, "-n", "2", "--dist", "loadfile")
    assert code == 0 and len(whole) == 9
    parts = [_run(small, "-n", "2", "--dist", "loadfile", "--no-loadscope-reorder", f"--part={n}/3") for n in (1, 2, 3)]
    assert [code for code, _, _ in parts] == [0, 0, 0]
    together = Counter(name for _, ran, _ in parts for name in ran)
    assert set(together) == whole and max(together.values()) == 1


def test_a_failing_test_fails_its_part_and_a_part_that_isnt_one_is_refused(small):
    (small / "tests" / "test_two.py").write_text("def test_c(): assert False\n", encoding="utf-8")
    codes = [_run(small, "-n", "2", "--dist", "loadfile", f"--part={n}/2")[0] for n in (1, 2)]
    assert sorted(codes) == [0, 1]
    for wrong in ("0/2", "3/2", "2", "a/b", ""):
        code, _, said = _run(small, f"--part={wrong}")
        assert code == 4 and "say which part of how many" in said, wrong

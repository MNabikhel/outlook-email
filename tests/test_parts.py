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

from parts import HERE, TOOK, WORKFLOW, files_in, read_seconds, seconds_from_logs, split, workflow_parts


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


def test_windows_parts_are_even_by_windows_own_times(tmp_path):
    kept = {"browser": {"test_a.py": 1}, "not browser": {"test_a.py": 2}}
    (tmp_path / "seconds.json").write_text(json.dumps(kept), encoding="utf-8")
    assert read_seconds(tmp_path, False, windows=True) == {"test_a.py": 2}, "nobody timed them there yet"
    kept["windows"] = {"test_a.py": 9}
    (tmp_path / "seconds.json").write_text(json.dumps(kept), encoding="utf-8")
    assert read_seconds(tmp_path, False, windows=True) == {"test_a.py": 9}
    assert read_seconds(tmp_path, False, windows=False) == {"test_a.py": 2}
    assert read_seconds(tmp_path, True, windows=True) == {"test_a.py": 1}
    for windows in (True, False):
        parts = split(files_in(HERE), read_seconds(HERE, False, windows), 3)
        assert Counter(name for part in parts for name in part) == Counter(files_in(HERE))


def _job(text: str, name: str) -> str:
    return re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", text, re.M | re.S)[1]


def test_the_workflow_runs_every_part_on_every_system_and_python():
    text = WORKFLOW.read_text(encoding="utf-8")
    runs = workflow_parts(text)
    systems = {("ubuntu-latest", "3.11"), ("ubuntu-latest", "3.12"), ("ubuntu-latest", "3.13"), ("ubuntu-latest", "3.14"),
               ("windows-latest", "3.12")}
    found = {tuple(re.findall(r'(?:os|python): *"?([\w.-]+)', where)) for job, where in runs if job == "pytest"}
    assert found == systems
    # The Mac has a job of its own, and runs the tests on 3.12 (the Python set up last before them), with an Apple chip.
    assert [job for job, _ in runs if job != "pytest"] == ["browser", "mac"]
    assert "runs-on: macos-latest" in _job(text, "mac") and text.count("runs-on: macos-latest") == 1
    assert re.findall(r"python-version: (.*)", _job(text, "mac").split("- name: Test\n")[0])[-1] == '"3.12"'
    for where, parts in runs.items():
        count = len(parts)
        assert parts == [f"{number}/{count}" for number in range(1, count + 1)], where
    # Each job with parts hands its own to pytest, and nothing after pytest can turn its failure into a pass.
    for job, asked in (("pytest", '-m "not browser"'), ("mac", '-m "not browser"'), ("browser", "-m browser")):
        steps = _job(text, job)
        [command] = re.findall(r"^ +run: (pytest .*)$", steps, re.M)
        assert asked in command and "--part=${{ matrix.part }}" in command
        assert not re.search(r"[|;&]|continue-on-error", command) and "continue-on-error" not in steps
        assert job == "mac" or not re.search(r"\bif:", steps), "a step that is left out is green too"
    # What only shows when the database is really closed after each question (conftest.py) is looked for on Linux as well.
    real = [where for _, where in runs if 'opens_for_real: "1"' in where]
    assert len(real) == 1 and "ubuntu" in real[0] and text.count("CLOSEDESK_TESTS_OPEN_FOR_REAL:") == 2


def test_no_check_is_left_out_and_no_failure_is_passed_over():
    text = WORKFLOW.read_text(encoding="utf-8")
    # On every pull request, and on main.
    asked = re.sub(r"^ *#.*\n", "", re.search(r"^on:\n(.*?)(?=^\S)", text, re.M | re.S)[1], flags=re.M)
    assert asked.split() == ["push:", "branches:", "[main]", "pull_request:"]
    # A job that is left out counts as passed, and so does one that may fail.
    assert not re.search(r"^    if:", text, re.M) and "continue-on-error" not in text
    assert set(re.findall(r"\bif: (.*)", text)) == {"always()", "${{ !cancelled() }}"}
    assert not re.search(r"launcher_smoke\.py.*[|;&]", text)


@pytest.mark.parametrize("job", ["mac", "mac-intel", "linux"])
def test_a_job_of_several_checks_runs_each_whatever_the_others_said(job):
    steps = _job(WORKFLOW.read_text(encoding="utf-8"), job).split("\n      - ")[1:]
    assert steps[0].startswith("uses: actions/checkout")
    # The first set-up of a Python has nothing before it that could fail but the checkout.
    assert steps[1].startswith("uses: actions/setup-python") and "if:" not in steps[1]
    for step in steps[2:]:
        assert re.findall(r"^        if: (.*)$", step, re.M) == ["always()" if "upload-artifact" in step else "${{ !cancelled() }}"], step
        assert "continue-on-error" not in step and not re.search(r"^        run: .*(?:[|;]|&&)", step, re.M), step
        assert "uses:" in step or step.startswith("name: ")
        if "launcher_smoke.py" in step:
            assert "timeout-minutes:" in step, "one that hangs leaves the others no time"


def test_the_launcher_and_the_window_run_on_every_system_with_every_python():
    """Each check the workflow runs with launcher_smoke.py, as (system, Python, whether CloseDesk downloads its own)."""
    text = WORKFLOW.read_text(encoding="utf-8")
    launcher, window = [], []
    # Two jobs of a check on each computer: Windows.
    listed = _job(text, "launcher")
    assert "os: [windows-latest]" in listed and 'own_python: ["", "1"]' in listed and "run: python tests/launcher_smoke.py\n" in listed
    launcher += [("windows", "3.12", own) for own in (False, True)]
    listed = _job(text, "window")
    assert "os: [windows-latest]" in listed and 'python: ["3.12"]' in listed and 'own_python: ["", "1"]' in listed
    assert "run: python tests/launcher_smoke.py --window\n" in listed
    window += [("windows", "3.12", own) for own in (False, True)]
    window += [(*found, bool(own)) for *found, own in
               re.findall(r'- os: (\w+)-latest\n +python: "([\d.]+)"\n +own_python: "(1?)"', listed)]
    # The jobs of several, step by step. Both kinds of Mac open the window and run the launcher.
    for system, job, chip in (("macos", "mac", "macos-latest"), ("macos", "mac-intel", "macos-15-intel"), ("ubuntu", "linux", "ubuntu-latest")):
        assert re.findall(r"^    runs-on: (.*)$", _job(text, job), re.M) == [chip]
        now, downloaded, kinds = "", False, set()
        for step in _job(text, job).split("\n      - ")[1:]:
            if version := re.search(r'python-version: "(.*)"', step):
                now = version[1]
                continue
            if not (ran := re.search(r"run: python tests/launcher_smoke\.py *(\S*)", step)):
                continue
            own = 'CLOSEDESK_OWN_PYTHON: "1"' in step
            assert not downloaded, "after --get-python the computer isn't as it was: that check comes last, once"
            downloaded = own
            # The launcher finds 3.12 first: another one has to be named to it.
            assert ("CLOSEDESK_PYTHON: ${{ steps.python.outputs.python-path }}" in step) == (now != "3.12"), step
            assert ran[1] in ("", "--window"), step
            kinds.add(ran[1])
            (window if ran[1] == "--window" else launcher).append((system, now, own))
        assert kinds == {"", "--window"}, job
    systems = ("macos", "ubuntu", "windows")
    assert sorted(launcher) == sorted((system, "3.12", own) for system in systems for own in (False, True))
    assert sorted(window) == sorted([("ubuntu", "3.12", False)] + [
        (system, python, own) for system in ("macos", "windows")
        for python, own in (("3.11", False), ("3.12", False), ("3.12", True), ("3.14", False))])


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


def test_a_file_nobody_timed_is_begun_before_the_others(small):
    """It may be the longest of all. Begun last, it ran on alone while the other cores had nothing left to do: Windows'
    checks ended with well over a minute of that."""
    code, _, said = _run(small, "-n", "1", "--dist", "loadfile", "--no-loadscope-reorder", "--part=1/1")
    order = re.findall(r"PASSED tests/(\S+?)::", said)
    assert code == 0 and list(dict.fromkeys(order))[-2:] == ["test_one.py", "test_two.py"]


def test_the_checks_say_what_each_file_took_and_the_next_split_can_be_made_of_it(small):
    logs = []
    for n in (1, 2):
        _, _, said = _run(small, "-n", "2", "--dist", "loadfile", f"--part={n}/2", "-m", "not browser")
        logs.append("".join(f"2026-12-30T21:59:17.1234567Z {line}\n" for line in said.splitlines()))
    [(kind, took)] = seconds_from_logs(logs).items()
    assert kind == ("windows" if sys.platform == "win32" else "not browser")
    assert set(took) == {name for name in SMALL if "test_" in name}
    # A whole run splits nothing, so it says nothing.
    assert TOOK not in _run(small, "-n", "2", "--dist", "loadfile", "--part=1/1")[2]


def test_the_middle_one_of_a_files_times_counts():
    """The computers differ, and one is now and then three times slower."""
    says = [f'{TOOK}{{"windows": {{"test_a.py": {seconds}}}}}' for seconds in (10, 90, 12)]
    quoted = f"E   assert '{TOOK}' in 'nothing'"
    assert seconds_from_logs([*says, quoted, f'2026-12-30T21:59:17Z {TOOK}{{"browser": {{"test_a.py": 1.5}}}}\r']) == {
        "windows": {"test_a.py": 12}, "browser": {"test_a.py": 1.5}}

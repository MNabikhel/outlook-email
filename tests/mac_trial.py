"""What GitHub's Apple Mac does beside the tests, for one trial (.github/workflows/tests.yml, the job ``mac``): which Mac it
is, what else works on it, and which question about its own name takes 35 seconds. It checks nothing, and changes nothing.

    python tests/mac_trial.py           # the Mac, and what has used its time so far
    python tests/mac_trial.py --names   # each question about its name, timed
"""

from __future__ import annotations

import subprocess
import sys
import time

# What CloseDesk asks (web.py, _this_computer), in its order, and then the parts of it.
QUESTIONS = (
    "socket.gethostname()",
    "socket.getfqdn()",
    "socket.getaddrinfo(socket.gethostname(), None)",
    "socket.getfqdn()",
    "socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)",
    "socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET6)",
    "socket.gethostbyaddr('127.0.0.1')",
    "socket.gethostbyaddr('::1')",
)


def names() -> None:
    for question in QUESTIONS:
        began = time.monotonic()
        try:  # a Python for each, so none has the answer of the one before
            done = subprocess.run([sys.executable, "-c", f"import socket; print({question})"], capture_output=True, text=True, timeout=60)
            said = (done.stdout or done.stderr).strip().splitlines()[-1:]
        except subprocess.TimeoutExpired:
            said = ["no answer in a minute"]
        print(f"{time.monotonic() - began:6.1f} s  {question}  {''.join(said)[:200]}", flush=True)


def seconds(spent: str) -> float:
    """ps's "1:02.50" or "1:01:02.50" (or "1-01:01:02"), in seconds."""
    days, _, rest = spent.rpartition("-")
    total = 0.0
    for part in rest.split(":"):
        total = total * 60 + float(part)
    return total + 86400 * int(days or 0)


def who_worked() -> None:
    for what in ("machdep.cpu.brand_string", "hw.ncpu", "hw.memsize", "vm.loadavg"):
        done = subprocess.run(["sysctl", what], capture_output=True, text=True)
        print((done.stdout or done.stderr).strip(), flush=True)
    listed = subprocess.run(["ps", "-A", "-o", "time=", "-o", "comm="], capture_output=True, text=True).stdout
    used: dict[str, float] = {}
    for line in listed.splitlines():
        spent, _, program = line.strip().partition(" ")
        name = program.strip().rsplit("/", 1)[-1]
        used[name] = used.get(name, 0.0) + seconds(spent)
    print("Seconds of work since the Mac started, by the programs still running:")
    for name, spent in sorted(used.items(), key=lambda one: -one[1])[:20]:
        print(f"{spent:8.1f}  {name}")


if __name__ == "__main__":
    names() if "--names" in sys.argv[1:] else who_worked()

"""What Outlook is on this computer, found without going near anyone's mail.

This runs before the person has agreed to anything, so it only looks at the computer: whether classic Outlook and
the new Outlook are installed, which one opens, whether classic Outlook is open and was ever set up, and whether an
IT policy stops programs from copying mail out of it. It never connects to Outlook, never starts it (or any other
program), and reads no mail, folder name, profile name or address: Outlook's profiles are only counted.

It reads Windows' own settings (opened for reading only), whether two files are there, and the list of running
programs. What can't be read is "not known", never an error: ``look`` always answers.
"""

from __future__ import annotations

import ntpath
import os
import re
import sys
from dataclasses import dataclass

CLASSIC_EXE, NEW_EXE = "outlook.exe", "olk.exe"
_APP_PATHS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\OUTLOOK.EXE"
# Where Microsoft says classic Outlook is, for a computer whose list of programs lost its line.
_USUAL_PLACES = (
    r"%ProgramW6432%\Microsoft Office\root\Office16\OUTLOOK.EXE",
    r"%ProgramFiles%\Microsoft Office\root\Office16\OUTLOOK.EXE",
    r"%ProgramFiles(x86)%\Microsoft Office\root\Office16\OUTLOOK.EXE",
)
_NEW_ALIAS = r"%LOCALAPPDATA%\Microsoft\WindowsApps\olk.exe"
_NEW_PACKAGE = "Microsoft.OutlookForWindows_8wekyb3d8bbwe"
_PREFERENCES = r"Software\Microsoft\Office\16.0\Outlook\Preferences"
_PROFILES = r"Software\Microsoft\Office\{}\Outlook\Profiles"
_OLD_PROFILES = r"Software\Microsoft\Windows NT\CurrentVersion\Windows Messaging Subsystem\Profiles"  # Outlook 2010 and older
_VERSIONS = ("16.0", "15.0", "14.0")  # 16.0 is Outlook 2016 and every one since, 15.0 is 2013, 14.0 is 2010
# IT's Outlook settings: the ones sent from Microsoft 365 come before the ones set on the company's network.
_POLICIES = (r"Software\Policies\Microsoft\Cloud\Office\{}\Outlook\Security", r"Software\Policies\Microsoft\Office\{}\Outlook\Security")
_GUARD = r"SOFTWARE\Microsoft\Office\{}\Outlook\Security"
_BY_POLICY = 3  # AdminSecurityMode: Outlook follows IT's settings below; with any other value it ignores them
_DENY = 0  # PromptOOMSaveAs: refuse without asking (1 asks the person, 2 allows)
_NEVER_WARN = 2  # ObjectModelGuard: Outlook's guard against other programs is off
_NOT_THERE = (2, 3)  # Windows' numbers for "no such file" and "no such path"

BLOCKED = "Your company's Outlook settings stop other programs from copying mail out of Outlook."


@dataclass(frozen=True)
class Found:
    windows: bool
    classic: bool  # classic Outlook is installed
    new: bool  # the new Outlook is installed
    uses_new: bool  # classic is installed but its "New Outlook" switch is on, so opening Outlook opens the new one
    running: bool  # classic Outlook is open now, for the person signed in to Windows here
    set_up: bool | None  # classic has a mail profile (someone set it up once); None: can't be told
    blocked: str  # "", or one plain sentence: an IT policy stops programs from copying mail out of Outlook


def look() -> Found:
    """What is on this computer just now. Never raises; anything that can't be read counts as not known."""
    if sys.platform != "win32":
        return Found(False, False, False, False, False, None, "")
    exe = _quietly(_classic_exe, "")
    running = _quietly(_classic_running, False)
    classic = bool(exe) or running
    if not classic:
        return Found(True, False, _quietly(_new_installed, False), False, False, None, "")
    version = _version(exe)
    set_up = _quietly(lambda: _set_up(version), None)
    if running and set_up is False:
        set_up = None  # open at its first-time questions, or set up some way not known here
    return Found(
        windows=True,
        classic=True,
        new=_quietly(_new_installed, False),
        uses_new=_quietly(lambda: _value("HKEY_CURRENT_USER", _PREFERENCES, "UseNewOutlook") == 1, False),
        running=running,
        set_up=set_up,
        blocked=_quietly(lambda: BLOCKED if _denied(version) else "", ""),
    )


def say(found: Found) -> tuple[str, str]:
    """(what was found, what to do about it or ""), each one plain sentence."""
    if not found.windows:
        return "CloseDesk can read Outlook directly only on Windows.", "Save messages into the drop folder instead."
    if not found.classic:
        instead = "Install classic Outlook and sign in to it, or save messages into the drop folder instead."
        if found.new:
            return "This computer has only the new Outlook, which other programs can't read mail from.", instead
        return "CloseDesk didn't find classic Outlook on this computer.", instead
    if found.blocked:
        return found.blocked, "Ask your IT team to allow it, or save messages into the drop folder instead."
    if found.running:
        return "Classic Outlook is open on this computer.", ""
    if found.uses_new:
        return (
            "Classic Outlook is on this computer, but Outlook is set to open the new one, which CloseDesk can't read.",
            "In the new Outlook, turn off the New Outlook switch at the top right and choose Switch back to classic "
            "Outlook; if there is no switch, open Outlook (classic) from the Start menu.",
        )
    if found.set_up is False:
        return "Classic Outlook is on this computer, but it hasn't been set up yet.", "Open Outlook (classic) from the Start menu and sign in to your email."
    return "Classic Outlook is on this computer, but it isn't open.", "Open Outlook (classic) from the Start menu."


def _quietly(ask, otherwise):
    try:
        return ask()
    except Exception:  # a setting or file Windows won't show: not known
        return otherwise


# Classic Outlook ---------------------------------------------------------------------------------------


def _classic_exe() -> str:
    """Classic Outlook's program file, or "": where Windows has it listed (for everyone or for this person, by 32-bit
    or 64-bit Office), else where Microsoft puts it. A line left behind by an Outlook that was removed doesn't count."""
    listed = [
        _quietly(lambda h=hive, b=bits: _value(h, _APP_PATHS, "", b), None)
        for hive in ("HKEY_LOCAL_MACHINE", "HKEY_CURRENT_USER") for bits in (64, 32)
    ]
    for place in (*listed, *_USUAL_PLACES):
        path = ntpath.expandvars(str(place or "").strip().strip('"'))
        if path and not path.lower().endswith(".exe"):
            path += ".exe"  # Windows lets the ending be left out here
        if ntpath.basename(path).lower() == CLASSIC_EXE and "%" not in path and _there(path):
            return path
    return ""


def _version(exe: str) -> str:
    """Office's number for this Outlook, from its folder ("...\\Office16\\OUTLOOK.EXE" is 16.0), or ""."""
    folder = re.search(r"\\office(\d\d)\\outlook\.exe$", exe, re.IGNORECASE)
    return f"{folder[1]}.0" if folder else ""


def _there(path: str) -> bool:
    """Whether a file is there. One Windows won't let this person look at is there. The file itself is asked about,
    not what it points to: the new Outlook's is a pointer that can't be followed."""
    try:
        os.lstat(path)
    except OSError as exc:
        return isinstance(exc, PermissionError)
    return True


def _set_up(version: str) -> bool | None:
    """Whether this Outlook has a profile. False only when it is known to have none: every place was read, and no
    other version of Outlook left one that this one might take over."""
    own = _count(_PROFILES.format(version)) if version else 0
    if own:
        return True
    others = [_count(_PROFILES.format(other)) for other in _VERSIONS if other != version] + [_count(_OLD_PROFILES)]
    if version not in ("16.0", "15.0") or any(others):
        return None
    return False


def _denied(version: str) -> bool:
    """Whether IT set Outlook to refuse, without asking, a program that saves a copy of a message, which is how
    CloseDesk reads mail. A setting that makes Outlook ask first isn't a refusal, and one about addresses isn't
    counted: CloseDesk asks Outlook for none."""
    if not version:
        return False

    def policy(name: str):
        for place in _POLICIES:
            value = _value("HKEY_CURRENT_USER", place.format(version), name)
            if value is not None:
                return value
        return None

    if policy("AdminSecurityMode") != _BY_POLICY or policy("PromptOOMSaveAs") != _DENY:
        return False
    # With Outlook's guard switched off altogether, it isn't sure to refuse: not said to be blocked.
    guards = [policy("ObjectModelGuard"), *(_value("HKEY_LOCAL_MACHINE", _GUARD.format(version), "ObjectModelGuard", bits) for bits in (64, 32))]
    return _NEVER_WARN not in guards


# The new Outlook ---------------------------------------------------------------------------------------


def _new_installed() -> bool:
    alias = ntpath.expandvars(_NEW_ALIAS)
    return ("%" not in alias and _there(alias)) or _package_installed(_NEW_PACKAGE)


def _package_installed(family: str) -> bool:
    """Whether this person has a Windows app, asked of Windows by the app's name."""
    import ctypes
    from ctypes import wintypes

    ask = ctypes.WinDLL("kernel32").GetPackagesByPackageFamily
    ask.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
    ask.restype = wintypes.LONG
    count, length = ctypes.c_uint32(0), ctypes.c_uint32(0)
    ask(family, ctypes.byref(count), None, ctypes.byref(length), None)  # with no room given, it only counts
    return count.value > 0


# Windows' settings and running programs ----------------------------------------------------------------


def _open(hive: str, path: str, bits: int = 0):
    """One of Windows' settings folders, for reading only; None when it isn't there. ``bits``: the settings of 64-bit
    or of 32-bit programs, which Windows keeps apart."""
    import winreg

    view = {64: winreg.KEY_WOW64_64KEY, 32: winreg.KEY_WOW64_32KEY}.get(bits, 0)
    try:
        return winreg.OpenKey(getattr(winreg, hive), path, 0, winreg.KEY_READ | view)
    except OSError as exc:
        if _missing(exc):
            return None
        raise


def _value(hive: str, path: str, name: str, bits: int = 0):
    """One setting, or None when it isn't there. Raises when Windows won't show it."""
    import winreg

    key = _open(hive, path, bits)
    if key is None:
        return None
    with key:
        try:
            return winreg.QueryValueEx(key, name)[0]
        except OSError as exc:
            if _missing(exc):
                return None
            raise


def _count(path: str) -> int:
    """How many folders are in one of this person's settings folders: their names aren't read."""
    import winreg

    key = _open("HKEY_CURRENT_USER", path)
    if key is None:
        return 0
    with key:
        return int(winreg.QueryInfoKey(key)[0])


def _missing(exc: OSError) -> bool:
    return isinstance(exc, FileNotFoundError) or getattr(exc, "winerror", None) in _NOT_THERE


def _classic_running() -> bool:
    return CLASSIC_EXE in {name.lower() for name in _programs()}


def _programs() -> list[str]:
    """The file names of the programs running for the person signed in here. On a computer several people are signed
    in to, the others' are left out: their Outlook isn't this person's."""
    import ctypes
    from ctypes import wintypes

    class _Program(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
            ("module", wintypes.DWORD), ("threads", wintypes.DWORD), ("parent", wintypes.DWORD), ("priority", wintypes.LONG),
            ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for step in (kernel32.Process32FirstW, kernel32.Process32NextW):
        step.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Program)]
        step.restype = wintypes.BOOL
    kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    def session(pid: int) -> int | None:
        number = wintypes.DWORD()
        return number.value if kernel32.ProcessIdToSessionId(pid, ctypes.byref(number)) else None

    listing = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # the running programs
    if listing in (None, ctypes.c_void_p(-1).value):
        return []
    names = []
    try:
        mine = session(os.getpid())
        program = _Program()
        program.size = ctypes.sizeof(_Program)
        more = kernel32.Process32FirstW(listing, ctypes.byref(program))
        while more:
            if program.name.lower() == CLASSIC_EXE and session(program.pid) == mine:
                names.append(program.name)
            more = kernel32.Process32NextW(listing, ctypes.byref(program))
    finally:
        kernel32.CloseHandle(listing)
    return names

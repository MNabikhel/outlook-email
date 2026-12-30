#!/bin/bash
# Double-click (macOS) or run ./CloseDesk.command (Linux): read the drop folder, let the local model read,
# write today's digest, and open the dashboard.
#
# The first run sets everything up, and every start checks the set-up and puts right what isn't (after an
# update, a moved or replaced folder, a Python that went away).
#
# Python 3.11 or newer is the one thing CloseDesk needs on the computer. The Python that is there is used; none
# is ever installed unasked. Where there is none, CloseDesk says so and how to get it.
#
#   CloseDesk.command               start CloseDesk
#   CloseDesk.command --check       say what is and isn't in order, without starting it
#   CloseDesk.command --update      fetch the newest CloseDesk (mail and settings are kept)
#   CloseDesk.command --shortcut    put CloseDesk in Applications again (it opens CloseDesk in a window of its own)
#   CloseDesk.command --get-python  only when asked: download a Python for CloseDesk alone into your user
#                                   folder (no admin rights; nothing is installed on the computer), and use it
cd "$(dirname "$0")" || exit 1
OS="$(uname -s)"

# Where --get-python keeps the one tool it downloads (uv, which fetches Python): in your own folder.
if [ "$OS" = "Darwin" ]; then
  TOOLS="$HOME/Library/Application Support/CloseDesk"
else
  TOOLS="${XDG_DATA_HOME:-$HOME/.local/share}/CloseDesk"
fi
UV=""

finish() {
  # Keep the window open so the message can be read (when there is a window).
  if [ -t 0 ]; then read -r -p "Press Enter to close. " _; fi
  exit "${1:-1}"
}

# This file alone (opened inside the downloaded ZIP, or moved out of its folder): said, with what to do. An older
# CloseDesk's update, stopped half way, can have left no scripts here either: they go back from .previous, with the word
# on which version this is, so that the update isn't taken for done.
if [ ! -f scripts/launch.py ] && [ -f .previous/scripts/launch.py ]; then
  mkdir -p scripts && cp -R .previous/scripts/. scripts/
  if [ -f .previous/.git_archival.txt ]; then cp .previous/.git_archival.txt .git_archival.txt; fi
fi
if [ ! -f scripts/launch.py ]; then
  echo
  echo "CloseDesk's other files aren't beside this one."
  echo "If you opened it inside the ZIP it was downloaded in: extract the ZIP first (on a Mac, double-click it), then open"
  echo "CloseDesk from the extracted folder. If you moved this file, put it back in CloseDesk's folder."
  echo
  finish 1
fi

# macOS marks a download from the internet, and then wants an administrator to approve each double-click.
# Only once this is known to be CloseDesk's own folder. These files are yours: taking the mark off needs no rights, and the asking stops.
if [ "$OS" = "Darwin" ] && xattr -p com.apple.quarantine CloseDesk.command >/dev/null 2>&1; then
  xattr -dr com.apple.quarantine . 2>/dev/null || true
fi

python_ok() {
  "$1" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1
}

# A Python 3.11 or newer already on this computer: prints its path.
find_python() {
  local dirs="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin"
  local name found
  if [ -n "$CLOSEDESK_PYTHON" ] && python_ok "$CLOSEDESK_PYTHON"; then
    echo "$CLOSEDESK_PYTHON"
    return 0
  fi
  for name in python3.12 python3.11 python3.13 python3.14 python3 python; do
    found="$(PATH="$dirs" command -v "$name" 2>/dev/null)" || continue
    [ -n "$found" ] || continue
    # macOS keeps a stand-in at /usr/bin/python3. Without Apple's developer tools, running it only opens a
    # window asking an administrator to install them, so it is never run unless they are there.
    if [ "$OS" = "Darwin" ] && [ "${found#/usr/bin/}" != "$found" ] && ! xcode-select -p >/dev/null 2>&1; then
      continue
    fi
    if python_ok "$found"; then
      echo "$found"
      return 0
    fi
  done
  return 1
}

# uv: already installed, already fetched, or fetched now from its GitHub releases (one file, no installer).
get_uv() {
  UV="$(command -v uv 2>/dev/null)"
  [ -n "$UV" ] && return 0
  UV="$TOOLS/uv"
  [ -x "$UV" ] && return 0
  command -v curl >/dev/null 2>&1 || { UV=""; return 1; }
  local asset tmp
  case "$OS-$(uname -m)" in
    Darwin-arm64) asset=uv-aarch64-apple-darwin ;;
    Darwin-x86_64) asset=uv-x86_64-apple-darwin ;;
    Linux-x86_64) asset=uv-x86_64-unknown-linux-gnu ;;
    Linux-aarch64 | Linux-arm64) asset=uv-aarch64-unknown-linux-gnu ;;
    *) UV=""; return 1 ;;
  esac
  tmp="$(mktemp -d)" || { UV=""; return 1; }
  if curl -fsSL --retry 2 -o "$tmp/uv.tar.gz" "${CLOSEDESK_UV_URL:-https://github.com/astral-sh/uv/releases/latest/download}/$asset.tar.gz" 2>/dev/null \
    && tar -xzf "$tmp/uv.tar.gz" -C "$tmp" 2>/dev/null && [ -f "$tmp/$asset/uv" ]; then
    mkdir -p "$TOOLS" && mv "$tmp/$asset/uv" "$UV" && chmod +x "$UV"
  fi
  rm -rf "$tmp"
  [ -x "$UV" ] || { UV=""; return 1; }
}

# --get-python: a Python for CloseDesk alone, in your user folder. Nothing is installed on the computer and no
# rights are asked. Never done unasked.
managed_environment() {
  # The computer's own certificates, so a company proxy's is trusted as it is by the browser.
  UV_SYSTEM_CERTS=1 UV_NATIVE_TLS=1 UV_PYTHON_PREFERENCE=only-managed \
    "$UV" venv --quiet --seed --python 3.12 "$1" >/dev/null 2>&1
  [ -x "$1/bin/python" ] && python_ok "$1/bin/python"
}

make_managed() {
  local tmp made
  # The environment there is isn't replaced under a CloseDesk that runs from it.
  if [ -x .venv/bin/python ]; then
    .venv/bin/python -c 'import sys; from controller_inbox import doctor; sys.exit(3 if doctor.open_here() else 0)' >/dev/null 2>&1
    if [ $? -eq 3 ]; then return 3; fi
  fi
  get_uv || return 1
  echo "Downloading a Python for CloseDesk into your user folder (no admin rights needed). This takes a minute..."
  # One elsewhere first: it fetches all that is needed, so a download that fails leaves the environment there is.
  tmp="$(mktemp -d)" || return 1
  managed_environment "$tmp/venv"
  made=$?
  # Another person's set-up isn't replaced, even when asked for a Python.
  if [ "$made" -eq 0 ]; then
    "$tmp/venv/bin/python" scripts/launch.py --whose-environment
    if [ $? -eq 78 ]; then made=4; fi
  fi
  rm -rf "$tmp"
  if [ "$made" -eq 4 ]; then return 4; fi
  [ "$made" -eq 0 ] || return 1
  # The one there is steps aside until the new one is made (a full disk can stop it), and comes back if it isn't.
  rm -rf .venv-before
  if [ -d .venv ]; then mv .venv .venv-before || return 1; fi
  if managed_environment .venv; then
    rm -rf .venv-before
    return 0
  fi
  rm -rf .venv
  if [ -d .venv-before ]; then mv .venv-before .venv; fi
  return 1
}

# --get-python is for this script, not for CloseDesk: taken out of what is passed on.
get_python=""
args=()
for arg in "$@"; do
  if [ "$arg" = "--get-python" ]; then get_python=1; else args+=("$arg"); fi
done

no_python() {
  echo
  echo "CloseDesk needs Python 3.11 or newer (3.12 is the best choice), and this computer has none it can use."
  echo
  echo "Install Python from https://www.python.org/downloads/release/python-31210/ and open CloseDesk again."
  if [ "$OS" = "Darwin" ]; then echo "(On a Mac, Python's installer asks for an administrator's password.)"; fi
  # No window to answer in: nothing is asked, and nothing is downloaded.
  [ -t 0 ] || finish 1
  echo
  echo "If you can't install it, CloseDesk can download a copy of Python for itself into your own folder instead,"
  echo "with nothing installed on the computer. For that, type Y and press Enter. To close, just press Enter."
  local answer=""
  read -r answer
  case "$answer" in
    y | Y | yes | Yes | YES) exec bash "$PWD/CloseDesk.command" --get-python ${args[@]+"${args[@]}"} ;;
  esac
  exit 1
}

# A --get-python closed half way left the set-up there was beside its own: it goes back.
if [ ! -x .venv/bin/python ] && [ -x .venv-before/bin/python ]; then
  rm -rf .venv
  mv .venv-before .venv
fi

tries=0
while [ "$tries" -lt 3 ]; do
  tries=$((tries + 1))
  if [ -n "$get_python" ]; then
    # Asked for: the environment is made again, with the downloaded Python.
    make_managed
    made_it=$?
    if [ "$made_it" -eq 4 ]; then finish 1; fi             # launch.py said whose set-up it is
    if [ "$made_it" -eq 3 ]; then
      echo
      echo "Close CloseDesk first: it is open, and its set-up can't be replaced meanwhile."
      echo "Nothing was changed."
      finish 1
    fi
    if [ "$made_it" -ne 0 ]; then
      echo
      echo "The download didn't work. Check the internet connection, and that the disk isn't full, then try again."
      echo "Nothing was changed."
      finish 1
    fi
    PY=.venv/bin/python
  elif [ -x .venv/bin/python ] && python_ok .venv/bin/python; then
    PY=.venv/bin/python
  else
    # No environment, or one whose Python is gone (it was removed, upgraded, or made on another computer).
    PY="$(find_python)" || no_python
    if [ -d .venv ]; then
      # In a folder two people can write in, it can be the other one's, whose Python this one can't run.
      "$PY" scripts/launch.py --whose-environment
      if [ $? -eq 78 ]; then finish 1; fi
      export CLOSEDESK_AGAIN=1
    fi
    rm -rf .venv 2>/dev/null
  fi
  [ -n "$UV" ] && export CLOSEDESK_UV="$UV"
  "$PY" scripts/launch.py ${args[@]+"${args[@]}"}
  code=$?
  case "$code" in
    0 | 130) exit 0 ;;
    76) export CLOSEDESK_REBUILT=1; rm -rf .venv 2>/dev/null ;;        # launch.py: the environment is beyond repair, make it again
    75)
      # Settings' Update button: fetch the newest CloseDesk (mail and settings are kept), then start the new one.
      # The update replaces this file too, so the new file is started in this one's place rather than read on.
      # Without --get-python: the environment is there now, and stays.
      [ -x .venv/bin/python ] && PY=.venv/bin/python
      # The page that asked for the update is still open, and reloads itself: no second one is opened. (Said before
      # the update too: one that finds another update running, CloseDesk-Update's, waits for it.)
      export CLOSEDESK_REOPEN=1
      echo
      if ! "$PY" scripts/launch.py --update; then
        echo
        echo "CloseDesk starts again now. The message above says what didn't go as it should."
      fi
      exec bash "$PWD/CloseDesk.command" ${args[@]+"${args[@]}"}
      ;;
    77) finish "$code" ;;                                   # launch.py: an update runs in this folder now (said above)
    79) echo; echo "CloseDesk stopped. The message above says what to do."; finish 1 ;;  # launch.py: an update wouldn't help
    *)
      echo
      echo "CloseDesk stopped. The message above says why."
      # Not where the folder takes no files (said above): an update couldn't write there either.
      if [ "${#args[@]}" -eq 0 ] && [ -w . ]; then
        echo "If opening it again doesn't help, double-click CloseDesk-Update.command in this folder: it gets the newest"
        echo "version, and your mail and settings are kept."
      fi
      finish "$code"
      ;;
  esac
done
echo "CloseDesk couldn't finish setting up. Double-click CloseDesk-Update.command in this folder, then open CloseDesk again."
finish 1

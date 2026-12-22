#!/bin/bash
# Double-click to update CloseDesk to the newest version. Your mail and settings are kept, and the files it
# replaces are put in .previous. Then double-click CloseDesk as usual.
cd "$(dirname "$0")" || exit 1
if [ ! -f CloseDesk.command ]; then
  echo "CloseDesk's other files aren't beside this one."
  echo "If you opened it inside the ZIP it was downloaded in: extract the ZIP first (on a Mac, double-click it), then open"
  echo "it from the extracted folder. If you moved this file, put it back in CloseDesk's folder."
  if [ -t 0 ]; then read -r -p "Press Enter to close. " _; fi
  exit 1
fi
bash ./CloseDesk.command --update
code=$?
# CloseDesk.command has already asked when it stopped on a problem.
if [ "$code" -eq 0 ] && [ -t 0 ]; then read -r -p "Press Enter to close. " _; fi
exit "$code"

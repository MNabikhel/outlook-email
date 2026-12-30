---
name: verify
description: Check a CloseDesk change end to end, as the person using it would meet it. Use after any change to the app, its pages, the launchers or the reading of mail, before a commit or a pull request, and when asked whether something works.
---

# Verify CloseDesk

Tests passing is not enough: open the app and look. Everything here runs on the sample mailbox in a throwaway folder.
Never point a check at a real mailbox, a real `data/` folder or a real Outlook.

## 1. Look at the pages (about a minute)

```bash
python .claude/skills/verify/look.py --shots /some/temporary/folder
```

It opens 34 pages of both views (the workspace at `/app`, the classic pages at `/`) at two window sizes and names
errors in a page's script, pages that don't open or have nothing on them, things cut off at the side and requests to
the internet. A new page is added to the lists at the top of the script. Then
**look at the pictures** of the pages you touched: it can't tell a wrong figure or an ugly page. After a change to
colours or layout run it again with `--dark` (the workspace; the classic pages are light) and with `--large`. `--only bills` keeps it to some pages.

It needs the `browser` extra and a Chromium; `CLOSEDESK_CHROMIUM` names one that is already on the machine.

## 2. Use the thing you changed

Do what the person would do, in a browser, from the first click to the end, and read back what they would read.
Then try to break it: an empty mailbox, a very long name, two windows open, the page reloaded half-way, the model
off, the same button pressed twice. A fault gets a test that fails first.

To drive it by hand, on the sample mailbox:

```bash
export PYTHONPATH=$PWD/src; cd "$(mktemp -d)"     # away from any .env and data folder
export CONTROLLER_INBOX_DATA_DIR=$PWD/data CONTROLLER_INBOX_INBOX_DIR=$PWD/inbox  # mail is dropped into inbox/incoming
export CONTROLLER_INBOX_LLM=false CONTROLLER_INBOX_UPDATE_CHECK=false
python -m controller_inbox demo && python -m controller_inbox serve --port 8791
```

Use the Python CloseDesk is installed in, by its full path, and no other `CONTROLLER_INBOX_` setting.

## 3. Run the tests that fit

| Changed | Run |
| --- | --- |
| Anything | `ruff check src tests scripts`, the nearest test files, then `pytest -m "not browser" -n 4` |
| Pages, their scripts or styles | also `pytest -m browser -n 4`, and `node --check` on each script touched |
| The launchers or `scripts/launch.py` | also `python tests/launcher_smoke.py` |
| Fraud, or anything the model is sent | also `pytest tests/test_held_*.py tests/test_fraud.py tests/test_model_proxy.py` |
| Outlook | also `pytest tests/test_outlook_*.py tests/test_graph_read_only.py` |

## 4. Say what was checked

Name what you ran and what it said. A step that was skipped, or a check that failed, is said too.

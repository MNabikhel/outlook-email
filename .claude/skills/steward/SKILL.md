---
name: steward
description: Take a CloseDesk pull request from open to merged. Use when opening, watching or repairing a pull request here.
---

# Steward a CloseDesk pull request

1. **Before opening it:** the `verify` skill, then `/code-review medium` on the branch. Fix what it proves; say in the
   pull request what changes for the person using CloseDesk.
2. **Watch the checks.** There are 21, on Linux, Windows and macOS: the long ones run in parts, and the whole takes 13
   to 21 minutes, mostly for the Apple Mac, and longer when that has to wait for a computer. The two Mac jobs each run several checks, a step each: the failed step
   says which.
   - A Mac job that says *cancelled* and never started found no free machine: run it again once the whole run has
     finished. That is the only re-run that needs no reason.
   - Any other failure is real until shown otherwise. Read its log, make it happen here, fix it with a test. A test
     that fails now and then has a cause: find it. Never skip, loosen or disable one, and never push an empty commit.
3. **Merge** once all 21 pass on the newest commit and nothing conflicts with `main`, naming that commit in the merge.
   Then say what went in, in plain words.
4. **Ask the owner first** about anything risky: what is held as fraud or let go, what leaves the computer, what is
   deleted, anything touching Outlook, a new dependency.

# Shared brief
CloseDesk (repo REPO, branch swarm-look-and-feel; read CLAUDE.md first) sorts an accountant's Outlook inbox. Its users are accountants, no computer people. Two views, both stay: workspace (/app, src/controller_inbox/static/ui/*.js + ui/app.css + web_api.py) and classic (/, templates/*.html + static/app.js + static/app.css + web.py).
Goal of the team: make it FEEL SMOOTH and LOOK FINISHED. Not a redesign; the owner likes it. Fix by taking away or lining up rather than adding. If a page is good, say so and leave it.
Known already: digest has a heading "Markdown copy"; on a narrow window the fraud warning and meetings push the workspace's Today list below the first screen; classic Settings opens with a tall card beside a mostly empty one; loading the sample mailbox shows no progress in the classic view; "Same bill: close this copy" has no Undo in the classic view; classic pages have no <main> landmark, and the Importance/Category filter selects have no names.
Rules: Outlook only read. Held (possible fraud) mail never reaches the model, previews or downloads. No web fonts, no new dependency, no build step, Python 3.11 syntax. Only made-up names in anything written into the repo; no model/AI names there.
## Tools (T=handover/look-and-feel; python = REPO/.venv/bin/python)
- Servers already up, for LOOKING ONLY (never change data there): empty 8101, one email 8102, sample 8103, hundreds 8104.
- Your own server to click in: `cd <checkout> && PYTHONPATH=src CD_TMP=SCRATCH/tmpdata python $T/serve.py sample|many|one|empty PORT &` (fresh copy each start, up in ~3 s). Use only the port range you are given; stop only your own servers, by process id.
- `python $T/shoot.py OUT [--port sample=PORT] [--states sample,many] [--sizes laptop,desktop,zoom,phone] [--looks light,dark,cb,cbdark,large,larger] [--pages REGEX] [--audit] [--full]` : names are <state>-<page>-<size>-<look>.png; c-* pages are classic, w-* workspace; zoom = 200% on a 1366x768 laptop; phone = 400 px. `python $T/sum.py OUT/audit.json` sums up the audit.
- Pictures already taken: SCRATCH/shots/{before,before-states,before-looks,before-zoom}. Open them with Read.
- Browser scripts: Playwright python with chromium.launch(executable_path="/opt/pw-browsers/chromium"). Never "playwright install".
- The computer has 4 cores shared by all helpers: keep any one command to about a minute, at most 3 browser pages at a time.
- API calls by hand need the header X-CloseDesk: 1.

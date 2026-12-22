"""dump.py CODE WORK OUT: every table and the main pages' JSON and HTML, ids and clock times taken out."""
import os, re, sqlite3, sys
from pathlib import Path
code, work, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
sys.path.insert(0, str(code / "src")); os.chdir(work)
os.environ.update(CONTROLLER_INBOX_LLM="false", CONTROLLER_INBOX_TIMEZONE="America/Los_Angeles")
from controller_inbox.config import Settings
from controller_inbox.store import Store
from controller_inbox.web import create_app
from fastapi.testclient import TestClient
s = Settings(); store = Store(s.db_path); seen = {}
def clean(t):
    t = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}", lambda m: seen.setdefault(m[0], f"id{len(seen)}"), str(t))
    t = re.sub(re.escape(str(work.parent)) + r'/[\w-]+', 'WORK', t).replace(str(code), 'CODE')
    t = re.sub(r"\?v=\w+", "?v=", t)
    return re.sub(r"2026-12-2[2345]T\d\d:\d\d:\d\d\.\d+[+-]\d\d:\d\d", "CLOCK", t)
out.mkdir(parents=True, exist_ok=True)
def tables(name):
    con = sqlite3.connect(s.db_path); lines = []
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT IN ('bills_word', 'held_word', 'mail_from') ORDER BY name").fetchall():
        cols = [c[1] for c in con.execute(f"PRAGMA table_info({t})")]
        for row in con.execute(f"SELECT * FROM {t}" + (" WHERE key != 'statements_checked'" if t == "sync_state" else "") + (" ORDER BY rowid" if t != 'sync_state' else " ORDER BY 1")).fetchall():
            lines.append(t + "|" + "|".join(f"{c}={v!r}" for c, v in zip(cols, row)))
    (out / name).write_text(clean("\n".join(lines)))
tables("0_tables.txt")
client = TestClient(create_app(s, store), base_url="http://127.0.0.1:8787")
H = {"X-CloseDesk": "1", "Sec-Fetch-Site": "same-origin", "Origin": "http://127.0.0.1:8787"}
ids = [r[0] for r in sqlite3.connect(s.db_path).execute("SELECT id FROM emails ORDER BY id")]
some = ids[:: max(1, len(ids) // 40)]
urls = ["/api/focus", "/api/state", "/api/bills", "/api/tasks", "/api/tasks?status=all", "/api/fraud", "/api/coding", "/api/coding?status=all", "/api/later", "/api/digest",
        "/", "/?all=1", "/bills", "/bills.csv", "/actions", "/fraud", "/coding", "/attachments", "/inbox", "/inbox?q=invoice", "/inbox?q=electric", "/digest", "/later", "/export/actions.csv", "/fraud/log.csv", "/api/calendar?start=2026-12-01&end=2027-01-15",
        *[f"/api/mail?folder={f}&offset={o}&only={x}" for f in ("important", "informational", "reference") for o in (0, 200) for x in ("", "files")],
        "/api/mail?limit=500", "/api/mail?q=invoice", "/api/mail?q=hold+payment", "/api/mail?q=ele&order=starts", "/api/mail?q=INV-", "/api/mail?flag=fraud_risk",
        "/folder/important", "/folder/informational", "/folder/reference",
        *[f"/api/mail/{i}" for i in some], *[f"/inbox/{i}" for i in some], *[f"/api/trace/{i}" for i in some[:10]],
        *[f"/api/mail/{i}/files/1" for i in some], *[f"/api/mail/{i}/files/1/sheet" for i in some[::3]]]
from urllib.parse import quote
codes = {}
for n, u in enumerate(urls):
    r = client.get(u, headers=H); codes[r.status_code] = codes.get(r.status_code, 0) + 1
    t = clean(r.text)
    t = re.sub(r'"generated_at":"[^"]*"|"run":"\w+"|"version":"\w{12}"|"whose":\{[^}]*\}', "", t)
    t = re.sub(r"Written at [\d:apm]+", "", t)
    (out / f"{n+1:03d}{re.sub(r'[^A-Za-z0-9]+', '_', u)[:60]}.txt").write_text(f"{u} {r.status_code}\n{t}")
tables("9_tables_after.txt")
print(out.name, codes, "same ids in", len(ids), "emails")

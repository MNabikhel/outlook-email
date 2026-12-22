"""read.py CODE MAIL WORK [PROFILE]: read a folder of made-up mail with the CloseDesk in CODE, into WORK."""
import cProfile, os, pstats, shutil, sys, time
from datetime import datetime, timezone
from pathlib import Path
code, mail, work = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
sys.path.insert(0, str(code / "src"))
shutil.rmtree(work, ignore_errors=True); work.mkdir(parents=True); os.chdir(work)
os.environ.update(CONTROLLER_INBOX_LLM="false", CONTROLLER_INBOX_TIMEZONE="America/Los_Angeles")
from controller_inbox.config import Settings
from controller_inbox.store import Store
from controller_inbox.folder_mail import ingest_folder
import controller_inbox; assert str(code) in controller_inbox.__file__
s = Settings(); s.ensure_data_dir()
for f in sorted(mail.iterdir()): shutil.copyfile(f, s.inbox_incoming / f.name)
old = time.time() - 1000
for f in s.inbox_incoming.iterdir(): os.utime(f, (old, old))
store = Store(s.db_path); store.set_state("profile", "finance")
report = {}
t, c = time.perf_counter(), time.process_time()
p = cProfile.Profile() if len(sys.argv) > 4 else None
if p: p.enable()
with store.kept_open(): ingest_folder(store, s, now=datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc), report=report)
if p: p.disable(); p.dump_stats(sys.argv[4])
t, c = time.perf_counter() - t, time.process_time() - c
n = report["read"] + report["already_read"]
print(f"{mail.name}: {n} read ({report['already_read']} already), {len(report['failed'])} failed, {t:.1f}s, {1000*t/max(n,1):.1f} ms each, cpu {1000*c/max(n,1):.1f} ms", flush=True)

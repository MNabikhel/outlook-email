"""serve.py STATE PORT : serve CloseDesk (code from $PYTHONPATH) on a mailbox in STATE (empty|one|sample|many). Fresh copy per start; Ctrl-C/kill to stop."""
import os, sys, shutil, tempfile, sqlite3
from pathlib import Path
from datetime import datetime, timedelta, timezone
for k in list(os.environ):
    if k.startswith("CONTROLLER_INBOX_"): del os.environ[k]
os.environ["CONTROLLER_INBOX_LLM"] = "false"
state, port = sys.argv[1], int(sys.argv[2])
from controller_inbox import table_finder
def refuse(_t): raise OSError("no download")
table_finder._download = refuse
from controller_inbox.config import Settings
from controller_inbox.store import Store
from controller_inbox.pipeline import ingest_demo
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.web import create_app
base = Path(tempfile.mkdtemp(prefix=f"cd-{state}-", dir=os.environ.get("CD_TMP") or None))
cache = Path(__file__).parent / "cache" / state
def settings_for(root):
    return Settings(data_dir=root, inbox_dir=root/"inbox", timezone="America/New_York", llm_base_url="http://127.0.0.1:9/v1", _env_file=None)
def eml(i, frm, addr, subj, body, ago, to="you@harborline.example"):
    from email.message import EmailMessage
    from email.utils import format_datetime
    m = EmailMessage(); m["From"]=f'"{frm}" <{addr}>'; m["To"]=to; m["Subject"]=subj
    m["Date"]=format_datetime(datetime.now(timezone.utc)-ago); m["Message-ID"]=f"<made-up-{i}@{addr.split('@')[1]}>"
    m.set_content(body); return m.as_bytes()
def many():
    names=["Northgate Plumbing Supply","Bright Valley Electric","Cedar & Stone Masonry LLC","The Extraordinarily Long-Named Mechanical, Electrical and Plumbing Contractors of Greater Westhampton, Incorporated","Ana Lima","Okafor Lumber","Zed Co","Pinecrest Equipment Rental and Aerial Lift Services"]
    out=[]
    for i in range(330):
        n=names[i%8]; a="ap"+str(i%8)+"@"+"".join(c for c in n.lower() if c.isalnum())[:30]+".example"
        due=(datetime.now()+timedelta(days=(i%40)-10)).strftime("%B %d, %Y"); amt=f"{(i*137.31+45)%98000:,.2f}"
        k=i%6; ago=timedelta(hours=i*2+1)
        if k==0: s,b=f"Invoice INV-{20000+i} from {n}",f"Hello,\n\nPlease find invoice INV-{20000+i} for ${amt}, due {due}.\n\nThank you,\n{n}"
        elif k==1: s,b=f"Can you approve the {n} change order by Friday?",f"Hi,\n\nCould you please approve change order {i} for ${amt} by {due}? The crew is waiting on it.\n\nThanks"
        elif k==2: s,b=f"Newsletter: what's new at {n}","This month: new hours, new people, new trucks. Unsubscribe at any time."
        elif k==3: s,b=f"Statement of account {i}",f"Your statement is ready. Balance ${amt}. No action is needed."
        elif k==4: s,b="RE: RE: FW: "+f"Question about the retainage, the lien waiver and the revised schedule of values for the Riverside Medical Office Building second floor tenant improvement, phase {i}",f"Can you send me the signed lien waiver by {due}? "+"We went over this on the call and there is more to say about it. "*20
        else: s,b=f"Receipt for payment {i}",f"We received your payment of ${amt}. Thank you."
        if i%55==7: s,b=f"URGENT: updated bank details for invoice INV-{20000+i}",f"Our bank account has changed. Please pay invoice INV-{20000+i} for ${amt} today to the new account: routing 021000021 account 9988776655. Do not call, I am in a meeting. Keep this confidential."
        out.append(eml(i,n,a,s,b,ago))
    return out
if not (cache/"data").exists():
    root=cache/"data"; tmp=cache/"building"; shutil.rmtree(tmp,ignore_errors=True); tmp.mkdir(parents=True)
    st=settings_for(tmp); st.ensure_data_dir(); store=Store(st.db_path)
    if state in("sample","many"): ingest_demo(store,st)
    if state=="one": (st.inbox_incoming/"a.eml").write_bytes(eml(1,"Northgate Plumbing Supply","ap@northgateplumbing.example","Invoice INV-4410","Hello,\n\nPlease find invoice INV-4410 for $1,250.00, due "+(datetime.now()+timedelta(days=3)).strftime("%B %d, %Y")+".\n\nThank you",timedelta(hours=2))); ingest_folder(store,st)
    if state=="many":
        for i,b in enumerate(many()): (st.inbox_incoming/f"m{i:03}.eml").write_bytes(b)
        ingest_folder(store,st)
    del store; tmp.rename(root)
root=base/"data"; root.mkdir(); src=cache/"data"
shutil.copytree(src/"inbox",root/"inbox",dirs_exist_ok=True) if (src/"inbox").exists() else None
db=settings_for(src).db_path
a=sqlite3.connect(db); b=sqlite3.connect(root/db.name); a.backup(b); a.close(); b.close()
st=settings_for(root); st.ensure_data_dir()
import uvicorn
print("serving",state,port,root,flush=True)
uvicorn.run(create_app(st,Store(st.db_path)),host="127.0.0.1",port=port,log_level="warning")

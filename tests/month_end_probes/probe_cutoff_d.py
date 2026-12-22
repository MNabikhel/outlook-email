# ruff: noqa
# Unfinished: tries at breaking the Month-end page. Run one by name: PYTHONPATH=tests:src pytest -s <this file>
import sys; sys.path.insert(0,'tests')
from test_month_end import *
from probe_c import show, inv, H, B, P, D31
from controller_inbox import later
MIKE=("Mike Reyes","mike.reyes@horizongoods.example"); PAT=("Pat Lee","pat.lee@horizongoods.example"); PM=("Joe Park","joe.park@otherco.example")
def tasks(store):
    for a,e in store.list_actions(status=None): print("  TASK",e.id,e.category.value,a.source,a.status.value,"|",a.title)
def at(store,settings,n,t,subject,body,sender,pdf=None,talk=None):
    raw=RawMessage(id=n,subject=subject,sender_name=sender[0],sender_email=sender[1],received_at=datetime.fromisoformat(t),body_text=body,body_preview="",has_attachments=False,attachments=[],internet_message_id=f"<{n}@x>",conversation_id=talk or n,threading={"to":[ME]})
    return process_message(raw,store,settings,now=datetime(2026,12,7,20,tzinfo=timezone.utc))
def test_asks(store,settings,box):
    box("ap","2026-11-05","Approval needed: change order 4","Hi Dana,\n\nPlease approve change order 4 for $12,000.00 by Friday.\n\nThanks,\nPat",PAT)
    box("ap2","2026-11-06","PO 5521 for your approval","Dana,\n\nPlease review and approve PO 5521. Can you also send me the budget?\n\nPat",PAT)
    box("q1","2026-11-07","Question on job 14","Hi Dana,\n\nWhich cost code should I use for the crane?\n\nPat",PAT,talk="t1")
    box("q1b","2026-11-08","RE: Question on job 14","Never mind, I found it. Thanks!\n\nPat",PAT,talk="t1")
    box("q2","2026-11-09","W-9","Hi Dana,\n\nPlease send me your W-9 by Friday.\n\nThanks\nJoe",PM)
    box("q3","2026-11-10","Job cost report","Hi Dana,\n\nCould you send me the job cost report?\n\nPat",PAT,talk="t3")
    box("q3c","2026-11-12","RE: Job cost report","Hi Dana,\n\nJust following up. Could you send me the job cost report?\n\nPat",PAT,talk="t3")
    box("q4","2026-11-13","When will HC-55 be paid?","Hi Dana,\n\nWhen will invoice HC-55 for $800.00 be paid?\n\nThanks",H)
    box("news","2026-11-14","Are you ready for year end?","Join our webinar. Are you ready? Can you afford to miss it? Unsubscribe here.",("CPA News","news@cpanews.example"))
    box("fyi","2026-11-15","Timesheets","Dana, please code these timesheets to job 14 and enter them by Monday.\n\nPat",PAT)
    box("sub","2026-11-16","Please approve invoice HC-60","Dana,\n\nPlease approve the attached invoice for payment.\n\nMike",MIKE,pdf=("HC-60.pdf",inv("HC-60",date_="11/15/2026")))
    box("inv","2026-11-17","Invoice HC-61",B+"\n\nCan you confirm you received this? Which PO should we use?",H,pdf=("HC-61.pdf",inv("HC-61",date_="11/15/2026",due="")))
    box("inv2","2026-11-17","Invoice HC-62","Hi Dana,\n\nInvoice attached. Can you send us your new tax exemption certificate?\n\nThanks",H,pdf=("HC-62.pdf",inv("HC-62",date_="11/15/2026")))
    box("oops","2026-11-18","Out of office","I am out of the office until Monday. Do you need help? Please contact Mike.",PAT)
    at(store,settings,"tzq","2026-12-01T03:30:00+00:00","Budget","Hi Dana,\n\nCan you send me the November budget?\n\nPat",PAT)
    at(store,settings,"tzq2","2026-12-01T05:30:00+00:00","Budget B","Hi Dana,\n\nCan you send me the December budget?\n\nPat",PAT)
    at(store,settings,"tzq0","2026-11-01T03:30:00+00:00","Budget C","Hi Dana,\n\nCan you send me the October budget?\n\nPat",PAT)
    show(store,settings); tasks(store)
def test_bills(store,settings,box):
    box("n1","2026-11-05","Invoice HC-1",B,H,pdf=("HC-1.pdf",inv("HC-1",date_="11/05/2026",total="",due="")))
    box("n2","2026-11-06","Invoice HC-2",B,H,pdf=("HC-2.pdf",inv("HC-2",date_="11/05/2026",due="Due on receipt")))
    box("n3","2026-11-06","Invoice HC-3",B,H,pdf=("HC-3.pdf",inv("HC-3",date_="11/05/2026",due="Terms: Net 30")))
    box("n4","2026-11-07","Invoice HC-4",B,H,pdf=("HC-4.pdf",inv("HC-4",date_="11/05/2026",due="")))
    box("n5","2026-12-05","Corrected invoice HC-4",B,H,pdf=("HC-4c.pdf",inv("HC-4",date_="11/05/2026",title="CORRECTED INVOICE",total="Total due: $950.00")))
    box("n6","2026-11-08","Invoice HC-6",B,H,pdf=("HC-6.pdf",inv("HC-6",date_="11/05/2026")))
    box("h6","2026-12-02","HC-6","Dana,\n\nPlease hold payment on HC-6 until the leak is fixed.\n\nMike",MIKE)
    box("n7","2026-11-08","Invoice HC-7",B,H,pdf=("HC-7.pdf",inv("HC-7",date_="11/05/2026")))
    box("h7","2026-11-12","HC-7","Dana,\n\nPlease hold payment on HC-7 until the leak is fixed.\n\nMike",MIKE)
    box("r7","2026-12-02","RE: HC-7","Dana,\n\nYou can release payment on HC-7 now.\n\nMike",MIKE)
    box("n8","2026-11-09","Invoice HC-8",B,H,pdf=("HC-8.pdf",inv("HC-8",date_="11/05/2026",due="")))
    box("n8b","2026-11-19","Invoice HC-8",B,H,pdf=("HC-8.pdf",inv("HC-8",date_="11/05/2026",due="")))
    box("n8d","2026-12-19","Invoice HC-8 with due date",B,H,pdf=("HC-8x.pdf",inv("HC-8",date_="11/05/2026")))
    box("n9","2026-10-09","Invoice HC-9",B,H,pdf=("HC-9.pdf",inv("HC-9",date_="10/05/2026")))
    box("h9","2026-12-12","HC-9","Dana,\n\nPlease hold payment on HC-9.\n\nMike",MIKE)
    show(store,settings); tasks(store)
    services.mark_done(store,"n1",True); later.put_away(store,"n2","2027-01-05") if hasattr(later,"put_away") else print(dir(later))
def test_ask_word(store,settings,box):
    box("x","2026-11-08","Invoice HC-6",B,H,pdf=("HC-6.pdf",inv("HC-6",date_="11/05/2026")))
    box("hh","2026-11-12","Hold","Dana,\n\nPlease hold the Harbor Cleaning invoice until I talk to them.\n\nMike",MIKE)
    box("hz","2026-11-13","Zeta","Dana,\n\nPlease don't pay Zeta Roofing until we have the lien waiver. Can you confirm?\n\nMike",MIKE)
    show(store,settings); tasks(store)
def test_stmt(store,settings,box):
    S=lambda *rows:["Harbor Cleaning LLC","STATEMENT OF ACCOUNT","Statement date: 11/30/2026",["Invoice","Date","Amount"],*rows,"Total due: $900.00"]
    box("i1","2026-11-04","Invoice HC-21",B,H,pdf=("HC-21.pdf",inv("HC-21",date_="11/03/2026",total="Total due: $450.00")))
    box("s1","2026-11-30","Statement of account November 2026",B,H,pdf=("Statement.pdf",S(["HC-21","11/03/2026","$400.00"],["HC-22","11/17/2026","$500.00"])))
    box("s2","2026-11-30","Statement of account","Please find our statement.",("Zeta","ar@zeta.example"),pdf=("Statement.pdf",["Zeta Inc","STATEMENT OF ACCOUNT","Statement date: 11/30/2026",["Invoice","Date","Amount"],["Z-22","11/17/2026","$500.00"],"Total due: $500.00"]))
    show(store,settings); tasks(store)
    box("i2","2026-12-04","Invoice HC-22",B,H,pdf=("HC-22.pdf",inv("HC-22",date_="11/17/2026",total="Total due: $500.00")))
    box("i3","2026-12-04","Invoice Z-22",B,("Zeta","ar@zeta.example"),pdf=("Z-22.pdf",["Zeta Inc","INVOICE","Invoice number: Z-22","Invoice date: 11/17/2026","Total due: $500.00","Due date: 12/28/2026"]))
    show(store,settings)

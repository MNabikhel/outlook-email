# ruff: noqa
# Unfinished: tries at breaking the Month-end page. Run one by name: PYTHONPATH=tests:src pytest -s <this file>
import sys; sys.path.insert(0,'tests')
from test_month_end import *
from probe_b import run
from controller_inbox import bills
H=("Harbor Cleaning","ar@harborcleaning.example")
D31=date(2026,12,31)
def show(store,settings,month=NOV,today=D31):
    p=month_end.board(store,settings,today,month)
    for k in("late",):
        for r in p[k]: print("  LATE",r["email_id"],r["vendor"],r["number"],r["amount_label"],r["came"],"|",r["why"])
    for g in p["open"]:
        for r in g["rows"]: print("  OPEN",g["label"],"|",r["email_id"],r["vendor"],r["number"],r["amount_label"],r["came"],"|",r["why"])
    for g in bills.board(store,settings,today)["groups"]:
        for b in g["bills"]: print("  BILL",g["label"],"|",b["id"],b["vendor"],b["invoice"],b["pay_app"],b["amount_label"],b["due"],b["counted"],b["note"],b["hold"] and b["hold"]["line"])
    return p
def inv(n,extra=(),total="Total due: $900.00",date_="12/02/2026",due="Due date: 12/30/2026",title="INVOICE"):
    return ["Harbor Cleaning LLC",title,f"Invoice number: {n}",f"Invoice date: {date_}",*extra,["Description","Amount"],["Services","$900.00"],total,*([due] if due else [])]
P="Service period: 11/01/2026 - 11/30/2026"
B="Hello Dana,\n\nPlease find it attached.\n\nThanks,\nHarbor Cleaning"
def test_split(store,settings,box):
    run(store,settings,box,["Service period start: 11/15/2026\nService period end: 12/14/2026","Period start 10/16/2026 Period end 11/15/2026","Service period from: 11/01/2026 to: 11/30/2026","Period from: 10/26/2026\nPeriod to: 11/25/2026","Rental period: from 10/20/2026\nto 11/17/2026","Usage billed for November, 2026 and December, 2026","Service period: Oct 30 - Nov 30","Thank you for your payment for November services"],inv="12/02/2026",due="12/30/2026")
def test_corrected(store,settings,box):
    box("o1","2026-12-02","Invoice HC-1",B,H,pdf=("HC-1.pdf",inv("HC-1",[P])))
    box("o2","2026-12-05","Corrected invoice HC-1",B,H,pdf=("HC-1 corrected.pdf",inv("HC-1",[P],"Total due: $950.00",title="CORRECTED INVOICE")))
    show(store,settings)
def test_corrected_from_nov(store,settings,box):
    box("o1","2026-11-28","Invoice HC-1",B,H,pdf=("HC-1.pdf",inv("HC-1",[P],date_="11/28/2026")))
    box("o2","2026-12-05","Corrected invoice HC-1",B,H,pdf=("HC-1 corrected.pdf",inv("HC-1",[P],"Total due: $950.00",title="CORRECTED INVOICE")))
    show(store,settings)
def test_credit(store,settings,box):
    box("cm","2026-12-03","Credit memo CM-7",B,H,pdf=("CM-7.pdf",["Harbor Cleaning LLC","CREDIT MEMO","Credit memo number: CM-7","Date: 12/02/2026",P,"Credit for missed service","Total credit: ($120.00)"]))
    box("both","2026-12-04","Invoice HC-8 and credit memo CM-8",B,H,pdf=("CM-8.pdf",["Harbor Cleaning LLC","CREDIT NOTE","Invoice number: HC-8","Credit date: 12/02/2026",P,"Total: -$120.00"]))
    box("cn","2026-12-05","Credit for invoice HC-7","Hi Dana,\n\nWe issued a credit of $120.00 on invoice HC-7 for the November services.\n\nThanks",H)
    show(store,settings)
def test_eur(store,settings,box):
    box("e","2026-12-03","Rechnung / Invoice HC-9",B,H,pdf=("HC-9.pdf",["Harbor GmbH","INVOICE","Invoice number: HC-9","Invoice date: 30.11.2026","Service period: 01.11.2026 - 30.11.2026","Total due: EUR 1.250,00","Due date: 30.12.2026"]))
    box("g","2026-12-03","Invoice HC-10",B,H,pdf=("HC-10.pdf",["Harbor Ltd","INVOICE","Invoice number: HC-10","Invoice date: 01/12/2026","Period: 01/11/2026 to 30/11/2026","Total due: \xa31,250.00","Due date: 31/12/2026"]))
    show(store,settings)
def test_paid(store,settings,box):
    box("r","2026-12-03","Receipt for your payment, invoice HC-11",B,H,pdf=("HC-11.pdf",inv("HC-11",[P,"PAID 11/20/2026"],"Amount due: $0.00")))
    box("s","2026-12-04","Statement of account November 2026",B,H,pdf=("Statement.pdf",["Harbor Cleaning LLC","STATEMENT OF ACCOUNT","Statement date: 11/30/2026","Statement period: 11/01/2026 - 11/30/2026",["Invoice","Date","Amount"],["HC-21","11/03/2026","$400.00"],["HC-22","11/17/2026","$500.00"],"Total due: $900.00"]))
    box("q","2026-12-04","Quote for work",B,H,pdf=("Quote.pdf",["Harbor Cleaning LLC","QUOTE","Quote number: Q-5","Quote date: 11/29/2026","Total: $900.00"]))
    show(store,settings)
def test_copy(store,settings,box):
    box("a","2026-11-29","Invoice HC-1",B,H,pdf=("HC-1.pdf",inv("HC-1",[P],date_="11/28/2026")))
    box("b","2026-12-04","FW: Invoice HC-1","fyi",("Mike Reyes","mike.reyes@horizongoods.example"),pdf=("HC-1.pdf",inv("HC-1",[P],date_="11/28/2026")))
    box("c","2026-12-21","Second notice: Invoice HC-1",B,H,pdf=("HC-1b.pdf",inv("HC-1",[P,"SECOND NOTICE"],"Total due: $915.00",date_="11/28/2026")))
    show(store,settings)
def test_body_quote(store,settings,box):
    box("a","2026-12-03","RE: Cleaning","Hi Dana,\n\nInvoice number: HC-3\nInvoice for December cleaning.\nAmount due: $500.00\nDue date: 12/28/2026\n\nFrom: Dana Reed\nSent: Friday, November 27, 2026 9:00 AM\nTo: AR\nSubject: Cleaning\n\nThanks for the November cleaning. Where is the bill for the service period 11/01/2026 - 11/30/2026?",H)
    box("m","2026-12-04","Invoice HC-31 - November 2026 cleaning",B,H,pdf=("HC-31.pdf",inv("HC-31")))
    box("m2","2026-12-04","Invoice HC-32","Hi Dana,\n\nAttached is our invoice for November services.\n\nThanks",H,pdf=("HC-32.pdf",inv("HC-32")))
    show(store,settings)
def test_tz(store,settings,box):
    from controller_inbox.pipeline import process_message
    for n,t in (("z1","2026-12-01T03:30:00+00:00"),("z2","2026-12-01T05:30:00+00:00"),("z3","2026-11-01T03:30:00+00:00")):
        num=f"HC-9{n[1]}"
        raw=RawMessage(id=n,subject=f"Invoice {num}",sender_name=H[0],sender_email=H[1],received_at=datetime.fromisoformat(t),body_text=f"Invoice number: {num}\nInvoice date: 11/20/2026\n{P}\nAmount due: $50{n[1]}.00",body_preview="",has_attachments=False,attachments=[],internet_message_id=f"<{n}@x>",conversation_id=n,threading={"to":[ME]})
        process_message(raw,store,settings,now=datetime(2026,12,7,20,tzinfo=timezone.utc))
    show(store,settings)
def test_payapp(store,settings,box):
    g=("Keystone Builders","ar@keystonebuilders.example")
    for i,p in enumerate(["PERIOD TO: 11/30/2026","PERIOD TO: 12/31/2026","PERIOD: 11/01/2026 TO 11/30/2026","PERIOD FROM: 11/26/2026 TO: 12/25/2026"]):
        box(f"p{i}","2026-12-03",f"Pay application {i+1}",B,g,pdf=(f"Pay App {i+1}.pdf",["APPLICATION AND CERTIFICATE FOR PAYMENT","AIA DOCUMENT G702",f"APPLICATION NO: {i+1}","APPLICATION DATE: 12/01/2026",p,"PROJECT: Elm Street Tower","FROM CONTRACTOR: Keystone Builders","CONTRACT DATE: 03/01/2026","1. ORIGINAL CONTRACT SUM $500,000.00","2. Net change by Change Orders $0.00","3. CONTRACT SUM TO DATE $500,000.00","4. TOTAL COMPLETED & STORED TO DATE $%d0,000.00"%(i+1),"5. RETAINAGE $%d,000.00"%(i+1),"6. TOTAL EARNED LESS RETAINAGE $%d,000.00"%(9*(i+1)),"7. LESS PREVIOUS CERTIFICATES FOR PAYMENT $%d,000.00"%(9*i),"8. CURRENT PAYMENT DUE $9,000.00"]))
    show(store,settings); show(store,settings,DEC)

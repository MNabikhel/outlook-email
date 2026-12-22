# ruff: noqa
# Unfinished: tries at breaking the Month-end page. Run one by name: PYTHONPATH=tests:src pytest -s <this file>
import sys; sys.path.insert(0,'tests')
from test_month_end import *
from probe_c import show as _s, inv, H, B, P, D31
from probe_d import tasks, MIKE, PAT
from controller_inbox import later, bills
from controller_inbox.pipeline import process_message as pm
def show(*a,**k): print(); return _s(*a,**k)
def many(store,settings,n,day,subject,body,sender,pdfs):
    f=[RawAttachment(id=f"a-{n}-{i}",filename=x,content_type="application/pdf",size_bytes=9,content=make_pdf([l])) for i,(x,l) in enumerate(pdfs)]
    raw=RawMessage(id=n,subject=subject,sender_name=sender[0],sender_email=sender[1],received_at=datetime.fromisoformat(f"{day}T15:00:00+00:00"),body_text=body,body_preview="",has_attachments=True,attachments=f,internet_message_id=f"<{n}@x>",conversation_id=n,threading={"to":[ME]})
    return pm(raw,store,settings,now=datetime(2026,12,7,20,tzinfo=timezone.utc))
def test_two(store,settings):
    many(store,settings,"two","2026-12-04","Invoices HC-41 and HC-42","Hi Dana,\n\nAttached are our invoices for November services (HC-41) and December services (HC-42).\n\nThanks",H,[("HC-41.pdf",inv("HC-41")),("HC-42.pdf",inv("HC-42"))])
    many(store,settings,"three","2026-12-05","Invoices HC-43 and HC-44","Hi Dana,\n\nAttached are our November services invoice and the deposit invoice for next year.\n\nThanks",H,[("HC-43.pdf",inv("HC-43",total="Total due: $300.00")),("HC-44.pdf",inv("HC-44",["Deposit for 2027 contract"],total="Total due: $5,000.00"))])
    show(store,settings)
def test_stmt_with_invoice(store,settings,box):
    S=["Harbor Cleaning LLC","STATEMENT OF ACCOUNT","Statement date: 11/30/2026",["Invoice","Date","Amount"],["HC-21","11/03/2026","$400.00"],["HC-22","11/17/2026","$500.00"],["HC-23","11/28/2026","$300.00"],"Total due: $1,200.00"]
    many(store,settings,"sw","2026-11-30","Statement and invoice HC-23","Hi Dana,\n\nPlease find our statement and the invoice HC-23.\n\nThanks",H,[("Statement.pdf",S),("HC-23.pdf",inv("HC-23",date_="11/28/2026",total="Total due: $300.00"))])
    many(store,settings,"sw2","2026-11-30","Statement of account November","Hi Dana,\n\nPlease find our statement.\n\nThanks",("Zeta Roofing","ar@zetaroofing.example"),[("Statement.pdf",[s if not isinstance(s,list) else [s[0].replace("HC","ZR"),*s[1:]] for s in S]),("ZR-23.pdf",inv("ZR-23",date_="11/28/2026",total="Total due: $300.00"))])
    show(store,settings); tasks(store)
def test_acct(store,settings,box):
    for i,(d,m) in enumerate((("2026-10-05","10/01/2026 - 10/31/2026"),("2026-11-05","10/01/2026 - 10/31/2026"),("2026-12-05","11/01/2026 - 11/30/2026"))):
        box(f"acc{i}",d,"Your bill","Account statement of charges\nInvoice number: 700123\nBilling period: "+m+"\nAmount due: $88.50\nDue date: December 28, 2026",("Lakeside Telecom","ar@lakesidetelecom.example"))
    for i,(d,m) in enumerate((("2026-11-01","October"),("2026-12-01","November"))):
        box(f"rent{i}",d,"Rent invoice",f"Hi Dana,\n\nInvoice for {m} rent.\nAmount due: $2,000.00\n\nThanks",("Ann Landlord","ann@landlord.example"),talk="rent")
    show(store,settings)
def test_autopay(store,settings,box):
    box("auto","2026-12-03","Invoice HC-71",B,H,pdf=("HC-71.pdf",inv("HC-71",[P,"Paid by card on 12/02/2026"],"Balance due: $0.00",due="")))
    box("auto2","2026-12-03","Invoice HC-72",B,H,pdf=("HC-72.pdf",inv("HC-72",[P,"Previous balance $100.00","Payments $100.00"],"Total due: $900.00")))
    box("auto3","2026-12-03","Invoice HC-73",B,H,pdf=("HC-73.pdf",inv("HC-73",[P])))
    services.mark_done(store,"auto3",True)
    show(store,settings); tasks(store)
def test_away(store,settings,box):
    box("q","2026-11-10","Job cost report","Hi Dana,\n\nCould you send me the job cost report?\n\nPat",PAT)
    box("n2","2026-11-06","Invoice HC-2",B,H,pdf=("HC-2.pdf",inv("HC-2",date_="11/05/2026",due="")))
    later.put_away(store,"q","2027-01-05",D31); later.put_away(store,"n2","2027-01-05",D31)
    show(store,settings); tasks(store)
def test_hold_ask(store,settings,box):
    box("x","2026-11-08","Invoice HC-6",B,H,pdf=("HC-6.pdf",inv("HC-6",date_="11/05/2026")))
    box("x2","2026-11-09","Invoice HC-7",B,H,pdf=("HC-7.pdf",inv("HC-7",date_="11/05/2026")))
    box("hh","2026-11-12","Hold","Dana,\n\nPlease hold the Harbor Cleaning invoice until I talk to them.\n\nMike",MIKE)
    box("hz","2026-11-13","Zeta","Dana,\n\nPlease don't pay Zeta Roofing until we have the lien waiver.\n\nMike",MIKE)
    box("cr","2026-11-14","Credit memo","Hi",H,pdf=("CM.pdf",["Harbor Cleaning LLC","CREDIT MEMO","Credit memo number: CM-7","Date: 11/12/2026","Total credit: ($120.00)"]))
    show(store,settings); print([ (a.get("id"),a.get("line")) for a in bills.board(store,settings,D31)["asks"]]); tasks(store)
def test_unclear_dated(store,settings,box):
    for i,m in enumerate((["November rent","October rent received - thank you"],[P,"Payment received for period 10/01/2026 - 10/31/2026"],["Week ending 11/28/2026  $400","Week ending 12/05/2026  $500"],["October services $450","November services $450"],["Period start 11/15/2026 Period end 12/14/2026"],["Service period 11/15/2026 - 12/14/2026","Contract period 1/1/2026 - 12/31/2026","Usage 11/15/2026 - 12/14/2026, 410 kWh"],["Services through 12/05/2026"],["Balance for October services $0.00","Services for November"])):
        box(f"u{i}","2026-12-03",f"Invoice HC-8{i}",B,H,pdf=(f"HC-8{i}.pdf",inv(f"HC-8{i}",m,date_="11/30/2026")))
    show(store,settings)

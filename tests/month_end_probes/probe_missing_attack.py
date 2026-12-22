# ruff: noqa
# Unfinished: tries at breaking the Month-end page. Run one by name: PYTHONPATH=tests:src pytest -s <this file>
from datetime import date, datetime, timezone
import pytest
from controller_inbox import month_end, services
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
ME="dana.reed@horizongoods.example"; NOV=date(2026,11,1); TODAY=date(2026,12,12)
MIKE=("Mike Reyes","mike.reyes@horizongoods.example"); SCAN=("Office Scanner","scanner@horizongoods.example")
BC=("Brightline Cleaning","ar@brightlinecleaning.example")
@pytest.fixture
def w(store,settings):
    settings.mailbox=ME; settings.timezone="America/New_York"
    class W:
        n=0
        def add(s,day,subj,body,sender=BC,files=(),talk=None,at="15:00:00+00:00",reply=""):
            s.n+=1; name=f"m{s.n}"
            atts=[RawAttachment(id=f"a-{name}-{i}",filename=f,content_type={"pdf":"application/pdf","jpg":"image/jpeg","png":"image/png"}.get(f.rsplit(".",1)[-1],"application/octet-stream"),size_bytes=9,content=make_pdf([c]) if isinstance(c,list) else c) for i,(f,c) in enumerate(files)]
            r=RawMessage(id=name,subject=subj,sender_name=sender[0],sender_email=sender[1],received_at=datetime.fromisoformat(f"{day}T{at}"),body_text=body,body_preview="",has_attachments=bool(atts),attachments=atts,internet_message_id=f"<{name}@x>",conversation_id=talk or f"c-{name}",threading={"to":[ME]})
            if reply: r.reply_to=reply
            return process_message(r,store,settings,now=datetime(2026,12,12,20,tzinfo=timezone.utc))
        def paper(s,num,day,amt,name="Brightline Cleaning LLC",more=()):
            return [name,"12 Mill Road, Dover, NH 03820","INVOICE",f"Invoice number: {num}",f"Invoice date: {day}","Bill to: Horizon Goods",*more,f"Total due: ${amt:,.2f}"]
        def pdf(s,num,day,amt,sender=BC,came=None,**k):
            return s.add(came or day,f"Invoice {num}","Please find our invoice attached.",sender,[(f"{num}.pdf",s.paper(num,day,amt,**k))])
        def hist(s,amts=(1210,1198,1240),sender=BC,months=(8,9,10),d=15,**k):
            for m,a in zip(months,amts): s.pdf(f"BC-26{m:02}",f"2026-{m:02}-{d:02}",a,sender,**k)
        def quiet(s,last=date(2026,12,11)):
            d=date(2026,6,2)
            while d<=last:
                s.add(str(d),"Lunch on Friday","Notes from today. Nothing needed.",("Pat Lee","pat.lee@otherco.example")); d=date.fromordinal(d.toordinal()+5)
        def see(s,month=NOV,today=TODAY):
            p=month_end.board(store,settings,today,month)
            return {k:[(r["vendor"],r["why"],[e["day"] for e in r["earlier"]]) for r in p[k]] for k in ("expected","waiting","unsure","statements")}|{"unread":p["unread"]}
    x=W(); x.store=store; x.settings=settings; x.quiet(); return x
S={}
def sc(f): S[f.__name__]=f; return f
PNG=b"\x89PNG\r\n\x1a\n"+b"0"*50
@sc
def base(w): w.hist()
@sc
def here(w): w.hist(); w.pdf("BC-2611","2026-11-16",1205)
@sc
def reminder_only(w):
    w.hist(); return w.add("2026-11-28","Reminder: invoice BC-2611 is due","Hello,\n\nThis is a friendly reminder that invoice BC-2611 for $1,205.00, dated November 15, 2026, is due on December 1, 2026. When will it be paid?\n\nThanks, Brightline Cleaning")
@sc
def asks_when(w):
    w.hist(); return w.add("2026-11-28","Payment status","Hi Dana,\n\nCould you let me know when invoice BC-2611 for $1,205.00 will be paid?\n\nPat")
@sc
def reminder_pastdue(w):
    w.hist(); return w.add("2026-12-05","Past due: BC-2611","Invoice BC-2611\nAmount due: $1,205.00\nThis is a reminder that your invoice is past due.")
@sc
def jpg(w): w.hist(); return w.add("2026-11-16","November cleaning","Hi, attached. Thanks!",files=[("IMG_0123.jpg",PNG)])
@sc
def xlsx(w): w.hist(); return w.add("2026-11-16","November cleaning","Hi, attached. Thanks!",files=[("november.xls",b"\xd0\xcf\x11\xe0junk")])
@sc
def zipf(w): w.hist(); return w.add("2026-11-16","November cleaning","Hi, attached. Thanks!",files=[("november.zip",b"PKjunk")])
@sc
def scanpdf(w): w.hist(); return w.add("2026-11-16","November cleaning","Hi, attached. Thanks!",files=[("x.pdf",make_pdf([[]]))])
@sc
def eml_from_mike(w):
    w.hist(); return w.add("2026-11-16","FW: Brightline Cleaning invoice","See attached",MIKE,[("Invoice.eml",b"From: Brightline Cleaning <ar@brightlinecleaning.example>\r\nSubject: Invoice BC-2611\r\n\r\nInvoice number: BC-2611\r\nAmount due: $1,205.00\r\n")])
@sc
def jpg_from_mike(w): w.hist(); return w.add("2026-11-16","FW: Brightline Cleaning invoice November","See attached",MIKE,[("IMG_1.jpg",PNG)])
@sc
def mike_names_only(w): w.hist(); return w.add("2026-11-16","Brightline Cleaning","The November bill is on the portal, please download it.",MIKE)
@sc
def qb_link(w): w.hist(); return w.add("2026-11-16","New invoice from Brightline Cleaning","Your invoice is ready. View invoice online.",("QuickBooks","quickbooks@notification.intuit.com"))
@sc
def billcom(w): w.hist(); return w.add("2026-11-16","Brightline Cleaning sent you an invoice","Brightline Cleaning sent you an invoice for $1,350.00. Due December 15, 2026. Invoice # BC-2611. View it in BILL.",("BILL","account-services@hq.bill.com"))
@sc
def qb_name(w): w.hist(); return w.pdf("BC-2611","2026-11-16",1350,("Brightline Cleaning via QuickBooks","quickbooks@notification.intuit.com"))
@sc
def dropped_history(w):
    for m,a in ((8,1210),(9,1198),(10,1240)): w.pdf(f"BC-26{m:02}",f"2026-{m:02}-15",a,("",""),came="2026-12-05")
    return w.pdf("BC-2611","2026-11-16",1205)
@sc
def dropped_all_reverse(w):
    for m,a in ((11,1205),(10,1240),(9,1198),(8,1210)):
        w.add("2026-12-05","x","",("",""),[(f"{m}.pdf",w.paper(f"BC-26{m:02}",f"2026-{m:02}-15",a))],at=f"15:{20-m:02}:00+00:00")
PAT=("Pat Lee","pat@blcsvc.example")
@sc
def person_then_scanner(w):
    w.hist(sender=PAT); return w.add("2026-11-16","Scanned document","",SCAN,[("scan1.pdf",w.paper("BC-2611","2026-11-15",1350))])
@sc
def person_then_qb(w): w.hist(sender=PAT); return w.pdf("BC-2611","2026-11-16",1350,("Brightline Cleaning","quickbooks@notification.intuit.com"))
@sc
def person_then_person(w):
    w.hist(sender=("Pat Lee","patlee77@gmail.com")); return w.pdf("BC-2611","2026-11-16",1350,("Kim Cho","kimcho@gmail.com"))
@sc
def held_forward(w):
    w.hist(); return w.add("2026-11-17","FW: Invoice BC-2611 new bank details","Please pay.\n\nFrom: Brightline Cleaning <ar@brightlinecleaning.example>\nSent: Tuesday, November 17, 2026 9:00 AM\nSubject: Invoice BC-2611\n\nOur bank account has changed. Please send the payment today to the new account and keep this confidential.\nInvoice number: BC-2611\nAmount due: $1,205.00\nRouting 021000021 Account 555123456",MIKE)
@sc
def held_desk_lookalike(w):
    w.hist(); return w.add("2026-11-17","Invoice BC-2611 new bank details","Our bank account has changed. Please send the payment today to the new account and keep this confidential.\nInvoice number: BC-2611\nAmount due: $1,205.00\nRouting 021000021 Account 555123456\nBrightline Cleaning",("Accounts Receivable","ar@brightlinec1eaning.example"))
@sc
def held_direct(w):
    w.hist(); return w.add("2026-11-17","Invoice BC-2611 new bank details","Our bank account has changed. Please send the payment today to the new account and keep this confidential.\nInvoice number: BC-2611\nAmount due: $1,205.00\nRouting 021000021 Account 555123456")
@sc
def two_files_one_unread(w):
    w.hist(); return w.add("2026-11-16","Bills","Two bills attached.",MIKE,[("lt.pdf",w.paper("LT-9","2026-11-14",88,name="Lakeside Telecom Inc")),("scan2.pdf",make_pdf([[]]))])
@sc
def one_pdf_two_vendors(w):
    w.hist(); return w.add("2026-11-16","Scan","",SCAN,[("s.pdf",w.paper("LT-9","2026-11-14",88,name="Lakeside Telecom Inc")+[" "]*20+w.paper("BC-2611","2026-11-15",1350))])
@sc
def installments(w):
    for i,m in enumerate((8,9,10),1): w.pdf(f"IN-{i}",f"2026-{m:02}-15",500,("Granite Insurance","ar@graniteinsurance.example"),name="Granite Insurance LLC",more=[f"Installment {i} of 3"])
@sc
def usual_stmt(w):
    w.add("2026-07-20","Statement of account","Statement attached.",files=[("st.pdf",["Brightline Cleaning LLC","STATEMENT OF ACCOUNT","Statement date: 07/20/2026","BC-2607 07/15/2026 1,200.00","Balance due: $1,200.00"])])
    w.hist(); return w.add("2026-11-16","November statement","Statement attached.",files=[("st.pdf",["Brightline Cleaning LLC","STATEMENT OF ACCOUNT","Statement date: 11/16/2026","BC-2611 11/15/2026 1,205.00","Balance due: $1,205.00"])])
@sc
def telecom_account_body(w):
    for m in (8,9,10,11): e=w.add(f"2026-{m:02}-08","Lakeside Telecom account 88421",f"Invoice number: 88421\nInvoice date: 2026-{m:02}-08\nAmount due: ${88+m}.50\nDue date: 2026-{m+1:02}-01",("Lakeside Telecom","billing@lakesidetelecom.example"))
    return e
@sc
def telecom_account_notice(w):
    for m in (8,9,10): w.pdf("88421",f"2026-{m:02}-08",88+m,("Lakeside Telecom","billing@lakesidetelecom.example"),name="Lakeside Telecom Inc")
    return w.add("2026-11-08","Your bill for account 88421 is ready","Sign in to view it.",("Lakeside Telecom","billing@lakesidetelecom.example"))
@sc
def nondated_same(w):
    for m in (8,9,10,11): e=w.add(f"2026-{m:02}-08","Invoice","Invoice number: 88421\nAmount due: $88.50",("Lakeside Telecom","billing@lakesidetelecom.example"))
    return e
@sc
def inv_subject(w): w.hist(); return w.add("2026-11-16","INV BC-2611","Hello, please use the link below to see it.\nhttps://x.example/1")
@sc
def cancelled(w): w.hist(); return w.add("2026-10-30","Your cancellation","We confirm that your cleaning service has been cancelled as of October 31, 2026. Thank you.")
@sc
def paid(w): w.hist(); return w.pdf("BC-2611","2026-11-16",0,more=["Total: $1,205.00","PAID - thank you"])
@sc
def arrears(w):
    for m in (8,9): w.pdf(f"BC-26{m:02}",f"2026-{m:02}-15",1210,more=[f"Service period: {m-1:02}/01/2026 - {m-1:02}/28/2026"])
    w.pdf("BC-2607","2026-07-15",1210,more=["Service period: 06/01/2026 - 06/30/2026"])
    return w.pdf("BC-2610","2026-10-15",1210,came="2026-11-12",more=["Service period: 09/01/2026 - 09/30/2026"])
@sc
def rent_nonum(w):
    for d in ("2026-08-03","2026-09-02","2026-10-01","2026-10-31"): e=w.add(d,"Rent","Rent invoice for the warehouse.\nAmount due: $5,000.00",("Oak Properties","rent@oakproperties.example"))
    return e
@sc
def renamed(w): w.hist(); return w.pdf("SP-1","2026-11-16",1350,("Sparkle Group","billing@sparklegroup.example"),name="Sparkle Group LLC",more=["Formerly Brightline Cleaning"])
@sc
def renamed_short(w): 
    w.hist(sender=("Brightline Cleaning Services","ar@brightlinecleaning.example"),name="Brightline Cleaning Services LLC"); return w.pdf("SP-1","2026-11-16",1350,("Sparkle Group","billing@sparklegroup.example"),name="Sparkle Group LLC",more=["Formerly Brightline Cleaning"])
@sc
def receipt_autopay(w): w.hist(); return w.add("2026-11-16","Thank you","We charged your card $1,205.00 for November. Receipt number 5531. Nothing else is due.")
@pytest.mark.parametrize("name",list(S))
def test_it(name,w,capsys):
    e=S[name](w); m=date(2026,10,1) if name=="arrears" else NOV
    with capsys.disabled():
        if e is not None:
            print("\n##",name,"|",e.category,[a.document_type for a in e.attachments],"held" if e.id in w.store.held_ids() else "",e.extracted.primary_invoice,e.extracted.primary_amount)
        else: print("\n##",name)
        r=w.see(m); print("  ",{k:v for k,v in r.items() if v})

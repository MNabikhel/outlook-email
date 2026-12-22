# ruff: noqa
# Unfinished: tries at breaking the Month-end page. Run one by name: PYTHONPATH=tests:src pytest -s <this file>
from probe_missing_attack import *
from probe_missing_attack import S as _old
B={}
def sb(f): B[f.__name__]=f; return f
DROP=("Dropped file","")
def okt(w,m,**k): return 0
@sb
def drop_hist_mail_nov(w):
    for m,a in ((8,1210),(9,1198),(10,1240)): w.pdf(f"BC-26{m:02}",f"2026-{m:02}-15",a,DROP,came="2026-12-05")
    return w.pdf("BC-2611","2026-11-16",1205)
@sb
def drop_last_only(w):
    w.hist((1210,1198),months=(8,9)); w.pdf("BC-2610","2026-10-15",1240,DROP,came="2026-12-05")
    return w.pdf("BC-2611","2026-11-16",1205)
@sb
def drop_all_reverse(w):
    for i,(m,a) in enumerate(((11,1205),(10,1240),(9,1198),(8,1210))):
        w.add("2026-12-05","x","",DROP,[(f"{m}.pdf",w.paper(f"BC-26{m:02}",f"2026-{m:02}-15",a))],at=f"15:{i:02}:00+00:00")
@sb
def drop_all_order(w):
    for i,(m,a) in enumerate(((8,1210),(9,1198),(10,1240),(11,1205))):
        w.add("2026-12-05","x","",DROP,[(f"{m}.pdf",w.paper(f"BC-26{m:02}",f"2026-{m:02}-15",a))],at=f"15:{i:02}:00+00:00")
@sb
def prepaid(w):
    w.hist((1200,1200,1200),months=(7,8,9)); return w.pdf("BC-2610","2026-10-15",3600,more=["Service period: 10/01/2026 - 12/31/2026"])
@sb
def two_months(w):
    w.hist((1200,1200,1200),months=(7,8,9)); return w.pdf("BC-2610","2026-10-15",1200,more=["Service period: 10/01/2026 - 11/30/2026"])
@sb
def late_in_month_undated(w):
    O=("Oak Properties","rent@oakproperties.example")
    for m,i in ((8,71),(9,82),(10,93)): w.add(f"2026-{m:02}-03","Rent",f"Invoice number: R{i}\nAmount due: $5,000.00",O)
    return w.add("2026-11-28","Rent","Invoice number: R104\nAmount due: $5,000.00",O)
@sb
def early_nonum(w):
    O=("Oak Properties","rent@oakproperties.example")
    for d in ("2026-08-15","2026-09-15","2026-10-20","2026-11-09"): e=w.add(d,"Rent","Rent invoice for the warehouse.\nAmount due: $5,000.00",O)
    return e
@sb
def scanned_from_scanner(w): w.hist(); return w.add("2026-11-16","Scanned document from copier","",SCAN,[("doc.pdf",make_pdf([[]]))])
@sb
def scan_vendor(w): w.hist(); return w.add("2026-11-16","Brightline Cleaning November","Attached.",files=[("doc.pdf",make_pdf([[]]))])
@sb
def damaged(w): w.hist(); return w.add("2026-11-16","Brightline Cleaning November","Attached.",files=[("doc.pdf",b"%PDF-1.4 junk")])
@sb
def portal(w): w.hist(); return w.add("2026-11-16","Your November charges are ready","Sign in to see them.")
@sb
def payapps(w):
    for i,(m,c) in enumerate(((8,40000),(9,42000),(10,38000)),1):
        done=[40000,82000,120000][i-1]
        e=w.add(f"2026-{m:02}-25",f"Pay App {i}","Attached.",("Granite Drywall","ar@granitedrywall.example"),[(f"payapp{i}.pdf",["APPLICATION AND CERTIFICATE FOR PAYMENT","AIA DOCUMENT G702",f"APPLICATION NO: {i}",f"PERIOD TO: 2026-{m:02}-30","FROM CONTRACTOR: Granite Drywall LLC","1. ORIGINAL CONTRACT SUM $120,000.00","2. NET CHANGE BY CHANGE ORDERS $0.00","3. CONTRACT SUM TO DATE $120,000.00",f"4. TOTAL COMPLETED AND STORED TO DATE ${done:,}.00","5. RETAINAGE $0.00",f"6. TOTAL EARNED LESS RETAINAGE ${done:,}.00",f"7. LESS PREVIOUS CERTIFICATES FOR PAYMENT ${done-c:,}.00",f"8. CURRENT PAYMENT DUE ${c:,}.00",f"9. BALANCE TO FINISH, INCLUDING RETAINAGE ${120000-done:,}.00"])])
    return e
@sb
def held_fw_lookalike(w):
    w.hist(); return w.add("2026-11-17","FW: Invoice BC-2611 new bank details","Dana, is this right?\n\nFrom: Brightline Cleaning <ar@brightlinec1eaning.example>\nSent: Tuesday, November 17, 2026 9:00 AM\nSubject: Invoice BC-2611\n\nOur bank account has changed. Please send the payment today to the new account and keep this confidential.\nInvoice number: BC-2611\nAmount due: $1,205.00\nRouting 021000021 Account 555123456",MIKE)
@sb
def held_person(w):
    w.hist(); return w.add("2026-11-17","Invoice BC-2611 new bank details","Our bank account has changed. Please send the payment today to the new account and keep this confidential.\nInvoice number: BC-2611\nAmount due: $1,205.00\nRouting 021000021 Account 555123456",("Pat Lee","patlee77@gmail.com"),[("BC-2611.pdf",w.paper("BC-2611","2026-11-15",1205))])
@sb
def credit_memo(w): w.hist(); return w.add("2026-11-16","Credit memo CM-12","Attached.",files=[("cm.pdf",["Brightline Cleaning LLC","CREDIT MEMO","Credit memo number: CM-12","Credit date: 2026-11-15","Total credit: $100.00"])])
@sb
def midnight(w): w.hist(d=28); return w.pdf("BC-2611","2026-11-30",1210,came="2026-12-01")
@sb
def two_jobs(w):
    for m in (8,9,10):
        w.pdf(f"A-{m}",f"2026-{m:02}-15",900,more=["Job: Elm St"]); w.pdf(f"B-{m}",f"2026-{m:02}-16",910,more=["Job: Oak St"])
@sb
def usual_statement2(w):
    st=lambda d,n:w.add(d,f"{n} statement of account","Please see your statement of account attached.",files=[("st.pdf",["Brightline Cleaning LLC","STATEMENT OF ACCOUNT",f"Statement date: {d}","Date Invoice Amount Balance","07/15/2026 BC-2607 1,200.00 1,200.00","08/15/2026 BC-2608 1,210.00 2,410.00","Current 1-30 days 31-60 days","Balance: $2,410.00"])])
    st("2026-07-20","July"); w.hist(); return st("2026-11-16","November")
@sb
def revised_oct(w): w.hist(); return w.add("2026-11-12","REVISED Invoice BC-2610","Corrected invoice attached.",files=[("r.pdf",w.paper("BC-2610","2026-10-15",1140,more=["REVISED"]))])
@sb
def past_october(w): w.hist(months=(7,8,9)); return w.pdf("BC-2611","2026-11-15",1205)
@pytest.mark.parametrize("name",list(B))
def test_b(name,w,capsys):
    e=B[name](w); m=date(2026,10,1) if name=="past_october" else NOV
    with capsys.disabled():
        print("\n##",name, "" if e is None else (e.category.value,[a.document_type.value for a in e.attachments],"held" if e.id in w.store.held_ids() else "",e.extracted.primary_invoice,e.extracted.primary_amount))
        r=w.see(m); print("  ",{k:v for k,v in r.items() if v})

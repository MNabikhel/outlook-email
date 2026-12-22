# ruff: noqa
# Unfinished: tries at breaking the Month-end page. Run one by name: PYTHONPATH=tests:src pytest -s <this file>
import csv, io, threading, json
from datetime import date
import pytest
from controller_inbox import month_end, services, fraud, monthly_bills
from controller_inbox.store import Store
from test_month_end import *  # noqa
from test_month_end import box, filled  # noqa
from test_month_end import page as P, bill as B, client as C
GRS=("Granite Rentals","ar@graniterentals.example")
def allrows(f): return [(s,r["vendor"],r["amount_label"],r["why"],r["changed"],r["ticked"],r["note"],r["item"]) for s,r in month_end.rows_of(f)]
def M(st,se,item,month="2026-11",**k): return month_end.mark(st,se,TODAY,month,item,**k)
def fraudit(st,se,i,v="fraud"): return services.fraud_verdict(st,se,i,v)
def dump(t,f): print("\n==",t); [print("  ",r) for r in allrows(f)]; print("  unread",f["unread"],"held",f["held"])

LATE="Service period: 11/01/2026 - 11/30/2026"
def test_hold_release(filled,box,settings):
    b=B(box,"GR","2026-12-03","$700.00",more=LATE)
    r=P(filled,settings)["late"][0]; M(filled,settings,r["item"],ticked=True,note="n1")
    for v in ("fraud","safe","fraud"):
        fraudit(filled,settings,b.id,v); f=P(filled,settings); dump(v,f)
        assert ("700" in month_end.as_csv(f)) == (v=="safe")
        if v=="fraud":
            with pytest.raises(services.Invalid): M(filled,settings,r["item"],ticked=False)
    filled.delete_emails([b.id]); f=P(filled,settings); dump("held deleted",f); assert "700" not in month_end.as_csv(f)

def test_forward_of_later_held(filled,box,settings):
    b=B(box,"GR","2026-12-03","$700.00",more=LATE)
    body=b.body_text
    fw=box("fw","2026-12-04","FW: Invoice GR-2612","See below, please pay.\n\nFrom: Granite Rentals <ar@graniterentals.example>\nSent: Thursday, December 3, 2026 9:00 AM\nTo: Mike Reyes\nSubject: Invoice GR-2612\n\n"+body+"\nPlease remit within thirty days to our usual lockbox address in Trenton.",("Mike Reyes","mike.reyes@horizongoods.example"))
    services.mark_bill
    filled.delete_emails([])
    f=P(filled,settings); dump("before",f)
def test_forward_first_then_held(filled,box,settings):
    body=f"Invoice number: GR-55\nInvoice date: 2026-12-02\n{LATE}\nAmount due: $7,431.00\nDue date: December 28, 2026\nPlease remit within thirty days to our usual lockbox address in Trenton."
    fw=box("fw","2026-12-04","FW: Invoice GR-55","See below, please pay.\n\nFrom: Granite Rentals <ar@graniterentals.example>\nSent: Thursday, December 3, 2026 9:00 AM\nTo: Mike Reyes\nSubject: Invoice GR-55\n\n"+body,("Mike Reyes","mike.reyes@horizongoods.example"))
    f=P(filled,settings); dump("fw only",f); r=f["late"][0]; M(filled,settings,r["item"],ticked=True,note="paid")
    g=box("orig","2026-12-03","Invoice GR-55",body,GRS)
    fraudit(filled,settings,"orig"); print("held",filled.held_ids())
    f=P(filled,settings); dump("orig held",f)
    assert "7,431" not in repr(f) and "7431" not in month_end.as_csv(f)

def test_unsure_quotes_held_subject(filled,box,settings):
    box("note","2026-11-18","Invoice BC-2611 for $4,321.00 secretword","Your invoice is ready. Log in to see it.",("Brightline Cleaning","ar@brightlinecleaning.example"))
    f=P(filled,settings); dump("u",f); r=[r for s,r in month_end.rows_of(f) if r["vendor"].startswith("Bright")][0]
    M(filled,settings,r["item"],ticked=True)
    fraudit(filled,settings,"note"); f=P(filled,settings); dump("after hold",f)
    assert "secretword" not in repr(f)

def test_hold_line_leak(filled,box,settings):
    B(box,"GR","2026-11-11","$400.00",number="GR-3")
    box("h","2026-11-20","GR-3","Dana,\n\nPlease hold payment on GR-3 until they fix the delivery.\n\nMike",("Mike Reyes","mike.reyes@horizongoods.example"))
    f=P(filled,settings); dump("hold",f); r=f["open"][0]["rows"][0]; M(filled,settings,r["item"],ticked=True)
    fraudit(filled,settings,"h"); f=P(filled,settings); dump("hold note held",f)
    assert "Mike" not in repr(f)

def test_missing_then_held_bill(filled,box,settings):
    f=P(filled,settings); r=f["expected"][0]; M(filled,settings,r["item"],ticked=True)
    b=B(box,"BC","2026-11-17","$1,205.00"); fraudit(filled,settings,b.id)
    f=P(filled,settings); dump("held vendor bill",f); print(month_end.view(f)["sections"][-1])
    filled.delete_emails([b.id]); dump("deleted",P(filled,settings))
    assert not P(filled,settings)["expected"]

@pytest.mark.parametrize("how",["colleague","freemail","desk"])
def test_held_other_sender(filled,box,settings,how):
    body="Invoice number: BC-2611\nInvoice date: 2026-11-17\nAmount due: $1,205.00\nDue date: December 28, 2026"
    if how=="colleague": b=box("x","2026-11-18","FW: Invoice BC-2611","Please pay.\n\nFrom: Brightline Cleaning <ar@brightlinecleaning.example>\nSent: Tuesday, November 17, 2026 9:00 AM\nTo: Mike Reyes\nSubject: Invoice BC-2611\n\n"+body,("Mike Reyes","mike.reyes@horizongoods.example"))
    if how=="freemail": b=box("x","2026-11-18","Invoice BC-2611",body+"\nBrightline Cleaning",("Accounts Receivable","brightline.ar@gmail.com"))
    if how=="desk": b=box("x","2026-11-18","Invoice BC-2611",body,("Billing","ar@brightlinecleaning.example"))
    dump(how+" before",P(filled,settings))
    fraudit(filled,settings,"x"); f=P(filled,settings); dump(how,f)
    assert not f["expected"]

def test_two_bills_mark_moves(filled,box,settings):
    pdfs=[RawAttachment(id=f"t{n}",filename=f"inv{n}.pdf",content_type="application/pdf",size_bytes=9,content=make_pdf([f"INVOICE\nGranite Rentals\nInvoice number: GR-{n}\nInvoice date: 11/10/2026\nAmount due: $300.00"])) for n in (71,72)]
    raw=RawMessage(id="two",subject="Two invoices",sender_name=GRS[0],sender_email=GRS[1],received_at=datetime(2026,11,11,15,tzinfo=timezone.utc),body_text="Two invoices attached.",body_preview="",has_attachments=True,attachments=pdfs,internet_message_id="<two@x>",conversation_id="c-two",threading={"to":[ME]})
    process_message(raw,filled,settings,now=datetime(2026,12,7,20,tzinfo=timezone.utc))
    f=P(filled,settings); dump("two",f)
    rows=[r for s,r in month_end.rows_of(f) if r["email_id"]=="two"]; assert len(rows)==2
    M(filled,settings,rows[0]["item"],ticked=True,note="only for 71")
    services.mark_bill(filled,settings,"two",rows[0]["bill"],"done",TODAY)
    f=P(filled,settings); dump("71 done",f)
    left=[r for s,r in month_end.rows_of(f) if r["number"]=="GR-72"][0]
    assert not left["ticked"] and not left["note"]

@pytest.mark.parametrize("note",["\ud83d","a\x00b","\x00","=1+1","\u202eabc","x"*200000,"😀"*1500])
def test_notes(filled,settings,note):
    from starlette.testclient import TestClient
    web=TestClient(create_app(settings,filled),headers=PAGE,raise_server_exceptions=False)
    it=P(filled,settings)["expected"][0]["item"]
    r=web.post("/api/month-end/mark",content=json.dumps({"month":"2026-11","item":it,"note":note}),headers={"content-type":"application/json"}); print(r.status_code,r.text[:200])
    assert r.status_code<500
    assert web.get("/month-end?month=2026-11").status_code==200 and web.get("/month-end.csv?month=2026-11").status_code==200

def test_json_types(filled,settings):
    from starlette.testclient import TestClient
    web=TestClient(create_app(settings,filled),headers=PAGE,raise_server_exceptions=False)
    it=P(filled,settings)["expected"][0]["item"]
    for d in ({"month":202611,"item":it},{"month":"2026-11","item":[1]},{"month":["2026-11"],"item":it},{"month":"2026-11","item":it,"ticked":"yes","note":5},{"month":"2026-11","item":it,"ticked":1},[],"x",None,{"month":"2026-11","item":"\ud800"},{"month":"２０26-11","item":it,"ticked":True},{"month":"20２６-11","item":it,"ticked":True}):
        r=web.post("/api/month-end/mark",content=json.dumps(d)); print(repr(d)[:90],r.status_code,r.text[:120]); assert r.status_code<500
    for m in ("2000-01","9999-12","2099-12","2027-01","2026-12","2026-00","x"*5000,"2026-11\n","2026-11'","%00"):
        for u in ("/month-end","/api/month-end","/month-end.csv"):
            r=web.get(u,params={"month":m}); assert r.status_code==200,(m,u)
        r=web.post("/month-end/mark",data={"month":m,"item":it,"tick":"1"},follow_redirects=False); print(m[:20],r.status_code,r.headers.get("location","")[:100])
    assert web.post("/month-end/mark",data={"month":"2026-11","item":it,"note":"\ud83d".encode("utf-8","surrogatepass")}).status_code<500
    print("--csrf")
    no=TestClient(create_app(settings,filled),raise_server_exceptions=False)
    print(no.get("/api/month-end").status_code,no.post("/api/month-end/mark",json={"month":"2026-11","item":it,"ticked":True}).status_code)
    for h in ({"Origin":"http://evil.example"},{"Sec-Fetch-Site":"cross-site"},{"Origin":"null"}):
        for hh in (h,{**h,**PAGE}):
            print(hh,no.post("/month-end/mark",data={"month":"2026-11","item":it,"tick":"0"},headers=hh,follow_redirects=False).status_code,no.post("/api/month-end/mark",json={"month":"2026-11","item":it,"ticked":True},headers=hh).status_code,no.get("/month-end.csv",headers=hh).status_code)
    print(no.get("/month-end",headers={"host":"evil.example"}).status_code,no.get("/month-end.csv",headers={"host":"evil.example"}).status_code)

def test_race(filled,settings):
    it=P(filled,settings)["expected"][0]["item"]; lost=0
    for n in range(40):
        M(filled,settings,it,ticked=False,note="")
        e=[]
        def go(**k):
            try: M(filled,settings,it,**k)
            except Exception as x: e.append(x)
        t=[threading.Thread(target=go,kwargs=k) for k in ({"ticked":True},{"note":"JE 114"})]
        [x.start() for x in t];[x.join() for x in t]
        r=P(filled,settings)["expected"][0]; lost+=not(r["ticked"] and r["note"]); assert not e,e
    print("LOST",lost); assert not lost

def test_clear_backup_sample(filled,settings,tmp_path):
    it=P(filled,settings)["expected"][0]["item"]; M(filled,settings,it,ticked=True,note="x")
    last=it.split("|")[1]
    filled.delete_emails([last]); dump("last bill deleted",P(filled,settings)); print(filled.month_marks("2026-11"))
    filled.clear_mail(); print("AFTER CLEAR",filled.month_marks("2026-11"))
    assert not filled.month_marks("2026-11")

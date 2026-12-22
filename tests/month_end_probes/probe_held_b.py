# ruff: noqa
# Unfinished: tries at breaking the Month-end page. Run one by name: PYTHONPATH=tests:src pytest -s <this file>
from test_zz_attack import *  # noqa
from test_zz_attack import box, filled, P, B, M, dump, fraudit, GRS, LATE  # noqa
BODY="Invoice number: GR-55\nInvoice date: 2026-11-18\nAmount due: $7,431.00\nPlease remit within thirty days to our usual lockbox address in Trenton."
def Q(box,name="fw",day="2026-11-20",body=BODY,own="See below, please pay.\n\n",**k): return box(name,day,"FW: Invoice GR-55",own+"From: Granite Rentals <ar@graniterentals.example>\nSent: Wednesday, November 18, 2026 9:00 AM\nTo: Mike Reyes\nSubject: Invoice GR-55\n\n"+body,("Mike Reyes","mike.reyes@horizongoods.example"),**k)
def test_b_forward_leak(filled,box,settings):
    Q(box); f=P(filled,settings); dump("fw",f)
    r=[r for s,r in month_end.rows_of(f) if r["email_id"]=="fw"][0]; M(filled,settings,r["item"],ticked=True)
    box("orig","2026-11-18","Invoice GR-55",BODY,GRS); fraudit(filled,settings,"orig"); print(filled.held_ids())
    f=P(filled,settings); dump("held",f); assert "7,431" not in repr(f)
def lines(n,extra=()): return [["INVOICE","Granite Rentals",f"Invoice number: GR-{n}","Invoice date: 11/10/2026",*extra,"Amount due: $300.00"]]
def many(filled,settings,ns,day,extra=(),id="two",att=None):
    pdfs=[RawAttachment(id=f"{id}{n}",filename=f"inv{n}.pdf",content_type="application/pdf",size_bytes=9,content=make_pdf(lines(n,extra))) for n in ns]
    raw=RawMessage(id=id,subject="Invoices",sender_name=GRS[0],sender_email=GRS[1],received_at=datetime.fromisoformat(day+"T15:00:00+00:00"),body_text="Invoices attached.",body_preview="",has_attachments=True,attachments=pdfs,internet_message_id=f"<{id}@x>",conversation_id="c-"+id,threading={"to":[ME]})
    return process_message(raw,filled,settings,now=datetime(2026,12,7,20,tzinfo=timezone.utc))
def test_b_two(filled,settings):
    many(filled,settings,(71,72),"2026-11-11"); f=P(filled,settings); dump("two",f)
    rows=[r for s,r in month_end.rows_of(f) if r["email_id"]=="two"]; assert len(rows)==2
    a=rows[0]
    M(filled,settings,a["item"],ticked=True,note="only "+a["number"])
    services.mark_bill(filled,settings,"two",a["bill"],"done",TODAY)
    f=P(filled,settings); dump("one done",f)
    left=[r for s,r in month_end.rows_of(f) if r["number"]==rows[1]["number"]][0]
    assert not left["ticked"] and not left["note"]
def test_b_late_pdf_forward(filled,box,settings):
    c=make_pdf([["INVOICE","Granite Rentals","Invoice number: GR-55","Invoice date: 12/02/2026",LATE,"Amount due: $7,431.00"]])
    box("fw","2026-12-04","FW: Invoice GR-55","Please pay.",("Mike Reyes","mike.reyes@horizongoods.example"),pdf=("GR-55 Granite.pdf",c))
    f=P(filled,settings); dump("fw",f); r=f["late"][0]; M(filled,settings,r["item"],ticked=True)
    box("orig","2026-12-03","Invoice GR-55","Attached.",GRS,pdf=("GR-55 Granite.pdf",c)); fraudit(filled,settings,"orig")
    f=P(filled,settings); dump("held",f); assert "7,431" not in repr(f)
def test_b_unread_name(filled,box,settings):
    box("orig","2026-11-17","Documents","Attached.",GRS,pdf=("Brightline SECRET.pdf",b"%PDF-junk"))
    box("fw","2026-11-18","FW: Documents","Is this ours?",("Mike Reyes","mike.reyes@horizongoods.example"),pdf=("Brightline SECRET.pdf",b"%PDF-junk"))
    fraudit(filled,settings,"orig"); f=P(filled,settings); dump("unread",f)
    print([a.filename for a in fraud.as_model_reads(filled,filled.get_email("fw")).attachments]); assert "SECRET" not in repr(f)
def test_b_unsure_subject(filled,box,settings):
    box("note","2026-11-18","Your account balance secretword","Good morning. Have a nice week ahead.",("Brightline Cleaning","ar@brightlinecleaning.example"))
    f=P(filled,settings); dump("u",f); r=f["unsure"][0]
    M(filled,settings,r["item"],ticked=True)
    fraudit(filled,settings,"note"); f=P(filled,settings); dump("after hold",f)
    assert "secretword" not in repr(f)
def test_b_names_them(filled,box,settings):
    b=B(box,"GR","2026-11-18","$300.00",number="HELD-99",more="For Brightline Cleaning services")
    f=P(filled,settings); dump("u",f); r=f["unsure"][0]; M(filled,settings,r["item"],note="n")
    fraudit(filled,settings,b.id); f=P(filled,settings); dump("held",f); assert "HELD-99" not in repr(f)
def test_b_came_and_held(filled,box,settings):
    r=P(filled,settings)["expected"][0]; M(filled,settings,r["item"],ticked=True)
    b=B(box,"BC","2026-12-06","$1,214.00",number="BC-2611",more=LATE); dump("came",P(filled,settings))
    r=P(filled,settings)["off"][0]; M(filled,settings,r["item"],note="z")
    fraudit(filled,settings,b.id); f=P(filled,settings); dump("held",f); assert "1,214" not in repr(f)
def test_b_two_vendors(filled,box,settings):
    pass
def test_b_orphans(filled,settings):
    from controller_inbox import demo
    r=P(filled,settings)["expected"][0]; M(filled,settings,r["item"],ticked=True,note="secret note")
    filled.clear_mail(); assert not filled.month_marks("2026-11")
def test_b_resort(filled,box,settings):
    b=B(box,"GR","2026-11-10","$300.00",due=""); r=[r for s,r in month_end.rows_of(P(filled,settings)) if r["email_id"]==b.id][0]
    M(filled,settings,r["item"],ticked=True,note="k")
    B(box,"GR","2026-11-10","$300.00",due=""); dump("read again",P(filled,settings))
    from controller_inbox import sort_again
    print([n for n in dir(sort_again) if "sort" in n or "again" in n])
    box("h","2026-11-20","GR-2611","Dana,\n\nPlease hold payment on GR-2611 until they fix the delivery.\n\nMike",("Mike Reyes","mike.reyes@horizongoods.example"))
    dump("on hold",P(filled,settings)); dump("oct",P(filled,settings,date(2026,10,1))); dump("dec",P(filled,settings,DEC))
    services.mark_bill(filled,settings,b.id,"","not_bill",TODAY); dump("not bill",P(filled,settings))
    services.mark_bill(filled,settings,b.id,"","",TODAY); dump("put back",P(filled,settings))
    services.mark_done(filled,b.id,True); dump("done",P(filled,settings))
    services.mark_done(filled,b.id,False); services.correct_category(filled,settings,b.id,"newsletter","x") if False else None
    services.correct_category(filled,settings,b.id,"vendor_statement","is one"); dump("statement",P(filled,settings))
    print(len(month_end.rows_of(P(filled,settings,today=date(2026,12,30)))), P(filled,settings,today=date(2026,12,8))["month"])
    f=P(filled,settings); rows=list(csv.DictReader(io.StringIO(month_end.as_csv(f)))); assert len(rows)==f["count"]
def test_b_untick_changed(filled,box,settings):
    b=B(box,"GR","2026-11-10","$300.00",due=""); g=lambda:[r for s,r in month_end.rows_of(P(filled,settings)) if r["email_id"]==b.id][0]
    M(filled,settings,g()["item"],ticked=True); B(box,"GR","2026-11-10","$350.00",due=""); print(g()["changed"])
    M(filled,settings,g()["item"],ticked=False); B(box,"GR","2026-11-10","$300.00",due=""); print("after untick, back to 300: ticked",g()["ticked"])

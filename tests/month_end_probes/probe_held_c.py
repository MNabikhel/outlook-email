# ruff: noqa
# Unfinished: tries at breaking the Month-end page. Run one by name: PYTHONPATH=tests:src pytest -s <this file>
from test_zz_b import *  # noqa
from test_zz_b import box, filled, P, B, M, dump, fraudit, GRS, LATE, BODY, Q, many  # noqa
from fastapi.testclient import TestClient as TC
def both(store,settings,box_day,id,vend,extra=()):
    pdfs=[RawAttachment(id=f"{id}{v}",filename=f"{v}-{box_day}.pdf",content_type="application/pdf",size_bytes=9,content=make_pdf([["INVOICE",v,f"Invoice number: {v[:2].upper()}-{box_day[5:7]}",f"Invoice date: {box_day}","Bill to: Horizon Goods","Amount due: "+a,"Due date: 12/28/2026"]])) for v,a in vend]
    raw=RawMessage(id=id,subject="FW: Invoices",sender_name="Mike Reyes",sender_email="mike.reyes@horizongoods.example",received_at=datetime.fromisoformat(box_day+"T15:00:00+00:00"),body_text="Please pay these.",body_preview="",has_attachments=True,attachments=pdfs,internet_message_id=f"<{id}@x>",conversation_id="c-"+id,threading={"to":[ME]})
    return process_message(raw,store,settings,now=datetime(2026,12,7,20,tzinfo=timezone.utc))
def test_c_two_vendors(box,store,settings):
    every_day(box)
    V=(("Harbor Plumbing LLC","$500.00"),("Zenith Electric Inc","$900.00"))
    for d in ("2026-08-14","2026-09-15","2026-10-15"): both(store,settings,d,"b"+d,V)
    f=P(store,settings); dump("two missing",f); a,b=f["expected"]
    M(store,settings,a["item"],ticked=True,note="accrued JE 114"); dump("one ticked",P(store,settings))
    both(store,settings,"2026-11-17","n",V[:1] if a["vendor"].startswith("Harb") else V[1:]); f=P(store,settings); dump("first came",f)
    (r,)=f["expected"]; assert not r["ticked"] and not r["note"]
def test_c_changed_leak(filled,box,settings):
    Q(box,own="Mine: Invoice number GR-55, amount due: $500.00.\n\n"); f=P(filled,settings); dump("fw",f)
    r=[r for s,r in month_end.rows_of(f) if r["email_id"]=="fw"][0]; M(filled,settings,r["item"],ticked=True)
    box("orig","2026-11-18","Invoice GR-55",BODY,GRS); fraudit(filled,settings,"orig")
    f=P(filled,settings); dump("held",f)
def test_c_orphans_sample(filled,settings):
    from controller_inbox.cli import load_sample
    r=P(filled,settings)["expected"][0]; M(filled,settings,r["item"],ticked=True,note="secret note"); 
    filled.delete_emails([r["email_id"]])
    load_sample(filled,settings,replace=True); f=P(filled,settings,today=date(2026,12,7)); dump("sample",f); assert "Brightline" not in repr(f)
def test_c_backup(filled,settings,tmp_path):
    from controller_inbox import backups
    r=P(filled,settings)["expected"][0]; M(filled,settings,r["item"],ticked=True,note="nn")
    import sqlite3
    made=backups.fresh(filled,settings); assert sqlite3.connect(made).execute("select count(*) from month_marks where note='nn'").fetchone()[0]==1
def test_c_race_http(filled,settings):
    web=TC(create_app(settings,filled),headers=PAGE); it=P(filled,settings)["expected"][0]["item"]; lost=0
    with web:
        for n in range(20):
            web.post("/api/month-end/mark",json={"month":"2026-11","item":it,"ticked":False,"note":""})
            t=[threading.Thread(target=lambda k=k: web.post("/api/month-end/mark",json={"month":"2026-11","item":it,**k})) for k in ({"ticked":True},{"note":"JE 114"})]
            [x.start() for x in t];[x.join() for x in t]
            r=P(filled,settings)["expected"][0]; lost+=not(r["ticked"] and r["note"]=="JE 114")
    print("HTTP LOST",lost,"/20")
def test_c_cache(filled,box,settings):
    b=B(box,"GR","2026-11-10","$300.00",due="")
    def same(t):
        a=P(filled,settings); month_end._PAGES.clear(); from controller_inbox import bills,memo; memo.clear_all(); assert P(filled,settings)==a,t
    same("a"); services.mark_done(filled,b.id,True); same("done"); services.mark_done(filled,b.id,False); same("undone")
    fraudit(filled,settings,b.id); same("held"); fraudit(filled,settings,b.id,"safe"); same("safe")
    services.mark_bill(filled,settings,b.id,"","not_bill",TODAY); same("nb"); services.mark_bill(filled,settings,b.id,"","",TODAY); same("back")
    settings.timezone="Pacific/Auckland"; same("tz"); settings.mailbox="x@brightlinecleaning.example"; same("mb"); filled.delete_emails([b.id]); same("del"); filled.clear_mail(); same("clear"); assert P(filled,settings)["empty"]
    assert P(filled,settings,today=date(2026,12,9)) is not None
def test_c_csv(filled,box,settings):
    b=box("ev","2026-11-10","Invoice","Invoice number: EV-9\nInvoice date: 2026-11-10\nAmount due: €1.234,50\nRegards",('=HYPERLINK("http://x","a"),\nInc',"ar@evil-co.example"))
    B(box,"GR","2026-11-10","$-300.00",due=""); f=P(filled,settings); dump("csv",f)
    for r in f["open"][0]["rows"]: M(filled,settings,r["item"],note="+1,\"q\"\nline2")
    f=P(filled,settings); t=month_end.as_csv(f); print(t); rows=list(csv.reader(io.StringIO(t))); assert len(rows)==f["count"]+1 and all(len(r)==14 for r in rows) and not any(c[:1] in ("=","+","@","-") for r in rows for c in r)

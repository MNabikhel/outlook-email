# ruff: noqa
# Unfinished: tries at breaking the Month-end page. Run one by name: PYTHONPATH=tests:src pytest -s <this file>
import sys; sys.path.insert(0,'tests')
from test_month_end import *
from controller_inbox import bills
HC=("Harbor Cleaning","ar@harborcleaning.example")
MIKE=("Mike Reyes","mike.reyes@horizongoods.example"); PAT=("Pat Lee","pat.lee@horizongoods.example")
def inv(box,name,day,n,*more,total="$900.00",dated="12/02/2026",due="12/30/2026",title="INVOICE",subject=None,body="Hello Dana,\n\nPlease find it attached.",who=HC):
    return box(name,day,subject or f"Invoice {n}",body,who,pdf=(f"{name}.pdf",["Harbor Cleaning LLC",title,f"Invoice number: {n}",f"Invoice date: {dated}",*more,f"Total due: {total}",*([f"Due date: {due}"] if due else [])]))
P="Service period: 11/01/2026 - 11/30/2026"
def late(store,settings,m=NOV): return page(store,settings,m,date(2026,12,31))["late"]

def test_corrected_amount(box,store,settings):
    inv(box,"o1","2026-12-02","HC-1",P); inv(box,"o2","2026-12-05","HC-1",P,total="$950.00",title="CORRECTED INVOICE")
    assert [r["amount_label"] for r in late(store,settings)]==["$950.00"]
def test_corrected_of_nov(box,store,settings):
    inv(box,"o1","2026-11-28","HC-1",P,dated="11/28/2026"); inv(box,"o2","2026-12-05","HC-1",P,total="$950.00",title="CORRECTED INVOICE")
    assert [r["amount_label"] for r in late(store,settings)]==["$950.00"]
@pytest.mark.parametrize("more",[["November rent","October rent received - thank you"],[P,"Payment received for period 10/01/2026 - 10/31/2026"],[P,"Last year usage 11/01/2025 - 11/30/2025"],["Week ending 11/21/2026  $400","Week ending 12/05/2026  $500"],["Service period start: 11/15/2026","Service period end: 12/14/2026"],["Services through 12/05/2026"],["Professional services - November 2026"],["Period: November 2026"],["Service from: 11/01/2026 to: 11/30/2026"],["For the period beginning November 1, 2026 and ending November 30, 2026"]])
@pytest.mark.parametrize("dated",["11/30/2026","12/02/2026"])
def test_left_out(box,store,settings,more,dated):
    inv(box,"u","2026-12-03","HC-8",*more,dated=dated); assert late(store,settings)
@pytest.mark.parametrize("more",["Thank you for your payment of November rent","Payment received for service period 11/01/2026 - 11/30/2026","Your last bill: service period 11/01/2026 - 11/30/2026","Previous period usage 11/01/2026 - 11/30/2026","Balance forward for service period 11/01/2026 - 11/30/2026","Late fee for November","Customer service hours: November 23 through November 27, 8am-5pm","Office hours November 26 - 27: closed","Work to be completed 11/24/2026","Quote delivered 11/20/2026"])
def test_not_for_it(box,store,settings,more):
    inv(box,"u","2026-12-03","HC-8","Deposit for January 2027 project",more); assert [r["why"] for r in late(store,settings)]==[]
@pytest.mark.parametrize("more",["Rent for November and December 2026","Rent: November, December","Period start 10/16/2026 Period end 11/15/2026"])
def test_only_partly(box,store,settings,more):
    inv(box,"u","2026-12-03","HC-8",more); assert late(store,settings)[0]["why"].startswith("Partly")
def test_real_approval(box,store,settings):
    inv(box,"sub","2026-11-16","HC-60",dated="11/15/2026",subject="Please approve invoice HC-60",body="Dana,\n\nPlease approve the attached invoice for payment.\n\nMike",who=MIKE)
    assert "body" in [a.source for a,_ in store.list_actions()]
    assert "approvals" in groups(page(store,settings))
def test_vendor_question(box,store,settings):
    inv(box,"i","2026-11-16","HC-62",dated="11/15/2026",body="Hi Dana,\n\nInvoice attached. Can you send us your new tax exemption certificate?\n\nThanks")
    assert "questions" in groups(page(store,settings))
def test_approval_title(box,store,settings):
    for i in range(6): box(f"ap{i}",f"2026-11-0{i+1}",f"PO 552{i} for your approval",f"Dana,\n\nPlease review and approve PO 552{i}. Can you also send me the budget?\n\nPat",PAT)
    rows=page(store,settings)["open"]; print([(g["label"],r["why"]) for g in rows for r in g["rows"]])
    assert all("approve" in r["why"] for g in rows for r in g["rows"])
def test_w9(box,store,settings):
    box("w","2026-11-09","W-9","Hi Dana,\n\nCan you send me your W-9 by Friday?\n\nThanks\nJoe",("Joe","joe@otherco.example")); assert "questions" in groups(page(store,settings))
def test_hold_nobody_can_place(box,store,settings):
    box("hz","2026-11-23","Zeta","Dana,\n\nPlease don't pay Zeta Roofing until we have the lien waiver.\n\nMike",MIKE)
    print("ASKS",[{k:a[k] for k in list(a)[:6]} for a in bills.board(store,settings,TODAY)["asks"]],[(a.source,a.status.value,a.title) for a,_ in store.list_actions()])
    assert page(store,settings)["open"]
def test_hold_put_in_december(box,store,settings):
    inv(box,"n9","2026-10-09","HC-9",dated="10/05/2026"); box("h9","2026-12-05","HC-9","Dana,\n\nPlease hold payment on HC-9.\n\nMike",MIKE)
    g=page(store,settings)["open"]; print([(x["label"],x["rows"][0]["why"]) for x in g]); assert "from before" not in g[0]["label"]
def test_request_as_question(box,store,settings):
    box("f","2026-11-15","Timesheets","Dana, please code these timesheets to job 14 and enter them by Monday.\n\nPat",PAT); g=page(store,settings)["open"]; print([(x["label"],x["rows"][0]["why"]) for x in g]); assert not g
def test_same_number_each_month(box,store,settings):
    for m in (11,12): box(f"a{m}",f"2026-{m}-05","Your bill",f"Invoice number: 700123\nBilling period: {m-1}/01/2026 - {m-1}/{31 if m==11 else 30}/2026\nAmount due: $88.50\nDue date: {m}/28/2026",("Lakeside Telecom","ar@lakesidetelecom.example"))
    assert late(store,settings)
def test_payapp_no(box,store,settings):
    box("p","2026-12-03","Pay application 3","Attached.",("Keystone Builders","ar@keystonebuilders.example"),pdf=("Pay App 3.pdf",["APPLICATION AND CERTIFICATE FOR PAYMENT","AIA DOCUMENT G702","APPLICATION NO: 3","APPLICATION DATE: 12/01/2026","PERIOD TO: 11/30/2026","PROJECT: Elm Street Tower","FROM CONTRACTOR: Keystone Builders","1. ORIGINAL CONTRACT SUM $500,000.00","8. CURRENT PAYMENT DUE $9,000.00"]))
    r,=late(store,settings); b=[b for g in bills.board(store,settings,TODAY)["groups"] for b in g["bills"]]; print("PA",r["number"],r["why"],b[0]["pay_app"]); assert r["number"]=="Pay app 3"
def test_second_notice(box,store,settings):
    inv(box,"a","2026-11-20","HC-1",P,dated="11/19/2026"); inv(box,"c","2026-12-15","HC-1",P,"SECOND NOTICE",total="$915.00",dated="11/19/2026"); print([(r["amount_label"],r["why"]) for r in late(store,settings)]); assert not late(store,settings)

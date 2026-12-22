# ruff: noqa
# Unfinished: tries at breaking the Month-end page. Run one by name: PYTHONPATH=tests:src pytest -s <this file>
import sys; sys.path.insert(0,'tests')
from test_month_end import *
import test_month_end as T
def run(store,settings,box,V,inv="02/12/2026",due="30/12/2026",came="2026-12-03",months=(NOV,),today=date(2026,12,31),pre="p"):
    for i,v in enumerate(V):
        n=f"{pre.upper()}C-{4400+i}"
        L=["Harbor Cleaning LLC","INVOICE",f"Invoice number: {n}",f"Invoice date: {inv}",*v.split("\n"),["Description","Amount"],["Services","$900.00"],"Total due: $900.00",f"Due date: {due}"]
        box(f"{pre}{i}",came,f"Invoice {n}","Hello Dana,\n\nPlease find our invoice attached.\n\nThanks,\nHarbor Cleaning",("Harbor Cleaning",f"ar@harborcleaning.example"),pdf=(f"{n}.pdf",L))
    for m in months:
        R={r["email_id"]:r for r in month_end.board(store,settings,today,m)["late"]}
        for i,v in enumerate(V):
            r=R.get(f"{pre}{i}"); print(m,("%-75s"%v.replace("\n"," // ")),"=>",r and r["why"])
def test_dayfirst(store,settings,box):
    run(store,settings,box,["Period: 1/11/2026 - 30/11/2026","Billing period 01/11/2026 - 30/11/2026","Service period: 01/11/26 to 30/11/26","Week ending 05/12/2026","Period to 05/11/2026","Service date 05/11/2026","Service period 02/11/2026 - 08/11/2026"])
def test_jan(store,settings,box):
    run(store,settings,box,["Service period: 12/01 - 12/31","period 12/15 - 1/14","Service period 12/15/26 - 1/14/27","Service period: December 15 - January 14, 2027","Service period: December 15 - January 14","Service period: Dec 15 - Jan 14, 2027","December rent","Services for December","Service period: 12/1 - 12/31/2026","Service period: Dec 1 - 31","W/E 1/2","W/E 12/31","Week ending January 2, 2027","Service dates: 12/28 - 1/3","Service period 1/1 - 1/31","Service period: 12/01/26 - 12/31/26","Hours 12/1 - 12/31","Rent for December","Period to 12/31","Service period: 12/01 to 12/31/2025","December 2025 rent"],inv="01/02/2027",due="01/30/2027",came="2027-01-04",months=(DEC,date(2027,1,1)),today=date(2027,1,20),pre="j")
def test_more(store,settings,box):
    run(store,settings,box,["Period to: December 5, 2026",
"November rent\nPrevious balance October rent $0.00","November rent\nOctober rent received, thank you","Service period: 11/01/2026 - 11/30/2026\nPayment received for period 10/01/2026 - 10/31/2026",
"Service period: 11/01/2026 - 11/30/2026\nNext billing period: 12/01/2026 - 12/31/2026",
"Service period: 11/01/2026 - 11/30/2026\nLast year usage 11/01/2025 - 11/30/2025",
"Service period: 11/01/2026 - 11/30/2026\nUsage last period 10/01/2026 - 10/31/2026",
"Service period: 11/01/2026 - 11/30/2026\nThe rent increases for services from January 2027",
"Service period: 11/01/2026 - 11/30/2026\nThank you for paying your October service",
"Service period: 11/01/2026 - 11/30/2026\nService charge from 12/01/2026 on late payment",
"Service period: 11/01/2026 - 11/30/2026\nOur office hours December 24 - 26: closed",
"Billing period: 12/01/2026 - 12/31/2026\nUsage period: 11/01/2026 - 11/30/2026",
"Previous period usage 11/01/2026 - 11/30/2026",
"Usage in the prior month 11/01/2026 - 11/30/2026",
"Usage history: Usage November 410 kWh",
"Your last bill: service period 11/01/2026 - 11/30/2026",
"Payment received for service period 11/01/2026 - 11/30/2026. Thank you.",
"Balance forward for service period 11/01/2026 - 11/30/2026",
"Credit for missed service 11/18/2026",
"Annual support 12/01/2026 - 11/30/2027\nLast delivered 11/18/2026",
"Period of performance: 11/01/2026 - 10/31/2027",
"Lease period: 11/01/2026 - 10/31/2027",
"Rental agreement for rental period 11/01/2024 to 11/30/2026",
"Extended warranty service period 11/15/2026 - 11/15/2027",
"Annual maintenance, service period 11/01/2026 - 10/31/2027",
"Your order was shipped 11/24/2026",
"Order received 11/24/2026",
"Quote accepted 11/24/2026",
"Work to be completed 11/24/2026",
"Interest period 11/01/2026 - 11/30/2026",
"Deposit for rental starting 12/10/2026\nQuote delivered 11/20/2026",
"November and December rent","Rent: November, December","Rent for November and December 2026",
"November rent increase","November Lease Payment","Rent November","Rent - November 2026","Rent Nov 26","Rent - Nov-26","Rent 11/2026","Service period 11/2026","Service month: 11/2026",
"Service period Nov 1st through Nov 30th, 2026","Service period: Sunday, November 1, 2026 - Monday, November 30, 2026","For the period November 1, 2026 through November 30, 2026",
"For the period beginning November 1, 2026 and ending November 30, 2026",
"Service period start: 11/01/2026\nService period end: 11/30/2026","Period start 11/01/2026 Period end 11/30/2026","Billing period from 11/01/2026 until 11/30/2026",
"Period: 11/01/2026 ~ 11/30/2026","Services provided 11/2, 11/9, 11/16","Attorney fees through 11/30/2026","Fees for November 2026","Monthly fee November 2026"],inv="12/02/2026",due="12/30/2026")

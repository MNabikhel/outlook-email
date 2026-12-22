"""ten.py [--port-sample 8130] [--port-many 8131] [--out ten.json] [--code CHECKOUT] [--only REGEX] [--reps 3] [--trace]
Does the ten commonest jobs in both views, on the sample and the many mailbox, at 1366x768, and prints a table (and the JSON).
Starts a fresh server of its own on each port (serve.py) and stops it at the end; a port already in use is refused.

What the columns are (all times are the browser's own clock, from the click or Enter to the first frame that shows the result):
  clicks/keys   what a person does, from the page the job starts on; typed words are "keys"
  ms            each step's median of --reps, added up; "worst" is the slowest single step (its median)
  glide         controls that moved >2 px in the first 300 ms after the result was shown (a panel sliding in, a list closing up)
  late          the same, later than that: how many, the most px, which. This is what makes a person miss
  moved         the same, from before the click to the end (a list closing up counts here)
  shift         the browser's layout-shift score after the click (also what it leaves out because of the click)
  under         what is under the pointer before -> after, when a second click would hit another thing
  focus         where the keys are afterwards ("body" = lost)
Second-click test: the button pressed again N ms after, at the same spot; how many things were marked done (1 = right)."""
import argparse, json, os, re, socket, statistics as st, subprocess, sys, time, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as Slow
T=Path(__file__).resolve().parent
a=argparse.ArgumentParser(); a.add_argument("--port-sample",type=int,default=8130); a.add_argument("--port-many",type=int,default=8131)
a.add_argument("--out",default=""); a.add_argument("--code",default="."); a.add_argument("--only",default="."); a.add_argument("--reps",type=int,default=3); a.add_argument("--trace",action="store_true"); a.add_argument("--boxes",default="sample,many")
A=a.parse_args()
import signal; signal.signal(signal.SIGTERM,lambda *_:sys.exit("stopped"))

# In every page: the time of the last press, the first frame `want` holds in (kept over a page load), and where controls stand.
JS=r"""(()=>{
const now=()=>performance.timeOrigin+performance.now(), get=k=>{try{return JSON.parse(sessionStorage.getItem('ten-'+k))}catch(e){return null}}, put=(k,v)=>{try{sessionStorage.setItem('ten-'+k,JSON.stringify(v))}catch(e){}};
const SEL='a[href],button,summary,input:not([type=hidden]),select,textarea,#list .item';
const name=e=>{const k=e.closest('[data-key],[data-email]');return (e.tagName+' '+(e.getAttribute('aria-label')||e.innerText||e.placeholder||e.name||'').replace(/\s+/g,' ').trim().slice(0,60)+(k?' @'+(k.dataset.key||k.dataset.email):'')).trim()};
const boxes=()=>{const out={},n={};for(const e of document.querySelectorAll(SEL)){const r=e.getBoundingClientRect();if(r.width<2||r.height<2||r.bottom<0||r.top>innerHeight||e.closest('.leaving,[hidden]')||!e.checkVisibility({visibilityProperty:true}))continue;let k=name(e);n[k]=(n[k]||0)+1;out[k+'#'+n[k]]=[Math.round(r.left),Math.round(r.top)]}return out};
const under=p=>{if(!p)return '';const e=document.elementFromPoint(p[0],p[1]);const c=e&&e.closest('a[href],button,summary,input,select,textarea,label');return c?name(c):''};
const focus=()=>{const e=document.activeElement;return !e||e===document.body?'body':name(e)||(e.id||e.className)};
let shift=0;try{new PerformanceObserver(l=>{const p=get('press');for(const e of l.getEntries())if(p&&performance.timeOrigin+e.startTime>=p.at)shift+=e.value}).observe({type:'layout-shift',buffered:true})}catch(e){}
const press=e=>{if(!get('want')||get('press'))return;if(e.type==='keydown'&&e.key!=='Enter')return;put('press',{at:now(),pos:e.type==='click'?[e.clientX,e.clientY]:null,under:e.type==='click'?under([e.clientX,e.clientY]):'',boxes:boxes()})};
addEventListener('click',press,true);addEventListener('keydown',press,true);
const look=()=>{const w=get('want'),p=get('press');if(w&&p&&!get('seen')&&document.body){let ok=false;try{ok=new Function('$','$$','shown','return ('+w+')')(s=>document.querySelector(s),s=>[...document.querySelectorAll(s)],shown)}catch(e){}
 if(ok)put('seen',{at:now(),boxes:boxes(),under:under(p.pos)})}
 const q=get('seen');if(q&&!get('calm')&&now()-q.at>300)put('calm',boxes());requestAnimationFrame(look)};
const shown=s=>{const e=typeof s==='string'?document.querySelector(s):s;if(!e||!e.checkVisibility({visibilityProperty:true}))return false;const r=e.getBoundingClientRect();return r.height>1&&r.bottom>0&&r.top<innerHeight&&(e.innerText||e.value||'x').trim()!==''};
requestAnimationFrame(look);
window.TEN={arm:w=>{for(const k of ['press','seen','calm'])sessionStorage.removeItem('ten-'+k);put('want',w);shift=0},seen:()=>get('seen')&&{ms:get('seen').at-get('press').at},
end:()=>{const p=get('press'),s=get('seen'),n=boxes(),diff=(a,b)=>{let c=0,m=0,w='';for(const k in a)if(b[k]){const d=Math.max(Math.abs(a[k][0]-b[k][0]),Math.abs(a[k][1]-b[k][1]));if(d>2){c++;if(d>m){m=d;w=k.replace(/#1$/,'')}}}return [c,m,w]};
 sessionStorage.removeItem('ten-want');return {ms:s.at-p.at,glide:diff(s.boxes,get('calm')||n),late:diff(get('calm')||n,n),moved:diff(p.boxes,n),shift:Math.round(shift*1e4)/1e4,before:p.under,at_seen:s.under,after:under(p.pos),focus:focus()}}};
})()"""

def ready(pg): pg.wait_for_function("()=>!location.pathname.startsWith('/app')||(document.body.classList.contains('ready')&&document.querySelector('#list .item'))",polling=30)

class Run:
    def __init__(s,pg,base): s.pg,s.base,s.steps,s.clicks,s.keys=pg,base,[],0,0
    def go(s,url):
        s.pg.goto(s.base+url,wait_until="load"); ready(s.pg); s.pg.wait_for_timeout(150)
    def press(s,name,what,want,settle,wait=8000):
        """One click (a selector or a locator) or Enter ("Enter"), and how long until `want` shows."""
        pg=s.pg
        if what!="Enter":
            loc=pg.locator(what).first if isinstance(what,str) else what
            loc.scroll_into_view_if_needed(timeout=3000); b=loc.bounding_box()
            x,y=b["x"]+min(b["width"]/2,120),b["y"]+b["height"]/2; pg.mouse.move(x,y,steps=2); pg.wait_for_timeout(90); s.clicks+=1
        pg.evaluate("w=>TEN.arm(w)",want)
        if what=="Enter": pg.keyboard.press("Enter"); s.keys+=1
        else: pg.mouse.click(x,y)
        end=time.time()+wait/1000
        while True:
            try:
                if pg.evaluate("()=>window.TEN&&TEN.seen()"): break
            except Exception: pass
            if time.time()>end: raise Slow(f"{name}: never saw {want}")
            pg.wait_for_timeout(15)
        pg.wait_for_timeout(700 if settle else 40)
        r=pg.evaluate("()=>TEN.end()"); r["step"]=name; s.steps.append(r)
    def type(s,words): s.pg.keyboard.type(words); s.keys+=len(words)

ROW="#list .item:not(.is-locked)"
def reader(id): return f"shown('.rd[data-email=\"{id}\"] .rd-subject')"
def ws_row(r,i,sel=ROW):
    rows=r.pg.locator(sel); row=rows.nth(i%max(1,rows.count())); key=row.locator(".item-main").get_attribute("href").split("/mail/")[1].split("?")[0]
    return row,key,row.get_attribute("data-key")
def cl_row(r,i,sel=".focus-item:not(.fraud)"):
    rows=r.pg.locator(sel+":visible"); row=rows.nth(i%max(1,rows.count())); return row,row.get_attribute("data-email")

def ws_today(r,i,z):
    r.go("/app/all"); r.press("Today","#rail-nav a[data-id=today]","$('.list-title').innerText.includes('Today')&&shown('#list .item')&&/left today|Nothing/.test($('#reader').innerText)",z)
def cl_today(r,i,z): r.go("/inbox"); r.press("Today","#rail-nav a[href='/']","shown('.headline')&&location.pathname==='/'",z)
def ws_open(r,i,z):
    r.go("/app"); row,id,_=ws_row(r,i); r.press("open",row.locator(".item-subj"),reader(id),z); return id
def cl_open(r,i,z,url="/"):
    r.go(url); row,id=cl_row(r,i); r.press("open",row.locator(".focus-top a"),f"shown('.drawer .preview[data-email-id=\"{id}\"] h2')",z); return id
def ws_done(r,i,z):
    r.go("/app"); row,id,key=ws_row(r,i); n=row.locator(".item-subj").inner_text()
    r.press("done",row.locator(".item-done"),f"shown('#toasts .toast-action')&&!$$('#list .item').some(e=>e.dataset.key==={json.dumps(key)}&&e.querySelector('.item-subj').innerText==={json.dumps(n)})",z)
def ws_undo(r,i,z):
    n=r.pg.locator(ROW).count(); r.press("undo","#toasts .toast-action",f"!$('#toasts .toast:not(.leaving) .toast-action')&&$$('{ROW}').length>={n}",z); r.pg.wait_for_timeout(200)
def cl_done(r,i,z):
    r.go("/"); row,id=cl_row(r,i); n=row.locator(".focus-top a").inner_text()
    r.press("done",row.locator(".focus-action button").first,"shown('#toast')&&$('#toast').innerText.startsWith('Marked done')",z)
def cl_undo(r,i,z): r.press("undo",r.pg.locator("#toast button",has_text="Undo"),"shown('#toast')&&$('#toast').innerText.startsWith('Put back')",z)
def ws_done_open(r,i,z):
    id=ws_open(r,i,False); r.steps.clear(); r.clicks=0
    r.press("done",".rd-bar [data-keep=done]",f"shown('.rd[data-email] .rd-subject')&&$('.rd[data-email]').dataset.email!=={json.dumps(id)}&&shown('#toasts .toast-action')",z)
def cl_done_open(r,i,z):
    cl_open(r,i,False); r.steps.clear(); r.clicks=0
    r.press("done",".drawer .preview-done button","shown('#toast')&&$('#toast').innerText.startsWith('Marked done')",z)
def ws_later(r,i,z):
    id=ws_open(r,i,z); r.press("Later",r.pg.locator(".rd-bar button",has_text="Later"),"shown('.later-choice')",z)
    r.press("choose",".later-choice >> nth=1",f"shown('#toasts .toast-action')&&$('#toasts').innerText.includes('Put away')&&shown('.rd[data-email] .rd-subject')&&$('.rd[data-email]').dataset.email!=={json.dumps(id)}",z)
def ws_unlater(r): r.pg.locator("#toasts .toast-action").click(); r.pg.wait_for_timeout(500)
def cl_later(r,i,z):
    r.go("/"); row,id=cl_row(r,i); r.press("Later",row.locator("details.later summary"),f"$('.focus-item[data-email=\"{id}\"] details.later').open&&shown('.focus-item[data-email=\"{id}\"] .later-menu button')",z)
    r.press("choose",row.locator(".later-menu button").nth(1),"shown('#toast')&&$('#toast').innerText.startsWith('Put away')",z)
def cl_unlater(r): r.pg.locator("#toast button",has_text="Undo").click(); r.pg.wait_for_timeout(500)
def ws_find(r,i,z):
    r.go("/app"); no=r.inv[i%len(r.inv)]; r.press("search box","#top .palette-btn","document.activeElement.closest('.palette')",z); r.type(no)
    r.press("Enter","Enter",f"shown('.rd[data-email] .rd-subject')&&$('#reader').innerText.includes('{no}')",z)
def cl_find(r,i,z):
    r.go("/"); no=r.inv[i%len(r.inv)]; r.press("search box",".top-search input","document.activeElement.name==='q'",z); r.type(no)
    r.press("Enter","Enter","location.pathname==='/inbox'&&shown('table.mail tbody a.subj')",z)
    r.press("open","table.mail tbody a.subj >> nth=0","shown('.drawer .preview h2')",z)
def ws_bill(r,i,z):
    r.go("/app"); r.press("Bills to pay","#rail-nav a[data-id=bills]","$('.list-title').innerText.includes('Bills')&&shown('#list .kind-bill')",z)
    sel="#list .kind-bill:not(.is-locked)"; row,id,_=ws_row(r,(i if r.files is None else r.files["ws"]),sel); r.press("open",row.locator(".item-subj"),reader(id),z)
    if r.files is not None: r.press("its file","#reader a.file-thumb >> nth=0","shown('.file-view')&&!/Drawing the pages|Opening the file/.test($('.file-view').innerText)&&$$('.file-view img, .file-view iframe, .file-view table, .file-view pre, .pvw p').some(e=>shown(e)&&(e.tagName!=='IMG'||e.naturalWidth>0))",z)
def cl_bill(r,i,z):
    r.go("/"); r.press("Bills to pay","#rail-nav a[href='/bills']","shown('.bill-totals')",z)
    rows=r.pg.locator(".bill-group table.bills tbody a.subj"); n=i if r.files is None else r.files["cl"]
    r.press("open",rows.nth(n),"shown('.drawer .preview h2')",z)
    if r.files is not None: r.press("its file",".drawer .file-list .file-actions a >> nth=0","location.pathname.includes('/files/')&&($$('.main img, .main table, .main pre').some(e=>shown(e)))",z)
def ws_draft(r,i,z):
    ws_open(r,i+3,False); r.pg.wait_for_timeout(250); r.steps[-1]["step"]="open"
    r.press("Draft reply",r.pg.locator(".rd-bar button",has_text="Draft reply"),"$('.draft .draft-text')&&shown('.draft .draft-text')&&$('.draft .draft-text').value.length>10",z); r.said=r.pg.locator(".draft .draft-note").inner_text(); r.pg.evaluate("()=>{sessionStorage.removeItem('closedesk-kept')}")
def cl_draft(r,i,z):
    cl_open(r,i+3,False); r.press("Draft a reply",".drawer [data-action=draft] >> nth=0","$('.drawer .draft-text').value.length>10&&shown('.drawer .draft-text')",z); r.said=r.pg.locator(".drawer .draft-note").inner_text(); r.pg.evaluate("()=>{sessionStorage.removeItem('closedesk-kept')}")
Q="What is overdue?"
def ask(r,z,btn,root):
    if r.pg.locator(root).is_visible(): r.pg.locator(btn).click(); r.pg.wait_for_timeout(250) # left open by the round before
    r.press("Ask CloseDesk",btn,f"document.activeElement.closest('{root}')&&document.activeElement.tagName==='TEXTAREA'",z); r.type(Q)
    r.press("Enter","Enter",f"$$('{root} .msg-text').some(e=>shown(e)&&!e.querySelector('.typing')&&e.innerText.length>30&&!e.closest('.pending,.user'))",z,20000)
    r.said=r.pg.locator(f"{root} .msg-text").last.inner_text()[:160]
def ws_ask(r,i,z): r.go("/app"); ask(r,z,"#chat-btn","#chat")
def cl_ask(r,i,z): r.go("/"); ask(r,z,"#chat-toggle","#chat")
def ws_fraud(r,i,z):
    r.go("/app"); row,id,_=ws_row(r,min(i,r.pg.locator("#list .item.is-locked").count()-1),"#list .item.is-locked")
    r.press("Review warning",row.locator(".item-done"),reader(id)+"&&shown('.rd-alert')",z)
    r.press("See the fraud check",".rd-alert-link","(()=>{const b=$('#rd-fraud').getBoundingClientRect();return b.top>=0&&b.top<innerHeight*.6})()",z)
def cl_fraud(r,i,z):
    r.go("/"); b=r.pg.locator(".focus-item .review-warning"); r.press("Review warning",b.nth(min(i,b.count()-1)),"$('#fraud')&&$('#fraud').getBoundingClientRect().top<innerHeight*.6&&shown('.fraud-panel h3')&&location.hash==='#fraud'",z)
def cold(url,want):
    def f(r,i,z): r.go("/static/icon.svg"); t=r.pg.goto(r.base+url); r.pg.evaluate("w=>new Promise(d=>{const f=()=>{try{if(new Function('$','return ('+w+')')(s=>document.querySelector(s)))return requestAnimationFrame(()=>d(1))}catch(e){}requestAnimationFrame(f)};f()})",want); r.steps.append(dict(step="load",ms=r.pg.evaluate("()=>performance.now()"),glide=[0,0,""],late=[0,0,""],moved=[0,0,""],shift=0,before="",at_seen="",after="",focus=""))
    return f
JOBS=[("1 open Today",ws_today,cl_today),("1b first page, cold",cold("/app","$('#list .item')&&$('#reader h1')"),cold("/","$('.headline')")),("2 open an email",ws_open,cl_open),("3 mark done, in the list",ws_done,cl_done),("4 undo",ws_undo,cl_undo),
("3b mark done, email open",ws_done_open,cl_done_open),("5 put away until later",ws_later,cl_later),("6 find an invoice by number",ws_find,cl_find),("7 check a bill",ws_bill,cl_bill),("8 draft a reply",ws_draft,cl_draft),("9 ask a question",ws_ask,cl_ask),("10 check a payment warning",ws_fraud,cl_fraud)]

def post(base,path,body): urllib.request.urlopen(urllib.request.Request(base+path,json.dumps(body).encode(),{"X-CloseDesk":"1","Content-Type":"application/json"})).read()
def get(base,path): return json.load(urllib.request.urlopen(urllib.request.Request(base+path,headers={"X-CloseDesk":"1"})))
def done_count(base): return get(base,"/api/tasks?status=done")["items"].__len__()+sum(get(base,f"/api/mail?folder={f}&done=1")["total"] for f in("important","informational","reference"))

def second(pg,base,view):
    """A press on the third row's Done, and another N ms after at the same spot: how many rows went."""
    out={}
    for how,gap in (("double-click",120),("double-click",350),("two clicks",650)):
        pg.goto(base+("/app" if view=="workspace" else "/"),wait_until="load"); ready(pg); pg.wait_for_timeout(250)
        rows=pg.locator(ROW if view=="workspace" else ".focus-item:not(.fraud):visible"); b=rows.nth(min(1,rows.count()-1)).locator(".item-done" if view=="workspace" else ".focus-action button >> nth=0"); b.scroll_into_view_if_needed(); q=b.bounding_box(); x,y=q["x"]+q["width"]/2,q["y"]+q["height"]/2
        n=get(base,"/api/state")["counts"]["open_actions"]; m=pg.mouse; m.move(x,y); pg.wait_for_timeout(100)
        c=2 if how=="double-click" else 1
        m.down(click_count=1); m.up(click_count=1); t=time.time()
        while time.time()-t<gap/1000: pg.wait_for_timeout(5)
        m.down(click_count=c); m.up(click_count=c); pg.wait_for_timeout(700); out[f"{how} {gap} ms"]=n-get(base,"/api/state")["counts"]["open_actions"]
    return out

def main():
    t0=time.time(); procs=[]; out={"rows":[],"second_click":{}}
    env={**os.environ,"PYTHONPATH":A.code+"/src","CD_TMP":str(T.parent/"tmpdata")}
    boxes=dict(sample=A.port_sample,many=A.port_many)
    try:
        for state,port in boxes.items():
            with socket.socket() as k:
                if k.connect_ex(("127.0.0.1",port))==0: sys.exit(f"port {port} is in use: stop that server, ten.py starts a fresh one")
            procs.append(subprocess.Popen([sys.executable,str(T/"serve.py"),state,str(port)],env=env,cwd=A.code,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL))
        for port in boxes.values():
            for _ in range(300):
                try: urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state"); break
                except urllib.error.HTTPError: break
                except Exception: time.sleep(.1)
        def mailbox(which): # the two mailboxes at the same time, each in a browser of its own
          with sync_playwright() as p:
            b=p.chromium.launch(executable_path="/opt/pw-browsers/chromium")
            for state,port in [which]:
                base=f"http://127.0.0.1:{port}"
                bills=[x for g in get(base,"/api/bills")["groups"] for x in g["bills"]]
                mail=lambda x: get(base,f"/api/mail/{x['id']}")
                withfile=next((i for i,x in enumerate(bills[:12]) if any(not f.get("locked") for f in mail(x)["attachments"])),None)
                for v,view in enumerate(("workspace","classic")):
                    c=b.new_context(viewport=dict(width=1366,height=768)); c.add_init_script(JS); pg=c.new_page(); pg.set_default_timeout(4000); errs=[]; pg.on("pageerror",lambda e:errs.append(str(e)))
                    for job in JOBS:
                        if not re.search(A.only,job[0]+" "+view+" "+state): continue
                        reps=[]; said=""; fail=""; j0=time.time()
                        for i in range(A.reps):
                            r=Run(pg,base); r.files=None if withfile is None else dict(ws=withfile,cl=withfile); r.said=""; r.inv=[x["invoice"] for x in bills if x["invoice"]][:3]
                            try:
                                if job[0].startswith("4"): JOBS[3][1+v](r,i,False); r.steps.clear(); r.clicks=0
                                job[1+v](r,i,i==0); reps.append(r); said=said or r.said
                                if job[0].startswith("5"): (ws_unlater,cl_unlater)[v](r)
                                if job[0].startswith("3"): (r.pg.locator("#toasts .toast-action") if v==0 else r.pg.locator("#toast button",has_text="Undo")).first.click(); r.pg.wait_for_timeout(350)
                            except Exception as e: fail=str(e).split("\n")[0][:200]; break
                        row=dict(box=state,view=view,job=job[0],clicks=reps[0].clicks if reps else None,keys=reps[0].keys if reps else None,said=said,fail=fail,errors=errs[:]); errs.clear()
                        if reps:
                            row["steps"]=[{**s,"ms":round(st.median(x.steps[k]["ms"] for x in reps)),"all":[round(x.steps[k]["ms"]) for x in reps]} for k,s in enumerate(reps[0].steps)]
                            row["ms"]=sum(s["ms"] for s in row["steps"]); row["worst"]=max(row["steps"],key=lambda s:s["ms"])["ms"]
                        row["took"]=round(time.time()-j0,1); out["rows"].append(row)
                        if A.trace: print(state,view,job[0],row["took"],"s",fail,file=sys.stderr,flush=True)
                    if re.search(A.only,"second click"): out["second_click"][f"{state} {view}"]=second(pg,base,view)
                    c.close()
            b.close()
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(2) as pool: list(pool.map(mailbox,[w for w in boxes.items() if w[0] in A.boxes.split(",")]))
    finally:
        for q in procs: q.terminate()
        for q in procs: q.wait()
    out["seconds"]=round(time.time()-t0)
    if A.out: Path(A.out).write_text(json.dumps(out,indent=1))
    print("| job | view | mailbox | clicks+keys | ms (worst step) | glide | late moves | moved | shift | under pointer | focus |\n|---|---|---|---|---|---|---|---|---|---|---|")
    for w in sorted(out["rows"],key=lambda w:([j[0] for j in JOBS].index(w["job"]),w["view"]<"d",w["box"]<"n")):
        if "steps" not in w: print(f"| {w['job']} | {w['view']} | {w['box']} | FAILED {w['fail']} |"); continue
        g=max((s["glide"] for s in w["steps"]),key=lambda x:x[1]); l=max((s["late"] for s in w["steps"]),key=lambda x:x[1]); m=max((s["moved"] for s in w["steps"]),key=lambda x:x[1]); e=w["steps"][-1]
        diff=[f"{s['step']}: {s['before'][:34]} -> {s['after'][:34]}" for s in w["steps"] if s["before"]!=s["after"] and s["after"]]
        print(f"| {w['job']} | {w['view']} | {w['box']} | {w['clicks']}+{w['keys']} | {w['ms']} ({w['worst']}) | {g[0]}, {g[1]} px | {l[0]}, {l[1]} px {l[2][:30]} | {m[0]}, {m[1]} px | {max(s['shift'] for s in w['steps'])} | {'; '.join(diff) or 'same or nothing'} | {e['focus'][:40]} |"+(f" FAIL {w['fail']}" if w["fail"] else "")+(f" ERR {w['errors'][:1]}" if w["errors"] else ""))
        if A.trace:
            for s in w["steps"]: print("    ",json.dumps(s))
    for k,v in out["second_click"].items(): print("second click",k,v)
    print(out["seconds"],"s")
main()

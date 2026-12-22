"""shoot.py OUT [--port sample=8103 ...] [--states a,b] [--sizes laptop,desktop,zoom,phone] [--looks light,dark,cb,cbdark,large,larger] [--pages regex] [--audit] [--full]
Screenshots OUT/<state>-<page>-<size>-<look>.png and, with --audit, OUT/audit.json: axe faults, sideways scroll, cut-off text, small targets."""
import argparse, asyncio, json, re
from pathlib import Path
from playwright.async_api import async_playwright
a=argparse.ArgumentParser(); a.add_argument("out"); a.add_argument("--port",nargs="*",default=[]); a.add_argument("--states",default="sample")
a.add_argument("--sizes",default="laptop,desktop,zoom,phone"); a.add_argument("--looks",default="light"); a.add_argument("--pages",default="."); a.add_argument("--audit",action="store_true"); a.add_argument("--full",action="store_true"); a.add_argument("-j",type=int,default=5)
A=a.parse_args()
PORT=dict(empty=8101,one=8102,sample=8103,many=8104); PORT.update({k:int(v) for k,v in (p.split("=") for p in A.port)})
SIZE=dict(laptop=(1366,768,1),desktop=(1920,1080,1),zoom=(683,384,2),phone=(400,800,1))
CL={"c-today":"/","c-digest":"/digest","c-digests":"/digests","c-important":"/folder/important","c-info":"/folder/informational","c-reference":"/folder/reference","c-actions":"/actions","c-actions-done":"/actions?status=done","c-later":"/later","c-inbox":"/inbox","c-noresult":"/inbox?q=zzzz","c-attachments":"/attachments","c-coding":"/coding","c-bills":"/bills","c-fraud":"/fraud","c-settings":"/settings","c-chat":"/chat/window","c-missing":"/inbox/nothing-here"}
WS={"w-today":"/app","w-important":"/app/folder/important","w-info":"/app/folder/informational","w-reference":"/app/folder/reference","w-all":"/app/all","w-noresult":"/app/all?q=zzzz","w-tasks":"/app/tasks","w-later":"/app/later","w-fraud":"/app/fraud","w-bills":"/app/bills","w-coding":"/app/coding","w-digest":"/app/digest","w-calendar":"/app/calendar","w-calmonth":"/app/calendar?view=month","w-settings":"/app/settings","w-missing":"/app/mail/nothing-here"}
DEMO={"c-mail":"/inbox/demo-inv-10482","c-file":"/inbox/demo-inv-10482/files/1","w-mail":"/app/mail/demo-inv-10482","w-file":"/app/mail/demo-inv-10482/file/1","w-trace":"/app/trace/demo-inv-10482","c-held":"/inbox/HELD","w-held":"/app/mail/HELD"}
AXE=(Path(__file__).parent/"package/axe.min.js").read_text()
CHECK="""()=>{const vis=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>1&&r.height>1&&s.visibility!=='hidden'&&!e.closest('[hidden],[aria-hidden=true]')};
const name=e=>e.tagName.toLowerCase()+(e.className&&e.className.baseVal===undefined?'.'+String(e.className).trim().split(/\\s+/).join('.'):'')+' "'+(e.innerText||e.getAttribute('aria-label')||'').trim().slice(0,50)+'"';
const cut=[],small=[];for(const e of document.querySelectorAll('body *')){if(!vis(e))continue;const s=getComputedStyle(e);
if((s.overflowX==='hidden'||s.overflowX==='clip')&&e.scrollWidth>e.clientWidth+1&&e.innerText&&!e.title)cut.push(name(e));
if(e.matches('a,button,input:not([type=hidden]),select,summary')){const r=e.getBoundingClientRect();if((r.height<24||r.width<24)&&s.display!=='inline')small.push(name(e)+' '+Math.round(r.width)+'x'+Math.round(r.height))}}
return {sideways:document.documentElement.scrollWidth-innerWidth,cut:[...new Set(cut)].slice(0,15),small:[...new Set(small)].slice(0,15)}}"""
async def main():
    out=Path(A.out); out.mkdir(parents=True,exist_ok=True); audit={}; sem=asyncio.Semaphore(A.j)
    async with async_playwright() as p:
        b=await p.chromium.launch(executable_path="/opt/pw-browsers/chromium")
        async def one(state,page,url,size,look):
            async with sem:
                w,h,d=SIZE[size]
                c=await b.new_context(viewport=dict(width=w,height=h),device_scale_factor=d,color_scheme="dark" if "dark" in look else "light")
                attrs={}
                if look.startswith("cb"): attrs["data-colors"]="color-blind"
                if look.startswith("larg"): attrs["data-text-size"]=look
                pg=await c.new_page(); errs=[]; pg.on("pageerror",lambda e:errs.append(str(e)))
                if attrs: await pg.add_init_script("new MutationObserver((m,o)=>{const r=document.documentElement;if(r){o.disconnect();for(const [k,v] of Object.entries(%s))r.setAttribute(k,v)}}).observe(document,{childList:true})"%json.dumps(attrs))
                key=f"{state}-{page}-{size}-{look}"
                try:
                    await pg.goto(f"http://127.0.0.1:{PORT[state]}{url}",wait_until="networkidle",timeout=20000); await pg.wait_for_timeout(250)
                    await pg.screenshot(path=out/f"{key}.png",full_page=A.full)
                    if A.audit:
                        r=await pg.evaluate(CHECK); await pg.evaluate(AXE)
                        r["axe"]=await pg.evaluate("async()=>(await axe.run(document,{resultTypes:['violations']})).violations.map(v=>[v.id,v.impact,v.nodes.length,v.nodes.slice(0,4).map(n=>n.target.join(' ')+' '+(n.any[0]?n.any[0].message:'').slice(0,140))])")
                        r["errors"]=errs; audit[key]=r
                except Exception as e: audit[key]={"FAILED":str(e)[:200]}
                await c.close()
        jobs=[]
        for st in A.states.split(","):
            pages={**CL,**WS}
            if st in("sample","many"):
                import urllib.request
                r=json.load(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORT[st]}/api/fraud",headers={"X-CloseDesk":"1"})))
                m=re.search(r'"(?:id|email_id)": "([^"]+)"',json.dumps(r)); held=m.group(1) if m else "x"
                pages.update({k:v.replace("HELD",held) for k,v in DEMO.items()})
            for n,u in pages.items():
                if re.search(A.pages,n):
                    for s in A.sizes.split(","):
                        for l in A.looks.split(","): jobs.append(one(st,n,u,s,l))
        await asyncio.gather(*jobs); await b.close()
    if audit: (out/"audit.json").write_text(json.dumps(audit,indent=1))
    print(len(jobs),"shots",[k for k,v in audit.items() if "FAILED" in v])
asyncio.run(main())

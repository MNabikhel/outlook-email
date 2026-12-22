import json,sys,collections
d=json.load(open(sys.argv[1])); by=collections.defaultdict(lambda: collections.defaultdict(list))
for k,r in d.items():
    if "FAILED" in r: print("FAILED",k,r["FAILED"]); continue
    if r["sideways"]>0: by["SIDEWAYS"][""].append(f"{k}:{r['sideways']}")
    for e in r["errors"]: by["ERROR"][e[:100]].append(k)
    for c in r["cut"]: by["cut"][c].append(k)
    for c in r["small"]: by["small"][c].append(k)
    for v in r["axe"]:
        for n in v[3]: by["axe "+v[0]+" "+str(v[1])][n[:170]].append(k)
for kind,x in sorted(by.items()):
    print("##",kind)
    for w,ks in sorted(x.items(),key=lambda t:-len(t[1]))[:14]: print("  ",len(ks),w.replace("\n"," "),"|",ks[:4])

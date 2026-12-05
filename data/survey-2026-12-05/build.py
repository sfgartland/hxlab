import json, re
exec(open("curated.py").read())
P=json.load(open("prs_scored.json")); M={int(k):v for k,v in json.load(open("merge.json")).items()}
G=json.load(open("greedy.json")); gm=set(G["merged"]); gf={int(k):v for k,v in G["failed"].items()}
D=json.load(open("digest.json"))
rows=[]
for p in P:
    n=p["number"]; c=C.get(n)
    stance=""
    if p["maint_approved"]: stance="approved"
    elif p["maint_changes"]: stance="changes requested"
    elif p["maint_reviews"]: stance="reviewed"
    rows.append({"n":n,"t":p["title"],"k":p["kind"],"a":(p["author"] or {}).get("login",""),
      "add":p["additions"],"del":p["deletions"],"files":p["changedFiles"],"d":p["demand"],"draft":p["isDraft"],
      "created":p["createdAt"][:10],"updated":p["updatedAt"][:10],
      "clean":M[n]["clean"],"cf":[f for f in M[n].get("files",[])][:8],
      "stack":"in" if n in gm else ("conflict" if n in gf else "-"),"with":gf.get(n,{}).get("with",[])[:6],
      "stance":stance,"m":p["maturity"],"labels":[l for l in p["labels_"]],
      "tier":c[0] if c else "","group":c[1] if c else "","note":c[2] if c else ""})
rows.sort(key=lambda r:-r["d"])
open("data.json","w").write("[\n"+",\n".join(json.dumps(r,ensure_ascii=False) for r in rows)+"\n]\n")
print(len(rows), sum(1 for r in rows if r["tier"]))

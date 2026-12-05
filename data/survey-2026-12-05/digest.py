import json, subprocess, sys
MAINT={"the-mikedavis","archseer","pascalkuthe","dead10ck","kirawi","sudormrfbin","gabydd"}
Q='''query($n:Int!){repository(owner:"helix-editor",name:"helix"){pullRequest(number:$n){
 comments(last:40){nodes{author{login} createdAt body}}
 reviews(last:30){nodes{author{login} state submittedAt body comments(first:3){nodes{body}}}}
 timelineItems(last:15, itemTypes:[CROSS_REFERENCED_EVENT]){nodes{... on CrossReferencedEvent{source{... on PullRequest{number state title}}}}}
}}}'''
out={}
for n in open(sys.argv[1]).read().split():
    r=json.loads(subprocess.run(["gh","api","graphql","-f",f"query={Q}","-F",f"n={n}"],capture_output=True,text=True).stdout)
    pr=r["data"]["repository"]["pullRequest"]
    items=[]
    for c in pr["comments"]["nodes"]:
        items.append((c["createdAt"],(c["author"] or {}).get("login"),"comment",c["body"]))
    for rv in pr["reviews"]["nodes"]:
        b=rv["body"] or ""
        b+= " | " + " | ".join(x["body"] for x in rv["comments"]["nodes"])
        items.append((rv["submittedAt"] or "",(rv["author"] or {}).get("login"),"review:"+rv["state"],b))
    items.sort()
    maint=[i for i in items if i[1] in MAINT][-3:]
    lastany=[i for i in items if i[1] not in MAINT and i[1]!="github-actions"][-2:]
    xref=[(x["source"].get("number"),x["source"].get("state"),x["source"].get("title","")[:50]) for x in pr["timelineItems"]["nodes"] if x.get("source") and x["source"].get("number")]
    out[n]={"maint":[(a[:10],b,k,t[:500]) for a,b,k,t in maint],"last":[(a[:10],b,k,t[:300]) for a,b,k,t in lastany],"xref":xref}
    print(n,file=sys.stderr,end=" ")
json.dump(out,open("digest.json","w"))

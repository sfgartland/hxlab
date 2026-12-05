import json, subprocess, os
R="/home/severingartland/programing_linux/helix"
P={p["number"]:p for p in json.load(open("prs_scored.json"))}; M={int(k):v for k,v in json.load(open("merge.json")).items()}
REJECTED={4545,15220,14664,13468,11738}  # maintainer-opposed or superseded
order_kind={"code-fix":0,"code-refactor":1,"code-feature":2,"language":3,"theme":4,"other":5}
cands=[n for n,p in P.items() if M[n]["clean"] and p["kind"] in order_kind and n not in REJECTED]
cands.sort(key=lambda n:(order_kind[P[n]["kind"]],-P[n]["maturity"],-P[n]["demand"]))
def git(*a,**k): return subprocess.run(["git","-C",R,*a],capture_output=True,text=True,**k)
env=dict(os.environ,GIT_AUTHOR_NAME="x",GIT_AUTHOR_EMAIL="x@x",GIT_COMMITTER_NAME="x",GIT_COMMITTER_EMAIL="x@x")
cur=git("rev-parse","origin/master").stdout.strip()
merged=[];failed={}
filesof={}
for n in cands:
    r=git("merge-tree","--write-tree","--name-only","--no-messages",cur,f"refs/remotes/pr/{n}")
    if r.returncode==0:
        tree=r.stdout.split()[0]
        cur=subprocess.run(["git","-C",R,"commit-tree",tree,"-p",cur,"-p",f"refs/remotes/pr/{n}","-m",f"merge #{n}"],capture_output=True,text=True,env=env).stdout.strip()
        merged.append(n)
        filesof[n]=set(git("diff","--name-only",f"origin/master...refs/remotes/pr/{n}").stdout.split())
    else:
        cf=r.stdout.strip().split("\n")[1:]
        blame=sorted({m for m in merged for f in cf if f in filesof[m]})
        failed[n]={"files":cf,"with":blame}
git("update-ref","refs/heads/survey/greedy-all",cur)
json.dump({"merged":merged,"failed":failed,"head":cur},open("greedy.json","w"))
import collections
print("merged",len(merged),"failed",len(failed)); print(collections.Counter(P[n]["kind"] for n in merged)); print(collections.Counter(P[n]["kind"] for n in failed))
for n,f in failed.items(): print(n,P[n]["kind"][:8],P[n]["title"][:55],"| files:",",".join(x.split("/")[-1] for x in f["files"][:3]),"| with:",f["with"][:5])

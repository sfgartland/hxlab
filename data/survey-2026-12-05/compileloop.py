import json, subprocess, os, re, sys
S="/tmp/claude-1000/-home-severingartland-programing-linux-helix/5bc9b52e-d001-4619-a2c4-fc8020879b26/scratchpad"
R="/home/severingartland/programing_linux/helix"; WT=S+"/greedy-wt"
P={p["number"]:p for p in json.load(open("prs_scored.json"))}; M={int(k):v for k,v in json.load(open("merge.json")).items()}
REJECTED={4545,15220,14664,13468,11738}
order_kind={"code-fix":0,"code-refactor":1,"code-feature":2,"language":3,"theme":4,"other":5}
env=dict(os.environ,GIT_AUTHOR_NAME="x",GIT_AUTHOR_EMAIL="x@x",GIT_COMMITTER_NAME="x",GIT_COMMITTER_EMAIL="x@x")
def git(*a,cwd=R): return subprocess.run(["git","-C",cwd,*a],capture_output=True,text=True,env=env)
excluded={10913:["uses str::as_str (unstable on 1.95) after upstream path type change"],15599:["calls char_width removed from helix-tui buffer"],16382:["new code uses once_cell, which master removed"],15199:["changes paste() signature; other call sites not updated"]}
log=[]
def stack():
    cands=[n for n,p in P.items() if M[n]["clean"] and p["kind"] in order_kind and n not in REJECTED and n not in excluded]
    cands.sort(key=lambda n:(order_kind[P[n]["kind"]],-P[n]["maturity"],-P[n]["demand"]))
    cur=git("rev-parse","origin/master").stdout.strip(); merged=[]; failed=[]
    for n in cands:
        r=git("merge-tree","--write-tree","--no-messages",cur,f"refs/remotes/pr/{n}")
        if r.returncode==0:
            cur=git("commit-tree",r.stdout.split()[0],"-p",cur,"-p",f"refs/remotes/pr/{n}","-m",f"merge #{n}").stdout.strip(); merged.append(n)
        else: failed.append(n)
    return cur,merged,failed
for rnd in range(25):
    cur,merged,failed=stack()
    git("checkout","--detach","-f",cur,cwd=WT)
    r=subprocess.run(["cargo","check","--workspace","--all-targets","--message-format","short"],cwd=WT,capture_output=True,text=True,env=dict(env,HELIX_DISABLE_AUTO_GRAMMAR_BUILD="1",CARGO_TARGET_DIR=S+"/target"))
    errs=[l for l in r.stderr.split("\n") if re.search(r"error(\[E\d+\])?:",l) and ":" in l.split("error")[0]]
    print(f"round {rnd}: merged {len(merged)} errors {len(errs)}",flush=True)
    if r.returncode==0: break
    culprits=set()
    for e in errs[:30]:
        m=re.match(r"([^:]+):(\d+):",e)
        if not m: continue
        f,l=m.group(1),m.group(2)
        b=git("blame","-L",f"{l},{l}","--porcelain",f,cwd=WT).stdout.split()
        if not b: continue
        c=b[0]
        cont=git("for-each-ref","--contains",c,"--format=%(refname:short)",*[f"refs/remotes/pr/{n}" for n in merged]).stdout.split()
        prs=[int(x.split("/")[-1]) for x in cont]
        if prs and not git("merge-base","--is-ancestor",c,"origin/master").returncode==0:
            culprits.add(min(prs,key=lambda n:merged.index(n)))
        else:
            # error is in master code: caused by an API change from some merged PR touching that file
            touch=[n for n in merged if f in git("diff","--name-only",f"origin/master...refs/remotes/pr/{n}").stdout.split()]
            if touch: culprits.add(touch[-1])
    if not culprits:
        print("could not attribute:",errs[:5]); break
    for n in culprits:
        excluded[n]=[e for e in errs if True][:3]; print("  exclude",n,P[n]["title"][:60],"|",excluded[n][0][:140],flush=True)
json.dump({"excluded":{str(k):v for k,v in excluded.items()},"merged":merged,"failed":failed,"head":cur,"ok":r.returncode==0},open("compile.json","w"))
git("update-ref","refs/heads/survey/greedy-compiles",cur)
print("final ok" if r.returncode==0 else "final NOT ok", len(merged))

import json, subprocess
R="/home/severingartland/programing_linux/helix"
P=json.load(open("prs_scored.json"))
res={}
for p in P:
    n=p["number"]; ref=f"refs/remotes/pr/{n}"
    r=subprocess.run(["git","-C",R,"merge-tree","--write-tree","--name-only","--no-messages","origin/master",ref],capture_output=True,text=True)
    if r.returncode==0: res[n]={"clean":True,"files":[],"tree":r.stdout.split()[0]}
    elif r.returncode==1:
        lines=r.stdout.strip().split("\n"); res[n]={"clean":False,"files":lines[1:],"tree":lines[0]}
    else: res[n]={"clean":None,"err":r.stderr[:200]}
    # commits behind
json.dump(res,open("merge.json","w"))
import collections
print(collections.Counter((p["kind"],res[p["number"]]["clean"]) for p in P))

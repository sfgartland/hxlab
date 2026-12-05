import json
rows=json.load(open("data.json")); C=json.load(open("compile.json"))
merged=set(C["merged"]); exc={int(k) for k in C["excluded"]}
for r in rows:
    if r["n"] in exc: r["stack"]="dropped"
    elif r["n"] in merged: r["stack"]="in"
    elif r["stack"]=="in": r["stack"]="conflict"
open("site/data.json","w").write("[\n"+",\n".join(json.dumps(r,ensure_ascii=False) for r in rows)+"\n]\n")
s={"compiles":len(merged) if C["ok"] else "–","compile_label":(f"compile together after dropping {len(exc)} that broke the build" if C["ok"] else "compile loop did not converge")}
json.dump(s,open("site/summary.json","w")); print(s, sorted(exc))

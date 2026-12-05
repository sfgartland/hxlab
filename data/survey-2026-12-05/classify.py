import json, re, collections
P=json.load(open("prs.json"))
MAINT={"the-mikedavis","archseer","pascalkuthe","dead10ck","kirawi","sudormrfbin","gabydd"}
def kind(p):
    files=[f["path"] for f in p["files"]["nodes"]]
    t=p["title"].lower()
    code=[f for f in files if re.match(r"helix-[a-z-]+/src/|xtask/|helix-term/tests",f) or f.endswith(".rs")]
    if any(l["name"]=="dependencies" for l in p["labels"]["nodes"]) or (files and all(f in("Cargo.lock","Cargo.toml") or f.startswith(".github") or f.endswith("Cargo.toml") for f in files) and not code): return "deps/ci"
    if files and all(f.startswith("runtime/themes") or f.startswith("book/") for f in files): return "theme"
    if files and not code and all(f.startswith(("runtime/","languages.toml","book/src/generated","book/")) for f in files):
        return "docs" if all(f.startswith("book/") for f in files) else "language"
    if not code: return "other"
    if re.match(r"^(fix|bug|fixes|correct|prevent|avoid|don't|do not|handle)\b|^fix[:(]|panic|crash",t): return "code-fix"
    if re.match(r"^(refactor|chore|perf|minor|cleanup|style|test|ci|docs?)\b",t): return "code-refactor"
    return "code-feature"
for p in P:
    p["kind"]=kind(p)
    revs=p["reviews"]["nodes"]
    mr=[r for r in revs if r["author"] and r["author"]["login"] in MAINT]
    p["maint_reviews"]=len(mr)
    p["maint_reviewers"]=sorted({r["author"]["login"] for r in mr})
    last={}
    for r in sorted(mr,key=lambda r:r["submittedAt"] or ""):
        if r["state"] in("APPROVED","CHANGES_REQUESTED"): last[r["author"]["login"]]=r["state"]
    p["maint_approved"]=sorted(k for k,v in last.items() if v=="APPROVED")
    p["maint_changes"]=sorted(k for k,v in last.items() if v=="CHANGES_REQUESTED")
    p["labels_"]= [l["name"] for l in p["labels"]["nodes"]]
    p["demand"]=p["reactions"]["totalCount"]+p["heart"]["totalCount"]+sum(i["reactions"]["totalCount"] for i in p["closingIssuesReferences"]["nodes"])
    p["linked"]=[(i["number"],i["reactions"]["totalCount"]) for i in p["closingIssuesReferences"]["nodes"]]
    p["has_tests"]=any("tests" in f["path"] or "test" in f["path"].split("/")[-1] for f in p["files"]["nodes"])
    p["by_maint"]=(p["author"] or {}).get("login") in MAINT
    p["size"]=p["additions"]+p["deletions"]
    # maturity score
    m=0
    m+= 3*len(p["maint_approved"]) - 3*len(p["maint_changes"])
    m+= min(p["maint_reviews"],4)
    m+= 2 if p["mergeable"]=="MERGEABLE" else (-1 if p["mergeable"]=="CONFLICTING" else 0)
    m+= -4 if p["isDraft"] else 0
    L=p["labels_"]
    m+= 2*("S-waiting-on-review" in L) -2*("S-waiting-on-author" in L) -2*("S-needs-discussion" in L) -3*("S-experimental" in L) -5*("R-wontfix" in L) -2*("S-inactive" in L)
    m+= 1 if p["has_tests"] else 0
    m+= 2 if p["by_maint"] else 0
    p["maturity"]=m
json.dump(P,open("prs_scored.json","w"))
print(collections.Counter(p["kind"] for p in P))

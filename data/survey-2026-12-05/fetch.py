import json, subprocess, sys
Q = '''query($cursor:String){ repository(owner:"helix-editor",name:"helix"){ pullRequests(states:OPEN, first:50, after:$cursor){
 pageInfo{hasNextPage endCursor}
 nodes{ number title isDraft createdAt updatedAt additions deletions changedFiles mergeable reviewDecision
  author{login} authorAssociation
  labels(first:20){nodes{name}}
  reactions(content:THUMBS_UP){totalCount}
  heart: reactions(content:HEART){totalCount}
  comments{totalCount}
  reviews(first:50){nodes{state author{login} authorAssociation submittedAt}}
  files(first:100){nodes{path additions deletions}}
  closingIssuesReferences(first:5){nodes{number title reactions(content:THUMBS_UP){totalCount}}}
  bodyText
 }}}}'''
out=[]; cursor=None
while True:
    args=["gh","api","graphql","-f",f"query={Q}"]
    if cursor: args+=["-f",f"cursor={cursor}"]
    r=json.loads(subprocess.run(args,capture_output=True,text=True,check=True).stdout)
    pr=r["data"]["repository"]["pullRequests"]; out+=pr["nodes"]
    print(len(out),file=sys.stderr)
    if not pr["pageInfo"]["hasNextPage"]: break
    cursor=pr["pageInfo"]["endCursor"]
for p in out: p["bodyText"]=p["bodyText"][:1500]
json.dump(out,open("prs.json","w"))

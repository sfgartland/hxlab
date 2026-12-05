"""Fetch open pull request metadata from GitHub through the gh CLI."""
import json
import subprocess

QUERY = """query($cursor:String){ repository(owner:"helix-editor",name:"helix"){ pullRequests(states:OPEN, first:50, after:$cursor){
 pageInfo{hasNextPage endCursor}
 nodes{ number title isDraft createdAt updatedAt additions deletions changedFiles mergeable headRefOid
  author{login}
  labels(first:20){nodes{name}}
  reactions(content:THUMBS_UP){totalCount}
  heart: reactions(content:HEART){totalCount}
  reviews(first:50){nodes{state author{login} submittedAt}}
  files(first:100){nodes{path}}
  closingIssuesReferences(first:5){nodes{number reactions(content:THUMBS_UP){totalCount}}}
  body
 }}}}"""


def fetch_open_prs() -> list[dict]:
    out: list[dict] = []
    cursor = None
    while True:
        args = ["gh", "api", "graphql", "-f", f"query={QUERY}"]
        if cursor:
            args += ["-f", f"cursor={cursor}"]
        r = subprocess.run(args, capture_output=True, text=True, check=True)
        page = json.loads(r.stdout)["data"]["repository"]["pullRequests"]
        for node in page["nodes"]:
            node["body"] = (node.get("body") or "")[:4000]
        out += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return out
        cursor = page["pageInfo"]["endCursor"]

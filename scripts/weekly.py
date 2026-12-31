"""Rewrite the README activity section from the last 7 days of GitHub activity.

The profile (and its Actions logs) are public: private repository names must never be written or printed.
"""
import json, os, re, urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone

USER = "leolionart"
SKIP = {f"{USER}/{USER}", f"{USER}/github-stats"}  # bot commits only
START, END = "<!--START_SECTION:activities-->", "<!--END_SECTION:activities-->"
VN = timezone(timedelta(hours=7))

def rest(path):
    req = urllib.request.Request("https://api.github.com" + path,
        headers={"Authorization": f"bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)

def commits_by_repo(since):
    """Count commits per repository, listing each recently pushed repo directly.

    The commit search index lags and skips forks, so it is only used to add repos the token does not list
    (e.g. upstream projects). Commits are deduplicated by SHA, so a fork does not count its upstream's twice.
    """
    stamp = f"{since:%Y-%m-%dT%H:%M:%SZ}"
    repos, seen = {}, set()

    def add(repo, sha):
        if sha not in seen:
            seen.add(sha)
            repos.setdefault(repo["full_name"], [repo, 0])[1] += 1

    for page in range(1, 11):  # search API stops at 1000 results
        items = rest(f"/search/commits?q=author:{USER}+author-date:>={stamp}&per_page=100&page={page}")["items"]
        for item in items:
            add(item["repository"], item["sha"])
        if len(items) < 100:
            break

    page, recent = 1, []
    while True:
        batch = rest(f"/user/repos?sort=pushed&per_page=100&page={page}")
        recent += [r for r in batch if (r["pushed_at"] or "") >= stamp]
        if len(batch) < 100 or (batch[-1]["pushed_at"] or "") < stamp:
            break
        page += 1
    for repo in recent:
        page = 1
        while True:
            try:
                commits = rest(f"/repos/{repo['full_name']}/commits?author={USER}&since={stamp}&per_page=100&page={page}")
            except OSError as e:  # never print the repo name, it may be private
                print(f"Skipped one repository: {getattr(e, 'code', type(e).__name__)}")
                break
            for c in commits:
                if c["commit"]["author"]["date"] >= stamp:
                    add(repo, c["sha"])
            if len(commits) < 100:
                break
            page += 1
    return repos

def gql(query, **variables):
    req = urllib.request.Request("https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={"Authorization": f"bearer {os.environ['GH_TOKEN']}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        body = json.load(r)
    if body.get("errors"):
        raise SystemExit("GraphQL error: " + ", ".join(e.get("type", "unknown") for e in body["errors"]))
    return body["data"]["user"]

WEEK = """query($u:String!,$from:DateTime!,$to:DateTime!){user(login:$u){contributionsCollection(from:$from,to:$to){
  contributionCalendar{totalContributions weeks{contributionDays{contributionCount}}}
  totalPullRequestContributions}}}"""
RELEASES = """query($u:String!){user(login:$u){repositories(first:60,privacy:PUBLIC,isFork:false,ownerAffiliations:OWNER,
  orderBy:{field:PUSHED_AT,direction:DESC}){nodes{name latestRelease{tagName url publishedAt}}}}}"""

def bar(share, width=20):
    n = round(share * width)
    return "█" * n + "░" * (width - n)

def table(rows, total):
    return "\n".join(f"{name[:28]:<28} {count:>4} {'commit ' if count == 1 else 'commits'}  {bar(count / total)} {count / total:6.1%}" for name, count in rows)

def main():
    now = datetime.now(timezone.utc)
    week = lambda end: gql(WEEK, u=USER, **{"from": (end - timedelta(days=7)).isoformat(), "to": end.isoformat()})["contributionsCollection"]
    cur, prev = week(now), week(now - timedelta(days=7))

    repos, langs, links, private, private_repos = Counter(), Counter(), [], 0, 0
    for full_name, (repo, n) in commits_by_repo(now - timedelta(days=7)).items():
        if full_name in SKIP:
            continue
        try:
            language = rest(f"/repos/{full_name}")["language"]
        except OSError:  # no access; the error would contain the repo name, so drop it
            language = None
        if language:
            langs[language] += n
        if repo["private"]:
            private += n
            private_repos += 1
        else:
            repos[repo["name"]] += n
            links.append((n, repo["name"], repo["html_url"]))

    total = sum(repos.values()) + private
    count, before = cur["contributionCalendar"]["totalContributions"], prev["contributionCalendar"]["totalContributions"]
    days = [d["contributionCount"] for w in cur["contributionCalendar"]["weeks"] for d in w["contributionDays"]][-7:]
    delta = count - before
    out = [f"### 📊 This week", "",
           f"**{count}** contributions ({'▲' if delta >= 0 else '▼'} {abs(delta)} vs last week) · "
           f"**{sum(d > 0 for d in days)}/7** active days · **{cur['totalPullRequestContributions']}** pull requests", ""]
    if total:
        rows = repos.most_common(5)
        if private:
            rows.append((f"Private projects ({private_repos})", private))
        other = total - sum(n for _, n in rows)
        if other:
            rows.append(("Other public repos", other))
        out += ["**Where my time went**", "", "```text", table(rows, total), "```"]
        if links:
            out += ["🔗 " + " · ".join(f"[{name}]({url})" for _, name, url in sorted(links, reverse=True)[:5]), ""]
        if langs:
            out += ["**Languages** (by each repo's main language)", "", "```text", table(langs.most_common(5), sum(langs.values())), "```"]
    else:
        out.append("_Quiet week, no commits._")

    releases = sorted(((r["latestRelease"], r["name"]) for r in gql(RELEASES, u=USER)["repositories"]["nodes"] if r["latestRelease"]),
                      key=lambda x: x[0]["publishedAt"], reverse=True)[:5]
    if releases:
        out += ["", "### 🚀 Latest releases", ""]
        out += [f"- [**{name}** {rel['tagName']}]({rel['url']}) · {rel['publishedAt'][:10]}" for rel, name in releases]
    out += ["", f"<sub>Updated {now.astimezone(VN):%d %b %Y} from GitHub activity.</sub>"]

    readme = open("README.md", encoding="utf-8").read()
    if START not in readme or END not in readme:
        raise SystemExit("README markers not found")
    block = f"{START}\n" + "\n".join(out) + f"\n{END}"
    open("README.md", "w", encoding="utf-8").write(re.sub(f"{START}.*?{END}", lambda _: block, readme, flags=re.S))

if __name__ == "__main__":
    main()

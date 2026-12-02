#!/usr/bin/env python3
"""Collect the public usage counts of Plone in a Box into a CSV, and summarize them.

    python3 scripts/usage-stats.py usage.csv README.md

Nothing here touches anyone's server. It reads counts the providers and GitHub keep anyway:

* Linode: how many servers each public StackScript has created, and how many of them still exist
  (no login needed). The test deploys use a private StackScript, so they aren't counted.
* GHCR: the "Total downloads" of each image package, from its public page (no API has it). It counts
  every pull, including CI and the weekly updates, so it's a rough measure.
* Usage reports: the published totals of the opt-in reports that servers send (plone-stats), when their owners
  turned usage statistics on.
* AWS: how often the Launch Stack template was fetched, a day at a time, from the template bucket's S3 access
  logs (scripts/aws-usage-logs-setup.sh), when the workflow has copied them into a folder (AWS_LOGS_DIR). Only
  counts are kept, not the addresses in the logs.
* GitHub: views and clones of the repositories, a day at a time (the summary leaves clones out: most come
  from automated services that copy public repositories). GitHub keeps only the last 14 days,
  so this needs to run at least weekly. It needs a token with push access (GH_TOKEN); without one,
  it's skipped.

Rows are (date, source, item, metric, value). Running it again on the same day replaces that day's rows.
"""
import csv
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.request

LINODE_STACKSCRIPTS = {931893: "Plone in a Box", 692002: "deprecated duplicate"}
PACKAGES = ["collective/plone-in-a-box-frontend", "collective/plone-in-a-box-backend"]
REPOS = ["tkimnguyen/plone-in-a-box", "collective/plone-in-a-box"]
# The Totals tab of the usage reports' spreadsheet, published as CSV: only the totals of the servers whose owners
# turned usage statistics on (plone-stats), counted from each server's newest report. The reports themselves stay
# private.
REPORT_TOTALS = ("https://docs.google.com/spreadsheets/d/e/2PACX-1vR2QfM2HZHZ5MA0ZtxYh9WrPi8Jn8eZqhTmPEscbkw8GkwsWqAFAv7rWA8"
                 "PBhYA4y59FLZoyYwMe3MG/pub?gid=1815799459&single=true&output=csv")
ADDONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "addons.yml")


def get(url, token=None):
    headers = {"User-Agent": "plone-in-a-box-usage-stats"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
        headers["Accept"] = "application/vnd.github+json"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
        return r.read().decode("utf-8")


def addon_stackscripts():
    """{number: add-on name} for the catalog's add-ons with their own public StackScript."""
    found, name = {}, None
    for line in open(ADDONS, encoding="utf-8"):
        m = re.match(r"\s*-?\s*name:\s*(.+)", line)
        if m:
            name = m.group(1).strip()
        m = re.match(r"\s*linode_stackscript:\s*(\d+)", line)
        if m:
            found[int(m.group(1))] = name
    return found


def linode(today):
    rows = []
    for number, label in {**LINODE_STACKSCRIPTS, **addon_stackscripts()}.items():
        try:
            d = json.loads(get(f"https://api.linode.com/v4/linode/stackscripts/{number}"))
        except (urllib.error.URLError, ValueError) as e:
            print(f"Linode StackScript {number}: {e}", file=sys.stderr)
            continue
        item = f"{number} {label}"
        rows.append((today, "linode", item, "deploys_total", d["deployments_total"]))
        rows.append((today, "linode", item, "deploys_active", d["deployments_active"]))
    return rows


def ghcr(today):
    rows = []
    for package in PACKAGES:
        owner, name = package.split("/")
        try:
            page = get(f"https://github.com/orgs/{owner}/packages/container/package/{name}")
        except urllib.error.URLError as e:
            print(f"GHCR {package}: {e}", file=sys.stderr)
            continue
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))
        m = re.search(r"Total downloads ([\d,.]+[kKmM]?)", text)
        if not m:
            print(f"GHCR {package}: no download count on the page", file=sys.stderr)
            continue
        count = m.group(1).replace(",", "")
        scale = {"k": 1000, "m": 1000000}.get(count[-1].lower(), 1)
        value = int(float(count.rstrip("kKmM")) * scale)
        rows.append((today, "ghcr", package, "downloads_total", value))
    return rows


def traffic(token):
    rows = []
    if not token:
        print("GitHub traffic: skipped (no GH_TOKEN)", file=sys.stderr)
        return rows
    for repo in REPOS:
        for kind in ("views", "clones"):
            try:
                d = json.loads(get(f"https://api.github.com/repos/{repo}/traffic/{kind}?per=day", token))
            except urllib.error.HTTPError as e:
                print(f"GitHub {kind} of {repo}: {e} (the token needs push access)", file=sys.stderr)
                continue
            for day in d.get(kind, []):
                date = day["timestamp"][:10]
                rows.append((date, f"github-{kind}", repo, "count", day["count"]))
                rows.append((date, f"github-{kind}", repo, "uniques", day["uniques"]))
    return rows


def report_totals(today):
    """Rows from the published totals of the opt-in usage reports: (what, value, servers)."""
    try:
        text = get(REPORT_TOTALS)
    except urllib.error.URLError as e:
        print(f"Usage report totals: {e}", file=sys.stderr)
        return []
    rows = []
    for r in list(csv.reader(text.splitlines()))[1:]:
        if len(r) < 3 or r[2].startswith("#") or r[1] == "(none)":
            continue
        try:
            rows.append((today, "reports", f"{r[0]}: {r[1]}", "servers", int(float(r[2]))))
        except ValueError:
            continue
    return rows


S3_LOG = re.compile(r'^\S+ \S+ \[(\d+)/(\w+)/(\d+):[^\]]*\] \S+ \S+ \S+ (\S+) (\S+) "[^"]*" (\S+) '
                    r'\S+ \S+ \S+ \S+ \S+ "[^"]*" "([^"]*)"')
MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}


def aws_templates(folder):
    """Launch Stack template fetches per day, from S3 access logs copied into folder (by AWS_LOGS_DIR)."""
    if not folder or not os.path.isdir(folder):
        return []
    counts = {}
    for root, _dirs, files in os.walk(folder):
        for name in files:
            for line in open(os.path.join(root, name), encoding="utf-8", errors="replace"):
                m = S3_LOG.match(line)
                if not m:
                    continue
                day, month, year, operation, key, status, agent = m.groups()
                if operation != "REST.GET.OBJECT" or not key.endswith("cloudformation.yaml") or status not in ("200", "304"):
                    continue
                agent = agent.lower()
                who = ("cloudformation" if "cloudformation" in agent else "curl" if agent.startswith("curl")
                       else "browser" if agent.startswith("mozilla") else "other")
                date = f"{year}-{MONTHS.get(month, 0):02d}-{int(day):02d}"
                item = f"{key.split('/')[0]} {who}"
                counts[(date, item)] = counts.get((date, item), 0) + 1
    return [(date, "aws-template", item, "gets", n) for (date, item), n in counts.items()]


def merge(path, new):
    rows = {}
    if os.path.exists(path):
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rows[(r["date"], r["source"], r["item"], r["metric"])] = int(r["value"])
    for date, source, item, metric, value in new:
        rows[(date, source, item, metric)] = value
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "source", "item", "metric", "value"])
        for key in sorted(rows):
            w.writerow([*key, rows[key]])
    return rows


def summary(rows, today):
    """A Markdown page: the latest counts, and GitHub traffic by week."""
    latest = {}
    for (date, source, item, metric), value in sorted(rows.items()):
        if source in ("linode", "ghcr"):
            latest[(source, item, metric)] = (date, value)
    reports = {}
    for (date, source, item, metric), value in rows.items():
        if source == "reports" and date == today:
            reports[item] = value
    lines = ["# Plone in a Box usage counts", "",
             f"Updated {today} by `scripts/usage-stats.py`; every row is in `usage.csv`.", "",
             "## Servers created on Linode", "",
             "| StackScript | Servers created | Still running | As of |", "|---|---:|---:|---|"]
    for (source, item, metric), (date, value) in latest.items():
        if source == "linode" and metric == "deploys_total":
            active = latest.get((source, item, "deploys_active"), (date, ""))[1]
            lines.append(f"| {item} | {value} | {active} | {date} |")
    lines += ["", "## Servers that send usage statistics", "",
              "Only servers whose owners turned usage statistics on (`plone-stats`), each counted once, from its newest "
              "report; a server that hasn't reported for 8 days no longer counts as reporting.", ""]
    if reports:
        lines += ["| What | Value | Servers |", "|---|---|---:|"]
        for item, value in sorted(reports.items(), key=lambda kv: (kv[0].split(": ")[0] != "servers", kv[0])):
            what, _, val = item.partition(": ")
            lines.append(f"| {what} | {val} | {value} |")
    else:
        lines.append("No totals today.")
    launches = {}
    for (date, source, item, metric), value in rows.items():
        if source == "aws-template":
            d = datetime.date.fromisoformat(date)
            week = (d - datetime.timedelta(days=d.weekday())).isoformat()
            who = item.split(" ", 1)[1]
            launches.setdefault(week, {})
            launches[week][who] = launches[week].get(who, 0) + value
    lines += ["", "## Launch Stack on AWS (template fetches by week)", "",
              "CloudFormation fetches the template to show the Launch Stack page, and probably again to create the "
              "stack, so this counts interest more than servers. Curl is the release workflow's own check.",
              ""]
    if launches:
        lines += ["| Week of | By CloudFormation | Browsers | Curl | Other |", "|---|---:|---:|---:|---:|"]
        for week, v in sorted(launches.items(), reverse=True):
            lines.append(f"| {week} | {v.get('cloudformation', 0)} | {v.get('browser', 0)} | {v.get('curl', 0)} "
                         f"| {v.get('other', 0)} |")
    else:
        lines.append("No logs yet.")
    lines += ["", "## Image downloads (every pull, including CI and weekly updates)", "",
              "| Package | Downloads | As of |", "|---|---:|---|"]
    for (source, item, metric), (date, value) in latest.items():
        if source == "ghcr":
            lines.append(f"| ghcr.io/{item} | {value} | {date} |")
    weeks = {}
    for (date, source, item, metric), value in rows.items():
        if source.startswith("github-"):
            d = datetime.date.fromisoformat(date)
            week = (d - datetime.timedelta(days=d.weekday())).isoformat()
            key = (week, item)
            weeks.setdefault(key, {})
            col = f"{source[7:]} {metric}"
            weeks[key][col] = weeks[key].get(col, 0) + value
    lines += ["", "## GitHub visitors by week (unique visitors are summed over the days)", "",
              "Clones are left out: most come from automated services that copy public repositories, "
              "so they don't measure use. They're still in `usage.csv`.", "",
              "| Week of | Repository | Views | Unique viewers |", "|---|---|---:|---:|"]
    for (week, repo), v in sorted(weeks.items(), reverse=True):
        lines.append(f"| {week} | {repo} | {v.get('views count', 0)} | {v.get('views uniques', 0)} |")
    return "\n".join(lines) + "\n"


def main(argv):
    if len(argv) != 3:
        sys.exit(__doc__)
    today = datetime.date.today().isoformat()
    token = os.environ.get("GH_TOKEN", "")
    new = linode(today) + ghcr(today) + traffic(token) + report_totals(today) + aws_templates(os.environ.get("AWS_LOGS_DIR"))
    rows = merge(argv[1], new)
    with open(argv[2], "w", encoding="utf-8") as f:
        f.write(summary(rows, today))
    print(f"{len(new)} counts collected; {len(rows)} rows in {argv[1]}")


if __name__ == "__main__":
    main(sys.argv)

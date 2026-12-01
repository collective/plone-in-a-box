#!/usr/bin/env python3
"""Collect the public usage counts of Plone in a Box into a CSV, and summarize them.

    python3 scripts/usage-stats.py usage.csv README.md

Nothing here touches anyone's server. It reads counts the providers and GitHub keep anyway:

* Linode: how many servers each public StackScript has created, and how many of them still exist
  (no login needed). The test deploys use a private StackScript, so they aren't counted.
* GHCR: the "Total downloads" of each image package, from its public page (no API has it). It counts
  every pull, including CI and the weekly updates, so it's a rough measure.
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
    lines = ["# Plone in a Box usage counts", "",
             f"Updated {today} by `scripts/usage-stats.py`; every row is in `usage.csv`.", "",
             "## Servers created on Linode", "",
             "| StackScript | Servers created | Still running | As of |", "|---|---:|---:|---|"]
    for (source, item, metric), (date, value) in latest.items():
        if source == "linode" and metric == "deploys_total":
            active = latest.get((source, item, "deploys_active"), (date, ""))[1]
            lines.append(f"| {item} | {value} | {active} | {date} |")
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
    new = linode(today) + ghcr(today) + traffic(token)
    rows = merge(argv[1], new)
    with open(argv[2], "w", encoding="utf-8") as f:
        f.write(summary(rows, today))
    print(f"{len(new)} counts collected; {len(rows)} rows in {argv[1]}")


if __name__ == "__main__":
    main(sys.argv)

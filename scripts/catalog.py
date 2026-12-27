#!/usr/bin/env python3
"""The add-on catalog (addons.yml): checks it, and makes what's built from it.

  python3 scripts/catalog.py check    check the entries, and that the start page
                                      (docs/index.html), the Create your site page
                                      (docs/setup/), the domain page
                                      (docs/domain/) and docs/try/ are up to date
                                      (CI runs this)
  python3 scripts/catalog.py pages    write the start page, the Create your site and
                                      domain pages, and the Try It pages
  python3 scripts/catalog.py matrix   print the frontend image builds, as a
                                      GitHub Actions matrix (JSON)
  python3 scripts/catalog.py images   check that the ready-made images can be
                                      pulled without logging in, and are built
                                      for the right platforms (CI runs this)

No dependencies: addons.yml is a list of flat entries, which this reads
itself (see the comments at the top of addons.yml).
"""
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import quote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG = os.path.join(ROOT, "addons.yml")
DOCS = os.path.join(ROOT, "docs")
PAGES = os.path.join(DOCS, "try")

KEYS = ("id name description url volto packages addons theme backend_addons site_behaviors demo_roles "
        "frontend_image backend_image arm try_it try_hint linode_stackscript").split()
IMAGE_OWNER = "collective"
SITE = "https://collective.github.io/plone-in-a-box"
REPO = "https://github.com/tkimnguyen/plone-in-a-box"
DISCORD = "https://discord.gg/jRrsnYkNvS"
NEWS_GROUP = "https://groups.google.com/a/plone.org/g/box"  # box@plone.org, announcements only
DISCORD_CHANNEL = "https://discord.com/channels/786421998426521600/903993234248835082"  # opens only for people already in the Plone Discord
LINODE_STACKSCRIPT = "931893"
TEMPLATE_URL = "https://plone-in-a-box-templates.s3.us-east-1.amazonaws.com/latest/cloudformation.yaml"
NOT_FOR_DEMO = {"Manager", "Owner", "Authenticated", "Anonymous"}


class CatalogError(Exception):
    pass


def unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    if value.startswith(("\"", "'")):
        raise CatalogError(f"unbalanced quote: {value}")
    return value


def read(path=CATALOG):
    """The entries, as dicts of strings, in order."""
    entries = []
    for number, line in enumerate(open(path, encoding="utf-8"), 1):
        text = line.rstrip("\n")
        if not text.strip() or text.lstrip().startswith("#"):
            continue
        m = re.match(r"^(- |  )([a-z_]+):(?: (.*))?$", text)
        if not m:
            raise CatalogError(f"addons.yml line {number}: expected '- id: ...' or '  key: value'")
        start, key, value = m.group(1), m.group(2), unquote(m.group(3) or "")
        if start == "- ":
            if key != "id":
                raise CatalogError(f"addons.yml line {number}: an entry starts with '- id:'")
            entries.append({})
        elif not entries:
            raise CatalogError(f"addons.yml line {number}: before the first entry")
        if key not in KEYS:
            raise CatalogError(f"addons.yml line {number}: unknown key {key}")
        if key in entries[-1]:
            raise CatalogError(f"addons.yml line {number}: {key} given twice")
        entries[-1][key] = value
    for entry in entries:
        for key in KEYS:
            entry.setdefault(key, "")
    return entries


def roles(entry):
    return [r.strip() for r in entry["demo_roles"].split(",") if r.strip()]


def has_image(entry):
    return bool(entry["packages"])


def image(entry):
    return f"ghcr.io/{IMAGE_OWNER}/plone-in-a-box-frontend:{entry['volto']}-{entry['id']}"


def ready_made(entry):
    """Images someone else publishes, such as a Plone distribution's."""
    return bool(entry["frontend_image"] or entry["backend_image"])


def settings(entry):
    """What the server needs, in order: (launcher variable, Launch Stack parameter, Linode field, value)."""
    out = []
    if has_image(entry):
        return [("FRONTEND_IMAGE", "FrontendImage", "Frontend image", image(entry))]
    if entry["frontend_image"]:
        out.append(("FRONTEND_IMAGE", "FrontendImage", "Frontend image", entry["frontend_image"]))
    if entry["backend_image"]:
        out.append(("BACKEND_IMAGE", "BackendImage", "Backend image", entry["backend_image"]))
    if entry["backend_addons"]:
        out.append(("ADDONS", "Addons", "Backend add-ons", entry["backend_addons"]))
    if roles(entry):
        out.append(("DEMO_ROLES", "DemoRoles", "Roles of the demo login", ", ".join(roles(entry))))
    return out


def problems(entries):
    """What's wrong with the entries, as messages."""
    found, seen = [], set()
    for entry in entries:
        i = entry["id"]
        say = lambda msg: found.append(f"{i or '?'}: {msg}")  # noqa: E731
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,39}", i):
            say("id: lowercase letters, digits and hyphens, 2 to 40 characters")
        if i in seen:
            say("id is used twice")
        seen.add(i)
        for key in ("name", "description"):
            if not entry[key]:
                say(f"{key} is missing")
            elif re.search(r"[<>\"`]", entry[key]):
                say(f"{key}: no < > \" or `")
        if not re.fullmatch(r"https://[A-Za-z0-9./_~%+-]+", entry["url"]):
            say("url: an https:// address")
        if has_image(entry):
            if entry["volto"] not in ("18", "19"):
                say("volto: 18 or 19")
            for pkg in entry["packages"].split():
                if not re.fullmatch(r"(@[a-z0-9._-]+/)?[a-z0-9._-]+@\d+\.\d+\.\d+[0-9A-Za-z.+-]*", pkg):
                    say(f"packages: {pkg} isn't name@exact.version")
            if not entry["addons"]:
                say("addons: the Volto add-ons to load")
            if ready_made(entry):
                say("frontend_image and backend_image are for images made elsewhere, without packages")
        elif any(entry[k] for k in ("volto", "addons", "theme", "site_behaviors")):
            say("volto, addons, theme and site_behaviors need packages")
        for key in ("frontend_image", "backend_image"):
            if entry[key] and not re.fullmatch(r"[a-z0-9.-]+(:[0-9]+)?(/[a-z0-9._-]+)+:[A-Za-z0-9._-]+", entry[key]):
                say(f"{key}: an image name with its registry and a tag, such as ghcr.io/owner/name:1.2")
        for pkg in entry["backend_addons"].split():
            if not re.fullmatch(r"[A-Za-z0-9._-]+(\[[A-Za-z0-9,._-]+\])?==[0-9][0-9A-Za-z.+!-]*", pkg):
                say(f"backend_addons: {pkg} isn't name==exact.version")
        for key in ("addons", "theme", "site_behaviors"):
            if not re.fullmatch(r"[A-Za-z0-9@/ ._-]*", entry[key]):
                say(f"{key}: names separated by spaces")
        for role in roles(entry):
            if role in NOT_FOR_DEMO:
                say(f"demo_roles: {role} isn't allowed")
            elif not re.fullmatch(r"[A-Za-z0-9 ._-]+", role):
                say(f"demo_roles: {role} isn't a role name")
        if entry["arm"] not in ("", "yes", "no"):
            say("arm: yes or no")
        elif entry["arm"] == "yes" and not ready_made(entry):
            say("arm is for ready-made images (frontend_image, backend_image)")
        if entry["try_it"] not in ("", "yes", "no"):
            say("try_it: yes or no")
        if entry["try_it"] == "yes":
            if not (has_image(entry) or ready_made(entry) or entry["backend_addons"]):
                say("try_it needs packages, backend_addons, frontend_image or backend_image")
            if not entry["try_hint"]:
                say("try_hint: what to do after logging in as demo")
            elif re.search(r"[<>`]", entry["try_hint"]):
                say("try_hint: no < > or `")
        if entry["linode_stackscript"] and not entry["linode_stackscript"].isdigit():
            say("linode_stackscript: a number")
    return found


def matrix(entries):
    include = []
    for e in entries:
        if has_image(e):
            include.append({
                "variant": e["id"], "volto": e["volto"], "description": e["description"],
                "packages": e["packages"], "addons": e["addons"], "theme": e["theme"],
                "backend_addons": e["backend_addons"], "site_behaviors": e["site_behaviors"],
                "demo_roles": ", ".join(roles(e)),
            })
    return {"include": include}


def release():
    text = open(os.path.join(ROOT, "src", "user-data.sh"), encoding="utf-8").read()
    m = re.search(r"^PIAB_RELEASE='([^']+)'$", text, re.M)
    if not m:
        raise CatalogError("no PIAB_RELEASE in src/user-data.sh")
    return m.group(1)


# --- The ready-made images ---------------------------------------------------------

MANIFESTS = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])
# What setup expects of an image, from the official ones.
EXPECTED = {
    "backend_image": {"port": "8080/tcp", "entrypoint": ["/app/docker-entrypoint.sh"]},
    "frontend_image": {"port": "3000/tcp", "entrypoint": None},
}


class Registry:
    """Reads manifests and image configs from a registry, without logging in."""

    def __init__(self, ref):
        name, self.tag = ref.rsplit(":", 1)
        first, _, rest = name.partition("/")
        if "." in first or ":" in first:
            self.host, self.repo = first, rest
        else:  # Docker Hub
            self.host, self.repo = "registry-1.docker.io", name if "/" in name else f"library/{name}"
        self.token = None

    def get(self, path, accept=MANIFESTS):
        url = f"https://{self.host}/v2/{self.repo}/{path}"
        for attempt in range(3):
            headers = {"Accept": accept, "User-Agent": "plone-in-a-box-catalog"}
            if self.token:
                headers["Authorization"] = f"Bearer {self.token}"
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code == 401 and not self.token:
                    # An anonymous token, as docker pull gets one.
                    challenge = dict(re.findall(r'(\w+)="([^"]*)"', e.headers.get("WWW-Authenticate", "")))
                    if "realm" not in challenge:
                        raise
                    token_url = (f"{challenge['realm']}?service={quote(challenge.get('service', ''))}"
                                 f"&scope=repository:{self.repo}:pull")
                    with urllib.request.urlopen(token_url, timeout=30) as r:
                        answer = json.loads(r.read())
                    self.token = answer.get("token") or answer.get("access_token")
                    continue
                if e.code >= 500 and attempt < 2:
                    time.sleep(5)
                    continue
                raise
            except urllib.error.URLError:
                if attempt < 2:
                    time.sleep(5)
                    continue
                raise
        raise urllib.error.URLError(f"no answer from {self.host}")

    def platforms(self):
        """{"linux/amd64": the image's config, ...}."""
        manifest = self.get(f"manifests/{self.tag}")
        if "manifests" in manifest:
            found = {}
            for m in manifest["manifests"]:
                p = m.get("platform") or {}
                if p.get("os") == "linux":
                    found[f"linux/{p['architecture']}"] = m["digest"]
            return {p: self.config(self.get(f"manifests/{d}")) for p, d in found.items()}
        config = self.config(manifest)
        return {f"{config.get('os', 'linux')}/{config.get('architecture', '?')}": config}

    def config(self, manifest):
        return self.get(f"blobs/{manifest['config']['digest']}", accept="*/*")


def image_problems(entries, registry=Registry):
    """(problems, warnings) with the ready-made images, as messages."""
    found, warned = [], []
    for entry in entries:
        wanted = ["linux/amd64"] + (["linux/arm64"] if entry["arm"] == "yes" else [])
        all_arm = True
        for key in ("frontend_image", "backend_image"):
            ref = entry[key]
            if not ref:
                continue
            say = lambda msg: found.append(f"{entry['id']}: {key} {ref}: {msg}")  # noqa: E731
            warn = lambda msg: warned.append(f"{entry['id']}: {key} {ref}: {msg}")  # noqa: E731
            try:
                platforms = registry(ref).platforms()
            except urllib.error.HTTPError as e:
                if e.code in (401, 403, 404):
                    say("can't be pulled without logging in: it must be public, and the tag must exist")
                else:
                    say(f"the registry answered {e.code}")
                continue
            except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
                say(f"couldn't read it ({e})")
                continue
            missing = [p for p in wanted if p not in platforms]
            if missing:
                say(f"isn't built for {', '.join(missing)} (it has {', '.join(sorted(platforms)) or 'none'})")
            all_arm = all_arm and "linux/arm64" in platforms
            config = (platforms.get("linux/amd64") or {}).get("config") or {}
            expect = EXPECTED[key]
            if expect["port"] not in (config.get("ExposedPorts") or {}):
                warn(f"doesn't expose {expect['port']}, as the official image does")
            if expect["entrypoint"] and config.get("Entrypoint") != expect["entrypoint"]:
                warn(f"starts with {config.get('Entrypoint')}, not {expect['entrypoint']} as the official one does")
        if ready_made(entry) and entry["arm"] != "yes" and all_arm and not any(m.startswith(f"{entry['id']}: ") for m in found):
            warned.append(f"{entry['id']}: its images are built for linux/arm64 too: add arm: yes")
    return found, warned


# --- The pages --------------------------------------------------------------------

STYLE = """
:root {
  --bg: #ffffff; --fg: #1d2329; --muted: #5a6570; --line: #d9dee3; --panel: #f4f6f8;
  --link: #0068a8; --accent: #0083be; --code: #eef1f4;
  color-scheme: light;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #14181c; --fg: #e6eaee; --muted: #a3adb7; --line: #2e363e; --panel: #1c2228;
    --link: #6cc4f0; --accent: #3aa9dc; --code: #222a31;
    color-scheme: dark;
  }
}
:root[data-theme="dark"] {
  --bg: #14181c; --fg: #e6eaee; --muted: #a3adb7; --line: #2e363e; --panel: #1c2228;
  --link: #6cc4f0; --accent: #3aa9dc; --code: #222a31;
  color-scheme: dark;
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 16px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
main { max-width: 46rem; margin: 0 auto; padding: 2rem 16px 4rem; }
h1 { font-size: 1.9rem; line-height: 1.2; margin: 0 0 .5rem; }
h2 { font-size: 1.25rem; margin: 2.2rem 0 .6rem; padding-top: 1rem; border-top: 1px solid var(--line); }
a { color: var(--link); }
p, ol, ul { margin: .6rem 0; }
li { margin: .3rem 0; }
.lead { font-size: 1.1rem; color: var(--muted); }
.buttons { display: flex; flex-wrap: wrap; gap: .75rem; margin: 1.4rem 0; }
.button { display: inline-block; padding: .65rem 1.1rem; border-radius: 6px; background: var(--accent);
  color: #fff; font-weight: 600; text-decoration: none; }
.button:hover { filter: brightness(1.1); }
.steps { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: .6rem 1.2rem .6rem 2.4rem; }
.callout { background: var(--panel); border: 1px solid var(--line); border-left: 6px solid var(--accent);
  border-radius: 8px; padding: .7rem 1.2rem; margin: 1.4rem 0; }
.callout-title { font-size: 1.2rem; font-weight: 700; margin: .2rem 0 .3rem; }
code, pre { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .9em; }
code { background: var(--code); padding: .1em .35em; border-radius: 4px; overflow-wrap: anywhere; }
pre { background: var(--code); padding: .8rem 5rem .8rem 1rem; border-radius: 6px; overflow-x: auto; margin: 0; }
pre code { background: none; padding: 0; overflow-wrap: normal; }
.copy { position: relative; margin: .6rem 0; }
.copy button { position: absolute; top: .4rem; right: .4rem; font: inherit; font-size: .8rem; padding: .2rem .6rem;
  border: 1px solid var(--line); border-radius: 4px; background: var(--bg); color: var(--fg); cursor: pointer; }
table { border-collapse: collapse; width: 100%; margin: .6rem 0; }
th, td { text-align: left; vertical-align: top; padding: .45rem .5rem; border-bottom: 1px solid var(--line); }
th { font-weight: 600; width: 40%; }
.note { color: var(--muted); font-size: .95rem; }
footer { margin-top: 3rem; color: var(--muted); font-size: .9rem; }
"""

SCRIPT = """
document.querySelectorAll('.copy').forEach(function (box) {
  var button = document.createElement('button');
  button.type = 'button';
  button.textContent = 'Copy';
  button.addEventListener('click', function () {
    var text = box.querySelector('code').textContent;
    var done = function () { button.textContent = 'Copied'; setTimeout(function () { button.textContent = 'Copy'; }, 1500); };
    if (navigator.clipboard) { navigator.clipboard.writeText(text).then(done, function () {}); }
  });
  box.appendChild(button);
});
"""

GENERATED = "<!-- Written by scripts/catalog.py from addons.yml; don't edit by hand. -->"
FOOTER = f"""Set up by <a href="{SITE}/">Plone in a Box</a>, which installs Plone 6 on a cloud server of your own."""


def page(title, description, body, footer=FOOTER):
    return f"""<!doctype html>
{GENERATED}
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(description)}">
<style>{STYLE}</style>
</head>
<body>
<main>
{body}
<footer>{footer}
Questions? Ask in <a href="{DISCORD_CHANNEL}" style="white-space: nowrap"><strong>#plone-in-a-box</strong></a> on <a href="{DISCORD}">the Plone Discord</a>.
Plone and the Plone logo are trademarks of the Plone Foundation.</footer>
</main>
<script>{SCRIPT}</script>
</body>
</html>
"""


def copyable(text):
    return f'<div class="copy"><pre><code>{html.escape(text)}</code></pre></div>'


def aws_link(entry):
    params = {"DemoUser": "demo"}
    params.update((param, value) for _var, param, _field, value in settings(entry))
    query = "".join(f"&param_{k}={quote(v, safe='')}" for k, v in params.items())
    return ("https://us-east-1.console.aws.amazon.com/cloudformation/home?region=us-east-1#/stacks/create/review"
            f"?templateURL={quote(TEMPLATE_URL, safe='')}&stackName={entry['id']}-demo{query}")


def try_page(entry, version):
    e = {k: html.escape(v) for k, v in entry.items()}
    name = e["name"]
    role_text = ", ".join(roles(entry)) or "Site Administrator"
    linode_ss = entry["linode_stackscript"] or LINODE_STACKSCRIPT
    linode_url = f"https://cloud.linode.com/stackscripts/{linode_ss}"

    fields = [("Plone admin password", "a password of at least 12 characters, for you")]
    if not entry["linode_stackscript"]:
        fields.append(("Demo login", "<code>demo</code>"))
        fields += [(field, f"<code>{html.escape(value)}</code>") for _var, _param, field, value in settings(entry)]
    fields.append(("Demo login password", "at least 12 characters, for the people you let try it"))
    rows = "\n".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in fields)
    if entry["linode_stackscript"]:
        linode_steps = f"""<p>The <a href="{linode_url}">{name} StackScript</a> has {name} and the demo login filled in.</p>
<ol>
<li>Log in to <a href="https://cloud.linode.com">Cloud Manager</a>, open the <a href="{linode_url}">StackScript</a>,
and click <strong>Deploy New Linode</strong>.</li>
<li>Fill in the passwords:
<table>{rows}</table></li>
<li>Choose <strong>Ubuntu 26.04 LTS</strong>, a region, a 1 GB <strong>Nanode</strong> and <strong>No firewall</strong>,
set a root password, and click <strong>Create Linode</strong>.</li>
</ol>"""
    else:
        linode_steps = f"""<p>Linode can't fill in the form from a link, so you paste a few values into it.</p>
<ol>
<li>Log in to <a href="https://cloud.linode.com">Cloud Manager</a>, open the
<a href="{linode_url}">Plone in a Box StackScript</a>, and click <strong>Deploy New Linode</strong>.</li>
<li>Fill in these fields, and leave the others as they are:
<table>{rows}</table></li>
<li>Choose <strong>Ubuntu 26.04 LTS</strong>, a region, a 1 GB <strong>Nanode</strong> and <strong>No firewall</strong>,
set a root password, and click <strong>Create Linode</strong>.</li>
</ol>"""

    lines = ["#!/bin/bash", "export ADMIN_PASSWORD='CHANGE-ME'"]
    lines += [f"export {var}='{value}'" for var, _param, _field, value in settings(entry)]
    lines += ["export DEMO_USER='demo'", "export DEMO_PASSWORD='CHANGE-ME-TOO'",
              "curl -fsSL --retry 10 --retry-all-errors -o /root/plone-in-a-box.sh "
              f"https://raw.githubusercontent.com/tkimnguyen/plone-in-a-box/{version}/src/StackScript"
              " && bash /root/plone-in-a-box.sh"]

    arm_note = ("" if not ready_made(entry) or entry["arm"] == "yes" else f"""
<p class="note">On Hetzner, choose an <strong>x86</strong> server type (Intel or AMD), not Arm: {name}'s images
are made for x86.</p>""")

    page_url = f"{SITE}/try/{entry['id']}/"
    badge = (f"[![Try It in Plone in a Box](https://img.shields.io/badge/Try%20It-Plone%20in%20a%20Box-0083be)]"
             f"({page_url})")

    # The description, unless it only repeats the name.
    about = "" if entry["description"].lower() == entry["name"].lower() else f", {e['description']},"
    role_word = "role" if len(roles(entry)) <= 1 else "roles"
    body = f"""<h1>Try {name}</h1>
<p class="lead">Your own Plone 6 site with <a href="{e['url']}">{name}</a>{about} in about
10 minutes.</p>
<p>It runs on a cloud server in your own account, set up by Plone in a Box. A small server costs a few cents an
hour, paid to the cloud provider; delete it when you're done, which deletes the site too.</p>

<div class="buttons">
<a class="button" href="{html.escape(aws_link(entry))}">Launch on AWS</a>
<a class="button" href="#linode">Deploy on Linode</a>
<a class="button" href="#digitalocean-and-hetzner">DigitalOcean or Hetzner</a>
</div>

<ol class="steps">
<li>Choose a provider below and create the server. You fill in two passwords: one for <code>admin</code>, and one
for the <code>demo</code> login you'll share.</li>
<li>Open the server's address in a browser. Setup takes about 10 minutes, and the page shows how far it got.</li>
<li>Log in as <code>demo</code> with the demo password, then {e['try_hint']}.</li>
</ol>

<p>The <code>demo</code> login has the {role_word} <strong>{html.escape(role_text)}</strong>: it can do what {"that role allows" if role_word == "role" else "those roles allow"}
on the site, and nothing more. Share it with whoever you want to try {name}.</p>
<p class="note">The site has no domain name, so it gets an HTTPS certificate for the server's IP address and is at
<code>https://</code> followed by that address; if it opens on <code>http://</code> during setup, it moves to
<code>https://</code> when it's ready.</p>

<h2 id="aws">Amazon AWS</h2>
<ol>
<li>Sign in to the <a href="https://console.aws.amazon.com/">AWS console</a>, then click
<a href="{html.escape(aws_link(entry))}">Launch on AWS</a>: a form with {name} and the demo login filled in.</li>
<li>Fill in <strong>AdminPassword</strong> and <strong>DemoPassword</strong> (at least 12 characters each), and click
<strong>Create stack</strong>.</li>
<li>When the stack says <strong>CREATE_COMPLETE</strong>, open the <strong>SiteURL</strong> on its
<strong>Outputs</strong> tab.</li>
</ol>
<p class="note">The default <code>t3.small</code> server costs more than the other providers' 1 GB ones. To delete it,
delete the stack.</p>

<h2 id="linode">Linode (Akamai)</h2>
{linode_steps}
<p class="note">Then open the Linode's IP address in a browser. To delete it: <strong>⋯ → Delete</strong>.</p>

<h2 id="digitalocean-and-hetzner">DigitalOcean and Hetzner</h2>
<p>Create an Ubuntu 26.04 server with 1 GB of memory or more, and paste these lines into <strong>Additional Options →
Startup scripts</strong> (DigitalOcean) or <strong>Cloud config</strong> (Hetzner). Replace
<code>CHANGE-ME</code> with an admin password and <code>CHANGE-ME-TOO</code> with a demo password, each at least 12
characters:</p>
{copyable(chr(10).join(lines))}{arm_note}
<p class="note">Then open the server's IP address in a browser. More detail:
<a href="{REPO}/blob/main/docs/setup-guide.md#option-c-digitalocean">DigitalOcean</a>,
<a href="{REPO}/blob/main/docs/setup-guide.md#option-d-hetzner">Hetzner</a>.</p>

<h2 id="password">Forgot the demo password?</h2>
<p>Log in as <code>admin</code>, open <strong>Site Setup → Users</strong>, click <code>demo</code> and set a new one.
If you left it empty, setup made one up: open your provider's browser console (Linode's <strong>Launch LISH
Console</strong>, DigitalOcean's <strong>Access → Launch Droplet Console</strong>, AWS's <strong>Connect → EC2 Instance
Connect</strong>, Hetzner's <strong>&gt;_ Console</strong>) and run:</p>
{copyable("sudo cat /root/plone-credentials.txt")}

<h2 id="button">For {name}'s README</h2>
<p>A button that links here:</p>
{copyable(badge)}
"""
    return page(f"Try {entry['name']}",
                f"Your own Plone 6 site with {entry['name']} in about 10 minutes, on your own cloud server.", body)


def index_page(entries):
    items = "\n".join(
        f'<li><a href="{html.escape(e["id"])}/">{html.escape(e["name"])}</a>: {html.escape(e["description"])}</li>'
        for e in entries if e["try_it"] == "yes")
    body = f"""<h1>Try a Plone add-on</h1>
<p class="lead">Your own Plone 6 site with one of these add-ons, and a demo login to share, in about 10 minutes, on
a cloud server of your own.</p>
<div class="callout">
<p><strong>Just want Plone?</strong> <a href="{SITE}/">Install Plone 6 with the standard Volto frontend</a>,
without an add-on.</p>
</div>
<ul>
{items}
</ul>
<p>Add-on authors: add yours with a pull request; see
<a href="{REPO}/blob/main/docs/try-it-buttons.md">Try It buttons</a>.</p>
"""
    return page("Try a Plone add-on", "Try Plone add-ons on a Plone 6 site of your own, set up by Plone in a Box.", body)


GUIDE = f"{REPO}/blob/main/docs/setup-guide.md"
AWS_LAUNCH = ("https://us-east-1.console.aws.amazon.com/cloudformation/home?region=us-east-1#/stacks/create/review"
              f"?templateURL={quote(TEMPLATE_URL, safe='')}&stackName=plone-in-a-box")


def start_page(version, entries):
    """The start page, at the project's address: the easiest way first, then the choices."""
    tries = [e for e in entries if e["try_it"] == "yes"]
    try_links = ", ".join(f'<a href="try/{html.escape(e["id"])}/">{html.escape(e["name"])}</a>' for e in tries[:-1])
    if tries:
        last = tries[-1]
        last_link = f'<a href="try/{html.escape(last["id"])}/">{html.escape(last["name"])}</a>'
        try_links = f"{try_links} or {last_link}" if try_links else last_link
    launcher = "\n".join([
        "#!/bin/bash",
        "export ADMIN_PASSWORD='CHANGE-ME'",
        "curl -fsSL --retry 10 --retry-all-errors -o /root/plone-in-a-box.sh "
        f"https://raw.githubusercontent.com/tkimnguyen/plone-in-a-box/{version}/src/StackScript"
        " && bash /root/plone-in-a-box.sh"])
    linode_url = f"https://cloud.linode.com/stackscripts/{LINODE_STACKSCRIPT}"
    aws = html.escape(AWS_LAUNCH)
    body = f"""<h1>Plone in a Box™</h1>
<p class="lead">Your own Plone 6 website on a cloud server, without needing a command line.
Or <a href="try/">try one with an add-on</a> first.</p>

<ol class="steps">
<li><strong>Pick a provider:</strong> Linode, DigitalOcean, AWS or Hetzner.</li>
<li><strong>Choose a password</strong> for your site's <code>admin</code> account.</li>
<li><strong>Click Create.</strong> About 10 minutes later, your server's address shows your new Plone site.</li>
</ol>

<div class="buttons">
<a class="button" href="#linode">Deploy on Linode</a>
<a class="button" href="{aws}">Launch on AWS</a>
<a class="button" href="#digitalocean-and-hetzner">DigitalOcean or Hetzner</a>
</div>

<p><strong>New to all of them?</strong> Choose Linode: a form, nothing to paste, and among the lowest prices.
<strong>Already have an account somewhere?</strong> Use that one. <strong>Prefer a European provider?</strong>
Hetzner.</p>
<p class="note">You need an account with the provider and a way to pay. A small server costs a few cents an hour,
paid to the provider. Nothing to install on your computer.</p>

<div class="callout" id="try">
<p class="callout-title">Try Plone with an add-on</p>
<p>The Try It pages fill everything in for {try_links}, with a demo login to share.</p>
<p><a class="button" href="try/">Try an add-on</a></p>
</div>

<h2 id="later">No need to decide everything now</h2>
<p>Everything else can be added once your site is running:</p>
<ul>
<li><a href="{GUIDE}#adding-a-domain-later">your domain name</a></li>
<li><a href="{GUIDE}#sending-email">email</a>, so your site can send password resets and form results</li>
<li><a href="{GUIDE}#day-to-day-administration">offsite backups</a>, encrypted copies in cloud storage</li>
<li><a href="{GUIDE}#updates">notifications</a> on your phone or in your team chat</li>
<li><a href="{GUIDE}#where-to-send-the-logs">logs</a> &amp; <a href="{GUIDE}#graphs">graphs</a> of your server and site</li>
<li><a href="{GUIDE}#add-ons">add-ons</a> and a <a href="{GUIDE}#themes-and-frontend-images">theme</a></li>
<li>a <a href="{GUIDE}#control-panel-preview">control panel</a>: how your site is doing, on your phone, with
buttons to back up now and more (or tick <strong>Control panel</strong> when you create the server)</li>
</ul>

<h2 id="linode">Linode (Akamai)</h2>
<ol>
<li>Log in to <a href="https://cloud.linode.com">Cloud Manager</a>, open the
<a href="{linode_url}">Plone in a Box StackScript</a>, and click <strong>Deploy New Linode</strong>.</li>
<li>Fill in the <strong>Plone admin password</strong> (at least 12 characters).</li>
<li>Choose <strong>Ubuntu 26.04 LTS</strong>, a region, a 1 GB <strong>Nanode</strong> and <strong>No firewall</strong>,
set a root password, and click <strong>Create Linode</strong>.</li>
</ol>
<p class="note">Then open the Linode's IP address in a browser. More detail:
<a href="{GUIDE}#option-a-linode">setup guide</a>.</p>

<h2 id="aws">Amazon AWS</h2>
<ol>
<li>Sign in to the <a href="https://console.aws.amazon.com/">AWS console</a>, then click
<a href="{aws}">Launch on AWS</a>.</li>
<li>Fill in the <strong>AdminPassword</strong> (at least 12 characters), and click <strong>Create stack</strong>.</li>
<li>When the stack says <strong>CREATE_COMPLETE</strong>, open the <strong>SiteURL</strong> on its
<strong>Outputs</strong> tab.</li>
</ol>
<p class="note">The default <code>t3.small</code> server costs more than the other providers' 1 GB ones. More detail:
<a href="{GUIDE}#console-deployment-easiest">setup guide</a>.</p>

<h2 id="digitalocean-and-hetzner">DigitalOcean and Hetzner</h2>
<p>Create an Ubuntu 26.04 server with 1 GB of memory or more, and paste these lines into <strong>Additional Options →
Startup scripts</strong> (DigitalOcean) or <strong>Cloud config</strong> (Hetzner). Replace <code>CHANGE-ME</code>
with your admin password (at least 12 characters), keeping the quotes:</p>
{copyable(launcher)}
<p>Want a domain name, email or a theme from the start? <a href="setup/">Create your site</a> from a form, and it writes the setup
text for you. With a key from your cloud company, it can also <a href="setup/#create">create the server for you</a>, on
DigitalOcean, Linode or Hetzner.</p>
<p>Using your own domain name? <a href="domain/">See which DNS record to add</a>, and check it.</p>
<p class="note">Then open the server's IP address in a browser. More detail:
<a href="{GUIDE}#option-c-digitalocean">DigitalOcean</a>,
<a href="{GUIDE}#option-d-hetzner">Hetzner</a>.</p>

<h2 id="make-it-yours">Make it yours</h2>
<p>Know what the site is for? Fill in just these fields when you create the server:</p>
<table>
<tr><th>Just trying Plone</th><td>Nothing more: your site opens on a welcome page that shows you where to start.</td></tr>
<tr><th>A site for your organization</th><td><strong>Domain name</strong>, the <strong>Email</strong> fields and a
<strong>Notification URL</strong>; then <a href="{GUIDE}#day-to-day-administration">offsite backups</a>.</td></tr>
<tr><th>An intranet</th><td><strong>Backend image</strong> and <strong>Frontend image</strong>:
<a href="{GUIDE}#custom-backend-image">kitconcept's intranet</a>.</td></tr>
<tr><th>Letting others try your site</th><td>A <a href="{GUIDE}#demo-login">demo login</a>, with the roles you
choose.</td></tr>
<tr><th>Training or a workshop</th><td>A server per person, each with a demo login, or
<a href="{GUIDE}#terraform-deployment-automated-more-technical">Terraform</a> for many at once; tick
<strong>Control panel</strong> to give the demo login a new password after each session.</td></tr>
<tr><th>Showing off your add-on</th><td>A <a href="try/">Try It page</a> and button for your README
(<a href="{REPO}/blob/main/docs/try-it-buttons.md">how</a>).</td></tr>
<tr><th>Full control</th><td>Terraform, your own images, and every setting in the
<a href="{GUIDE}">setup guide</a>.</td></tr>
</table>

<h2 id="more">More</h2>
<ul>
<li><a href="slides/">The slides</a>: Plone in a Box™ in a few minutes</li>
<li><a href="try/">Try a Plone add-on</a> on a site of your own</li>
<li><a href="{NEWS_GROUP}">Get the news by email</a>: new releases and changes to make, a few emails a month
(or send an email to <code>box+subscribe@plone.org</code>)</li>
<li><a href="{GUIDE}">The setup guide</a>, and the code, on <a href="{REPO}">GitHub</a></li>
</ul>
"""
    footer = (f'<a href="{REPO}">Plone in a Box™</a> is open source, and part of the '
              '<a href="https://github.com/collective">Plone collective</a>.')
    return page("Plone in a Box™",
                "Your own Plone 6 website on a cloud server, without needing a command line.", body, footer)


# --- The Create your site page ------------------------------------------------------------
# A form that writes the setup text to paste into a DigitalOcean or Hetzner server, in the browser only.
# (variable, label, kind, help). Kinds: text, secret, email, url, number, yesno, timezone. The defaults come from
# src/user-data.sh, and the page leaves out what matches them, since the server uses the same defaults.
SETUP_GROUPS = [
    ("Your site", [
        ("ADMIN_PASSWORD", "Admin password", "secret",
         "For the <code>admin</code> login, at least 12 characters. Left empty, one is made up for you."),
        ("DOMAIN", "Domain name", "text",
         "Optional, such as <code>www.example.org</code>. Point it at the server first, to get HTTPS "
         '(<a href="../domain/">see how</a>). You can add it later too.'),
        ("LETSENCRYPT_EMAIL", "Email for the HTTPS certificate", "email",
         "Needed with a domain name: Let's Encrypt writes here if the certificate has a problem."),
        ("SITE_TIMEZONE", "Time zone", "timezone", ""),
        ("SITE_LANGUAGE", "Language", "text", "A language code, such as <code>en</code>, <code>de</code>, "
         "<code>fr</code>, <code>es</code> or <code>pt-br</code>."),
        ("STARTER_CONTENT", "Start with Plone's welcome page", "yesno", "Untick for an empty site."),
    ]),
    ("Letting others try it", [
        ("DEMO_USER", "Demo login", "text", "Optional: a username such as <code>demo</code>, for people you let "
         "try the site."),
        ("DEMO_PASSWORD", "Demo login password", "secret",
         "At least 12 characters. Left empty, one is made up for you."),
        ("DEMO_ROLES", "Demo login roles", "text", "Separated by commas, such as <code>Editor</code>. Left empty: "
         "the roles the theme suggests, or Site Administrator."),
    ]),
    ("Updates and notifications", [
        ("AUTO_UPDATE", "Install updates automatically", "yesno",
         "Every week, after a backup, and undone if the site doesn't come back."),
        ("NOTIFY_URL", "Notification URL", "url", "Optional: update reports go here, such as an "
         "<code>https://ntfy.sh/</code> topic for the ntfy phone app, or a Slack, Discord, Google Chat, Mattermost "
         "or Teams webhook."),
    ]),
    ("Email", [
        ("SMTP_HOST", "SMTP server", "text", "Optional: your email relay service, for password resets, forms and "
         f'update reports (see <a href="{GUIDE}#sending-email">Sending email</a>).'),
        ("SMTP_PORT", "SMTP port", "number", ""),
        ("SMTP_USER", "SMTP username", "text", ""),
        ("SMTP_PASSWORD", "SMTP password", "secret", ""),
        ("EMAIL_FROM", "Send from", "email", "At a domain the service has verified."),
        ("REPORT_EMAIL", "Send reports to", "email", "Left empty: the Send from address."),
    ]),
    ("Extras", [
        ("CONTROL_PANEL", "Control panel (preview)", "yesno",
         "How your site is doing, on your phone, with a few buttons."),
        ("SHARE_STATS", "Usage statistics", "yesno",
         "Once a week, tells the Plone in a Box developers which release, provider, size and features the server "
         f'uses, and nothing about you or your site (<a href="{GUIDE}#usage-statistics">what\'s sent</a>).'),
    ]),
]
SETUP_MORE = [
    ("PLONE_VERSION", "Plone version", "text", ""),
    ("VOLTO_VERSION", "Volto version", "text", ""),
    ("ADDONS", "Backend add-ons", "text", "Python package names, separated by spaces."),
    ("FRONTEND_IMAGE", "Frontend image", "text", "Replaces the theme chosen above."),
    ("SITE_ICON_URL", "Site icon", "url", "Optional: the address of a square PNG, JPEG or SVG image, at least 512 "
     "pixels, for browser tabs and phone home screens."),
    ("SITE_CSS_URL", "Extra CSS", "url", "Optional: the address of a CSS file added to every page, after the "
     "theme's own."),
    ("BACKEND_IMAGE", "Backend image", "text", "Such as a Plone distribution's."),
    ("REGISTRY_USER", "Registry username", "text", "For private images."),
    ("REGISTRY_TOKEN", "Registry token", "secret", "Read-only."),
    ("SPAMHAUS_KEY", "Spamhaus key", "secret", ""),
    ("LOG_SERVER", "Log server", "text", "<code>HOST:PORT</code>, over TLS."),
    ("LOG_TOKEN", "Log token", "secret", ""),
    ("LOG_REQUESTS", "Send one log line per web request", "yesno", ""),
    ("METRICS_ENDPOINT", "OpenTelemetry endpoint", "url", f'See <a href="{GUIDE}#graphs">Graphs</a>.'),
    ("METRICS_USER", "OpenTelemetry user or instance ID", "text", ""),
    ("METRICS_TOKEN", "OpenTelemetry token", "secret", ""),
]

SETUP_SCRIPT = r"""
(function () {
  var form = document.getElementById('setup');
  var out = document.getElementById('lines');
  var notes = document.getElementById('problems');
  var data = JSON.parse(document.getElementById('setup-data').textContent);
  var tz = document.getElementById('f-SITE_TIMEZONE');
  var here = 'UTC';
  try { here = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; } catch (e) {}
  var zones = [];
  try { zones = Intl.supportedValuesOf('timeZone').slice(); } catch (e) {}
  if (zones.indexOf('UTC') < 0) { zones.unshift('UTC'); }
  if (zones.indexOf(here) < 0) { zones.push(here); }
  zones.forEach(function (z) { var o = document.createElement('option'); o.value = o.textContent = z; tz.appendChild(o); });
  tz.value = here;

  function value(name) {
    var el = document.getElementById('f-' + name);
    if (!el) { return ''; }
    if (el.type === 'checkbox') { return el.checked ? 'yes' : 'no'; }
    return el.value.trim();
  }
  // The lines, the settings that differ from the defaults, and what's wrong. overrides replaces form values
  // (the one-click launch uses it for an admin password made up in the browser).
  function compute(overrides) {
    overrides = overrides || {};
    var problems = [];
    var blocking = false;
    var chosen = {};
    var settings = {};
    var theme = data.themes[document.getElementById('f-theme').value];
    if (theme) { theme.settings.forEach(function (s) { chosen[s[0]] = s[1]; }); }
    var lines = ['#!/bin/bash'];
    data.order.forEach(function (name) {
      var el = document.getElementById('f-' + name);
      if (el) { el.removeAttribute('aria-invalid'); }
      var v = overrides[name] !== undefined ? overrides[name] : value(name);
      if (chosen[name] !== undefined) {
        if (v === '' || v === data.defaults[name]) { v = chosen[name]; }
        else if (v !== chosen[name]) { problems.push(data.labels[name] + ' replaces ' + theme.name + '\u2019s.'); }
      }
      if (/['\\]/.test(v)) {
        problems.push(data.labels[name] + ' can\u2019t contain a single quote or a backslash.');
        if (el) { el.setAttribute('aria-invalid', 'true'); }
        blocking = true;
        return;
      }
      if (v === data.defaults[name]) { return; }
      settings[name] = v;
      lines.push('export ' + name + "='" + v + "'");
    });
    var pw = overrides.ADMIN_PASSWORD !== undefined ? overrides.ADMIN_PASSWORD : value('ADMIN_PASSWORD');
    if (pw === '') { problems.push('No admin password yet: without one, a password is made up and saved on the server.'); }
    else if (pw.length < 12) { problems.push('The admin password is shorter than 12 characters, so one would be made up instead.'); }
    var demo = value('DEMO_PASSWORD');
    if (demo !== '' && demo.length < 12) { problems.push('The demo login password is shorter than 12 characters, so one would be made up instead.'); }
    if (demo !== '' && value('DEMO_USER') === '') { problems.push('There\u2019s a demo login password, but no demo login.'); }
    if (value('DOMAIN') !== '' && value('LETSENCRYPT_EMAIL') === '') { problems.push('With a domain name, fill in the email for the HTTPS certificate too.'); }
    if (value('SMTP_HOST') !== '' && value('EMAIL_FROM') === '') { problems.push('With an SMTP server, fill in Send from too.'); }
    if (theme && theme.x86_only) { problems.push('On Hetzner, choose an x86 server type (Intel or AMD), not Arm: ' + theme.name + '\u2019s images are made for x86.'); }
    lines.push(data.launcher);
    return {text: lines.join('\n'), settings: settings, problems: problems, blocking: blocking,
            x86Only: !!(theme && theme.x86_only), domain: settings.DOMAIN || '', adminPassword: pw};
  }
  function update() {
    var c = compute();
    out.textContent = c.text;
    notes.textContent = '';
    c.problems.forEach(function (p) { var li = document.createElement('li'); li.textContent = p; notes.appendChild(li); });
    notes.hidden = c.problems.length === 0;
    form.dispatchEvent(new CustomEvent('lines'));
  }
  window.ploneSetupLines = compute;
  form.addEventListener('input', update);
  form.addEventListener('change', update);
  form.addEventListener('submit', function (e) { e.preventDefault(); });
  update();
})();
"""

SETUP_STYLE = """
fieldset { border: 1px solid var(--line); border-radius: 8px; padding: .4rem 1rem .8rem; margin: 1.2rem 0; min-width: 0; }
legend { font-weight: 700; padding: 0 .3rem; }
.field { margin: .8rem 0; }
.field > label { display: block; font-weight: 600; margin-bottom: .2rem; }
.field .note { margin: .2rem 0 0; }
label.check { font-weight: 600; }
input[type=text], input[type=password], input[type=email], input[type=url], input[type=number], select {
  width: 100%; font: inherit; padding: .45rem .55rem; border: 1px solid var(--line); border-radius: 6px;
  background: var(--bg); color: var(--fg); }
input[aria-invalid=true] { border-color: #c0392b; }
details { margin: 1.2rem 0; }
summary { cursor: pointer; color: var(--link); }
.warning { background: var(--panel); border: 1px solid var(--line); border-left: 6px solid #d68910;
  border-radius: 8px; padding: .6rem .9rem; margin: .6rem 0 0; color: var(--fg); }
.warning::before { content: "⚠️ "; }
.problems { background: var(--panel); border: 1px solid var(--line); border-left: 6px solid #d68910;
  border-radius: 8px; padding: .6rem 1.2rem .6rem 2.4rem; }
.launch button { font: inherit; font-weight: 700; padding: .55rem 1.1rem; border-radius: 6px; cursor: pointer;
  border: 1px solid var(--link); background: var(--link); color: var(--bg); }
.launch button:disabled { opacity: .5; cursor: default; }
.launch button.quiet { background: transparent; color: var(--link); }
.launch h3 { margin: 1.4rem 0 .4rem; }
.providers { display: flex; flex-wrap: wrap; gap: .6rem; }
.providers legend { font-size: 1.4rem; font-weight: 700; margin-bottom: .4rem; }
.providers label { flex: 1 1 9rem; display: flex; align-items: center; gap: .5rem; padding: .8rem 1rem;
  border: 2px solid var(--line); border-radius: 8px; cursor: pointer; font-weight: 700; }
.providers label:has(input:checked) { border-color: var(--link); background: var(--panel); }
.providers input { width: 1.2rem; height: 1.2rem; margin: 0; }
.status { list-style: none; padding: 0; }
.status li { margin: .5rem 0; padding: .6rem .9rem; border-radius: 8px; border: 1px solid var(--line);
  background: var(--panel); overflow-wrap: anywhere; }
.status li.bad { border-left: 6px solid #c0392b; }
.status li.good { border-left: 6px solid #1e8449; }
.status li.wait { border-left: 6px solid #d68910; }
.record { border-collapse: collapse; width: 100%; }
.record th, .record td { text-align: left; padding: .35rem .6rem; border: 1px solid var(--line); overflow-wrap: anywhere; }
"""

# --- One-click: create the server from the Create your site page ---------------------------------------
# With a key (API token) people make at their cloud company, the page creates the server by calling the company's
# API straight from the browser: DigitalOcean, Linode and Hetzner all allow it (CORS). The key stays in the page.
LAUNCH_PROVIDERS = {
    "digitalocean": {
        "name": "DigitalOcean", "api": "https://api.digitalocean.com/v2",
        "tokens": "https://cloud.digitalocean.com/account/api/tokens",
        "sizes": ["s-1vcpu-1gb", "s-1vcpu-2gb", "s-2vcpu-4gb"], "size": "s-1vcpu-2gb",
        "near": {"west": ["sfo3", "sfo2"], "America": ["nyc3", "tor1", "nyc1", "sfo3"],
                 "Europe": ["ams3", "fra1", "lon1"], "Asia": ["sgp1", "blr1"], "Australia": ["syd1"],
                 "other": ["nyc3"]},
    },
    "linode": {
        "name": "Linode", "api": "https://api.linode.com/v4",
        "tokens": "https://cloud.linode.com/profile/tokens",
        "sizes": ["g6-nanode-1", "g6-standard-1", "g6-standard-2"], "size": "g6-standard-1",
        "near": {"west": ["us-west", "us-lax", "us-sea"], "America": ["us-east", "us-ord", "ca-central", "us-iad"],
                 "Europe": ["eu-central", "nl-ams", "eu-west", "fr-par"],
                 "Asia": ["ap-south", "sg-sin-2", "ap-northeast"], "Australia": ["ap-southeast", "au-mel"],
                 "other": ["us-east"]},
    },
    "hetzner": {
        "name": "Hetzner", "api": "https://api.hetzner.cloud/v1",
        "tokens": "https://console.hetzner.com/projects",
        "near": {"west": ["hil", "ash"], "America": ["ash", "hil"], "Europe": ["fsn1", "nbg1", "hel1"],
                 "Asia": ["sin"], "Australia": ["sin"], "other": ["fsn1", "nbg1", "hel1"]},
    },
}

LAUNCH_SCRIPT = r"""
(function () {
  var P = JSON.parse(document.getElementById('launch-data').textContent);
  var form = document.getElementById('setup');
  // The chosen cloud company ('' until one is chosen), like the select it replaces.
  var radios = Array.prototype.slice.call(document.querySelectorAll('input[name="l-provider"]'));
  var provider = {
    get value() { var c = radios.filter(function (x) { return x.checked; })[0]; return c ? c.value : ''; },
    set value(v) { radios.forEach(function (x) { x.checked = x.value === v; }); },
    addEventListener: function (type, fn) { radios.forEach(function (x) { x.addEventListener(type, fn); }); }
  };
  var keyPart = document.getElementById('l-key');
  var key = document.getElementById('l-token');
  var check = document.getElementById('l-check');
  var size = document.getElementById('l-size');
  var region = document.getElementById('l-region');
  var create = document.getElementById('l-create');
  var choices = document.getElementById('l-choices');
  var status = document.getElementById('l-status');
  var sizes = [];
  var regionNames = {};
  var busy = false;
  var made = false;

  var zone = 'UTC';
  try { zone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; } catch (e) {}
  var part = zone.split('/')[0];
  var near = /Los_Angeles|Vancouver|Denver|Phoenix|Edmonton|Boise|Tijuana/.test(zone) ? 'west' : part;

  function say(text, kind, html) {
    var li = document.createElement('li');
    li.className = kind || '';
    if (html) { li.appendChild(html); } else { li.textContent = text; }
    status.appendChild(li);
    return li;
  }
  function el(tag, text, attrs) {
    var e = document.createElement(tag);
    if (text) { e.textContent = text; }
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    return e;
  }
  function para(parts) {
    var p = document.createElement('span');
    parts.forEach(function (x) { p.appendChild(typeof x === 'string' ? document.createTextNode(x) : x); });
    return p;
  }
  function secret(length) {
    var abc = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789';
    var bytes = new Uint32Array(length);
    crypto.getRandomValues(bytes);
    return Array.prototype.map.call(bytes, function (b) { return abc[b % abc.length]; }).join('');
  }
  function api(method, path, body) {
    var p = P[provider.value];
    var headers = {'Authorization': 'Bearer ' + key.value.trim()};
    if (body) { headers['Content-Type'] = 'application/json'; }
    return fetch(p.api + path, {method: method, headers: headers, body: body ? JSON.stringify(body) : undefined})
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (j) {
          if (r.ok) { return j; }
          var m = j.message || (j.error && j.error.message) ||
            (j.errors && j.errors.map(function (e) { return (e.field ? e.field + ': ' : '') + e.reason; }).join('; ')) ||
            ('error ' + r.status);
          if (r.status === 401) { throw new Error('The key wasn’t accepted (' + m + '). Check that it’s from ' + p.name + ', the company chosen in step 1, that you copied all of it, and that it hasn’t expired.'); }
          if (r.status === 403) { throw new Error('The key isn’t allowed to do this (' + m + '). See which permissions it needs, above.'); }
          throw new Error(p.name + ' said: ' + m);
        });
      }, function () { throw new Error('Couldn’t reach ' + p.name + '. Check your internet connection, then try again.'); });
  }

  // Sizes and their regions, as [{id, label, memory (MB), regions: [id]}].
  function loadSizes() {
    var p = P[provider.value];
    if (provider.value === 'digitalocean') {
      return Promise.all([api('GET', '/sizes?per_page=200'), api('GET', '/regions?per_page=200')]).then(function (r) {
        r[1].regions.forEach(function (x) { if (x.available) { regionNames[x.slug] = x.name; } });
        return r[0].sizes.filter(function (s) { return s.available && p.sizes.indexOf(s.slug) >= 0; }).map(function (s) {
          return {id: s.slug, memory: s.memory, regions: s.regions.filter(function (x) { return regionNames[x]; }),
                  label: (s.memory / 1024) + ' GB memory, ' + s.vcpus + ' CPU, $' + s.price_monthly + ' a month'};
        });
      });
    }
    if (provider.value === 'linode') {
      return Promise.all([api('GET', '/linode/instances?page_size=25'), api('GET', '/linode/types'),
                          api('GET', '/regions?page_size=200')]).then(function (r) {
        var ids = [];
        r[2].data.forEach(function (x) {
          if (x.status === 'ok' && x.capabilities.indexOf('Linodes') >= 0 && (x.site_type || 'core') === 'core') {
            regionNames[x.id] = x.label; ids.push(x.id);
          }
        });
        return r[1].data.filter(function (t) { return p.sizes.indexOf(t.id) >= 0; }).map(function (t) {
          return {id: t.id, memory: t.memory, regions: ids,
                  label: (t.memory / 1024) + ' GB memory, ' + t.vcpus + ' CPU, $' + t.price.monthly + ' a month'};
        });
      });
    }
    var x86Only = window.ploneSetupLines().x86Only;
    return Promise.all([api('GET', '/server_types?per_page=50'), api('GET', '/locations')]).then(function (r) {
      r[1].locations.forEach(function (x) { regionNames[x.name] = x.city + ', ' + x.country; });
      return r[0].server_types.filter(function (t) {
        return !t.deprecation && !t.deprecated && t.cpu_type === 'shared' && t.memory <= 8 &&
          (t.architecture === 'x86' || !x86Only);
      }).map(function (t) {
        var where = t.locations ? t.locations.filter(function (l) { return !l.deprecation && l.available !== false; })
                                             .map(function (l) { return l.name; })
                                : t.prices.map(function (x) { return x.location; });
        var price = Math.min.apply(null, t.prices.map(function (x) { return parseFloat(x.price_monthly.gross); }));
        return {id: t.name, memory: t.memory * 1024, regions: where,
                label: t.memory + ' GB memory, ' + t.cores + ' CPU' + (t.architecture === 'arm' ? ' (Arm)' : '') +
                       ', from €' + price.toFixed(2) + ' a month'};
      }).filter(function (s) { return s.regions.length; });
    });
  }

  function fillRegions() {
    var s = sizes.filter(function (x) { return x.id === size.value; })[0];
    var p = P[provider.value];
    region.textContent = '';
    if (!s) { return; }
    var list = s.regions.slice().sort(function (a, b) { return (regionNames[a] || a).localeCompare(regionNames[b] || b); });
    list.forEach(function (id) { region.appendChild(el('option', (regionNames[id] || id) + ' (' + id + ')', {value: id})); });
    var best = (p.near[near] || p.near.other).concat(p.near.other).filter(function (id) { return list.indexOf(id) >= 0; })[0];
    region.value = best || list[0];
  }

  function reset() {
    sizes = []; regionNames = {};
    choices.hidden = true;
    create.disabled = true;
    document.querySelectorAll('[data-provider]').forEach(function (x) { x.hidden = x.getAttribute('data-provider') !== provider.value; });
    keyPart.hidden = !provider.value || provider.value === 'aws';
    document.getElementById('l-none').hidden = !!provider.value;
    awsNote.hidden = provider.value !== 'aws';
    if (provider.value === 'aws') { showAwsPassword(); }
    document.getElementById('l-name').textContent = provider.value ? P[provider.value].name : '';
  }

  // Only DigitalOcean's keys can be told apart for sure (they start with dop_v1_); Linode's and Hetzner's look
  // alike, so for those a rejected key gets a reminder of step 1 instead.
  function wrongCompany(k) {
    var isDO = /^dop_v1_/.test(k);
    if (isDO && provider.value !== 'digitalocean') {
      return 'This is a DigitalOcean key, but ' + P[provider.value].name + ' is chosen in step 1. Choose DigitalOcean there, or paste your ' + P[provider.value].name + ' key.';
    }
    if (!isDO && provider.value === 'digitalocean') {
      return 'This isn’t a DigitalOcean key: those start with dop_v1_. If it’s from Linode or Hetzner, choose that in step 1.';
    }
    return '';
  }

  check.addEventListener('click', function () {
    if (busy) { return; }
    if (!key.value.trim()) { key.focus(); return; }
    var wrong = wrongCompany(key.value.trim());
    if (wrong) { status.textContent = ''; say(wrong, 'bad'); return; }
    busy = true; check.disabled = true; status.textContent = '';
    var waiting = say('Checking the key with ' + P[provider.value].name + '…', 'wait');
    loadSizes().then(function (list) {
      list.sort(function (a, b) { return a.memory - b.memory; });
      sizes = list;
      size.textContent = '';
      list.forEach(function (s) { size.appendChild(el('option', s.label, {value: s.id, title: s.id})); });
      var p = P[provider.value];
      var pick = list.filter(function (s) { return s.id === p.size; })[0] || list.filter(function (s) { return s.memory >= 2048; })[0] || list[0];
      if (!pick) { throw new Error('None of the usual server sizes is available right now.'); }
      size.value = pick.id;
      fillRegions();
      status.removeChild(waiting);
      say('The key works. Choose a size and a place, then create your server.', 'good');
      choices.hidden = false;
      create.disabled = made;
    }).catch(function (e) {
      waiting.className = 'bad'; waiting.textContent = e.message;
    }).then(function () { busy = false; check.disabled = false; });
  });

  provider.addEventListener('change', function () { reset(); status.textContent = ''; });
  // AWS: its own form, opened with the settings that aren't secret.
  document.getElementById('l-aws').addEventListener('click', function () {
    var c = window.ploneSetupLines();
    status.textContent = '';
    if (c.blocking) { say('First fix the settings marked in the form above.', 'bad'); return; }
    var url = P.aws.launch;
    Object.keys(c.settings).forEach(function (name) {
      var param = P.aws.params[name];
      if (param) { url += '&param_' + param + '=' + encodeURIComponent(c.settings[name]); }
    });
    window.open(url, '_blank', 'noopener');
    say('AWS’s form is open in a new tab. Put the admin password into its AdminPassword field.', 'good');
  });
  // The admin password for AWS's form: copied from step 2 without showing it, or chosen in AWS's form.
  var awsCopy = document.getElementById('l-aws-copy');
  function showAwsPassword() {
    var chosen = window.ploneSetupLines().adminPassword.length >= 12;
    document.getElementById('l-aws-pw-chosen').hidden = !chosen;
    document.getElementById('l-aws-pw-none').hidden = chosen;
    awsCopy.textContent = 'Copy the admin password';
  }
  awsCopy.addEventListener('click', function () {
    navigator.clipboard.writeText(window.ploneSetupLines().adminPassword).then(
      function () { awsCopy.textContent = 'Copied'; },
      function () { awsCopy.textContent = 'Couldn’t copy: type it in AWS’s form'; });
  });
  form.addEventListener('lines', function () { if (provider.value === 'aws') { showAwsPassword(); } });
  // Under the admin password in step 2: on AWS, it's pasted into AWS's form.
  var awsNote = el('p', '', {'class': 'warning', role: 'note', hidden: ''});
  awsNote.appendChild(el('strong', 'On AWS, this password doesn’t carry over to AWS’s form.'));
  awsNote.appendChild(document.createTextNode(' You paste it in there: step 3 has a button to copy it. Left empty here, you choose one there instead.'));
  document.getElementById('f-ADMIN_PASSWORD').parentNode.appendChild(awsNote);
  key.addEventListener('input', function () { reset(); });
  size.addEventListener('change', fillRegions);
  // A theme made only for x86 changes which Hetzner sizes fit, so check the key again.
  var x86 = window.ploneSetupLines().x86Only;
  form.addEventListener('lines', function () {
    var now = window.ploneSetupLines().x86Only;
    if (now !== x86 && provider.value === 'hetzner' && sizes.length) { reset(); }
    x86 = now;
  });

  create.addEventListener('click', function () {
    if (busy || made) { return; }
    var typed = window.ploneSetupLines().adminPassword;
    var admin = typed.length >= 12 ? typed : secret(20);
    var c = window.ploneSetupLines({ADMIN_PASSWORD: admin});
    if (c.blocking) { say('First fix the settings marked in the form above.', 'bad'); return; }
    busy = true; create.disabled = true; check.disabled = true;
    var p = P[provider.value];
    var name = 'plone-in-a-box-' + secret(4).toLowerCase();
    var rootPassword = '';
    var waiting = say('Creating your server at ' + p.name + '…', 'wait');
    var made_;
    if (provider.value === 'digitalocean') {
      made_ = api('POST', '/droplets', {name: name, region: region.value, size: size.value, image: 'ubuntu-26-04-x64',
                                        ipv6: true, monitoring: true, user_data: c.text})
        .then(function (j) { return {id: j.droplet.id}; });
    } else if (provider.value === 'linode') {
      rootPassword = secret(32);
      made_ = api('POST', '/linode/instances', {label: name, region: region.value, type: size.value,
                                                 image: 'linode/ubuntu26.04', root_pass: rootPassword, booted: true,
                                                 stackscript_id: P.linode.stackscript, stackscript_data: c.settings,
                                                 tags: ['plone-in-a-box']})
        .then(function (j) { return {id: j.id, ip: j.ipv4 && j.ipv4[0]}; });
    } else {
      made_ = api('POST', '/servers', {name: name, server_type: size.value, location: region.value, image: 'ubuntu-26.04',
                                       user_data: c.text, labels: {app: 'plone-in-a-box'},
                                       public_net: {enable_ipv4: true, enable_ipv6: true}})
        .then(function (j) { rootPassword = j.root_password || ''; return {id: j.server.id, ip: j.server.public_net.ipv4 && j.server.public_net.ipv4.ip}; });
    }
    made_.then(function (server) {
      made = true;
      waiting.textContent = 'Your server ' + name + ' is being created.';
      return server.ip ? server.ip : waitForAddress(server.id);
    }).then(function (ip) {
      status.removeChild(waiting);
      done(p, name, ip, c, admin, typed.length >= 12, rootPassword);
    }).catch(function (e) {
      waiting.className = 'bad'; waiting.textContent = e.message;
      if (!made) { create.disabled = false; check.disabled = false; }
    }).then(function () { busy = false; });
  });

  function waitForAddress(id) {
    return new Promise(function (resolve, reject) {
      var tries = 0;
      (function again() {
        api('GET', '/droplets/' + id).then(function (j) {
          var v4 = (j.droplet.networks.v4 || []).filter(function (n) { return n.type === 'public'; })[0];
          if (v4) { resolve(v4.ip_address); }
          else if (++tries > 60) { reject(new Error('The server was created, but it has no address yet. Look for it in your DigitalOcean account.')); }
          else { setTimeout(again, 5000); }
        }, reject);
      })();
    });
  }

  function done(p, name, ip, c, admin, typed, rootPassword) {
    var site = 'http://' + ip;
    var link = function (url) { return el('a', url, {href: url, target: '_blank', rel: 'noopener'}); };
    if (c.domain) {
      // Once setup is done, the site is at the domain: the address is only for following setup.
      var home = (/LETSENCRYPT_EMAIL='/.test(c.text) ? 'https://' : 'http://') + c.domain;
      say('', 'good', para(['Your server is created. Setup takes about 10 minutes: follow it at ', link(site),
        '. When it’s done, your site is at ', link(home), '.']));
    } else {
      say('', 'good', para(['Your server is created, at ', link(site),
        '. Setup takes about 10 minutes: open it now, and the page shows how far it got.']));
    }
    if (typed) {
      say('Log in as admin, with the password you chose.', 'good');
    } else {
      var code = el('code', admin);
      say('', 'wait', para(['Your admin password: ', code,
        '. Save it in your password manager now: it’s shown only here, and you log in as admin with it.']));
    }
    if (c.domain) {
      var checkUrl = '../domain/?domain=' + encodeURIComponent(c.domain) + '&ip=' + encodeURIComponent(ip) + '&from=setup';
      say('', 'wait', para(['Now point ', el('strong', c.domain), ' at ' + ip + ', in the next few minutes, so setup can get the HTTPS certificate: ',
        el('a', 'see what to add, and check it', {href: checkUrl, target: '_blank', rel: 'noopener'}), '.']));
    }
    if (rootPassword) {
      say('', '', para(['The server’s root password, for ' + p.name + '’s console if you ever need it: ',
        el('code', rootPassword), '. Save it with the admin password.']));
    } else if (provider.value === 'digitalocean') {
      say('DigitalOcean emails you the server’s root password, for its console if you ever need it.', '');
    }
    say('', 'wait', para(['Last step: ', el('a', 'delete the key at ' + p.name, {href: p.tokens, target: '_blank', rel: 'noopener'}),
      '. The server doesn’t need it, and nothing here kept it.']));
    key.value = '';
  }

  reset();
})();
"""


def launch_section():
    """The one-click part of the Create your site page."""
    do, li, hz = (LAUNCH_PROVIDERS[p] for p in ("digitalocean", "linode", "hetzner"))
    return f"""<h2 id="create">3. Create your server</h2>
<div class="launch">
<p id="l-none">First choose where your site runs, in <a href="#where">step 1</a> at the top of the page.</p>
<div data-provider="aws" hidden><h3>On AWS's own form</h3>
<p>On AWS, no key is needed: the button below opens AWS's Launch Stack form, with your settings from step 2
filled in, except the admin password. That isn't put in the link, because a link stays in your browser's history.</p>
<ol>
<li id="l-aws-pw-chosen">Copy your admin password, the one from step 2:
<button type="button" id="l-aws-copy" class="quiet">Copy the admin password</button></li>
<li id="l-aws-pw-none">No admin password in step 2: you'll choose one in AWS's form, at least 12 characters.</li>
<li>Click <strong>Open the AWS form</strong>, below, and sign in to AWS if it asks.</li>
<li>Paste or type the password into the form's <strong>AdminPassword</strong> field, and click <strong>Create stack</strong>
at the bottom. Setup takes about 15 minutes; when the stack says <strong>CREATE_COMPLETE</strong>, your site's
address is the <strong>SiteURL</strong> on its <strong>Outputs</strong> tab.</li>
</ol>
<p class="note">It opens in US East (N. Virginia); you can choose another region at the top of AWS's page first.
The server, a <code>t3.small</code>, costs more than the other companies' smallest ones.</p>
<p><button type="button" id="l-aws">Open the AWS form</button></p>
</div>
<div data-provider="digitalocean" hidden><h3>Make a key at DigitalOcean</h3><p>In DigitalOcean, open <a href="{do["tokens"]}">API → Tokens</a> and
click <strong>Generate New Token</strong>. Choose the shortest <strong>Expiration</strong>, choose <strong>Custom
Scopes</strong>, and tick <strong>droplet</strong> (create and read), <strong>regions</strong> (read) and
<strong>sizes</strong> (read); DigitalOcean adds any others they need. Then copy the key.</p></div>
<div data-provider="linode" hidden><h3>Make a key at Linode</h3><p>In Cloud Manager, open <a href="{li["tokens"]}">your profile → API
Tokens</a> and click <strong>Create a Personal Access Token</strong>. Choose the shortest <strong>Expiry</strong>,
set <strong>Linodes</strong> to <strong>Read/Write</strong> and everything else to <strong>No Access</strong>. Then
copy the key.</p></div>
<div data-provider="hetzner" hidden><h3>Make a key at Hetzner</h3><p>In the <a href="{hz["tokens"]}">Hetzner Console</a>, create a
<strong>new project</strong> just for this server, open it, then <strong>Security → API tokens → Generate API
token</strong>, with <strong>Read &amp; Write</strong>. A Hetzner key can't be limited further, which is why it gets
its own project. Then copy the key.</p></div>
<div id="l-key" hidden>
<h3>Paste the key</h3>
<div class="field"><label for="l-token">Your <span id="l-name"></span> key</label><input type="password" id="l-token"
spellcheck="false" autocomplete="off"></div>
<p><button type="button" id="l-check" class="quiet">Check the key</button></p>
</div>
<div id="l-choices" hidden>
<h3>Choose a size and a place</h3>
<div class="field"><label for="l-size">Server size</label><select id="l-size"></select>
<p class="note">1 GB is enough for a small site; 2 GB or more for a busier one, or with a theme.</p></div>
<div class="field"><label for="l-region">Where</label><select id="l-region"></select>
<p class="note">Near your visitors. Where the server is can also matter for data protection rules.</p></div>
<p><button type="button" id="l-create" disabled>Create my server</button></p>
</div>
<ul id="l-status" class="status" aria-live="polite"></ul>
</div>"""


def provider_choice():
    """Step 1 of the Create your site page: where the site runs."""
    return """<div class="launch">
<fieldset class="providers" id="where"><legend>1. Where should your site run?</legend>
<label><input type="radio" name="l-provider" value="digitalocean" autocomplete="off"> DigitalOcean</label>
<label><input type="radio" name="l-provider" value="linode" autocomplete="off"> Linode (Akamai)</label>
<label><input type="radio" name="l-provider" value="hetzner" autocomplete="off"> Hetzner</label>
<label><input type="radio" name="l-provider" value="aws" autocomplete="off"> AWS</label>
</fieldset>
<p class="note">You need an account there. On DigitalOcean, Linode and Hetzner, this page creates the server with a
key from your account, straight from your browser: the key isn't saved, and isn't sent to us or anyone else. On AWS,
it opens AWS's own form. Rather create the server yourself? <a href="#your-lines">Copy the setup text</a>.</p>
</div>"""


# Settings never put in the AWS form's link: a link stays in the browser's history.
AWS_SECRET = {"ADMIN_PASSWORD", "DEMO_PASSWORD", "SMTP_PASSWORD", "REGISTRY_TOKEN", "LOG_TOKEN", "METRICS_TOKEN",
              "NOTIFY_URL", "SPAMHAUS_KEY"}


def aws_params():
    """{setting: the Launch Stack template's parameter for it}, for the settings that can go in the link."""
    text = open(os.path.join(ROOT, "src", "aws", "cloudformation.yaml"), encoding="utf-8").read()
    names = re.findall(r"^  ([A-Za-z]+):\n", text.split("\nParameters:", 1)[1].split("\nResources:", 1)[0], re.M)
    by_key = {n.lower(): n for n in names}
    return {var: by_key[var.replace("_", "").lower()] for var in user_data_defaults()
            if var not in AWS_SECRET and var.replace("_", "").lower() in by_key}


def launch_data():
    data = {k: {f: v for f, v in p.items()} for k, p in LAUNCH_PROVIDERS.items()}
    data["linode"]["stackscript"] = int(LINODE_STACKSCRIPT)
    data["aws"] = {"name": "AWS", "launch": AWS_LAUNCH, "params": aws_params()}
    return json.dumps(data).replace("</", "<\\/")


def user_data_defaults():
    """{variable: default} from the export lines in src/user-data.sh."""
    text = open(os.path.join(ROOT, "src", "user-data.sh"), encoding="utf-8").read()
    return dict(re.findall(r"^export ([A-Z_]+)='([^']*)'$", text, re.M))


def setup_field(name, label, kind, hint, defaults):
    fid = f"f-{name}"
    help_text = f'<p class="note">{hint}</p>' if hint else ""
    if kind == "yesno":
        checked = " checked" if defaults[name] == "yes" else ""
        return (f'<div class="field"><label class="check"><input type="checkbox" id="{fid}"{checked}> '
                f'{html.escape(label)}</label>{help_text}</div>')
    if kind == "timezone":
        control = f'<select id="{fid}"></select>'
    else:
        input_type = {"secret": "password", "email": "email", "url": "url", "number": "number"}.get(kind, "text")
        complete = "new-password" if kind == "secret" else "off"
        control = (f'<input type="{input_type}" id="{fid}" value="{html.escape(defaults[name])}" spellcheck="false" '
                   f'autocomplete="{complete}">')
    return f'<div class="field"><label for="{fid}">{html.escape(label)}</label>{control}{help_text}</div>'


def setup_page(version, entries):
    """Create your site: fill in a form, then copy the setup text or let the page create the server."""
    defaults = user_data_defaults()
    fields = [f for _title, group in SETUP_GROUPS for f in group] + SETUP_MORE
    missing = [f[0] for f in fields if f[0] not in defaults]
    if missing:
        raise CatalogError("the Create your site page has settings that src/user-data.sh doesn't: " + ", ".join(missing))
    names = {f[0] for f in fields}
    order = [name for name in defaults if name in names]
    themes = {e["id"]: {"name": e["name"], "settings": [[var, value] for var, _p, _f, value in settings(e)],
                        "x86_only": ready_made(e) and e["arm"] != "yes"}
              for e in entries if settings(e)}
    launcher = ("curl -fsSL --retry 10 --retry-all-errors -o /root/plone-in-a-box.sh "
                f"https://raw.githubusercontent.com/tkimnguyen/plone-in-a-box/{version}/src/StackScript"
                " && bash /root/plone-in-a-box.sh")
    data = {"order": order, "defaults": {n: defaults[n] for n in order}, "themes": themes, "launcher": launcher,
            "labels": {f[0]: f[1] for f in fields}}
    data_json = json.dumps(data).replace("</", "<\\/")  # in a <script> element, only "</" needs escaping

    theme_options = "\n".join(f'<option value="{html.escape(e["id"])}">{html.escape(e["name"])}</option>'
                              for e in entries if settings(e))
    groups = []
    for title, group in SETUP_GROUPS:
        inner = "\n".join(setup_field(*f, defaults) for f in group)
        if title == "Your site":
            inner += f"""
<div class="field"><label for="f-theme">Theme or distribution</label><select id="f-theme">
<option value="">Standard Volto</option>
{theme_options}
</select><p class="note">The same ones as the <a href="../try/">Try It pages</a>.</p></div>"""
        groups.append(f"<fieldset><legend>{html.escape(title)}</legend>\n{inner}\n</fieldset>")
    more = "\n".join(setup_field(*f, defaults) for f in SETUP_MORE)
    groups_html = "\n".join(groups)
    body = f"""<h1>Create your site</h1>
<p class="lead">Your own Plone site, on a cloud server of your own, in about 15 minutes: choose where it runs, fill
in a few settings, and this page creates the server for you.</p>
{provider_choice()}
<p><strong>Nothing you type is sent to us.</strong> The setup text is made in your browser. It contains your
passwords, so paste it only into your cloud company's form; if this page creates the server, it goes straight
to your cloud company, and nowhere else.</p>

<h2 id="settings">2. Your site's settings</h2>
<p>All of these are optional: left as they are, you get a standard Plone site, and a password is made up for you.</p>
<form id="setup" autocomplete="off">
{groups_html}
<details><summary>More settings, for the technical</summary>
<fieldset><legend>More</legend>
{more}
</fieldset>
</details>
</form>
<ul id="problems" class="problems" hidden></ul>
{launch_section()}

<h2 id="your-lines">Or copy the setup text</h2>
<p>If you'd rather create the server yourself, on DigitalOcean or Hetzner, paste this in when you do.</p>
<div class="copy"><pre><code id="lines"></code></pre></div>
<ol>
<li>Create an Ubuntu 26.04 server with 1 GB of memory or more: in DigitalOcean, <strong>Create → Droplets</strong>;
in the <a href="https://console.hetzner.com">Hetzner Console</a>, your project's <strong>Create server</strong>.</li>
<li>Paste the setup text into <strong>Additional Options → Startup scripts</strong> (DigitalOcean) or
<strong>Cloud config</strong> (Hetzner), and create the server.</li>
<li>Open the server's IP address in a browser. Setup takes about 10 minutes, and the page shows how far it got.</li>
</ol>
<p class="note">More detail: <a href="{GUIDE}#option-c-digitalocean">DigitalOcean</a>,
<a href="{GUIDE}#option-d-hetzner">Hetzner</a>. On Linode, the
<a href="https://cloud.linode.com/stackscripts/{LINODE_STACKSCRIPT}">StackScript</a> is already a form with the same
settings, and so is <a href="{html.escape(AWS_LAUNCH)}">Launch on AWS</a>.</p>
<noscript><p>This page needs JavaScript to make the setup text. Without it, use
<a href="https://raw.githubusercontent.com/tkimnguyen/plone-in-a-box/{version}/src/user-data.sh">user-data.sh</a>
and fill in its setting lines.</p></noscript>
<style>{SETUP_STYLE}</style>
<script type="application/json" id="setup-data">{data_json}</script>
<script>{SETUP_SCRIPT}</script>
<script type="application/json" id="launch-data">{launch_data()}</script>
<script>{LAUNCH_SCRIPT}</script>"""
    return page("Create your site: Plone in a Box™",
                "Fill in a form for your Plone in a Box site, then copy the setup text or let the page create the server "
                "on DigitalOcean, Linode or Hetzner.", body)


# --- The domain page ------------------------------------------------------------------------------
# Shows the DNS record to add for a domain, at whichever company runs its DNS, and checks it until it points at the
# server. Lookups go to Cloudflare's DNS-over-HTTPS service, which web pages may call.
DNS_HELP = [  # (part of a name server's name, company, help page about adding an A record)
    ("cloudflare.com", "Cloudflare", "https://developers.cloudflare.com/dns/manage-dns-records/how-to/create-dns-records/"),
    ("domaincontrol.com", "GoDaddy", "https://www.godaddy.com/help/add-an-a-record-19238"),
    ("registrar-servers.com", "Namecheap", "https://www.namecheap.com/support/knowledgebase/article.aspx/319/2237/how-can-i-set-up-an-a-address-record-for-my-domain/"),
    ("squarespacedns.com", "Squarespace", "https://support.squarespace.com/hc/en-us/articles/360002101888"),
    ("googledomains.com", "Squarespace (formerly Google Domains)", "https://support.squarespace.com/hc/en-us/articles/360002101888"),
    ("ui-dns.", "IONOS", "https://www.ionos.com/help/domains/dns-settings/"),
    ("porkbun.com", "Porkbun", "https://kb.porkbun.com/article/68-how-to-edit-dns-records"),
    ("gandi.net", "Gandi", "https://docs.gandi.net/en/domain_names/common_operations/dns_records.html"),
    ("digitalocean.com", "DigitalOcean", "https://docs.digitalocean.com/products/networking/dns/how-to/manage-records/"),
    ("linode.com", "Linode", "https://techdocs.akamai.com/cloud-computing/docs/manage-dns-records"),
    ("hetzner.", "Hetzner", "https://docs.hetzner.com/networking/dns/"),
    ("awsdns", "Amazon Route 53", "https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/resource-record-sets-creating.html"),
    ("wixdns.net", "Wix", "https://support.wix.com/en/article/adding-or-updating-a-records-in-your-wix-account"),
]
# Cloudflare's proxy addresses (cloudflare.com/ips-v4): a record pointing here has the orange cloud on.
CLOUDFLARE_V4 = ["173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22", "141.101.64.0/18",
                 "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20", "197.234.240.0/22", "198.41.128.0/17",
                 "162.158.0.0/15", "104.16.0.0/13", "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22"]

DOMAIN_SCRIPT = r"""
(function () {
  var data = JSON.parse(document.getElementById('domain-data').textContent);
  var form = document.getElementById('domain-form');
  var nameEl = document.getElementById('d-domain');
  var ipEl = document.getElementById('d-ip');
  var out = document.getElementById('d-result');
  var timer = null;
  var q = new URLSearchParams(location.search);
  if (q.get('domain')) { nameEl.value = q.get('domain'); }
  if (q.get('ip')) { ipEl.value = q.get('ip'); }
  // Opened from Create your site, for the server it just made with this domain: setup gets the certificate.
  var fromSetup = q.get('from') === 'setup' ? {domain: q.get('domain'), ip: q.get('ip')} : null;

  function el(tag, text, attrs) {
    var e = document.createElement(tag);
    if (text) { e.textContent = text; }
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    return e;
  }
  function line(kind, parts) {
    var li = el('li');
    li.className = kind;
    parts.forEach(function (x) { li.appendChild(typeof x === 'string' ? document.createTextNode(x) : x); });
    return li;
  }
  function lookup(name, type) {
    return fetch('https://cloudflare-dns.com/dns-query?name=' + encodeURIComponent(name) + '&type=' + type,
                 {headers: {accept: 'application/dns-json'}, cache: 'no-store'}).then(function (r) { return r.json(); });
  }
  function bare(n) { return n.replace(/\.$/, '').toLowerCase(); }
  function v4(ip) { var p = ip.split('.').map(Number); return (((p[0] << 24) >>> 0) + (p[1] << 16) + (p[2] << 8) + p[3]) >>> 0; }
  function cloudflare(ip) {
    if (!/^\d+\.\d+\.\d+\.\d+$/.test(ip)) { return false; }
    return data.cloudflare.some(function (c) {
      var parts = c.split('/');
      var mask = (~0 << (32 - +parts[1])) >>> 0;
      return ((v4(ip) & mask) >>> 0) === ((v4(parts[0]) & mask) >>> 0);
    });
  }
  function clean(text) {
    text = text.trim().replace(/^[a-z]+:\/\//i, '').split(/[\/?#:]/)[0];
    try { return new URL('http://' + text).hostname.replace(/\.$/, ''); } catch (e) { return ''; }
  }
  function NotFound(message) { this.message = message; }

  // The DNS zone the domain is in: where its records are kept. A CNAME's answer comes from the zone it points
  // into, so for a CNAME, ask about the name above it.
  function findZone(name) {
    return lookup(name, 'SOA').then(function (soa) {
      var answer = soa.Answer || [];
      if (answer.some(function (r) { return r.type === 6 && bare(r.name) === name; })) { return name; }
      if (answer.some(function (r) { return r.type === 5 && bare(r.name) === name; })) {
        return name.indexOf('.') > 0 ? findZone(name.slice(name.indexOf('.') + 1)) : '';
      }
      var rec = (soa.Authority || []).filter(function (r) { return r.type === 6; })[0];
      var zone = rec ? bare(rec.name) : '';
      // A domain nobody has registered gets its answer from the registry: org, or co.uk and the like.
      var labels = zone.split('.');
      if (labels.length === 1 || (labels.length === 2 && labels[1].length === 2 &&
          /^(co|com|org|net|ac|gov|edu|or|ne|go|gv|ltd|plc|nom|gob)$/.test(labels[0]))) { return ''; }
      return zone;
    });
  }

  function run(again) {
    clearTimeout(timer);
    var domain = clean(nameEl.value);
    var ip = ipEl.value.trim();
    if (!/^[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(domain)) {
      out.textContent = '';
      out.appendChild(line('bad', ['That doesn’t look like a domain name. Type one such as www.example.org.']));
      return;
    }
    if (ip && !/^\d+\.\d+\.\d+\.\d+$/.test(ip)) {
      out.textContent = '';
      out.appendChild(line('bad', ['The server address should look like 203.0.113.10: four numbers with dots.']));
      return;
    }
    if (!again) { out.textContent = ''; out.appendChild(line('wait', ['Looking up ' + domain + '…'])); }
    findZone(domain).then(function (zone) {
      if (!zone) { throw new NotFound(domain + ' doesn\u2019t seem to be registered yet. Check the spelling, or register it first.'); }
      return Promise.all([lookup(zone, 'NS'), lookup(domain, 'A'), lookup(domain, 'CNAME')]).then(function (r) {
        show(domain, ip, zone, (r[0].Answer || []).filter(function (x) { return x.type === 2; }).map(function (x) { return bare(x.data); }),
             (r[1].Answer || []).filter(function (x) { return x.type === 1; }).map(function (x) { return x.data; }),
             (r[2].Answer || []).filter(function (x) { return x.type === 5; }).map(function (x) { return bare(x.data); }));
      });
    }).catch(function (e) {
      out.textContent = '';
      out.appendChild(line('bad', [e instanceof NotFound ? e.message : 'The lookup didn’t work. Check your internet connection, then try again.']));
    });
  }

  function show(domain, ip, zone, ns, a, cname) {
    out.textContent = '';
    var host = domain === zone ? '@' : domain.slice(0, -(zone.length + 1));
    var table = el('table'); table.className = 'record';
    [['Type', 'A'], ['Name (or Host)', host], ['Value (or Points to)', ip || 'your server’s IP address'],
     ['TTL', 'the lowest offered, or Auto']].forEach(function (row) {
      var tr = el('tr'); tr.appendChild(el('th', row[0])); tr.appendChild(el('td', row[1])); table.appendChild(tr);
    });
    var company = null;
    ns.forEach(function (n) { data.help.forEach(function (h) { if (!company && n.indexOf(h[0]) >= 0) { company = h; } }); });
    // Once the record is there, the instructions for adding it are only in the way.
    var ready = !cname.length && !!ip && a.length === 1 && a[0] === ip;
    if (!ready) {
      out.appendChild(company
        ? line('', ['Your domain’s DNS is at ', el('strong', company[1]), '. Add this record there (',
                    el('a', 'how', {href: company[2], target: '_blank', rel: 'noopener'}), '):'])
        : line('', ['Your domain’s DNS is run by ' + (ns.length ? ns[0] : 'your domain company') +
                    '. Add this record in that company’s DNS settings:']));
      var holder = el('li'); holder.appendChild(table);
      holder.appendChild(el('p', 'If there’s already an A record or a CNAME for ' + (host === '@' ? 'the domain itself' : host) +
        ', change it instead of adding another.', {'class': 'note'}));
      out.appendChild(holder);
    }

    if (cname.length) {
      out.appendChild(line('bad', [domain + ' is a CNAME, pointing at ' + cname[0] + '. Delete it, then add the A record above.']));
    } else if (!a.length) {
      out.appendChild(line('wait', ['Not yet: ' + domain + ' doesn’t point anywhere.']));
    } else if (!ip) {
      out.appendChild(line('', [domain + ' points at ' + a.join(', ') + '. Fill in your server’s address to check it.']));
    } else if (ready) {
      if (fromSetup && ip === fromSetup.ip && domain === clean(fromSetup.domain)) {
        out.appendChild(line('good', ['Ready: ' + domain + ' points at your server. Setup gets the HTTPS certificate by itself: nothing more to do.']));
      } else {
        out.appendChild(line('good', ['Ready: ' + domain + ' points at your server. If you set the server up with this domain, setup gets the HTTPS certificate by itself. For a server that’s already running, see ',
          el('a', 'Adding a domain later', {href: data.later}), '.']));
      }
    } else if (a.indexOf(ip) >= 0) {
      out.appendChild(line('bad', [domain + ' points at your server, and also at ' + a.filter(function (x) { return x !== ip; }).join(', ') + '. Delete the other A records.']));
    } else if (a.some(cloudflare)) {
      out.appendChild(line('bad', [domain + ' points at Cloudflare’s proxy (the orange cloud). Point it at ' + ip + ' and set it to ',
        el('strong', 'DNS only'), ' (the grey cloud) for now. Once the site works, see ',
        el('a', 'Behind Cloudflare', {href: data.cloudflareHelp}), ' to turn the proxy back on.']));
    } else {
      out.appendChild(line('wait', ['Not yet: ' + domain + ' points at ' + a.join(', ') + ', not at ' + ip + '.']));
    }
    if (ip && !ready) {
      out.appendChild(line('', ['Checking again every 15 seconds. Changes usually show within a few minutes, sometimes an hour.']));
      if (!cname.length) {
        out.appendChild(line('', ['Don’t open ' + domain + ' in your browser until this page says it’s ready: your computer may remember that it doesn’t exist, for up to half an hour.']));
      }
      timer = setTimeout(function () { run(true); }, 15000);
    }
  }

  form.addEventListener('submit', function (e) { e.preventDefault(); run(false); });
  if (nameEl.value) { run(false); }
})();
"""


def domain_page():
    """Which DNS record to add, where, and whether it works yet."""
    data = {"help": [list(h) for h in DNS_HELP], "cloudflare": CLOUDFLARE_V4,
            "later": f"{GUIDE}#adding-a-domain-later", "cloudflareHelp": f"{GUIDE}#behind-cloudflare"}
    data_json = json.dumps(data).replace("</", "<\\/")
    body = f"""<h1>Your domain</h1>
<p class="lead">To use your own domain name, such as <code>www.example.org</code>, for your Plone in a Box site,
add one DNS record at the company that runs your domain's DNS. This page tells you what to add and where, and
checks it until it works.</p>
<form id="domain-form" autocomplete="off">
<div class="field"><label for="d-domain">Domain name</label><input type="text" id="d-domain" spellcheck="false"
placeholder="www.example.org"></div>
<div class="field"><label for="d-ip">Your server's IP address</label><input type="text" id="d-ip" spellcheck="false"
inputmode="decimal" placeholder="203.0.113.10"><p class="note">In your cloud company's list of servers. Without it,
the page shows where the domain points now.</p></div>
<p class="launch"><button type="submit">Check</button></p>
</form>
<ul id="d-result" class="status" aria-live="polite"></ul>
<p class="note">The lookups go to Cloudflare's public DNS service (1.1.1.1); nothing is sent to us. More detail in
the setup guide: <a href="{GUIDE}#before-you-start">Before you start</a> and
<a href="{GUIDE}#adding-a-domain-later">Adding a domain later</a>.</p>
<noscript><p>This page needs JavaScript. Without it, add an <code>A</code> record for your domain with your
server's IP address, and check it with <code>dig +short</code> followed by the domain.</p></noscript>
<style>{SETUP_STYLE}</style>
<script type="application/json" id="domain-data">{data_json}</script>
<script>{DOMAIN_SCRIPT}</script>"""
    return page("Your domain: Plone in a Box™",
                "What DNS record to add for your Plone in a Box site, where, and whether it works yet.", body)


def pages(entries):
    """{path relative to docs/: content} for the start page, the Create your site and domain pages, and docs/try/."""
    version = release()
    out = {"index.html": start_page(version, entries), "try/index.html": index_page(entries),
           "setup/index.html": setup_page(version, entries), "domain/index.html": domain_page()}
    for entry in entries:
        if entry["try_it"] == "yes":
            out[f"try/{entry['id']}/index.html"] = try_page(entry, version)
    return out


def existing_pages():
    """The pages written by pages(): the start page, docs/setup/, docs/domain/ and docs/try/, relative to docs/."""
    found = {}
    for rel in ("index.html", "setup/index.html", "domain/index.html"):
        path = os.path.join(DOCS, rel)
        if os.path.exists(path):
            found[rel] = open(path, encoding="utf-8").read()
    for folder, _dirs, files in os.walk(PAGES):
        for f in files:
            path = os.path.join(folder, f)
            found[os.path.relpath(path, DOCS)] = open(path, encoding="utf-8").read()
    return found


def main(argv):
    command = argv[1] if len(argv) > 1 else ""
    try:
        entries = read()
        if command == "matrix":
            print(json.dumps(matrix(entries)))
            return 0
        found = problems(entries)
        if found:
            print("addons.yml:\n  " + "\n  ".join(found), file=sys.stderr)
            return 1
        if command == "images":
            found, warned = image_problems(entries)
            for message in warned:
                print(f"::warning::{message}" if os.environ.get("GITHUB_ACTIONS") else f"warning: {message}")
            if found:
                print("Ready-made images in addons.yml:\n  " + "\n  ".join(found), file=sys.stderr)
                return 1
            print(f"Ready-made images: {sum(bool(e[k]) for e in entries for k in EXPECTED)} checked")
            return 0
        wanted = pages(entries)
        if command == "pages":
            have = existing_pages()
            for rel in have:
                if rel not in wanted:
                    os.remove(os.path.join(DOCS, rel))
            for rel, text in wanted.items():
                path = os.path.join(DOCS, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
            print(f"Wrote {len(wanted)} pages: docs/index.html, docs/setup/, docs/domain/ and docs/try/")
            return 0
        if command == "check":
            have = existing_pages()
            stale = sorted(set(wanted) ^ set(have) | {r for r in wanted if have.get(r) != wanted[r]})
            if stale:
                print("docs/index.html, docs/setup/, docs/domain/ or docs/try/ isn't up to date with addons.yml and the release: run "
                      "python3 scripts/catalog.py pages, and commit. Different: " + ", ".join(stale), file=sys.stderr)
                return 1
            print(f"addons.yml: {len(entries)} entries, docs/index.html, docs/setup/, docs/domain/ and docs/try/ up to date")
            return 0
    except CatalogError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))

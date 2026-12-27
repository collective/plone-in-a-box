#!/bin/bash

# =============================================================================
#  SET THE PLONE ADMIN PASSWORD HERE (at least 12 characters), between the
#  single quotes. It can't contain a single quote itself.
# =============================================================================
export ADMIN_PASSWORD=''
# If you leave it empty, a password is generated. To read it later, open the
# server's browser console and run:
#   sudo cat /root/plone-credentials.txt
# (or set a new one with: sudo plone-reset-admin-password)
#   DigitalOcean: the Droplet's Access > Launch Droplet Console
#   AWS: the instance's Connect > EC2 Instance Connect (user "ubuntu")
#   Hetzner: the server's Console button (>_)

#
# Plone in a Box(TM) without Terraform, for DigitalOcean, Amazon AWS and Hetzner.
#
# Create an Ubuntu 26.04 server, paste this whole file into its user data box,
# and edit the settings in it. Keep each value inside its single quotes.
#   DigitalOcean: Create > Droplets > Additional Options > "Startup scripts
#     (free)" > "Enter your scripts or data".
#   AWS: EC2 > Launch instance > Advanced details > "User data". In Network
#     settings, also allow HTTP and HTTPS traffic from the internet.
#   Hetzner: Cloud Console > Create server > "Cloud config".
#
# Open the server's address a minute or two after it boots to watch the setup
# progress page, which turns into your Plone site when it's ready (about
# 10 minutes). Log in as "admin".

# Domain name for the site, optional. DNS must already point at the server
# to get HTTPS, and LETSENCRYPT_EMAIL is required with it.
export DOMAIN=''
export LETSENCRYPT_EMAIL=''

# Site time zone, for example America/Chicago.
export SITE_TIMEZONE='UTC'
# Site language: a language code such as 'en', 'de', 'fr', 'es' or 'pt-br'.
export SITE_LANGUAGE='en'
# Starter content: 'yes' starts the site with Plone's welcome page (or a Plone
# distribution's own sample content); 'no' starts with an empty site.
export STARTER_CONTENT='yes'

# Plone backend and Volto frontend image tags.
export PLONE_VERSION='6.2'
export VOLTO_VERSION='19'

# Backend add-ons, optional: Python package names separated by spaces, for
# example 'collective.easyform'. Activate them afterwards in the site's
# Site Setup > Add-ons.
export ADDONS=''

# Frontend image, optional: a ready-made Plone in a Box image such as
# 'ghcr.io/collective/plone-in-a-box-frontend:19-vlt' (Volto Light Theme; its
# backend add-on is installed and activated too), or your own. Leave empty for
# the standard Volto image.
export FRONTEND_IMAGE=''
# The site's own icon, optional: the address (https://) of a square PNG, JPEG or
# SVG image, at least 512 pixels, for browser tabs and phone home screens. Leave
# empty for the frontend's own icon. Change it later with sudo plone-branding.
export SITE_ICON_URL=''
# Extra CSS, optional: the address (https://) of a CSS file that is added to
# every page, after the theme's own. Change it later with sudo plone-branding.
export SITE_CSS_URL=''
# Backend image, optional: replaces the official Plone backend, for example a
# Plone distribution such as 'ghcr.io/kitconcept/kitconcept-intranet-backend:3.11'
# (with its frontend image above), or your own project's. Leave empty for the
# official Plone backend.
export BACKEND_IMAGE=''
# Registry login, optional, for private frontend or backend images: a username
# and a read-only access token for their registry (for ghcr.io, your GitHub
# username and a token with only read:packages). Keep the token private.
export REGISTRY_USER=''
export REGISTRY_TOKEN=''
# Demo login, optional: a username such as 'demo', for people you let try the
# site. Setup creates it with a generated password, saved next to the admin
# password in /root/plone-credentials.txt. Its roles, separated by commas, for
# example 'Editor' or 'Site Administrator'; leave empty for the roles the
# frontend image suggests, or Site Administrator.
export DEMO_USER=''
# Its password, optional, at least 12 characters; leave empty to have one
# generated and saved in /root/plone-credentials.txt.
export DEMO_PASSWORD=''
export DEMO_ROLES=''
# Automatic updates: 'yes' installs Plone, Volto and PostgreSQL patch releases
# every week, after a database backup, and undoes them if the site doesn't come
# back. 'no' leaves updates to you (sudo plone-update).
export AUTO_UPDATE='yes'
# Notification URL, optional: update reports are posted here, for example
# 'https://ntfy.sh/a-long-random-topic' (the ntfy phone app), or a Slack,
# Discord, Google Chat, Mattermost or Microsoft Teams webhook URL. Keep it private.
export NOTIFY_URL=''
# Email, optional: the SMTP settings of an email relay service (see "Sending
# email" in the setup guide), for password resets, forms and update reports.
# EMAIL_FROM must be at a domain the service has verified. A test email goes to
# REPORT_EMAIL (or else EMAIL_FROM), where the update reports go too.
export SMTP_HOST=''
export SMTP_PORT='587'
export SMTP_USER=''
export SMTP_PASSWORD=''
export EMAIL_FROM=''
export REPORT_EMAIL=''
# Spamhaus DQS key, optional: a free key from spamhaus.com (Data Query Service),
# so the blocklist checks can ask Spamhaus, whose public servers refuse many
# cloud providers' DNS. Keep it private.
export SPAMHAUS_KEY=''
# Logs, optional: a syslog server or service that gets the server's logs too,
# as 'HOST:PORT' over TLS, with the token element it wants in each message
# (see "Sending the logs elsewhere" in the setup guide). LOG_REQUESTS='yes'
# sends one line per web request too, most of the volume. Keep the token private.
export LOG_SERVER=''
export LOG_TOKEN=''
export LOG_REQUESTS='no'
# Graphs, optional: an OpenTelemetry service's OTLP endpoint that gets the
# server's and the site's numbers, with your instance ID or user (Grafana
# Cloud), or 'header:NAME' for a token in a header (see "Graphs of your server
# and site" in the setup guide). Keep the token private.
export METRICS_ENDPOINT=''
export METRICS_USER=''
export METRICS_TOKEN=''
# Control panel (preview): 'yes' turns on a page in your browser that shows how
# your site is doing, with a few buttons, at https://<your site>:8443. Its
# login is saved next to the admin password.
export CONTROL_PANEL='no'
# Usage statistics: 'yes' tells the Plone in a Box developers, once a week,
# which release, provider, server size, versions and features this server uses.
# Nothing that identifies you or your site (no domain, addresses, names,
# passwords or content). This would really help the developers and the Plone
# community understand what people need. See what's sent: sudo plone-stats --show
export SHARE_STATS='no'

# --- No need to edit below this line -----------------------------------------

# The Plone in a Box release whose provisioning script is downloaded and run.
PIAB_RELEASE='2.28'
SCRIPT_URL="https://raw.githubusercontent.com/tkimnguyen/plone-in-a-box/${PIAB_RELEASE}/src/StackScript"

set -uo pipefail
SCRIPT=$(mktemp)
if ! curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --output "$SCRIPT" "$SCRIPT_URL"; then
  echo "[plone-in-a-box] Could not download $SCRIPT_URL" | tee -a /var/log/plone-in-a-box.log >&2
  exit 1
fi
exec bash "$SCRIPT"

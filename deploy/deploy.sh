#!/usr/bin/env bash
# Publishes the catalog to the VM. Safe to run again: the live papers.json is never overwritten.
# Usage: deploy/deploy.sh <vm-ip-address>
set -euo pipefail

if [ $# -ne 1 ]; then
  echo "Usage: $0 <vm-ip-address>" >&2
  exit 1
fi

VM="ubuntu@$1"
DOMAIN=ebpf.sutwalprince.in
cd "$(dirname "$0")/.."

ssh "$VM" 'mkdir -p /tmp/ebpf-papers'
scp -q server.py index.html style.css script.js favicon.svg papers.json deploy/nginx.conf deploy/nginx-headers.conf deploy/nginx-site.conf deploy/ebpf-papers.service "$VM":/tmp/ebpf-papers/

ssh "$VM" DOMAIN="$DOMAIN" 'bash -s' <<'REMOTE'
set -euo pipefail
cd /tmp/ebpf-papers

id ebpf-papers >/dev/null 2>&1 || sudo useradd --system --no-create-home --shell /usr/sbin/nologin ebpf-papers
sudo install -d -m 755 /opt/ebpf-papers
sudo install -m 644 server.py index.html style.css script.js favicon.svg /opt/ebpf-papers/
sudo install -d -o ebpf-papers -g ebpf-papers -m 700 /var/lib/ebpf-papers
if ! sudo test -f /var/lib/ebpf-papers/papers.json; then
  sudo install -o ebpf-papers -g ebpf-papers -m 600 papers.json /var/lib/ebpf-papers/papers.json
fi

sudo install -m 644 ebpf-papers.service /etc/systemd/system/ebpf-papers.service
sudo systemctl daemon-reload
sudo systemctl enable --quiet ebpf-papers
sudo systemctl restart ebpf-papers

# On a server whose Nginx is managed from ~/Desktop/my-apps (Authentik in front), that repo owns these
# files: overwriting them here would undo the Authentik setup. Only a fresh server gets them from here.
if ! sudo test -f /etc/nginx/MANAGED-BY-MY-APPS; then
# HTTPS settings are added to this file by Certbot, so only install it the first time.
if [ ! -f /etc/nginx/sites-available/ebpf-papers ]; then
  sudo install -m 644 nginx.conf /etc/nginx/sites-available/ebpf-papers
  sudo ln -sf /etc/nginx/sites-available/ebpf-papers /etc/nginx/sites-enabled/ebpf-papers
fi
sudo install -m 644 nginx-headers.conf /etc/nginx/snippets/ebpf-headers.conf
sudo install -m 644 nginx-site.conf /etc/nginx/snippets/ebpf-site.conf
# Sites set up before this shared file had these settings written in directly. Certbot's lines stay.
if ! sudo grep -q ebpf-site /etc/nginx/sites-available/ebpf-papers; then
  sudo python3 - <<'PY'
import re
path = "/etc/nginx/sites-available/ebpf-papers"
text = open(path).read()
new, count = re.subn(r"(server_name ebpf\.sutwalprince\.in;\n).*?(\n *listen \[::\]:443)", r"\1\n    include snippets/ebpf-site.conf;\n\2", text, count=1, flags=re.S)
if count != 1:
    raise SystemExit("Could not update the catalog's Nginx file")
open(path, "w").write(new)
PY
fi
sudo nginx -t
sudo systemctl reload nginx

if ! sudo grep -q 'managed by Certbot' /etc/nginx/sites-available/ebpf-papers; then
  if [ "$(dig +short @1.1.1.1 "$DOMAIN" A | tail -1)" = "$(curl -s -4 https://api.ipify.org || true)" ]; then
    sudo certbot --nginx -d "$DOMAIN" --non-interactive --redirect
  else
    echo "HTTPS is not set up yet: $DOMAIN doesn't point to this VM. Add the DNS record and run this again."
  fi
fi
fi

sudo rm -rf /etc/ebpf-papers  # the old admin token, no longer used
rm -rf /tmp/ebpf-papers
for attempt in 1 2 3 4 5; do
  if curl -fsS -o /dev/null http://127.0.0.1:5010/; then
    echo "Deployed. The catalog is running."
    exit 0
  fi
  sleep 1
done
echo "The catalog did not start. Recent logs:" >&2
sudo journalctl -u ebpf-papers -n 30 --no-pager >&2
exit 1
REMOTE

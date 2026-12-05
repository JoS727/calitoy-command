#!/usr/bin/env bash
# Idempotent (re)install of the Calitoy Command Center. Safe to re-run after an
# image update (which wipes /etc symlinks and /opt packages).
set -euo pipefail
APP=/home/ubuntu/calitoy-command
cd "$APP"

# 1. venv + deps
if [ ! -x venv/bin/gunicorn ]; then
  /usr/bin/python3 -m venv venv
  ./venv/bin/pip -q install --upgrade pip
  ./venv/bin/pip -q install -r requirements.txt
fi

# 2. systemd service
sudo ln -sf "$APP/deploy/calitoy-command.service" /etc/systemd/system/calitoy-command.service
sudo systemctl daemon-reload
sudo systemctl enable --now calitoy-command.service

# 3. nginx vhosts (native always; custom domain is harmless until 7.calitoy.com points here)
sudo ln -sf "$APP/deploy/7calitoy.vm.internal.conf" /etc/nginx/conf.d/7calitoy.vm.internal.conf
sudo ln -sf "$APP/deploy/7.calitoy.com.conf" /etc/nginx/conf.d/7.calitoy.com.conf
sudo nginx -t && sudo systemctl reload nginx

echo "Calitoy Command Center installed. Native URL: https://7calitoy.abacusai.cloud"

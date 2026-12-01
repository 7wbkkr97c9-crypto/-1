#!/usr/bin/env bash
# Обновление программы до последней версии из GitHub (с резервной копией перед обновлением).
set -euo pipefail
/usr/local/sbin/fond-backup
APP=/opt/fond
git -C "$APP" fetch -q origin main
git -C "$APP" reset -q --hard origin/main
chown -R fond:fond "$APP"
run() { sudo -u fond bash -c 'set -a; . /etc/fond.env; set +a; exec "$0" "$@"' "$APP/.venv/bin/python" "$APP/manage.py" "$@"; }
sudo -u fond "$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"
run migrate --noinput
run collectstatic --noinput -v0
chmod -R a+rX /var/lib/fond/static
systemctl restart fond
echo "Обновлено до версии $(git -C "$APP" log -1 --format='%h %s')"

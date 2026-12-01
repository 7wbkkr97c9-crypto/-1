#!/usr/bin/env bash
# Обновление программы до последней версии из GitHub (с резервной копией перед обновлением).
set -euo pipefail
/usr/local/sbin/fond-backup
APP=/opt/fond
git -C "$APP" fetch -q origin main
git -C "$APP" reset -q --hard origin/main
chown -R fond:fond "$APP"
set -a; . /etc/fond.env; set +a
sudo -u fond "$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"
sudo -u fond --preserve-env "$APP/.venv/bin/python" "$APP/manage.py" migrate --noinput
sudo -u fond --preserve-env "$APP/.venv/bin/python" "$APP/manage.py" collectstatic --noinput -v0
systemctl restart fond
echo "Обновлено до версии $(git -C "$APP" log -1 --format='%h %s')"

#!/usr/bin/env bash
# Установка ФондЦифра на чистый сервер Ubuntu 22.04–26.04.
# Запуск (от root):  bash install.sh fondcifra.ru
# Повторный запуск безопасен: обновляет код и настройки, данные не трогает.
set -euo pipefail

DOMAIN="${1:-fondcifra.ru}"
REPO="${FOND_REPO:-https://github.com/7wbkkr97c9-crypto/-1.git}"
APP=/opt/fond
DATA=/var/lib/fond
ENVF=/etc/fond.env
IP="$(hostname -I | awk '{print $1}')"

say() { echo -e "\n\033[1;34m==> $*\033[0m"; }
[ "$(id -u)" = 0 ] || { echo "Запустите от root"; exit 1; }

say "Устанавливаю системные пакеты"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q git python3-venv python3-dev postgresql nginx certbot python3-certbot-nginx ufw cron

say "Пользователь и папки"
id fond >/dev/null 2>&1 || useradd --system --home "$APP" --shell /usr/sbin/nologin fond
mkdir -p "$DATA/media" "$DATA/static" /var/backups/fond
chown -R fond:fond "$DATA"
# static — общедоступные стили/скрипты (их читает nginx); media — документы и сканы, только для приложения
chmod 755 "$DATA" "$DATA/static"
chmod 750 "$DATA/media" /var/backups/fond

say "Скачиваю программу"
if [ -d "$APP/.git" ]; then
  git -C "$APP" fetch -q origin main && git -C "$APP" reset -q --hard origin/main
else
  git clone -q "$REPO" "$APP"
fi
chown -R fond:fond "$APP"

say "Настройки"
if [ ! -f "$ENVF" ]; then
  DBPASS="$(openssl rand -hex 24)"
  cat > "$ENVF" <<CONF
DJANGO_SECRET_KEY=$(openssl rand -hex 40)
DJANGO_DEBUG=0
DJANGO_ALLOWED_HOSTS=$DOMAIN,www.$DOMAIN,$IP
DJANGO_CSRF_TRUSTED_ORIGINS=https://$DOMAIN,https://www.$DOMAIN,http://$IP
DJANGO_HTTPS=0
DJANGO_MEDIA_ROOT=$DATA/media
DJANGO_STATIC_ROOT=$DATA/static
POSTGRES_DB=fond
POSTGRES_USER=fond
POSTGRES_PASSWORD=$DBPASS
POSTGRES_HOST=localhost
CONF
  chmod 640 "$ENVF"; chown root:fond "$ENVF"
fi
set -a; . "$ENVF"; set +a

say "База данных PostgreSQL"
systemctl enable -q --now postgresql
sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='fond'" | grep -q 1 \
  || sudo -u postgres psql -qc "CREATE USER fond WITH PASSWORD '$POSTGRES_PASSWORD'"
sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='fond'" | grep -q 1 \
  || sudo -u postgres psql -qc "CREATE DATABASE fond OWNER fond"

say "Python-окружение и миграции"
sudo -u fond python3 -m venv "$APP/.venv"
sudo -u fond "$APP/.venv/bin/pip" install -q --upgrade pip
sudo -u fond "$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"
# Запуск manage.py от пользователя fond с настройками из /etc/fond.env
# (не через --preserve-env: в Ubuntu 26.04 sudo-rs его не поддерживает)
run() { sudo -u fond bash -c 'set -a; . /etc/fond.env; set +a; exec "$0" "$@"' "$APP/.venv/bin/python" "$APP/manage.py" "$@"; }
# Убираем случайно созданную временную базу SQLite (ранняя версия скрипта)
rm -rf "$APP/db.sqlite3" "$APP/staticfiles" "$APP/media"
run migrate --noinput
run collectstatic --noinput -v0
chmod -R a+rX "$DATA/static"
run seed_initial

say "Служба приложения"
cat > /etc/systemd/system/fond.service <<UNIT
[Unit]
Description=FondCifra (Django)
After=network.target postgresql.service

[Service]
User=fond
Group=fond
WorkingDirectory=$APP
EnvironmentFile=$ENVF
ExecStart=$APP/.venv/bin/gunicorn config.wsgi:application --bind 127.0.0.1:8001 --workers 3 --timeout 120
Restart=always

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable -q fond
systemctl restart fond

say "Веб-сервер nginx"
cat > /etc/nginx/sites-available/fond <<NGX
server {
    listen 80 default_server;
    server_name $DOMAIN www.$DOMAIN $IP _;
    client_max_body_size 25m;
    server_tokens off;

    location /static/ { alias $DATA/static/; expires 7d; }
    location / {
        proxy_pass http://127.0.0.1:8001;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;
    }
}
NGX
ln -sf /etc/nginx/sites-available/fond /etc/nginx/sites-enabled/fond
rm -f /etc/nginx/sites-enabled/default
nginx -t -q && systemctl reload nginx

say "Файрвол"
ufw allow OpenSSH >/dev/null; ufw allow 'Nginx Full' >/dev/null; ufw --force enable >/dev/null

say "Резервные копии (каждую ночь в 03:15, хранятся 30 дней)"
install -m 750 "$APP/deploy/backup.sh" /usr/local/sbin/fond-backup
install -m 750 "$APP/deploy/update.sh" /usr/local/sbin/fond-update
install -m 750 "$APP/deploy/https.sh" /usr/local/sbin/fond-https
echo "15 3 * * * root /usr/local/sbin/fond-backup >/var/log/fond-backup.log 2>&1" > /etc/cron.d/fond-backup

say "HTTPS"
/usr/local/sbin/fond-https "$DOMAIN" || true

if ! run shell -c "from django.contrib.auth.models import User; import sys; sys.exit(0 if User.objects.filter(is_superuser=True).exists() else 1)"; then
  say "Создайте свой логин и пароль для входа в систему"
  run createsuperuser
fi

say "Готово!"
if grep -q "DJANGO_HTTPS=1" "$ENVF"; then
  echo "Откройте: https://$DOMAIN"
else
  echo "Пока домен не заработал, система открывается по адресу: http://$IP"
  echo "Когда домен заработает, выполните команду:  fond-https $DOMAIN"
fi

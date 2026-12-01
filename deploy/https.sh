#!/usr/bin/env bash
# Подключение HTTPS-сертификата Let's Encrypt, когда домен уже указывает на этот сервер.
set -euo pipefail
DOMAIN="${1:-fondcifra.ru}"
IP="$(hostname -I | awk '{print $1}')"
RESOLVED="$(getent ahostsv4 "$DOMAIN" | awk 'NR==1{print $1}')"
if [ "$RESOLVED" != "$IP" ]; then
  echo "Домен $DOMAIN пока указывает на '${RESOLVED:-никуда}', а сервер — $IP."
  echo "Добавьте в DNS домена A-запись: $DOMAIN -> $IP (и www -> $IP), подождите и повторите: fond-https $DOMAIN"
  exit 1
fi
DOMAINS=(-d "$DOMAIN")
[ "$(getent ahostsv4 "www.$DOMAIN" | awk 'NR==1{print $1}')" = "$IP" ] && DOMAINS+=(-d "www.$DOMAIN")
certbot --nginx --non-interactive --agree-tos --register-unsafely-without-email --redirect "${DOMAINS[@]}"
sed -i 's/^DJANGO_HTTPS=.*/DJANGO_HTTPS=1/' /etc/fond.env
systemctl restart fond
echo "HTTPS включён: https://$DOMAIN"

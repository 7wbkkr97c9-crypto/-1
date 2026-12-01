#!/usr/bin/env bash
# Резервная копия базы и файлов. Хранит 30 последних дней в /var/backups/fond.
set -euo pipefail
DIR=/var/backups/fond
STAMP="$(date +%Y-%m-%d_%H%M)"
sudo -u postgres pg_dump -Fc fond > "$DIR/db_$STAMP.dump"
tar -czf "$DIR/files_$STAMP.tar.gz" -C /var/lib/fond media
find "$DIR" -type f -mtime +30 -delete
echo "Резервная копия создана: $DIR/*_$STAMP.*"

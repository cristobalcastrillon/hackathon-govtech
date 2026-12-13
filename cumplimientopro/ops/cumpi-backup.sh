#!/usr/bin/env bash
# Copia diaria de CumplimientoPRO: base de datos (copia consistente con la API
# de backup de SQLite), archivos subidos, capturas y .env. Solo root (umask 077).
set -euo pipefail
umask 077
VOL=/var/lib/docker/volumes
DEST=/root/backups/cumpi
TS=$(date +%F_%H%M)
mkdir -p "$DEST"
python3 - "$VOL/cumpi_app-db/_data/cumpi.db" "$DEST/cumpi-$TS.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=60)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst, pages=1024, sleep=0.05)
ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
dst.close(); src.close()
sys.exit(0 if ok == "ok" else f"integrity_check={ok}")
PY
gzip -9 "$DEST/cumpi-$TS.db"
tar -czf "$DEST/archivos-$TS.tar.gz" -C / \
  "${VOL#/}/cumpi_app-uploads/_data" root/cumpi/web/static/screenshots root/cumpi/.env
find "$DEST" -name 'cumpi-*.db.gz' -mtime +30 -delete
find "$DEST" -name 'archivos-*.tar.gz' -mtime +14 -delete
echo "$(date '+%F %T') OK $(du -sh "$DEST" | cut -f1) en $DEST"

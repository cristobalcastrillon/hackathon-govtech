#!/usr/bin/env bash
# Pasa la copia revisada (/root/cumpi-dev) a producción (/root/cumpi).
# Uso:  bash /root/cumpi-dev/desplegar_produccion.sh
# Vuelta atrás: bash /root/cumpi-dev/desplegar_produccion.sh --revertir <archivo codigo-antes-*.tar.gz>
set -euo pipefail
DEV=/root/cumpi-dev
PROD=/root/cumpi
BK=/root/backups/cumpi
TS=$(date +%F_%H%M)

esperar_salud() {
  for _ in $(seq 1 60); do
    estado=$(docker inspect -f '{{.State.Health.Status}}' cumplimiento-pro 2>/dev/null || echo "?")
    [ "$estado" = "healthy" ] && { echo "Producción saludable."; return 0; }
    sleep 3
  done
  echo "La app no quedó saludable."; return 1
}

if [ "${1:-}" = "--revertir" ]; then
  tar -xzf "$2" -C "$PROD"
  cd "$PROD" && docker compose up -d --no-build --force-recreate
  esperar_salud
  exit 0
fi

# 1) No cortar consultas en curso
EN_CURSO=$(docker exec cumplimiento-pro python -c "import sqlite3;print(sqlite3.connect('file:/app/web/cumpi-data/cumpi.db?mode=ro', uri=True).execute(\"select count(*) from jobs where status in ('running','pending')\").fetchone()[0])")
if [ "$EN_CURSO" != "0" ]; then
  echo "Hay $EN_CURSO consulta(s) en curso: espera a que terminen y vuelve a intentar."; exit 1
fi

# 2) Copias de seguridad: datos + código actual
/usr/local/bin/cumpi-backup.sh
tar -czf "$BK/codigo-antes-$TS.tar.gz" -C "$PROD" \
  --exclude='web/static/screenshots' --exclude='web/uploads' --exclude='__pycache__' \
  src web docker-compose.yml .env "bases OFAC" "Bases ONU" "Bases BID" "Bases FSF" "Bases DIAN" \
  "Bases Europol" "Bases Banco Mundial" $(cd "$PROD" && ls docker-compose.override*.yml 2>/dev/null)
echo "Código anterior guardado en $BK/codigo-antes-$TS.tar.gz"

# 3) Copiar código, listas actualizadas y configuración
RS="rsync -a --delete --exclude=__pycache__"
$RS "$DEV/src/" "$PROD/src/"
$RS --exclude='static/screenshots/' --exclude='uploads/' --exclude='cumpi-data/' "$DEV/web/" "$PROD/web/"
for d in "bases OFAC" "Bases ONU" "Bases BID" "Bases FSF" "Bases DIAN" "Bases Europol" "Bases Banco Mundial"; do
  $RS "$DEV/$d/" "$PROD/$d/"
done
cp "$DEV/docker-compose.yml" "$PROD/docker-compose.yml"
# .env: se conservan las llaves de producción y se agregan solo las variables nuevas
grep -E '^(BDME_|FSF_|ERP_SSO_|FRAME_ANCESTORS=|TRUSTED_ORIGINS=)' "$DEV/.env" | while IFS= read -r linea; do
  grep -q "^${linea%%=*}=" "$PROD/.env" || echo "$linea" >> "$PROD/.env"
done
# Los ajustes de puerto ya están en docker-compose.yml (127.0.0.1:5050)
rm -f "$PROD/docker-compose.override.yml" "$PROD/docker-compose.override.prueba.yml"

# 4) Recrear el contenedor con límites, montajes y código nuevos
cd "$PROD" && docker compose up -d --no-build --force-recreate
if ! esperar_salud; then
  echo "Revirtiendo..."; bash "$0" --revertir "$BK/codigo-antes-$TS.tar.gz"; exit 1
fi
curl -s -o /dev/null -w "Dominio: HTTP %{http_code}\n" https://cumplimientopro.controlrisk.net/login

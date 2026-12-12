#!/usr/bin/env bash
# Actualiza las listas restrictivas de CumplimientoPRO dentro del contenedor de
# producción (las carpetas Bases* están montadas). Cada descargador valida el
# archivo nuevo y, si algo falla, conserva el anterior. La app detecta el cambio
# de fecha del archivo y reconstruye su índice sola (en menos de 1 hora).
# Uso: cumpi-listas.sh [--todo]   (--todo incluye DIAN aunque no sea lunes)
set -uo pipefail
C=cumplimiento-pro
LOG=/var/log/cumpi-listas.log
FALLOS=0
SCRIPTS="descargar_ofac descargar_onu descargar_fsf descargar_bid descargar_bm"
if [ "$(date +%u)" = "1" ] || [ "${1:-}" = "--todo" ]; then
  SCRIPTS="$SCRIPTS descargar_dian_ficticios"
fi
for s in $SCRIPTS; do
  SALIDA=$(timeout 1200 docker exec -w /app/src "$C" python "$s.py" --once 2>&1)
  if [ $? -eq 0 ]; then
    echo "$(date '+%F %T') OK    $s" >> "$LOG"
  else
    echo "$(date '+%F %T') FALLO $s" >> "$LOG"
    echo "$SALIDA" | tail -5 | sed 's/^/        /' >> "$LOG"
    FALLOS=1
  fi
done
exit $FALLOS

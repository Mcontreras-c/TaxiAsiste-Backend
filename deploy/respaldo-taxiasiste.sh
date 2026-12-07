#!/bin/bash
# Respaldo diario de TaxiAsiste: base de datos + documentos subidos.
# Se instala en /usr/local/sbin/respaldo-taxiasiste.sh (propietario root) y lo ejecuta un temporizador
# de systemd (ver taxiasiste-respaldo.timer). Tambien se puede correr a mano: sudo respaldo-taxiasiste.sh
#
# Hace, en orden:
#   1. Copia local en /var/backups/taxiasiste (solo root la puede leer): base en formato comprimido
#      (db-FECHA.dump) y documentos subidos (media-FECHA.tar.gz).
#   2. Comprueba que el respaldo de la base se puede leer (pg_restore --list); si no, falla y avisa.
#   3. Si existe el destino "respaldos:" en rclone (Google Drive, idealmente cifrado), sube las copias
#      nuevas fuera del servidor. Mientras no este configurado, solo queda la copia local.
#   4. Borra copias locales de mas de RETENCION_LOCAL_DIAS dias y las de Drive de mas de RETENCION_REMOTA_DIAS.
#
# No contiene ninguna clave: la base se lee como el usuario "postgres" del sistema (sin contrasena) y
# rclone guarda su acceso a Drive en /root/.config/rclone/rclone.conf.
set -euo pipefail

BASE_DATOS="${BASE_DATOS:-taxiasiste_prod}"
DESTINO="${DESTINO:-/var/backups/taxiasiste}"
MEDIA_PADRE="${MEDIA_PADRE:-/var/lib/taxiasiste}"
RETENCION_LOCAL_DIAS="${RETENCION_LOCAL_DIAS:-14}"
RETENCION_REMOTA_DIAS="${RETENCION_REMOTA_DIAS:-60}"
REMOTO_RCLONE="${REMOTO_RCLONE:-respaldos:taxiasiste}"

umask 077
install -d -m 700 "$DESTINO"
FECHA="$(date +%Y%m%d-%H%M%S)"
DUMP="$DESTINO/db-$FECHA.dump"
MEDIA="$DESTINO/media-$FECHA.tar.gz"

echo "[$(date -Is)] respaldo de $BASE_DATOS"
runuser -u postgres -- pg_dump --format=custom --no-owner "$BASE_DATOS" > "$DUMP"
pg_restore --list "$DUMP" > /dev/null          # falla si el respaldo esta danado
tar -czf "$MEDIA" -C "$MEDIA_PADRE" media
echo "  base: $(du -h "$DUMP" | cut -f1) | documentos: $(du -h "$MEDIA" | cut -f1)"

if command -v rclone > /dev/null && rclone listremotes 2> /dev/null | grep -qx "${REMOTO_RCLONE%%:*}:"; then
    rclone copy "$DUMP" "$REMOTO_RCLONE" --quiet
    rclone copy "$MEDIA" "$REMOTO_RCLONE" --quiet
    rclone delete "$REMOTO_RCLONE" --min-age "${RETENCION_REMOTA_DIAS}d" --quiet
    echo "  copia fuera del servidor: OK ($REMOTO_RCLONE)"
else
    echo "  copia fuera del servidor: NO CONFIGURADA (solo copia local)"
fi

find "$DESTINO" -type f \( -name 'db-*.dump' -o -name 'media-*.tar.gz' \) -mtime +"$RETENCION_LOCAL_DIAS" -delete
echo "[$(date -Is)] respaldo terminado"

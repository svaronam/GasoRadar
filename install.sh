#!/usr/bin/env bash
# Instala GasoRadar como servicio en la Raspberry. Uso:  sudo bash install.sh
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Ejecútalo con sudo:  sudo bash install.sh"; exit 1; }
DIR="$(cd "$(dirname "$0")" && pwd)"
USR="${SUDO_USER:-sergio}"
PUERTO=$(python3 -c "import json;print(json.load(open('$DIR/config.json')).get('puerto',8807))" 2>/dev/null || echo 8807)

systemctl stop gasoradar.service 2>/dev/null || true  # si se reinstala
if ss -Hltn "sport = :$PUERTO" | grep -q .; then
  echo "⚠ El puerto $PUERTO ya está en uso. Cámbialo en config.json (\"puerto\") y vuelve a ejecutar."; exit 1
fi

mkdir -p "$DIR/data"
chown -R "$USR:$USR" "$DIR"

echo "→ Primera descarga de precios (puede tardar un minuto)…"
sudo -u "$USR" python3 "$DIR/gasoradar.py" revisar --sin-avisos || echo "⚠ La primera descarga ha fallado; el servicio lo reintentará solo."

cat > /etc/systemd/system/gasoradar.service <<EOF
[Unit]
Description=GasoRadar: gasolineras más baratas cerca de casa
After=network-online.target
Wants=network-online.target

[Service]
User=$USR
WorkingDirectory=$DIR
ExecStart=/usr/bin/python3 $DIR/gasoradar.py
Restart=always
RestartSec=20

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now gasoradar.service
sleep 2
systemctl is-active --quiet gasoradar.service && echo "✓ GasoRadar en marcha" || { echo "✗ No arranca:"; journalctl -u gasoradar -n 20 --no-pager; exit 1; }

TOKEN=$(python3 -c "import json;print(json.load(open('$DIR/config.json'))['token'])")
cat <<EOF

  Panel:            http://$(hostname):$PUERTO
  Clave del panel:  $TOKEN   (para Ajustes y «Revisar ahora»)

  Para los avisos al móvil, enlázalo en Pi Monitor como bot (servicio gasoradar.service).
EOF

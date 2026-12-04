#!/bin/bash
# Programa el script para que corra cada 15 min (solo actúa L-V de 11 a 17 hs).
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
PLIST="$HOME/Library/LaunchAgents/com.iol.alertas.plist"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.iol.alertas</string>
  <key>ProgramArguments</key><array>
    <string>/bin/bash</string><string>$DIR/correr.sh</string>
  </array>
  <key>StartInterval</key><integer>900</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$DIR/alertas.log</string>
  <key>StandardErrorPath</key><string>$DIR/alertas.log</string>
</dict></plist>
PL
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
echo "Listo. Log en $DIR/alertas.log"
echo "Para desinstalar: launchctl unload \"$PLIST\" && rm \"$PLIST\""

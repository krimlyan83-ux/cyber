#!/bin/sh
set -e
command -v curl >/dev/null || { echo "Нужен curl (sudo apt install curl)"; exit 1; }
D="$HOME/.cyberdeck"; mkdir -p "$D"
printf '%s\n%s\n' '@@URL@@' '@@TOKEN@@' > "$D/config"; chmod 600 "$D/config"
cat > "$D/agent.sh" <<'CDEOF'
@@AGENT@@
CDEOF
chmod +x "$D/agent.sh"
pkill -f "$D/agent.sh" 2>/dev/null || true
if [ "$(uname)" = Darwin ]; then
  P="$HOME/Library/LaunchAgents/com.cyberdeck.agent.plist"; mkdir -p "$HOME/Library/LaunchAgents"
  printf '<?xml version="1.0"?><plist version="1.0"><dict><key>Label</key><string>com.cyberdeck.agent</string><key>ProgramArguments</key><array><string>%s/agent.sh</string></array><key>RunAtLoad</key><true/><key>KeepAlive</key><true/></dict></plist>' "$D" > "$P"
  launchctl unload "$P" 2>/dev/null || true; launchctl load "$P"
elif command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
  mkdir -p "$HOME/.config/systemd/user"
  printf '[Unit]\nDescription=CYBERDECK agent\n\n[Service]\nExecStart=%s/agent.sh\nRestart=always\n\n[Install]\nWantedBy=default.target\n' "$D" > "$HOME/.config/systemd/user/cyberdeck-agent.service"
  systemctl --user daemon-reload; systemctl --user enable --now cyberdeck-agent.service
else
  (crontab -l 2>/dev/null | grep -v cyberdeck/agent.sh; echo "@reboot $D/agent.sh >/dev/null 2>&1") | crontab -
  nohup "$D/agent.sh" >/dev/null 2>&1 &
fi
echo "CYBERDECK: устройство подключено. Агент запускается сам."

#!/bin/bash
set -euo pipefail

ROOT="/Users/naveennadella/Trading Space/NNRobinhoodAgent"
LABEL="com.naga.ripsterema.alerts.supervisor"
SRC="$ROOT/launchd/$LABEL.plist"
DEST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

mkdir -p "$HOME/Library/LaunchAgents"
mkdir -p "$ROOT/logs"
chmod +x "$ROOT/launchd/run_ripster_ema_cloud_alerts_supervisor.sh"

plutil -lint "$SRC"
cp "$SRC" "$DEST"

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl enable "$DOMAIN/$LABEL"
if ! launchctl bootstrap "$DOMAIN" "$DEST"; then
  echo
  echo "launchctl bootstrap failed."
  echo "For richer macOS launchd diagnostics, run:"
  echo "  sudo launchctl bootstrap $DOMAIN \"$DEST\""
  echo
  exit 1
fi
launchctl kickstart -k "$DOMAIN/$LABEL"

echo "Installed and started $LABEL"
echo "Plist: $DEST"
echo "Logs:"
echo "  $ROOT/logs/ripster_ema_cloud_alerts_launchd_stdout.log"
echo "  $ROOT/logs/ripster_ema_cloud_alerts_launchd_stderr.log"

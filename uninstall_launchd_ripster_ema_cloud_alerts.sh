#!/bin/bash
set -euo pipefail

LABEL="com.naga.ripsterema.alerts.supervisor"
DEST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
rm -f "$DEST"

echo "Uninstalled $LABEL"

#!/bin/bash
set -euo pipefail

ROOT="/Users/naveennadella/Trading Space/NNRobinhoodAgent"
LABEL="com.naga.ripster.pre-market.codex-wakeup"
SOURCE="$ROOT/launchd/$LABEL.plist"
DESTINATION="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

mkdir -p "$HOME/Library/LaunchAgents" "$ROOT/logs"
chmod +x "$ROOT/launchd/run_chatgpt_for_ripster_pre_market.sh"
plutil -lint "$SOURCE"
cp "$SOURCE" "$DESTINATION"
launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$DESTINATION"

echo "Installed $LABEL"

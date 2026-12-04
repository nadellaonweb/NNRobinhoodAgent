#!/bin/bash
set -euo pipefail

SERVICE="${KEYCHAIN_SERVICE:-NNRobinhoodAgent}"

echo "This stores Robinhood MCP secrets in macOS Keychain under service: $SERVICE"
echo "Paste values at the hidden prompts. They will not be shown on screen."
echo

read -r -s -p "ROBINHOOD_MCP_TOKEN: " ROBINHOOD_MCP_TOKEN
echo

if [ -z "$ROBINHOOD_MCP_TOKEN" ]; then
  echo "ROBINHOOD_MCP_TOKEN was empty. Nothing changed."
  exit 1
fi

security add-generic-password \
  -U \
  -s "$SERVICE" \
  -a ROBINHOOD_MCP_TOKEN \
  -w "$ROBINHOOD_MCP_TOKEN" >/dev/null

security add-generic-password \
  -U \
  -s "$SERVICE" \
  -a ROBINHOOD_MCP_ACCESS_TOKEN \
  -w "$ROBINHOOD_MCP_TOKEN" >/dev/null

unset ROBINHOOD_MCP_TOKEN

read -r -s -p "ROBINHOOD_ACCOUNT_NUMBER (optional, press Enter to skip): " ROBINHOOD_ACCOUNT_NUMBER
echo

if [ -n "$ROBINHOOD_ACCOUNT_NUMBER" ]; then
  security add-generic-password \
    -U \
    -s "$SERVICE" \
    -a ROBINHOOD_ACCOUNT_NUMBER \
    -w "$ROBINHOOD_ACCOUNT_NUMBER" >/dev/null
  unset ROBINHOOD_ACCOUNT_NUMBER
fi

launchctl unsetenv ROBINHOOD_MCP_TOKEN >/dev/null 2>&1 || true
launchctl unsetenv ROBINHOOD_MCP_ACCESS_TOKEN >/dev/null 2>&1 || true

echo "Saved to Keychain."
echo "Token stored as ROBINHOOD_MCP_TOKEN and ROBINHOOD_MCP_ACCESS_TOKEN."
echo "Removed any launchd token environment override for this user session."
echo
echo "Next: restart the supervisor so it reads the new Keychain token:"
echo "  sudo launchctl kickstart -k gui/\$(id -u)/com.naga.mostonly.supervisor"

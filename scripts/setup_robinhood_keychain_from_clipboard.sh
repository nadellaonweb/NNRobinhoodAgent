#!/bin/bash
set -euo pipefail

SERVICE="${KEYCHAIN_SERVICE:-NNRobinhoodAgent}"
TOKEN="$(pbpaste | tr -d '\r\n')"

if [ -z "$TOKEN" ]; then
  echo "Clipboard is empty. Copy the Robinhood MCP token first, then run again."
  exit 1
fi

if [[ "$TOKEN" == export\ * ]]; then
  echo "Clipboard starts with 'export '. Copy only the token value, not the shell command."
  exit 1
fi

security add-generic-password -U -s "$SERVICE" -a ROBINHOOD_MCP_TOKEN -w "$TOKEN" >/dev/null
security add-generic-password -U -s "$SERVICE" -a ROBINHOOD_MCP_ACCESS_TOKEN -w "$TOKEN" >/dev/null
unset TOKEN

launchctl unsetenv ROBINHOOD_MCP_TOKEN >/dev/null 2>&1 || true
launchctl unsetenv ROBINHOOD_MCP_ACCESS_TOKEN >/dev/null 2>&1 || true

echo "Robinhood MCP token saved to Keychain."
echo "Clipboard still contains the token. Clear it now if you want:"
echo "  pbcopy < /dev/null"

#!/bin/bash
set -euo pipefail

SERVICE="${KEYCHAIN_SERVICE:-NNRobinhoodAgent}"

TOKEN="$(
  osascript <<'APPLESCRIPT'
set dialogResult to display dialog "Paste your ROBINHOOD_MCP_TOKEN. It will be stored in macOS Keychain." default answer "" with hidden answer buttons {"Cancel", "Save"} default button "Save" cancel button "Cancel"
text returned of dialogResult
APPLESCRIPT
)"

if [ -z "$TOKEN" ]; then
  osascript -e 'display alert "ROBINHOOD_MCP_TOKEN was empty. Nothing changed."'
  exit 1
fi

security add-generic-password -U -s "$SERVICE" -a ROBINHOOD_MCP_TOKEN -w "$TOKEN" >/dev/null
security add-generic-password -U -s "$SERVICE" -a ROBINHOOD_MCP_ACCESS_TOKEN -w "$TOKEN" >/dev/null
unset TOKEN

ACCOUNT="$(
  osascript <<'APPLESCRIPT'
set dialogResult to display dialog "Optional: paste your Robinhood Agentic account number, or leave blank to skip." default answer "" buttons {"Skip", "Save"} default button "Save"
text returned of dialogResult
APPLESCRIPT
)"

if [ -n "$ACCOUNT" ]; then
  security add-generic-password -U -s "$SERVICE" -a ROBINHOOD_ACCOUNT_NUMBER -w "$ACCOUNT" >/dev/null
  unset ACCOUNT
fi

launchctl unsetenv ROBINHOOD_MCP_TOKEN >/dev/null 2>&1 || true
launchctl unsetenv ROBINHOOD_MCP_ACCESS_TOKEN >/dev/null 2>&1 || true

osascript -e 'display alert "Robinhood MCP token saved to Keychain." message "Now run the checker again: PYTHONPATH=. python3 scripts/check_robinhood_keychain.py --probe"'

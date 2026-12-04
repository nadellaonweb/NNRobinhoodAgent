#!/bin/bash
set -euo pipefail

ROOT="/Users/naveennadella/Trading Space/NNRobinhoodAgent"
SERVICE="${KEYCHAIN_SERVICE:-NNRobinhoodAgent}"
TOKEN_FILE="$ROOT/.robinhood_mcp_token.once"

if [ ! -f "$TOKEN_FILE" ]; then
  echo "Create this file first:"
  echo "  $TOKEN_FILE"
  echo
  echo "Put only the token value in it, then run this script again."
  exit 1
fi

TOKEN="$(tr -d '\r\n' < "$TOKEN_FILE")"

if [ -z "$TOKEN" ]; then
  rm -f "$TOKEN_FILE"
  echo "Token file was empty. Deleted it. Nothing stored."
  exit 1
fi

if [[ "$TOKEN" == export\ * ]]; then
  rm -f "$TOKEN_FILE"
  echo "Token file started with 'export '. Deleted it."
  echo "Create it again with only the token value."
  exit 1
fi

security add-generic-password -U -s "$SERVICE" -a ROBINHOOD_MCP_TOKEN -w "$TOKEN" >/dev/null
security add-generic-password -U -s "$SERVICE" -a ROBINHOOD_MCP_ACCESS_TOKEN -w "$TOKEN" >/dev/null
unset TOKEN

rm -f "$TOKEN_FILE"
launchctl unsetenv ROBINHOOD_MCP_TOKEN >/dev/null 2>&1 || true
launchctl unsetenv ROBINHOOD_MCP_ACCESS_TOKEN >/dev/null 2>&1 || true

echo "Robinhood MCP token saved to Keychain."
echo "Deleted temporary token file."

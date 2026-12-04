#!/bin/bash
cd "/Users/naveennadella/Trading Space/NNRobinhoodAgent" || exit 1
./scripts/setup_robinhood_keychain_gui.sh
echo
echo "Done. You can close this window."
read -r -p "Press Enter to close..."

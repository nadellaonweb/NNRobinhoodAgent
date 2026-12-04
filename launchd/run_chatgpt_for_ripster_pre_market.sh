#!/bin/bash
set -euo pipefail

# Arizona does not observe daylight saving time, while New York does.
# launchd invokes this script at both possible local offsets; the script only
# starts ChatGPT when it is exactly the intended New York preparation time.
new_york_time="$(TZ=America/New_York /bin/date '+%u %H:%M')"
case "$new_york_time" in
  [1-5]' 09:25') ;;
  *) exit 0 ;;
esac

exec /usr/bin/open -gja ChatGPT

#!/usr/bin/env bash
# Cron wrapper: run only during the 23:00 hour in Europe/Lisbon.
#
# Install two UTC cron entries (22:30 and 23:30); DST decides which one lands
# at 23:30 Lisbon. This guard makes the other one a no-op.
set -euo pipefail
if [ "$(TZ=Europe/Lisbon date +%H)" != "23" ]; then
  exit 0
fi
exec "$(dirname "$0")/run.sh" "$@"

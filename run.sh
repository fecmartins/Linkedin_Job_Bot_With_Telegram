#!/usr/bin/env bash
# Run one Jobwatch LinkedIn pass (headless) and exit with its status code.
set -euo pipefail
cd "$(dirname "$0")/linkedin_jobs_notification"

# Playwright 1.58 does not recognise Ubuntu 26.04 yet; the 24.04 Chromium build
# works fine here. Harmless on other distros/versions.
export PLAYWRIGHT_HOST_PLATFORM_OVERRIDE="${PLAYWRIGHT_HOST_PLATFORM_OVERRIDE:-ubuntu24.04-x64}"

UV_BIN="${UV_BIN:-$(command -v uv || echo /home/fm/.local/bin/uv)}"
mkdir -p logs
exec "$UV_BIN" run python main.py "$@"

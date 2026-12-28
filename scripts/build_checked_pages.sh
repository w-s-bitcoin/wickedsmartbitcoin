#!/usr/bin/env bash
# Portable tests only build in disposable fixtures. The real build owns dist/.
# Join both tasks even on failure so neither can outlive the upload gate.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

bash scripts/check_project.sh &
checks=$!
status=0
bash scripts/build_pages_dist.sh || status=$?
wait "$checks" || status=$?
exit "$status"

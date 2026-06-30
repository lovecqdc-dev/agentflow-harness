#!/usr/bin/env bash
set -euo pipefail
bash "$(dirname "$0")/check-api.sh"
bash "$(dirname "$0")/check-runtime.sh"
bash "$(dirname "$0")/check-web.sh"
echo "All checks passed."

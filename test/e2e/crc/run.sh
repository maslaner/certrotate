#!/usr/bin/env bash
# Runs the full scenario. Cleanup runs on exit unless E2E_KEEP=1.
set -euo pipefail
d="$(cd "$(dirname "$0")" && pwd)"
if [ "${E2E_KEEP:-0}" != 1 ]; then trap '"$d/99-cleanup.sh" || true' EXIT; fi
"$d/01-setup.sh"
"$d/02-register.sh"
"$d/03-rotate.sh"

#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/app"
export SERVER_PORT="${SERVER_PORT:-7860}"
export MAESTRO_SOL_RUNTIME=1
exec env-rtx50/bin/python launch.py "$@"

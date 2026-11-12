#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
bash "${PROJECT_DIR}/scripts/ensure-venv.sh"
export AI_ASSISTANT_PYTHON="${PROJECT_DIR}/.venv/bin/python"
export DISPLAY="${DISPLAY:-:0}"
exec setsid -f bash -c 'exec "$AI_ASSISTANT_PYTHON" -m ai_assistant.main >> /tmp/ai-assistant.log 2>&1'

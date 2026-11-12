#!/usr/bin/env bash
# Autostart wrapper: update master/main, rebuild .venv onto the newest Python, then start.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOG_DIR="${XDG_STATE_HOME:-${HOME}/.local/state}/ai-assistant"
LOG_FILE="${LOG_DIR}/app.log"
mkdir -p "${LOG_DIR}"

log() {
  printf '[autostart %s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "${LOG_FILE}"
}

app_running() {
  command -v pgrep >/dev/null 2>&1 && pgrep -f '[a]i_assistant\.main' >/dev/null 2>&1
}

cd "${PROJECT_DIR}"

set +e
decision="$(bash "${SCRIPT_DIR}/ensure-venv.sh" --check)"
check_code=$?
set -e
decision="${decision//$'\r'/}"
if [[ "${check_code}" -ne 0 || "${decision}" == "FAIL" || -z "${decision}" ]]; then
  log "Python-Umgebung konnte nicht geprüft werden (${decision:-leer})."
  exit 1
fi

if [[ "${decision}" == "OK" ]] && app_running; then
  log "AI Assistant läuft bereits – Start übersprungen."
  exit 0
fi

head_before=""
head_after=""
branch="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"
if [[ "${branch}" == "master" || "${branch}" == "main" ]]; then
  if git diff --quiet && git diff --cached --quiet; then
    head_before="$(git rev-parse HEAD)"
    log "Branch=${branch} – versuche git pull --ff-only"
    if ! git pull --ff-only --quiet >> "${LOG_FILE}" 2>&1; then
      log "git pull fehlgeschlagen"
    fi
    head_after="$(git rev-parse HEAD)"
  else
    log "Branch=${branch} hat uncommittete Änderungen – kein Pull."
  fi
else
  log "Branch=${branch} – kein automatischer Pull (Entwicklungs-Branch)."
fi

bash "${SCRIPT_DIR}/ensure-venv.sh"

if [[ -n "${head_before}" && "${head_before}" != "${head_after}" && "${decision}" == "OK" ]]; then
  if git diff --name-only "${head_before}" "${head_after}" | grep -Eq '(^|/)(pyproject\.toml|requirements[^/]*)$'; then
    log "Abhängigkeiten geändert – pip install"
    "${PROJECT_DIR}/.venv/bin/python" -m pip install -e "${PROJECT_DIR}" >> "${LOG_FILE}" 2>&1
  fi
fi

LOCAL_LIB="${PROJECT_DIR}/.local-lib/usr/lib/x86_64-linux-gnu"
if [[ -d "${LOCAL_LIB}" ]]; then
  export LD_LIBRARY_PATH="${LOCAL_LIB}${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
fi
export DISPLAY="${DISPLAY:-:0}"

log "Starte AI Assistant (${PROJECT_DIR}/.venv/bin/python)"
exec "${PROJECT_DIR}/.venv/bin/python" -m ai_assistant.main

#!/usr/bin/env bash
# Ensures .venv uses the newest installed Python that satisfies requires-python.
# --check prints exactly one word to stdout: OK, RECREATE, or FAIL. Nothing is changed.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
VENV_DIR="${PROJECT_DIR}/.venv"
LOG_DIR="${XDG_STATE_HOME:-${HOME}/.local/state}/ai-assistant"
LOG_FILE="${LOG_DIR}/app.log"
CHECK_ONLY=0

if [[ "${1:-}" == "--check" ]]; then
  CHECK_ONLY=1
fi

mkdir -p "${LOG_DIR}"
export PIP_DISABLE_PIP_VERSION_CHECK=1

log() {
  printf '[venv %s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "${LOG_FILE}"
  if [[ "${CHECK_ONLY}" -eq 0 ]]; then
    printf '%s\n' "$*" >&2
  fi
}

fail() {
  log "$*"
  if [[ "${CHECK_ONLY}" -eq 1 ]]; then
    printf 'FAIL\n'
  fi
  exit 1
}

min_version() {
  local parsed=""
  if [[ -f "${PROJECT_DIR}/pyproject.toml" ]]; then
    parsed="$(sed -n 's/^requires-python[[:space:]]*=[[:space:]]*"[[:space:]]*>=[[:space:]]*\([0-9][0-9]*\.[0-9][0-9]*\).*/\1/p' "${PROJECT_DIR}/pyproject.toml")"
  fi
  if [[ -z "${parsed}" ]]; then
    printf '3.11\n'
  else
    printf '%s\n' "${parsed}"
  fi
}

cfg_value() {
  local key="$1"
  local file="${VENV_DIR}/pyvenv.cfg"
  [[ -f "${file}" ]] || return 0
  local line=""
  line="$(grep -m 1 -E "^${key}[[:space:]]*=" "${file}" || true)"
  line="${line#*=}"
  line="${line#"${line%%[![:space:]]*}"}"
  line="${line%"${line##*[![:space:]]}"}"
  printf '%s\n' "${line}"
}

version_tuple() {
  "$1" -c 'import sys; print("%d %d %d" % sys.version_info[:3])' 2>/dev/null
}

has_venv_module() {
  "$1" -c 'import venv, ensurepip' >/dev/null 2>&1
}

declare -a CANDIDATES=()
seen="|"

add_candidate() {
  local cand="$1"
  [[ -n "${cand}" && -x "${cand}" ]] || return 0
  local resolved="${cand}"
  if command -v readlink >/dev/null 2>&1; then
    local rl=""
    rl="$(readlink -f "${cand}" 2>/dev/null || true)"
    if [[ -n "${rl}" ]]; then
      resolved="${rl}"
    fi
  fi
  case "${resolved}" in
    */.venv/*) return 0 ;;
  esac
  case "${seen}" in
    *"|${resolved}|"*) return 0 ;;
  esac
  seen="${seen}${resolved}|"
  CANDIDATES+=("${resolved}")
}

shopt -s nullglob
IFS=':' read -r -a path_dirs <<< "${PATH}:/usr/local/bin:/usr/bin:${HOME}/.local/bin"
for dir in "${path_dirs[@]}"; do
  [[ -d "${dir}" ]] || continue
  for cand in "${dir}/python3" "${dir}/python3."[0-9] "${dir}/python3."[0-9][0-9]; do
    base="$(basename "${cand}")"
    case "${base}" in
      python3|python3.[0-9]|python3.[0-9][0-9]) add_candidate "${cand}" ;;
    esac
  done
done

if command -v pyenv >/dev/null 2>&1; then
  pyenv_root="$(pyenv root 2>/dev/null || true)"
  if [[ -n "${pyenv_root}" && -d "${pyenv_root}/versions" ]]; then
    for verdir in "${pyenv_root}/versions/"*; do
      [[ -d "${verdir}" ]] || continue
      add_candidate "${verdir}/bin/python3"
      add_candidate "${verdir}/bin/python"
    done
  fi
fi
shopt -u nullglob

MIN="$(min_version)"
MIN_MAJOR="${MIN%%.*}"
MIN_MINOR="${MIN#*.}"
MIN_MINOR="${MIN_MINOR%%.*}"

best_path=""
best_major=-1
best_minor=-1
skipped=()

if [[ "${#CANDIDATES[@]}" -gt 0 ]]; then
  for cand in "${CANDIDATES[@]}"; do
    maj=""
    min=""
    mic=""
    read -r maj min mic < <(version_tuple "${cand}" || true) || true
    if [[ -z "${maj}" || -z "${min}" ]]; then
      skipped+=("${cand} (Version nicht lesbar)")
      continue
    fi
    if (( maj < MIN_MAJOR || (maj == MIN_MAJOR && min < MIN_MINOR) )); then
      continue
    fi
    if ! has_venv_module "${cand}"; then
      skipped+=("${cand} (Modul venv/ensurepip fehlt)")
      continue
    fi
    if (( maj > best_major || (maj == best_major && min > best_minor) )); then
      best_path="${cand}"
      best_major="${maj}"
      best_minor="${min}"
    fi
  done
fi

if [[ -z "${best_path}" ]]; then
  if [[ "${#skipped[@]}" -gt 0 ]]; then
    for item in "${skipped[@]}"; do
      log "Überspringe ${item}"
    done
  fi
  fail "Kein Python >= ${MIN} mit venv-Modul gefunden."
fi

log "Neueste Python-Version: ${best_major}.${best_minor} (${best_path})"

needs="RECREATE"
reason="venv fehlt"
if [[ -x "${VENV_DIR}/bin/python" ]]; then
  base="$(cfg_value executable)"
  if [[ -z "${base}" || ! -x "${base}" ]]; then
    reason="Basisinterpreter fehlt (${base:-unbekannt})"
  else
    live_major=""
    live_minor=""
    live_micro=""
    read -r live_major live_minor live_micro < <(version_tuple "${base}" || true) || true
    if [[ -z "${live_major}" || -z "${live_minor}" ]]; then
      reason="Basisinterpreter startet nicht (${base})"
    elif (( live_major < best_major || (live_major == best_major && live_minor < best_minor) )); then
      reason="venv ist ${live_major}.${live_minor}, neueste Version ist ${best_major}.${best_minor}"
    else
      needs="OK"
      reason="venv ist aktuell (${live_major}.${live_minor}.${live_micro:-0})"
    fi
  fi
fi

log "${reason}"
if [[ "${CHECK_ONLY}" -eq 1 ]]; then
  printf '%s\n' "${needs}"
  exit 0
fi

install_project() {
  local python="$1"
  log "Installiere Abhängigkeiten mit ${python}"
  "${python}" -m pip install --upgrade pip >> "${LOG_FILE}" 2>&1 || log "pip-Update fehlgeschlagen, Installation wird trotzdem versucht."
  "${python}" -m pip install -e "${PROJECT_DIR}" >> "${LOG_FILE}" 2>&1 || fail "pip install fehlgeschlagen"
}

stop_app() {
  if command -v pgrep >/dev/null 2>&1 && pgrep -f '[a]i_assistant\.main' >/dev/null 2>&1; then
    log "Beende laufende Instanz für venv-Neuaufbau"
    pkill -f '[a]i_assistant\.main' || true
    sleep 1
  fi
}

installed=0
if [[ "${needs}" == "RECREATE" ]]; then
  stop_app
  rm -rf "${VENV_DIR}"
  log "Erstelle venv mit ${best_path}"
  "${best_path}" -m venv "${VENV_DIR}" || fail "venv konnte nicht erstellt werden"
  install_project "${VENV_DIR}/bin/python"
  installed=1
elif ! "${VENV_DIR}/bin/python" -m pip show ai-assistant >/dev/null 2>&1; then
  log "Paket ai-assistant fehlt im vorhandenen venv."
  install_project "${VENV_DIR}/bin/python"
  installed=1
fi

if [[ "${installed}" -eq 1 ]]; then
  if ! "${VENV_DIR}/bin/python" -c 'import PyQt6.QtWidgets, pynput, ai_assistant' >> "${LOG_FILE}" 2>&1; then
    fail "Import-Prüfung fehlgeschlagen"
  fi
fi
log "venv bereit (${best_major}.${best_minor})"
exit 0

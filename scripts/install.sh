#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="${PROJECT_DIR}/.venv"
AUTOSTART_DIR="${HOME}/.config/autostart"

echo "==> AI Assistant Installation"
echo "Projekt: ${PROJECT_DIR}"

echo "==> System-Abhängigkeiten prüfen..."
MISSING=()
for pkg in python3-venv libsecret-1-0; do
  if ! dpkg -s "$pkg" >/dev/null 2>&1; then
    MISSING+=("$pkg")
  fi
done

if [ "${#MISSING[@]}" -gt 0 ]; then
  echo "Fehlende Pakete: ${MISSING[*]}"
  echo "Installiere mit: sudo apt install ${MISSING[*]}"
fi

echo "==> Virtuelle Umgebung auf die neueste Python-Version setzen..."
chmod +x "${PROJECT_DIR}/scripts/ensure-venv.sh" \
  "${PROJECT_DIR}/scripts/ai-assistant-autostart.sh" \
  "${PROJECT_DIR}/scripts/start.sh"
bash "${PROJECT_DIR}/scripts/ensure-venv.sh"

echo "==> Python-Abhängigkeiten installieren..."
"${VENV_DIR}/bin/python" -m pip install --upgrade pip
"${VENV_DIR}/bin/python" -m pip install -e "${PROJECT_DIR}"

echo "==> Autostart einrichten..."
mkdir -p "${AUTOSTART_DIR}"
DESKTOP_FILE="${AUTOSTART_DIR}/ai-assistant.desktop"
sed "s|Exec=.*|Exec=/bin/bash \"${PROJECT_DIR}/scripts/ai-assistant-autostart.sh\"|" \
  "${PROJECT_DIR}/data/ai-assistant.desktop" > "${DESKTOP_FILE}"

echo "==> Fertig!"
echo "Manuell starten: ${VENV_DIR}/bin/ai-assistant"
echo "Hotkey: Ctrl+Shift+Leertaste"
echo "Konfiguration: ~/.config/ai-assistant/config.json"
echo "Autostart: ${DESKTOP_FILE}"

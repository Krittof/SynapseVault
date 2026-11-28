#!/usr/bin/env bash
# Cross-platform Linux (systemd --user) & macOS (launchd) installer for DSHMemory v2 (llm-memory-local).
# Pure Python 3.11+ stdlib, loopback-only (127.0.0.1), zero hardcoded private paths.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PORT="${LLM_MEMORY_PORT:-8775}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
DATA_DIR="${LLM_MEMORY_DATA_DIR:-}"
REGISTER_SERVICE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --data-dir) DATA_DIR="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --python) PYTHON_BIN="$2"; shift 2 ;;
    --register-service) REGISTER_SERVICE=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

PY_PATH="$(command -v "${PYTHON_BIN}")"
"${PY_PATH}" -c 'import sys; assert sys.version_info >= (3, 11), f"Need Python 3.11+, got {sys.version}"'
echo "[OK] Python verified: ${PY_PATH}"

OS_NAME="$(uname -s)"
if [[ -z "${DATA_DIR}" ]]; then
  if [[ "${OS_NAME}" == "Darwin" ]]; then
    DATA_DIR="${HOME}/Library/Application Support/llm-memory"
  else
    DATA_DIR="${XDG_DATA_HOME:-${HOME}/.local/share}/llm-memory"
  fi
fi
mkdir -p "${DATA_DIR}"
chmod 700 "${DATA_DIR}"
echo "[OK] Data directory ready: ${DATA_DIR}"

PYTHONPATH="${REPO_ROOT}" "${PY_PATH}" -m llm_memory.clients.cli --data-dir "${DATA_DIR}" status >/dev/null
echo "[OK] SQLite v2 vault initialized."

if [[ "${REGISTER_SERVICE}" -eq 1 ]]; then
  if [[ "${OS_NAME}" == "Darwin" ]]; then
    PLIST_DIR="${HOME}/Library/LaunchAgents"
    PLIST_PATH="${PLIST_DIR}/io.llmmemory.local.daemon.plist"
    mkdir -p "${PLIST_DIR}"
    sed \
      -e "s|__PYTHON_BIN__|${PY_PATH}|g" \
      -e "s|__REPO_ROOT__|${REPO_ROOT}|g" \
      -e "s|__DATA_DIR__|${DATA_DIR}|g" \
      -e "s|__PORT__|${PORT}|g" \
      "${SCRIPT_DIR}/io.llmmemory.local.daemon.plist" > "${PLIST_PATH}"
    launchctl unload "${PLIST_PATH}" 2>/dev/null || true
    launchctl load -w "${PLIST_PATH}"
    echo "[OK] Installed and loaded macOS LaunchAgent: ${PLIST_PATH}"
  else
    UNIT_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/systemd/user"
    UNIT_PATH="${UNIT_DIR}/llm-memory-local.service"
    mkdir -p "${UNIT_DIR}"
    sed \
      -e "s|__PYTHON_BIN__|${PY_PATH}|g" \
      -e "s|__REPO_ROOT__|${REPO_ROOT}|g" \
      -e "s|__DATA_DIR__|${DATA_DIR}|g" \
      -e "s|__PORT__|${PORT}|g" \
      "${SCRIPT_DIR}/llm-memory-local.service" > "${UNIT_PATH}"
    systemctl --user daemon-reload
    systemctl --user enable --now llm-memory-local.service
    echo "[OK] Installed and started systemd user service: ${UNIT_PATH}"
  fi
else
  echo "[INFO] Run manually:"
  echo "       PYTHONPATH=\"${REPO_ROOT}\" \"${PY_PATH}\" -m llm_memory.clients.cli --data-dir \"${DATA_DIR}\" daemon --host 127.0.0.1 --port ${PORT}"
fi

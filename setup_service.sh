#!/bin/bash
# Setup script for feishu-game-updater systemd service

set -e

SERVICE_NAME="feishu-game-updater"
SERVICE_FILE="${SERVICE_NAME}@.service"
USER_NAME="${1:-$USER}"

if [ "$EUID" -ne 0 ]; then
    echo "Please run as root (use sudo)"
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_PYTHON="${SCRIPT_DIR}/.venv/bin/python"

if [ ! -f "${VENV_PYTHON}" ]; then
    echo "Error: Virtual environment Python not found at ${VENV_PYTHON}"
    exit 1
fi

# Create temp service file with paths filled in
TEMP_SERVICE=$(mktemp)
sed -e "s|SCRIPT_DIR_PLACEHOLDER|${SCRIPT_DIR}|g" \
    -e "s|PYTHON_PATH_PLACEHOLDER|${VENV_PYTHON}|g" \
    "${SCRIPT_DIR}/${SERVICE_FILE}" > "${TEMP_SERVICE}"

# Copy service file to systemd directory
cp "${TEMP_SERVICE}" "/etc/systemd/system/${SERVICE_FILE}"
rm "${TEMP_SERVICE}"

# Reload systemd daemon
systemctl daemon-reload

echo "Service file installed to /etc/systemd/system/${SERVICE_FILE}"
echo "WorkingDirectory: ${SCRIPT_DIR}"
echo "Python: ${VENV_PYTHON}"
echo ""
echo "To enable and start the service for user ${USER_NAME}:"
echo "  sudo systemctl enable ${SERVICE_NAME}@${USER_NAME}"
echo "  sudo systemctl start ${SERVICE_NAME}@${USER_NAME}"
echo ""
echo "To check status:"
echo "  sudo systemctl status ${SERVICE_NAME}@${USER_NAME}"
echo ""
echo "To view logs:"
echo "  sudo journalctl -u ${SERVICE_NAME}@${USER_NAME} -f"

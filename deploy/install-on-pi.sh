#!/usr/bin/env bash
set -euo pipefail

# One-shot Raspberry Pi installer for Puzzle Telemetry Rig.
# Run from the unpacked project directory:
#   sudo bash deploy/install-on-pi.sh

if [[ ${EUID} -ne 0 ]]; then
  echo "Run this installer with sudo: sudo bash deploy/install-on-pi.sh" >&2
  exit 1
fi

INSTALL_USER="${SUDO_USER:-}"
if [[ -z "${INSTALL_USER}" || "${INSTALL_USER}" == "root" ]]; then
  echo "Run through sudo from the normal Pi user, not from a root login." >&2
  exit 1
fi

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PROJECT_DIR}/.venv/bin/python"
SERVICE_FILE="/etc/systemd/system/puzzle-dashboard.service"

echo "Installing operating-system packages..."
apt-get update
apt-get install -y python3-venv python3-gpiozero python3-lgpio python3-opencv curl

echo "Creating the project virtual environment..."
python3 -m venv --system-site-packages "${PROJECT_DIR}/.venv"
"${PROJECT_DIR}/.venv/bin/pip" install --upgrade pip
"${PROJECT_DIR}/.venv/bin/pip" install -r "${PROJECT_DIR}/requirements.txt"

usermod -aG gpio,video "${INSTALL_USER}"
chown -R "${INSTALL_USER}:${INSTALL_USER}" "${PROJECT_DIR}"

echo "Installing the boot service..."
cat > "${SERVICE_FILE}" <<EOF
[Unit]
Description=Puzzle Telemetry Rig dashboard
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=${INSTALL_USER}
WorkingDirectory=${PROJECT_DIR}
Environment=PYTHONUNBUFFERED=1
ExecStart=${PYTHON_BIN} -u ${PROJECT_DIR}/src/tools/live_dashboard.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now puzzle-dashboard.service

echo "Waiting for the local dashboard health endpoint..."
for _ in {1..20}; do
  if curl --fail --silent http://127.0.0.1:8000/api/status >/tmp/puzzle-rig-status.json; then
    echo "Puzzle Rig is installed and responding."
    "${PYTHON_BIN}" -m json.tool /tmp/puzzle-rig-status.json
    exit 0
  fi
  sleep 1
done

echo "The service did not become healthy within 20 seconds." >&2
systemctl status puzzle-dashboard.service --no-pager >&2 || true
journalctl -u puzzle-dashboard.service -n 50 --no-pager >&2 || true
exit 1

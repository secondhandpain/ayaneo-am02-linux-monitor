#!/usr/bin/env bash
set -e

if [[ $EUID -ne 0 ]]; then
   echo "Please run as root: sudo ./uninstall.sh"
   exit 1
fi

systemctl disable --now am02-monitor.service 2>/dev/null || true
rm -f /etc/systemd/system/am02-monitor.service
rm -f /usr/local/bin/am02-monitor /usr/local/bin/am02-screen
systemctl daemon-reload

echo "Uninstalled."

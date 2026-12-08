#!/usr/bin/env bash
set -e

if [[ $EUID -ne 0 ]]; then
   echo "Please run as root: sudo ./uninstall.sh"
   exit 1
fi

systemctl disable --now am02-monitor.service 2>/dev/null || true
rm -f /etc/systemd/system/am02-monitor.service
rm -f /usr/local/bin/am02-monitor
rm -f /etc/modules-load.d/am02-it87.conf /etc/modprobe.d/am02-it87.conf
rm -f /etc/modules-load.d/it87.conf /etc/modprobe.d/it87.conf
rm -f /run/am02-monitor.sock
systemctl daemon-reload

echo "Uninstalled."

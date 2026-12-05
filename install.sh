#!/usr/bin/env bash
set -e

if [[ $EUID -ne 0 ]]; then
   echo "Please run as root: sudo ./install.sh"
   exit 1
fi

install -m 755 am02-monitor.py /usr/local/bin/am02-monitor
install -m 644 am02-monitor.service /etc/systemd/system/am02-monitor.service

# Try loading it87 kernel module for Secure Boot-compatible fan RPM via hwmon
if modprobe it87 2>/dev/null || modprobe it87 ignore_resource_conflict=1 2>/dev/null; then
    mkdir -p /etc/modules-load.d /etc/modprobe.d
    echo "it87" > /etc/modules-load.d/am02-it87.conf
    if grep -q "ignore_resource_conflict" /sys/module/it87/parameters/* 2>/dev/null; then
        echo "options it87 ignore_resource_conflict=1" > /etc/modprobe.d/am02-it87.conf
    fi
    echo "Loaded it87 driver for hwmon fan telemetry."
else
    echo "Note: it87 module unavailable, falling back to /dev/port (requires Secure Boot disabled)."
fi

systemctl daemon-reload
systemctl enable --now am02-monitor.service

echo "Done! AYANEO AM02 mini screen service is active."

#!/usr/bin/env bash
set -e

if [[ $EUID -ne 0 ]]; then
   echo "Please run as root: sudo ./install.sh"
   exit 1
fi

install -m 755 am02-monitor.py /usr/local/bin/am02-monitor
install -m 755 am02-screen.py /usr/local/bin/am02-screen
install -m 644 am02-monitor.service /etc/systemd/system/am02-monitor.service

systemctl daemon-reload
systemctl enable --now am02-monitor.service

echo "Done! AYANEO AM02 mini screen service is active."

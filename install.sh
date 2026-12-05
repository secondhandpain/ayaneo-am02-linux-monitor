#!/usr/bin/env bash
set -e

if [[ $EUID -ne 0 ]]; then
   echo "Please run as root: sudo ./install.sh"
   exit 1
fi

if [[ -z "${AM02_SKIP_HWCHECK:-}" && ! -e /dev/ttyS0 ]]; then
   echo "Error: /dev/ttyS0 not found." >&2
   echo "This installer is intended for the AYANEO AM02 with its front subscreen." >&2
   echo "Set AM02_SKIP_HWCHECK=1 to install anyway." >&2
   exit 1
fi

install -m 755 am02-monitor.py /usr/local/bin/am02-monitor
install -m 644 am02-monitor.service /etc/systemd/system/am02-monitor.service

# Try loading it87 kernel module for Secure Boot-compatible fan RPM via hwmon.
# force_id=0x8620 is needed for the AM02's IT8620E Super I/O chip.
it87_loaded=0
it87_opts=""
for opts in "force_id=0x8620 ignore_resource_conflict=1" "force_id=0x8620" "ignore_resource_conflict=1" ""; do
    if modprobe it87 $opts 2>/dev/null; then
        it87_loaded=1
        it87_opts="$opts"
        break
    fi
done

if [[ $it87_loaded -eq 1 ]]; then
    mkdir -p /etc/modules-load.d /etc/modprobe.d
    echo "it87" > /etc/modules-load.d/am02-it87.conf

    opts=""
    if [[ "$it87_opts" == *force_id* && -e /sys/module/it87/parameters/force_id ]]; then
        opts="force_id=0x8620"
    fi
    if [[ "$it87_opts" == *ignore_resource_conflict* && -e /sys/module/it87/parameters/ignore_resource_conflict ]]; then
        opts="${opts:+$opts }ignore_resource_conflict=1"
    fi
    if [[ -n "$opts" ]]; then
        echo "options it87 $opts" > /etc/modprobe.d/am02-it87.conf
    else
        rm -f /etc/modprobe.d/am02-it87.conf
    fi
    echo "Loaded it87 driver for hwmon fan telemetry (${opts:-defaults})."
else
    echo "Note: it87 module unavailable, falling back to /dev/port (requires Secure Boot disabled)."
fi

systemctl daemon-reload
systemctl enable --now am02-monitor.service

echo "Done! AYANEO AM02 mini screen service is active."

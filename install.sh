#!/usr/bin/env bash
set -e

if [[ $EUID -ne 0 ]]; then
   echo "Please run as root: sudo ./install.sh"
   exit 1
fi

check_port="${AM02_PORT:-/dev/ttyS0}"
if [[ -z "${AM02_SKIP_HWCHECK:-}" && ! -e "$check_port" ]]; then
   echo "Error: $check_port not found." >&2
   echo "This installer is intended for the AYANEO AM02 with its front subscreen." >&2
   echo "Set AM02_SKIP_HWCHECK=1 to install anyway." >&2
   exit 1
fi

install -m 755 am02-monitor.py /usr/local/bin/am02-monitor
install -m 644 am02-monitor.service /etc/systemd/system/am02-monitor.service

# On SELinux systems (Bazzite/Fedora Atomic) make sure the new files get the
# expected labels even though /usr itself is read-only.
if command -v restorecon >/dev/null 2>&1; then
    restorecon -F /usr/local/bin/am02-monitor /etc/systemd/system/am02-monitor.service 2>/dev/null || true
fi

# Try loading it87 kernel module for Secure Boot-compatible fan RPM via hwmon.
# 0x8628 is the empirically confirmed ID on the AM02; 0x8620 (IT8620E) is kept
# as a fallback for other board revisions.
it87_loaded=0
it87_opts=""
it87_force_id=""
for opts in \
    "force_id=0x8628 ignore_resource_conflict=1" \
    "force_id=0x8628" \
    "force_id=0x8620 ignore_resource_conflict=1" \
    "force_id=0x8620" \
    "ignore_resource_conflict=1" ""; do
    if modprobe it87 $opts 2>/dev/null; then
        it87_loaded=1
        it87_opts="$opts"
        for token in $opts; do
            case "$token" in
                force_id=*) it87_force_id="$token" ;;
            esac
        done
        break
    fi
done

if [[ $it87_loaded -eq 1 ]]; then
    mkdir -p /etc/modules-load.d /etc/modprobe.d
    echo "it87" > /etc/modules-load.d/am02-it87.conf

    opts=""
    if [[ -n "$it87_force_id" && -e /sys/module/it87/parameters/force_id ]]; then
        opts="$it87_force_id"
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

sleep 1
if command -v journalctl >/dev/null 2>&1; then
    for _ in {1..14}; do
        log="$(journalctl -u am02-monitor -b --no-pager 2>/dev/null || true)"
        if grep -q "handshake OK" <<<"$log"; then
            break
        fi
        if grep -q "no reply from the screen" <<<"$log"; then
            echo
            echo "Warning: the screen did not answer on $check_port."
            echo "Find the right port with: sudo am02-monitor --probe"
            echo "Then set AM02_PORT=<port> in /etc/am02-monitor.conf and restart the service."
            break
        fi
        sleep 0.5
    done
fi

echo "Done! AYANEO AM02 mini screen service is active."
echo "Check it with: sudo am02-monitor status"

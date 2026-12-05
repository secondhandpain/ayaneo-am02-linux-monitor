# AYANEO AM02 Subscreen Daemon for Linux

Zero-dependency Python 3 service and CLI tool to drive the 4-inch front subscreen on the **AYANEO Retro Mini PC AM02** under Linux (`/dev/ttyS0` at `115200` baud).

## Features
- **Live Date & Clock** (24-hour format)
- **CPU Telemetry:** Usage %, Package Power (W via RAPL), Temperature (°C), Frequency (MHz)
- **AMD Radeon iGPU Telemetry:** Usage %, Power (W), Temperature (°C), SCLK Frequency (MHz)
- **Fan Speed (RPM):** via the `it87` hwmon driver when available *(works with Secure Boot enabled)*, falling back to a direct ITE Super I/O tachometer read via `/dev/port` *(requires Secure Boot disabled)*
- **System & Network:** RAM usage, disk usage (all mounted data partitions), Network RX/TX speed, Local IP, Uptime, and Linux Kernel version
- **Power Control CLI:** Turn the display on or off anytime (`sudo am02-monitor off` / `on` / `status`)

## Installation
```bash
git clone https://github.com/secondhandpain/ayaneo-am02-linux-monitor.git
cd ayaneo-am02-linux-monitor
chmod +x install.sh uninstall.sh
sudo ./install.sh
```

The installer checks that `/dev/ttyS0` exists (override with `AM02_SKIP_HWCHECK=1`) and tries to load the `it87` kernel module with `force_id=0x8620` for the AM02's IT8620E chip (plus `ignore_resource_conflict=1` if needed). The working options are persisted in `/etc/modules-load.d/am02-it87.conf` and `/etc/modprobe.d/am02-it87.conf`, so fan RPM is read through hwmon without touching `/dev/port`.

## Fan Speed & Secure Boot
Fan RPM can be read in two ways:

1. **`it87` hwmon driver (preferred):** works with **Secure Boot enabled**. The installer loads the module automatically with `force_id=0x8620` (IT8620E) and makes it load on boot. The daemon prefers a fan channel with non-zero RPM.
2. **Direct `/dev/port` access (fallback):** used only if the `it87` module is unavailable. It talks straight to the ITE Super I/O chip, so **Secure Boot must be disabled** (and `/dev/port` must be accessible).

You can check which path is active with:
```bash
cat /sys/class/hwmon/hwmon*/name | grep -iE 'it86|it87'   # module is bound
grep . /sys/class/hwmon/hwmon*/fan*_input        # fan RPM values
```

If the module is missing on your kernel, install your distro's `it87`/`dkms` package or keep Secure Boot disabled to use the fallback.

## Manual Screen Control
`am02-monitor` is both the telemetry daemon and the screen-control CLI. The daemon owns `/dev/ttyS0`; `on`/`off`/`status` talk to it over the Unix socket `/run/am02-monitor.sock`. If the daemon is not running, `on`/`off` fall back to direct serial access.

```bash
# Turn the display off/on while telemetry keeps running
sudo am02-monitor off
sudo am02-monitor on

# Check the current state
sudo am02-monitor status
```

`status` also prints the detected TDP limit (for example `tdp: 45 W`) when one is available.

## Uninstall
```bash
chmod +x uninstall.sh
sudo ./uninstall.sh
```

This also removes the `it87` module-load config (`/etc/modules-load.d/am02-it87.conf` and `/etc/modprobe.d/am02-it87.conf`) and the runtime socket; the module stays loaded until the next reboot.

## Notes
- The daemon validates the screen's 29-byte responses, re-handshakes after suspend/resume, and reconnects if the serial port fails.
- TDP mode/limit fields use the first available source: `AM02_TDP_WATTS`, `ryzenadj -i`, RAPL power limits, or hwmon `power1_cap` (all sysfs sources need no extra packages). Screen touch `Set`/`Reset` commands are parsed and logged but TDP is not changed.
- To pin the displayed limit on systems that expose none of these, create `/etc/am02-monitor.conf` with `AM02_TDP_WATTS=45` and restart the service.

## Credits
Serial frame layout, 29-byte response format, `gpu_metrics` layout, and ITE Super I/O details are based on reverse-engineering work in [HHHHHarris/ayalite](https://github.com/HHHHHarris/ayalite) and [renyuanluo-cloud/am02-reverse](https://github.com/renyuanluo-cloud/am02-reverse).

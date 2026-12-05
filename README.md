# AYANEO AM02 Subscreen Daemon for Linux

Zero-dependency Python 3 service and CLI tool to drive the 4-inch front subscreen on the **AYANEO Retro Mini PC AM02** under Linux (`/dev/ttyS0` at `115200` baud).

## Features
- **Live Date & Clock** (24-hour format)
- **CPU Telemetry:** Usage %, Package Power (W via RAPL), Temperature (°C), Frequency (MHz)
- **AMD Radeon iGPU Telemetry:** Usage %, Power (W), Temperature (°C), SCLK Frequency (MHz)
- **Fan Speed (RPM):** via the `it87` hwmon driver when available *(works with Secure Boot enabled)*, falling back to a direct ITE Super I/O tachometer read via `/dev/port` *(requires Secure Boot disabled)*
- **System & Network:** RAM usage, Root SSD usage, Network RX/TX speed, Local IP, Uptime, and Linux Kernel version
- **Power Control CLI:** Turn the display on or off anytime (`sudo am02-monitor off` / `on`)

## Installation
```bash
git clone https://github.com/secondhandpain/ayaneo-am02-linux-screen.git
cd ayaneo-am02-linux-screen
chmod +x install.sh uninstall.sh
sudo ./install.sh
```

If you downloaded the repository as a ZIP (e.g. on Windows), file permissions are not preserved. In that case either make the scripts executable with `chmod +x install.sh uninstall.sh am02-monitor.py` or run them via `bash`, e.g. `sudo bash install.sh`.

During installation the script tries to load the `it87` kernel module (also with `ignore_resource_conflict=1` if needed) and persists it in `/etc/modules-load.d/am02-it87.conf`, so fan RPM is read through hwmon without touching `/dev/port`.

## Fan Speed & Secure Boot
Fan RPM can be read in two ways:

1. **`it87` hwmon driver (preferred):** works with **Secure Boot enabled**. The installer loads the module automatically and makes it load on boot. The daemon prefers a fan channel with non-zero RPM.
2. **Direct `/dev/port` access (fallback):** used only if the `it87` module is unavailable. It talks straight to the ITE Super I/O chip, so **Secure Boot must be disabled** (and `/dev/port` must be accessible).

You can check which path is active with:
```bash
cat /sys/class/hwmon/hwmon*/name | grep -i it87   # module is bound
grep . /sys/class/hwmon/hwmon*/fan*_input        # fan RPM values
```

If the module is missing on your kernel, install your distro's `it87`/`dkms` package or keep Secure Boot disabled to use the fallback.

## Manual Screen Control
`am02-monitor` is both the telemetry daemon and the screen-control CLI. With `on`/`off` it sends a single command and exits; without arguments it runs the daemon (that is what systemd starts).

```bash
# Disable screen (stop telemetry service first if you want it to stay off)
sudo systemctl stop am02-monitor
sudo am02-monitor off

# Re-enable screen & telemetry
sudo am02-monitor on
sudo systemctl start am02-monitor
```

## Uninstall
```bash
chmod +x uninstall.sh   # if not already executable
sudo ./uninstall.sh
```

This also removes the `it87` module-load config (`/etc/modules-load.d/am02-it87.conf` and `/etc/modprobe.d/am02-it87.conf`); the module stays loaded until the next reboot.

## Credits
Serial frame layout and ITE Super I/O register offsets based on reverse-engineering work in [HHHHHarris/ayalite](https://github.com/HHHHHarris/ayalite) and [renyuanluo-cloud/am02-reverse](https://github.com/renyuanluo-cloud/am02-reverse).

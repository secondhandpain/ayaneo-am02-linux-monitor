# AYANEO AM02 Subscreen Daemon for Linux

Zero-dependency Python 3 service and CLI tool to drive the 4-inch front subscreen on the **AYANEO Retro Mini PC AM02** under Linux (`/dev/ttyS0` at `115200` baud by default, configurable with `AM02_PORT`).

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

The installer checks that `/dev/ttyS0` (or `AM02_PORT`, if set) exists, override with `AM02_SKIP_HWCHECK=1`, and tries to load the `it87` kernel module with `force_id=0x8628` (empirically confirmed on the AM02), falling back to `force_id=0x8620` (IT8620E), plus `ignore_resource_conflict=1` if needed. The working options are persisted in `/etc/modules-load.d/am02-it87.conf` and `/etc/modprobe.d/am02-it87.conf`, so fan RPM is read through hwmon without touching `/dev/port`.

## Fan Speed & Secure Boot
Fan RPM can be read in two ways:

1. **`it87` hwmon driver (preferred):** works with **Secure Boot enabled**. The installer loads the module automatically with `force_id=0x8628` (or `0x8620` on other revisions) and makes it load on boot. The daemon prefers a fan channel with non-zero RPM.
2. **Direct `/dev/port` access (fallback):** used only if the `it87` module is unavailable. It talks straight to the ITE Super I/O chip, so **Secure Boot must be disabled** (and `/dev/port` must be accessible).

You can check which path is active with:
```bash
cat /sys/class/hwmon/hwmon*/name | grep -iE 'it86|it87'   # module is bound
grep . /sys/class/hwmon/hwmon*/fan*_input        # fan RPM values
```

If the module is missing on your kernel, install your distro's `it87`/`dkms` package or keep Secure Boot disabled to use the fallback.

## Manual `it87` setup (fan RPM)

If `grep . /sys/class/hwmon/hwmon*/fan*_input` shows nothing (or fan RPM stays at 0), the `it87` driver did not bind to the Super I/O chip. On the AM02 the empirically confirmed module option is `force_id=0x8628`; some board revisions and references use `0x8620` (IT8620E).

Create the module option and load the driver on boot:

```bash
echo "options it87 force_id=0x8628" | sudo tee /etc/modprobe.d/it87.conf
echo "it87" | sudo tee /etc/modules-load.d/it87.conf
```

Apply it immediately by reloading the module (or just reboot):

```bash
sudo modprobe -r it87 2>/dev/null || true
sudo modprobe it87
```

Verify that hwmon sees the chip and the fans:

```bash
cat /sys/class/hwmon/hwmon*/name | grep -iE 'it86|it87'
grep . /sys/class/hwmon/hwmon*/fan*_input
```

If `0x8628` does not bind, try `0x8620` or add `ignore_resource_conflict=1`:

```bash
echo "options it87 force_id=0x8620 ignore_resource_conflict=1" | sudo tee /etc/modprobe.d/it87.conf
sudo modprobe -r it87 2>/dev/null || true
sudo modprobe it87
```

Notes:
- The installer writes its own `/etc/modprobe.d/am02-it87.conf` and `/etc/modules-load.d/am02-it87.conf`. If you also use the manual `it87.conf` files above, keep only one set to avoid conflicting `options it87` lines.
- With Secure Boot enabled, the `it87` module must be signed by your distribution (or signed by you). If it refuses to load, check `dmesg | grep -i it87` and your distro's `it87`/DKMS package.
- To undo the manual setup: `sudo rm -f /etc/modprobe.d/it87.conf /etc/modules-load.d/it87.conf`.

## Manual Screen Control
`am02-monitor` is both the telemetry daemon and the screen-control CLI. The daemon owns the serial port (`/dev/ttyS0` by default, or `AM02_PORT`); `on`/`off`/`status` talk to it over the Unix socket `/run/am02-monitor.sock`. If the daemon is not running, `on`/`off` fall back to direct serial access.

```bash
# Turn the display off/on while telemetry keeps running
sudo am02-monitor off
sudo am02-monitor on

# Check the current state
sudo am02-monitor status

# Find which serial port the screen answers on
sudo am02-monitor --probe
```

`status` also prints the detected TDP limit (for example `tdp: 45 W`) when one is available.

## Serial Port & Troubleshooting

The daemon talks to `/dev/ttyS0` by default. If the screen stays black, first check what it logs:

```bash
sudo systemctl stop am02-monitor
sudo am02-monitor
```

You should see either `screen handshake OK on /dev/ttyS0` or `no reply from the screen on /dev/ttyS0`. If there is no reply, find the right UART:

```bash
sudo am02-monitor --probe
```

`--probe` sends the handshake to `/dev/ttyS0` … `/dev/ttyS31`, `ttyUSB*` and `ttyACM*`, and prints which ports answer. If a port sends bytes that are not a valid handshake, they are printed as a hex dump — include that when reporting an issue. If the screen shows up on another port, pin it:

```bash
echo "AM02_PORT=/dev/ttyS1" | sudo tee /etc/am02-monitor.conf
sudo systemctl restart am02-monitor
```

If the panel shows its own idle dashboard (everything zero, time `0:0AM`, `0GB/0GB`), it is powered but not accepting the daemon's frames — the daemon always sends a real clock and RAM values. A quick check while the daemon runs:

```bash
sudo am02-monitor off   # the panel should go dark
sudo am02-monitor on    # and come back
```

If `off`/`on` work but the values stay zero, the serial link is fine and the panel firmware expects a different telemetry layout; report that with the `--probe` output and your model/BIOS. `am02-monitor status` prints `serial: no screen reply` in this state instead of claiming a connection.

Other things worth checking on a black screen:

```bash
cat /proc/cmdline                                   # console=ttyS0 steals the port
systemctl status ModemManager brltty --no-pager     # may claim the UART
sudo fuser -v /dev/ttyS0 2>/dev/null                # who else has it open
```

On Fedora Atomic / Bazzite `/usr` is read-only, but the installer only writes to `/usr/local` (a writable symlink to `/var/usrlocal`), `/etc` and `/run`, so that is not a blocker.

If `--probe` finds nothing on any port, the display may not be wired to a UART on your board revision. Check whether AYASpace drives it correctly under Windows and note your model/BIOS (`sudo dmidecode -s system-product-name`, `sudo dmidecode -s bios-version`) when reporting an issue.

## Uninstall
```bash
chmod +x uninstall.sh
sudo ./uninstall.sh
```

This also removes both the installer's `it87` config (`/etc/modules-load.d/am02-it87.conf` and `/etc/modprobe.d/am02-it87.conf`) and the manual `it87.conf` files, plus the runtime socket; the module stays loaded until the next reboot.

## Notes
- The daemon validates the screen's 29-byte responses, re-handshakes after suspend/resume, and reconnects if the serial port fails. On startup it logs `screen handshake OK on <port>` or `no reply from the screen on <port>` so a black screen is easy to diagnose.
- `AM02_PORT` overrides the serial device (default `/dev/ttyS0`); set it in `/etc/am02-monitor.conf` for the service. `sudo am02-monitor --probe` scans the available UARTs and reports which one answers.
- TDP mode/limit fields use the first available source: `AM02_TDP_WATTS`, `ryzenadj -i`, RAPL power limits, or hwmon `power1_cap` (all sysfs sources need no extra packages). Screen touch `Set`/`Reset` commands are parsed and logged but TDP is not changed.
- To pin the displayed limit on systems that expose none of these, create `/etc/am02-monitor.conf` with `AM02_TDP_WATTS=45` and restart the service.

## Credits
Serial frame layout, 29-byte response format, `gpu_metrics` layout, and ITE Super I/O details are based on reverse-engineering work in [HHHHHarris/ayalite](https://github.com/HHHHHarris/ayalite) and [renyuanluo-cloud/am02-reverse](https://github.com/renyuanluo-cloud/am02-reverse).

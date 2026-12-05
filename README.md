# AYANEO AM02 Subscreen Daemon for Linux

Zero-dependency Python 3 service and CLI tool to drive the 4-inch front subscreen on the **AYANEO Retro Mini PC AM02** under Linux (`/dev/ttyS0` at `115200` baud).

## Features
- **Live Date & Clock** (24-hour format)
- **CPU Telemetry:** Usage %, Package Power (W via RAPL), Temperature (°C), Frequency (MHz)
- **AMD Radeon iGPU Telemetry:** Usage %, Power (W), Temperature (°C), SCLK Frequency (MHz)
- **Fan Speed (RPM):** Direct ITE Super I/O tachometer read via `/dev/port` *(requires Secure Boot disabled)*
- **System & Network:** RAM usage, Root SSD usage, Network RX/TX speed, Local IP, Uptime, and Linux Kernel version
- **Power Control CLI:** Turn the display on or off anytime (`sudo am02-screen off` / `on`)

## Installation
```bash
git clone https://github.com/secondhandpain/ayaneo-am02-linux-screen.git
cd ayaneo-am02-linux-screen
sudo ./install.sh
```

## Manual Screen Control
```bash
# Disable screen (stop telemetry service first if you want it to stay off)
sudo systemctl stop am02-monitor
sudo am02-screen off

# Re-enable screen & telemetry
sudo am02-screen on
sudo systemctl start am02-monitor
```

## Uninstall
```bash
sudo ./uninstall.sh
```

## Credits
Serial frame layout and ITE Super I/O register offsets based on reverse-engineering work in [HHHHHarris/ayalite](https://github.com/HHHHHarris/ayalite) and [renyuanluo-cloud/am02-reverse](https://github.com/renyuanluo-cloud/am02-reverse).

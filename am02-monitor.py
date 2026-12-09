#!/usr/bin/env python3
import os, sys, time, zlib, struct, select, subprocess, shutil, glob, re, socket, fcntl, json, signal
from datetime import datetime

PORT = os.environ.get("AM02_PORT", "/dev/ttyS0")
SOCKET_PATH = os.environ.get("AM02_MONITOR_SOCK", "/run/am02-monitor.sock")
RESP_LEN = 29

_FAN_HWMON_PATH = None
_FAN_HWMON_CHECKED = False
_NET_IFACE = None

def boot_time():
    """Monotonic clock that keeps advancing while the system is suspended."""
    try:
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    except (AttributeError, OSError):
        return time.monotonic()

def find_hwmon_fan():
    for hw in glob.glob("/sys/class/hwmon/hwmon*"):
        name_p = os.path.join(hw, "name")
        if not os.path.exists(name_p):
            continue
        try:
            name = open(name_p).read().strip().lower()
            if name.startswith("it8"):
                fans = sorted(glob.glob(os.path.join(hw, "fan*_input")))
                # Prefer a fan channel with non-zero RPM
                for f_p in fans:
                    try:
                        if int(open(f_p).read().strip()) > 0:
                            return f_p
                    except Exception:
                        pass
                if fans:
                    return fans[0]
        except Exception:
            pass
    return None

def get_fan_rpm_port():
    fd = None
    try:
        fd = os.open("/dev/port", os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX)
        for b in (0x87, 0x01, 0x55, 0x55):
            os.pwrite(fd, bytes([b]), 0x2E)
        os.pwrite(fd, bytes([0x0E]), 0xA35)
        lo = os.pread(fd, 1, 0xA36)[0]
        os.pwrite(fd, bytes([0x19]), 0xA35)
        hi = os.pread(fd, 1, 0xA36)[0]
        os.pwrite(fd, bytes([0x02]), 0x2E)
        os.pwrite(fd, bytes([0x02]), 0x2F)
        c = (hi << 8) | lo
        return 1350000 // (c * 2) if 0x3f < c < 0xffff else 0
    except Exception:
        return 0
    finally:
        if fd is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)
            except Exception:
                pass

def get_fan_rpm():
    global _FAN_HWMON_PATH, _FAN_HWMON_CHECKED
    if not _FAN_HWMON_CHECKED:
        _FAN_HWMON_PATH = find_hwmon_fan()
        _FAN_HWMON_CHECKED = True

    if _FAN_HWMON_PATH:
        try:
            return int(open(_FAN_HWMON_PATH).read().strip())
        except Exception:
            _FAN_HWMON_PATH = None

    return get_fan_rpm_port()

def get_os_name():
    try:
        with open("/etc/os-release") as f:
            for line in f:
                if line.startswith("ID="):
                    val = line.split("=", 1)[1].strip().strip('"').upper()
                    if val:
                        return val[:15]
    except Exception:
        pass
    return "LINUX"

def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "No Network"

def get_uptime_str():
    try:
        sec = int(float(open("/proc/uptime").read().split()[0]))
        days, rem = divmod(sec, 86400)
        hours, rem = divmod(rem, 3600)
        mins, _ = divmod(rem, 60)
        if days > 0:
            return f"Up {days}d {hours:02d}h {mins:02d}m"
        return f"Up {hours:02d}h {mins:02d}m"
    except Exception:
        return "Up --"

def get_kernel_str():
    try:
        return os.uname().release.split("-")[0]
    except Exception:
        return ""

def put_str(buf, offset, max_len, text):
    raw = text.encode("utf-8")[:max_len - 1]
    buf[offset:offset + len(raw)] = raw

def read_cpu_times():
    with open("/proc/stat") as f:
        parts = [int(x) for x in f.readline().split()[1:8]]
    return parts[3] + parts[4], sum(parts)

def read_rapl_uj():
    base = "/sys/class/powercap"
    paths = []
    try:
        for name in os.listdir(base):
            if "rapl" in name:
                paths.append(os.path.join(base, name))
    except Exception:
        pass

    # Prefer the package domain (intel-rapl:0 / intel-rapl), then any RAPL domain.
    def rank(path):
        name = os.path.basename(path)
        return (0 if name in ("intel-rapl:0", "intel-rapl") else 1, name)

    for path in sorted(paths, key=rank):
        energy_p = os.path.join(path, "energy_uj")
        if not os.path.exists(energy_p):
            continue
        try:
            max_p = os.path.join(path, "max_energy_range_uj")
            max_v = int(open(max_p).read().strip()) if os.path.exists(max_p) else 0
            return int(open(energy_p).read().strip()), max_v
        except Exception:
            pass
    return None, 0

def get_cpu_temp():
    for path in glob.glob("/sys/class/hwmon/hwmon*/temp*_input"):
        try:
            name_file = os.path.join(os.path.dirname(path), "name")
            name = open(name_file).read().strip() if os.path.exists(name_file) else ""
            if name in ("k10temp", "zenpower", "coretemp", "acpitz"):
                val = int(open(path).read().strip())
                if val > 1000: val //= 1000
                if 10 < val < 120: return val
        except Exception:
            pass
    return 0

def get_cpu_freq():
    freqs = []
    for path in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq"):
        try:
            freqs.append(int(open(path).read().strip()) // 1000)
        except Exception:
            pass
    return max(freqs) if freqs else 0

def _u16(buf, offset):
    if offset + 2 <= len(buf):
        return struct.unpack_from("<H", buf, offset)[0]
    return 0

def parse_gpu_metrics(buf):
    """Parse amdgpu gpu_metrics (v1/v2) into (usage %, power W, temp C, freq MHz)."""
    if len(buf) < 4:
        return None
    revision = buf[2]
    if revision == 1:
        return (_u16(buf, 16) / 100.0,   # average_gfx_activity, centipercent
                _u16(buf, 22) / 1000.0,  # average_socket_power, mW
                _u16(buf, 6) // 100,     # temperature_hotspot, 0.01 C
                _u16(buf, 54))           # current_gfxclk, MHz
    if revision == 2:
        return (_u16(buf, 28) / 100.0,   # average_gfx_activity, centipercent
                _u16(buf, 46) / 1000.0,  # average_gfx_power, mW
                _u16(buf, 4) // 100,     # temperature_gfx, 0.01 C
                _u16(buf, 64))           # average_gfxclk_frequency, MHz
    return None

def read_gpu_metrics():
    # On the AM02 the iGPU is usually card1; prefer it, then fall back to others.
    cards = ["card1", "card0"] + [f"card{i}" for i in range(2, 10)]
    for card in cards:
        path = f"/sys/class/drm/{card}/device/gpu_metrics"
        if not os.path.exists(path):
            continue
        try:
            with open(path, "rb") as f:
                buf = f.read()
        except Exception:
            continue
        metrics = parse_gpu_metrics(buf)
        if metrics is not None:
            return metrics
    return None

def _get_gpu_stats_sysfs():
    usage, power, temp, freq = 0.0, 0.0, 0, 0
    for dev in glob.glob("/sys/class/drm/card[0-9]/device"):
        uevent = os.path.join(dev, "uevent")
        if not os.path.exists(uevent) or "amdgpu" not in open(uevent).read():
            continue
        try:
            busy_p = os.path.join(dev, "gpu_busy_percent")
            if os.path.exists(busy_p):
                usage = float(open(busy_p).read().strip())
        except Exception:
            pass
        try:
            sclk_p = os.path.join(dev, "pp_dpm_sclk")
            if os.path.exists(sclk_p):
                for line in open(sclk_p):
                    if "*" in line:
                        m = re.search(r"(\d+)\s*Mhz", line, re.IGNORECASE)
                        if m: freq = int(m.group(1))
                        break
        except Exception:
            pass
        for hw in glob.glob(os.path.join(dev, "hwmon/hwmon*")):
            try:
                t_p = os.path.join(hw, "temp1_input")
                if os.path.exists(t_p):
                    temp = int(open(t_p).read().strip()) // 1000
            except Exception:
                pass
            for p_name in ("power1_average", "power1_input"):
                p_p = os.path.join(hw, p_name)
                if os.path.exists(p_p):
                    try:
                        power = round(int(open(p_p).read().strip()) / 1_000_000.0, 1)
                        break
                    except Exception:
                        pass
        break
    return usage, power, temp, freq

def get_gpu_stats():
    usage, power, temp, freq = _get_gpu_stats_sysfs()
    metrics = read_gpu_metrics()
    if metrics is not None:
        m_usage, m_power, m_temp, m_freq = metrics
        usage = m_usage
        if m_power > 0: power = m_power
        if m_temp > 0: temp = m_temp
        if m_freq > 0: freq = m_freq
    return usage, power, temp, freq

def get_ram_gb():
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":")
            info[k] = int(v.strip().split()[0])
    total = round(info.get("MemTotal", 0) / 1048576)
    avail = info.get("MemAvailable", 0) / 1048576
    return max(0, round(total - avail)), total

def _unescape_mount(value):
    return (value.replace("\\040", " ").replace("\\011", "\t")
                 .replace("\\012", "\n").replace("\\134", "\\"))

def get_disk_gb():
    """Sum mounted data partitions, deduplicated by block device (like Windows)."""
    gb = 1024 ** 3
    mounts = []
    try:
        with open("/proc/mounts") as f:
            mounts = f.readlines()
    except Exception:
        pass

    seen = set()
    total = used = 0
    skip_fs = {"ntfs", "fuseblk", "vfat", "swap", "squashfs", "overlay", "tmpfs"}
    for line in mounts:
        parts = line.split()
        if len(parts) < 3:
            continue
        dev, mnt, fstype = parts[0], _unescape_mount(parts[1]), parts[2]
        base = os.path.basename(dev)
        if not (base.startswith("nvme") or base.startswith("sd") or
                base.startswith("mmcblk") or base.startswith("vd")):
            continue
        if fstype in skip_fs:
            continue
        # ext* / xfs are usually data partitions, but /boot ones are not.
        if fstype in ("ext2", "ext3", "ext4", "xfs") and mnt.startswith("/boot"):
            continue
        if dev in seen:
            continue
        seen.add(dev)
        try:
            st = os.statvfs(mnt)
        except OSError:
            continue
        frsize = st.f_frsize
        total += st.f_blocks * frsize
        used += (st.f_blocks - st.f_bfree) * frsize

    if total <= 0:
        try:
            du = shutil.disk_usage("/")
            return int((du.used + gb // 2) // gb), int((du.total + gb // 2) // gb)
        except Exception:
            return 0, 0
    return int((used + gb // 2) // gb), int((total + gb // 2) // gb)

def _read_int(path):
    with open(path) as f:
        return int(f.read().strip())

def get_net_iface():
    """Pick the best physical, up interface; fall back to any non-loopback one."""
    global _NET_IFACE
    if _NET_IFACE:
        base = os.path.join("/sys/class/net", _NET_IFACE)
        if os.path.isdir(base):
            try:
                if open(os.path.join(base, "operstate")).read().strip() == "up":
                    return _NET_IFACE
            except Exception:
                pass
        _NET_IFACE = None

    best = None
    try:
        names = os.listdir("/sys/class/net")
    except OSError:
        names = []
    for name in names:
        if name == "lo":
            continue
        base = os.path.join("/sys/class/net", name)
        physical = os.path.exists(os.path.join(base, "device"))
        try:
            up = open(os.path.join(base, "operstate")).read().strip() == "up"
        except Exception:
            up = False
        prio = 0 if physical and up else 1 if up else 2 if physical else 3
        if best is None or prio < best[0]:
            best = (prio, name)

    if best:
        _NET_IFACE = best[1]
        return _NET_IFACE
    return None

def get_net_stats():
    """Return (rx_bytes, tx_bytes, is_up) for one interface."""
    iface = get_net_iface()
    if iface:
        base = os.path.join("/sys/class/net", iface)
        try:
            rx = _read_int(os.path.join(base, "statistics", "rx_bytes"))
            tx = _read_int(os.path.join(base, "statistics", "tx_bytes"))
            up = open(os.path.join(base, "operstate")).read().strip() == "up"
            return rx, tx, 1 if up else 0
        except Exception:
            pass

    # Fallback: sum all non-loopback interfaces (old behaviour).
    rx = tx = 0
    try:
        with open("/proc/net/dev") as f:
            for line in f.readlines()[2:]:
                name, data = line.split(":")
                if name.strip() == "lo":
                    continue
                cols = data.split()
                rx += int(cols[0])
                tx += int(cols[8])
    except Exception:
        pass
    return rx, tx, 0

def _read_int_file(path):
    try:
        with open(path) as f:
            return int(f.read().strip())
    except Exception:
        return None

def _plausible_tdp(watts):
    return watts if 5.0 <= watts <= 150.0 else 0.0

def _tdp_from_env():
    raw = os.environ.get("AM02_TDP_WATTS", "").strip()
    if not raw:
        return 0.0
    try:
        return _plausible_tdp(float(raw))
    except ValueError:
        return 0.0

def _tdp_from_ryzenadj():
    exe = shutil.which("ryzenadj")
    if not exe:
        return 0.0
    try:
        out = subprocess.run([exe, "-i"], capture_output=True, text=True, timeout=2.0)
    except Exception:
        return 0.0
    if out.returncode != 0:
        return 0.0
    for key in ("STAPM LIMIT", "STAPM VALUE"):
        for line in out.stdout.splitlines():
            if key not in line.upper():
                continue
            tokens = re.findall(r"-?\d+(?:\.\d+)?", line)
            # Prefer a watt value (45.000), then a milliwatt value (45000).
            for token in tokens:
                try:
                    value = float(token)
                except ValueError:
                    continue
                if 5.0 <= value <= 150.0:
                    return value
            for token in tokens:
                try:
                    value = float(token)
                except ValueError:
                    continue
                if 5000.0 <= value <= 150000.0:
                    return value / 1000.0
    return 0.0

def _tdp_from_rapl():
    """Read a package power limit from the RAPL powercap interface (microwatts)."""
    try:
        names = os.listdir("/sys/class/powercap")
    except Exception:
        return 0.0

    def rank(name):
        # Package domain first, then any other RAPL domain.
        return (0 if name in ("intel-rapl:0", "intel-rapl") else 1, name)

    for name in sorted((n for n in names if "rapl" in n and n.count(":") <= 1), key=rank):
        base = os.path.join("/sys/class/powercap", name)
        for fname in ("constraint_0_power_limit_uw", "constraint_1_power_limit_uw"):
            uw = _read_int_file(os.path.join(base, fname))
            if not uw:
                continue
            watts = _plausible_tdp(uw / 1_000_000.0)
            if watts:
                return watts
    return 0.0

def _tdp_from_hwmon():
    """Read power1_cap from hwmon (microwatts); amdgpu/APU exposes the SoC limit."""
    best = None
    for hw in glob.glob("/sys/class/hwmon/hwmon*"):
        name = ""
        try:
            with open(os.path.join(hw, "name")) as f:
                name = f.read().strip().lower()
        except Exception:
            pass
        for fname in ("power1_cap", "power1_cap_default"):
            uw = _read_int_file(os.path.join(hw, fname))
            if not uw:
                continue
            watts = _plausible_tdp(uw / 1_000_000.0)
            if not watts:
                continue
            prio = 0 if name.startswith("amdgpu") else 1
            if best is None or (prio, watts) < best:
                best = (prio, watts)
    return best[1] if best else 0.0

def read_tdp_watts():
    """Best-effort TDP/STAPM limit in watts, without extra dependencies.

    Order: explicit override -> ryzenadj (if installed) -> RAPL -> hwmon.
    """
    for source in (_tdp_from_env, _tdp_from_ryzenadj, _tdp_from_rapl, _tdp_from_hwmon):
        watts = source()
        if watts:
            return watts
    return 0.0

def tdp_mode_from_watts(watts):
    if watts <= 0:
        return 3  # Office / unknown
    presets = ((45.0, 0), (40.0, 1), (30.0, 2), (20.0, 3))
    return min(presets, key=lambda p: abs(p[0] - watts))[1]

def build_packet(cmd, screen_en=None, share_bytes=None):
    d = bytearray(249)
    d[0] = cmd
    if screen_en is not None:
        d[9] = 1
        d[10] = 1 if screen_en else 0
    if share_bytes:
        d[11:11+218] = share_bytes
    crc = zlib.crc32(d) & 0xffffffff
    return struct.pack("<I", crc) + d

def build_share(cpu_pct, c_pwr, c_temp, c_freq, g_pct, g_pwr, g_temp, g_freq,
                ram_u, ram_t, ssd_u, ssd_t, fan_rpm, net_status, down_kbs, up_kbs,
                tdp_mode, tdp_watts, os_name):
    b = bytearray(218)
    struct.pack_into("<ffii", b, 0x12, cpu_pct, c_pwr, c_temp, c_freq)
    struct.pack_into("<ffii", b, 0x22, g_pct, g_pwr, g_temp, g_freq)
    struct.pack_into("<iiiii", b, 0x32, ram_u, ram_t, ssd_u, ssd_t, fan_rpm)
    struct.pack_into("<iii",  b, 0x46, net_status, down_kbs, up_kbs)
    struct.pack_into("<iif",  b, 0x52, tdp_mode, 0, tdp_watts)
    struct.pack_into("<ii",   b, 0x62, 80, 50)
    b[0x6a] = 1
    b[0x6b] = 0
    now = datetime.now()
    wday = (now.weekday() + 1) % 7
    struct.pack_into("<HBBBBBB", b, 0x6c, now.year, now.month, now.day, wday, now.hour, now.minute, now.second)
    b[0x74] = 1
    b[0x75] = 1
    put_str(b, 0x76, 16, os_name)
    put_str(b, 0x86, 16, get_local_ip())
    put_str(b, 0x96, 32, get_uptime_str())
    put_str(b, 0xb6, 12, get_kernel_str())
    return b

def configure_port(port):
    """Apply 115200 8N1 raw settings. Raises OSError on failure."""
    try:
        subprocess.run(
            ["stty", "-F", port, "115200", "cs8", "-cstopb", "-parenb",
             "raw", "-echo", "clocal"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except FileNotFoundError:
        raise OSError("stty not found (install coreutils)")
    except subprocess.TimeoutExpired:
        raise OSError(f"stty timed out on {port}")
    except subprocess.CalledProcessError as e:
        raise OSError(f"stty failed on {port} (exit {e.returncode})")

def open_port(port=None):
    port = port or PORT
    configure_port(port)
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        import termios
        termios.tcflush(fd, termios.TCIOFLUSH)
        bits = termios.TIOCM_DTR | termios.TIOCM_RTS
        fcntl.ioctl(fd, getattr(termios, "TIOCMBIS", 0x5416), struct.pack("I", bits))
    except Exception:
        pass
    return fd

def close_port(fd):
    try:
        os.close(fd)
    except OSError:
        pass

def drain_input(fd):
    while True:
        try:
            readable = select.select([fd], [], [], 0)[0]
        except (OSError, ValueError):
            return
        if not readable:
            return
        try:
            if not os.read(fd, 1024):
                return
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            return

def read_response(fd, timeout):
    """Read exactly RESP_LEN bytes, tolerating partial reads."""
    buf = bytearray()
    deadline = time.monotonic() + timeout
    while len(buf) < RESP_LEN:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            readable = select.select([fd], [], [], remaining)[0]
        except (OSError, ValueError):
            break
        if not readable:
            break
        try:
            chunk = os.read(fd, RESP_LEN - len(buf))
        except (BlockingIOError, InterruptedError):
            continue
        except OSError:
            break
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf) if len(buf) == RESP_LEN else None

def read_any(fd, timeout=1.2, maxlen=256):
    """Read whatever the device sends within timeout, without expecting a frame."""
    buf = bytearray()
    deadline = time.monotonic() + timeout
    while len(buf) < maxlen:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            readable = select.select([fd], [], [], remaining)[0]
        except (OSError, ValueError):
            break
        if not readable:
            break
        try:
            chunk = os.read(fd, maxlen - len(buf))
        except (BlockingIOError, InterruptedError):
            continue
        except OSError:
            break
        if not chunk:
            break
        buf.extend(chunk)
        # Once something arrived, give the device a short grace period.
        deadline = min(deadline, time.monotonic() + 0.2)
    return bytes(buf)

def parse_response(buf):
    return {
        "crc": struct.unpack_from("<I", buf, 0)[0],
        "cmd": buf[4],
        "sub_cmd": struct.unpack_from("<I", buf, 20)[0],
        "sub_param": struct.unpack_from("<I", buf, 24)[0],
        "status": buf[28],
    }

def send_normal(fd, screen_en):
    os.write(fd, build_packet(2, screen_en))
    time.sleep(0.2)

def handshake(fd, screen_en=True):
    """Send OnConnect, validate the 29-byte echo, and sync the screen state."""
    drain_input(fd)
    for attempt in range(3):
        frame = build_packet(1)
        sent_crc = struct.unpack_from("<I", frame, 0)[0]
        os.write(fd, frame)
        resp = read_response(fd, 3.5 if attempt == 0 else 0.75)
        if resp:
            parsed = parse_response(resp)
            if parsed["crc"] == sent_crc and parsed["cmd"] == 1:
                send_normal(fd, screen_en)
                return True
        time.sleep(0.3)

    # Firmware did not answer: keep the legacy fire-and-forget behaviour.
    send_normal(fd, screen_en)
    return False

def send_screen(fd, screen_en):
    drain_input(fd)
    os.write(fd, build_packet(1))
    time.sleep(0.3)
    os.write(fd, build_packet(2, screen_en))
    time.sleep(0.2)

def candidate_ports():
    """AM02_PORT first, then every ttyS/ttyUSB/ttyACM in numeric order."""
    def key(p):
        m = re.search(r"(\d+)$", p)
        return (p.rstrip("0123456789"), int(m.group(1)) if m else 0)

    ports = []
    override = os.environ.get("AM02_PORT")
    if override:
        ports.append(override)
    for pattern in ("/dev/ttyS*", "/dev/ttyUSB*", "/dev/ttyACM*"):
        for p in sorted(glob.glob(pattern), key=key):
            if p not in ports:
                ports.append(p)
    return ports

def probe_port(port, timeout=1.2):
    """Send OnConnect and classify the answer.

    Returns ("ok", parsed) for a valid 29-byte echo, ("data", raw) for any other
    bytes (useful to spot a silent screen or a firmware with a different reply),
    or ("none", None).
    """
    fd = open_port(port)
    try:
        drain_input(fd)
        frame = build_packet(1)
        sent_crc = struct.unpack_from("<I", frame, 0)[0]
        os.write(fd, frame)
        data = read_any(fd, timeout, RESP_LEN * 2)
    finally:
        close_port(fd)

    if len(data) >= RESP_LEN:
        parsed = parse_response(data[:RESP_LEN])
        if parsed["crc"] == sent_crc and parsed["cmd"] == 1:
            return "ok", parsed
    if data:
        return "data", data
    return "none", None

def probe_ports():
    ports = candidate_ports()
    if not ports:
        print("am02-monitor: no serial ports found", file=sys.stderr)
        return 1
    print("am02-monitor: stop the daemon first if it is running "
          "(sudo systemctl stop am02-monitor)", file=sys.stderr)
    print(f"am02-monitor: probing {len(ports)} port(s) at 115200 8N1, "
          f"this can take up to ~{int(len(ports) * 1.2) + 5} s...", flush=True)
    found = []
    noisy = 0
    skipped = 0
    for port in ports:
        try:
            kind, payload = probe_port(port)
        except OSError:
            skipped += 1
            continue
        if kind == "ok":
            print(f"  {port}: screen replied (cmd={payload['cmd']}, "
                  f"status={payload['status']})", flush=True)
            found.append(port)
        elif kind == "data":
            noisy += 1
            head = payload[:48].hex(" ")
            print(f"  {port}: got {len(payload)} byte(s), not a valid handshake: {head}",
                  flush=True)
        else:
            print(f"  {port}: no reply", flush=True)

    if skipped:
        print(f"am02-monitor: {skipped} port(s) could not be configured and were skipped",
              file=sys.stderr)

    if found:
        best = found[0]
        print(f"am02-monitor: screen found on {best}", flush=True)
        if best != PORT:
            print(f"am02-monitor: set AM02_PORT={best} (for example in "
                  f"/etc/am02-monitor.conf) and restart the service", flush=True)
        return 0

    if noisy:
        print("am02-monitor: some port(s) sent data but no valid handshake; "
              "paste the hex dump above when reporting the issue", file=sys.stderr)
        return 1

    print("am02-monitor: no screen replied on any serial port", file=sys.stderr)
    print("am02-monitor: check the screen cable/BIOS and whether AYASpace drives it "
          "correctly under Windows", file=sys.stderr)
    return 1

def control_screen(screen_en):
    fd = open_port()
    try:
        send_screen(fd, screen_en)
    finally:
        close_port(fd)

def create_socket():
    path = SOCKET_PATH
    if os.path.exists(path):
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(0.2)
        try:
            probe.connect(path)
        except (ConnectionRefusedError, FileNotFoundError):
            try:
                os.unlink(path)
            except OSError:
                pass
        except OSError as e:
            raise RuntimeError(f"socket {path} exists but is not accepting connections: {e}")
        else:
            raise RuntimeError("am02-monitor daemon is already running")
        finally:
            probe.close()

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(path)
    os.chmod(path, 0o660)
    sock.listen(5)
    sock.setblocking(False)
    return sock

def recv_command(conn):
    conn.settimeout(0.5)
    data = b""
    while b"\n" not in data and len(data) < 4096:
        chunk = conn.recv(4096)
        if not chunk:
            break
        data += chunk
    line = data.split(b"\n", 1)[0].decode("utf-8", "replace").strip()
    if not line:
        return {}
    try:
        return json.loads(line)
    except ValueError:
        return {"op": line}

def request_daemon(op):
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(2.0)
    try:
        sock.connect(SOCKET_PATH)
        sock.sendall((json.dumps({"op": op}) + "\n").encode("utf-8"))
        data = b""
        while b"\n" not in data:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
    finally:
        sock.close()
    line = data.split(b"\n", 1)[0]
    return json.loads(line.decode("utf-8")) if line else {}

def run_daemon():
    try:
        sock = create_socket()
    except RuntimeError as e:
        print(f"am02-monitor: {e}", file=sys.stderr)
        return
    except OSError as e:
        print(f"am02-monitor: cannot create socket {SOCKET_PATH}: {e}", file=sys.stderr)
        sys.exit(1)

    fd = None
    screen_enabled = True
    screen_ok = False
    last_warn = {}

    def warn(key, msg, repeat_after=60.0):
        now = time.monotonic()
        prev = last_warn.get(key)
        if prev is None or now - prev >= repeat_after:
            print(msg, file=sys.stderr, flush=True)
            last_warn[key] = now

    def log_handshake(ok):
        nonlocal screen_ok
        screen_ok = ok
        if ok:
            print(f"am02-monitor: screen handshake OK on {PORT}", file=sys.stderr, flush=True)
            last_warn.pop("handshake", None)
            return
        warn("handshake",
             f"am02-monitor: no reply from the screen on {PORT}; the daemon keeps "
             f"sending frames anyway. If the screen is on another UART, run "
             f"'sudo am02-monitor --probe' or set AM02_PORT.")

    try:
        fd = open_port()
    except Exception as e:
        print(f"am02-monitor: cannot open {PORT}: {e}", file=sys.stderr, flush=True)
    else:
        try:
            log_handshake(handshake(fd, screen_enabled))
        except OSError as e:
            print(f"am02-monitor: serial error on {PORT}: {e}", file=sys.stderr, flush=True)
            close_port(fd)
            fd = None

    os_name = get_os_name()
    prev_idle, prev_total = read_cpu_times()
    prev_uj, max_uj = read_rapl_uj()
    prev_rx, prev_tx, _ = get_net_stats()
    prev_t = boot_time()
    tdp_watts = read_tdp_watts()
    tdp_mode = tdp_mode_from_watts(tdp_watts)
    tdp_checked = prev_t

    def apply_op(op):
        nonlocal fd, screen_enabled
        if op in ("on", "off"):
            enabled = op == "on"
            screen_enabled = enabled
            if fd is not None:
                try:
                    send_screen(fd, enabled)
                except OSError as e:
                    close_port(fd)
                    fd = None
                    return {"ok": False, "error": f"serial error: {e}"}
            return {"ok": True, "screen": screen_enabled}
        if op == "status":
            return {"ok": True, "screen": screen_enabled, "port": fd is not None,
                    "handshake": bool(fd is not None and screen_ok),
                    "tdp": round(tdp_watts, 1)}
        return {"ok": False, "error": f"unknown op: {op}"}

    def handle_conn(conn):
        try:
            cmd = recv_command(conn)
            reply = apply_op(str(cmd.get("op", "")))
        except Exception as e:
            reply = {"ok": False, "error": str(e)}
        try:
            conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def stop(_signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    try:
        while True:
            try:
                readable = select.select([sock], [], [], 1.0)[0]
            except InterruptedError:
                continue
            if readable:
                for _ in range(16):
                    try:
                        conn, _ = sock.accept()
                    except (BlockingIOError, OSError):
                        break
                    handle_conn(conn)

            now_t = boot_time()
            dt = max(0.1, now_t - prev_t)
            prev_t = now_t

            # After suspend/resume the display loses its state, so re-sync it.
            if dt > 5.0:
                if fd is not None:
                    try:
                        log_handshake(handshake(fd, screen_enabled))
                    except OSError as e:
                        print(f"am02-monitor: re-handshake failed: {e}", file=sys.stderr, flush=True)
                        close_port(fd)
                        fd = None
                # Avoid a rate spike from counters collected before suspend.
                try:
                    prev_idle, prev_total = read_cpu_times()
                    prev_uj, max_uj = read_rapl_uj()
                    prev_rx, prev_tx, _ = get_net_stats()
                except Exception:
                    pass
                dt = 1.0

            if fd is None:
                try:
                    fd = open_port()
                except Exception as e:
                    warn("reconnect", f"am02-monitor: serial reconnect failed: {e}")
                    time.sleep(1.0)
                    continue
                last_warn.pop("reconnect", None)
                try:
                    log_handshake(handshake(fd, screen_enabled))
                except OSError as e:
                    warn("reconnect", f"am02-monitor: serial reconnect failed: {e}")
                    close_port(fd)
                    fd = None
                    time.sleep(1.0)
                    continue

            idle, total = read_cpu_times()
            d_total = max(1, total - prev_total)
            cpu_pct = round(100.0 * (1.0 - (idle - prev_idle) / d_total), 1)
            prev_idle, prev_total = idle, total

            g_pct, g_pwr, g_temp, g_freq = get_gpu_stats()

            cur_uj, _ = read_rapl_uj()
            if prev_uj is not None and cur_uj is not None:
                diff = cur_uj - prev_uj
                if diff < 0 and max_uj > 0: diff += max_uj
                cpu_pwr = round(max(0.0, diff / 1_000_000.0 / dt), 1)
                prev_uj = cur_uj
            else:
                cpu_pwr = g_pwr

            rx, tx, net_status = get_net_stats()
            down_kbs = max(0, int((rx - prev_rx) / 1024 / dt))
            up_kbs = max(0, int((tx - prev_tx) / 1024 / dt))
            prev_rx, prev_tx = rx, tx

            ram_u, ram_t = get_ram_gb()
            ssd_u, ssd_t = get_disk_gb()

            if now_t - tdp_checked >= 10.0:
                watts = read_tdp_watts()
                if watts > 0:
                    tdp_watts = watts
                tdp_checked = now_t
            tdp_mode = tdp_mode_from_watts(tdp_watts)

            share = build_share(
                cpu_pct, cpu_pwr, get_cpu_temp(), get_cpu_freq(),
                g_pct, g_pwr, g_temp, g_freq,
                ram_u, ram_t, ssd_u, ssd_t, get_fan_rpm(),
                net_status, down_kbs, up_kbs, tdp_mode, tdp_watts, os_name
            )

            if screen_enabled:
                try:
                    os.write(fd, build_packet(2, None, share))
                except OSError as e:
                    print(f"am02-monitor: serial write failed: {e}", file=sys.stderr, flush=True)
                    close_port(fd)
                    fd = None
                    continue

                resp = read_response(fd, 0.3)
                if resp:
                    parsed = parse_response(resp)
                    if parsed["sub_cmd"] in (1, 2):
                        print(f"am02-monitor: screen command sub_cmd={parsed['sub_cmd']} "
                              f"sub_param={parsed['sub_param']}", file=sys.stderr, flush=True)
    finally:
        if fd is not None:
            close_port(fd)
        try:
            sock.close()
        except OSError:
            pass
        try:
            os.unlink(SOCKET_PATH)
        except OSError:
            pass

def main():
    if len(sys.argv) > 1:
        arg = sys.argv[1].lower()
        if arg in ("probe", "--probe", "-p"):
            sys.exit(probe_ports())
        if arg in ("on", "off", "status"):
            try:
                reply = request_daemon(arg)
            except (FileNotFoundError, ConnectionRefusedError):
                if arg == "status":
                    print("daemon: not running")
                    sys.exit(1)
                # No daemon (or a stale socket): control the serial port directly.
                try:
                    control_screen(arg == "on")
                except Exception as e:
                    print(f"am02-monitor: {e}", file=sys.stderr)
                    sys.exit(1)
                return
            except (OSError, ValueError) as e:
                print(f"am02-monitor: daemon not responding: {e}", file=sys.stderr)
                sys.exit(1)

            if not reply.get("ok"):
                print(f"am02-monitor: {reply.get('error', 'unknown error')}", file=sys.stderr)
                sys.exit(1)
            if arg == "status":
                state = "on" if reply.get("screen") else "off"
                if reply.get("handshake"):
                    port = "connected"
                elif reply.get("port"):
                    port = "no screen reply"
                else:
                    port = "reconnecting"
                print(f"screen: {state} (serial: {port})")
                if reply.get("port") and not reply.get("handshake"):
                    print("hint: no handshake from the screen; run 'sudo am02-monitor --probe'")
                tdp = reply.get("tdp")
                if tdp:
                    print(f"tdp: {tdp:g} W")
            return
        print("Usage: am02-monitor [on|off|status|--probe]", file=sys.stderr)
        sys.exit(1)
    run_daemon()

if __name__ == "__main__":
    main()

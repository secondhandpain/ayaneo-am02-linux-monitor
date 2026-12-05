#!/usr/bin/env python3
import os, sys, time, zlib, struct, select, subprocess, shutil, glob, re, socket, fcntl
from datetime import datetime

PORT = "/dev/ttyS0"
_FAN_HWMON_PATH = None
_FAN_HWMON_CHECKED = False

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
            if name.startswith("it86") or name.startswith("it87"):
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
    for path in ("/sys/class/powercap/intel-rapl:0/energy_uj", "/sys/class/powercap/intel-rapl/intel-rapl:0/energy_uj"):
        if os.path.exists(path):
            try:
                max_p = os.path.join(os.path.dirname(path), "max_energy_range_uj")
                max_v = int(open(max_p).read().strip()) if os.path.exists(max_p) else 0
                return int(open(path).read().strip()), max_v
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

def get_gpu_stats():
    usage, power, cap_w, temp, freq = 0.0, 0.0, 45, 0, 0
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
            cap_p = os.path.join(hw, "power1_cap")
            if os.path.exists(cap_p):
                try:
                    c = int(open(cap_p).read().strip()) // 1_000_000
                    if c > 0: cap_w = c
                except Exception:
                    pass
        break
    return usage, power, cap_w, temp, freq

def get_ram_gb():
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":")
            info[k] = int(v.strip().split()[0])
    total = round(info.get("MemTotal", 0) / 1048576)
    avail = info.get("MemAvailable", 0) / 1048576
    return max(0, round(total - avail)), total

def get_net_bytes():
    rx = tx = 0
    with open("/proc/net/dev") as f:
        for line in f.readlines()[2:]:
            iface, data = line.split(":")
            if iface.strip() == "lo": continue
            cols = data.split()
            rx += int(cols[0])
            tx += int(cols[8])
    return rx, tx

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

def build_share(cpu_pct, c_pwr, c_temp, c_freq, g_pct, g_pwr, g_temp, g_freq, ram_u, ram_t, ssd_u, ssd_t, fan_rpm, down_kbs, up_kbs, tdp_w, cur_tdp, os_name):
    b = bytearray(218)
    struct.pack_into("<ffii", b, 0x12, cpu_pct, c_pwr, c_temp, c_freq)
    struct.pack_into("<ffii", b, 0x22, g_pct, g_pwr, g_temp, g_freq)
    struct.pack_into("<iiiii", b, 0x32, ram_u, ram_t, ssd_u, ssd_t, fan_rpm)
    struct.pack_into("<iii",  b, 0x46, 1, down_kbs, up_kbs)
    struct.pack_into("<iif",  b, 0x52, 3, tdp_w, cur_tdp)
    struct.pack_into("<ii",   b, 0x62, 80, 50)
    b[0x6a] = 1
    b[0x6b] = 0
    now = datetime.now()
    wday = (now.weekday() + 1) % 7
    struct.pack_into("<HBBBBBB", b, 0x6c, now.year, now.month, now.day, wday, now.hour, now.minute, now.second)
    b[0x74] = 0
    b[0x75] = 1
    put_str(b, 0x76, 16, os_name)
    put_str(b, 0x86, 16, get_local_ip())
    put_str(b, 0x96, 32, get_uptime_str())
    put_str(b, 0xb6, 12, get_kernel_str())
    return b

def open_port():
    subprocess.run(["stty", "-F", PORT, "115200", "cs8", "-cstopb", "-parenb", "raw", "-echo", "clocal"], check=True)
    return os.open(PORT, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)

def send_screen(fd, screen_en):
    while select.select([fd], [], [], 0.05)[0]:
        os.read(fd, 1024)
    os.write(fd, build_packet(1))
    time.sleep(0.3)
    os.write(fd, build_packet(2, screen_en))
    time.sleep(0.2)

def handshake(fd):
    send_screen(fd, True)

def control_screen(screen_en):
    fd = open_port()
    try:
        send_screen(fd, screen_en)
    finally:
        os.close(fd)

def run_daemon():
    fd = open_port()
    handshake(fd)

    os_name = get_os_name()
    prev_idle, prev_total = read_cpu_times()
    prev_uj, max_uj = read_rapl_uj()
    prev_rx, prev_tx = get_net_bytes()
    prev_t = boot_time()

    while True:
        time.sleep(1.0)
        now_t = boot_time()
        dt = max(0.1, now_t - prev_t)
        prev_t = now_t

        # After suspend/resume the display loses its state, so re-sync it.
        if dt > 5.0:
            handshake(fd)
            dt = 1.0

        idle, total = read_cpu_times()
        d_total = max(1, total - prev_total)
        cpu_pct = round(100.0 * (1.0 - (idle - prev_idle) / d_total), 1)
        prev_idle, prev_total = idle, total

        g_pct, g_pwr, cap_w, g_temp, g_freq = get_gpu_stats()

        cur_uj, _ = read_rapl_uj()
        if prev_uj is not None and cur_uj is not None:
            diff = cur_uj - prev_uj
            if diff < 0 and max_uj > 0: diff += max_uj
            cpu_pwr = round(max(0.0, diff / 1_000_000.0 / dt), 1)
            prev_uj = cur_uj
        else:
            cpu_pwr = g_pwr
        cur_tdp = g_pwr if g_pwr > 0 else cpu_pwr
        rx, tx = get_net_bytes()
        down_kbs = int((rx - prev_rx) / 1024 / dt)
        up_kbs = int((tx - prev_tx) / 1024 / dt)
        prev_rx, prev_tx = rx, tx
        ram_u, ram_t = get_ram_gb()
        du = shutil.disk_usage("/")
        ssd_t = round(du.total / (1024 ** 3))
        ssd_u = round(du.used / (1024 ** 3))
        share = build_share(
            cpu_pct, cpu_pwr, get_cpu_temp(), get_cpu_freq(),
            g_pct, g_pwr, g_temp, g_freq,
            ram_u, ram_t, ssd_u, ssd_t, get_fan_rpm(),
            down_kbs, up_kbs, cap_w, cur_tdp, os_name
        )
        os.write(fd, build_packet(2, None, share))
        while select.select([fd], [], [], 0.01)[0]:
            os.read(fd, 512)

def main():
    if len(sys.argv) > 1:
        arg = sys.argv[1].lower()
        if arg in ("on", "off"):
            control_screen(arg == "on")
            return
        print("Usage: am02-monitor [on|off]", file=sys.stderr)
        sys.exit(1)
    run_daemon()

if __name__ == "__main__":
    main()

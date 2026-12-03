#!/usr/bin/env python3
import sys, zlib, struct, time, os, select, subprocess

PORT = "/dev/ttyS0"

def pkt(cmd, en=None):
    d = bytearray(249)
    d[0] = cmd
    if en is not None:
        d[9] = 1
        d[10] = 1 if en else 0
    crc = zlib.crc32(d) & 0xffffffff
    return struct.pack("<I", crc) + d

def main():
    if len(sys.argv) < 2 or sys.argv[1].lower() not in ("on", "off"):
        print("Usage: sudo am02-screen [on|off]")
        sys.exit(1)
    state = sys.argv[1].lower() == "on"
    subprocess.run(["stty", "-F", PORT, "115200", "cs8", "-cstopb", "-parenb", "raw", "-echo", "clocal"], check=True)
    fd = os.open(PORT, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    while select.select([fd], [], [], 0.05)[0]:
        os.read(fd, 1024)
    os.write(fd, pkt(1))
    time.sleep(0.3)
    os.write(fd, pkt(2, state))
    time.sleep(0.2)
    os.close(fd)

if __name__ == "__main__":
    main()

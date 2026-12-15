#!/usr/bin/env python3
"""spark.sh's probe (`cmd`) for a host WITHOUT bcachefs, without forking: the same lines, read from /proc, /sys
and NVML. `--loop` prints one block per wall-clock second (spark-row.py runs it over ONE long-lived ssh per remote
host; Dec 15 2026: forking ~70 processes per row per second cost spark-1 ~0.45 core). Any read error prints no block,
so the row shows "no data" instead of a guess."""
import ctypes
import glob
import math
import os
import sys
import time


class Nvml:
    def __init__(self):
        self.lib = ctypes.CDLL("libnvidia-ml.so.1")
        self.check(self.lib.nvmlInit_v2())
        self.handle = ctypes.c_void_p()
        self.check(self.lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(self.handle)))

    @staticmethod
    def check(code):
        if code != 0:
            raise OSError(f"NVML error {code}")

    def line(self):
        util = (ctypes.c_uint * 2)()  # nvmlUtilization_t {gpu, memory}
        self.check(self.lib.nvmlDeviceGetUtilizationRates(self.handle, util))
        milliwatts = ctypes.c_uint()
        self.check(self.lib.nvmlDeviceGetPowerUsage(self.handle, ctypes.byref(milliwatts)))
        return f"{util[0]}, {milliwatts.value / 1000:.2f}"  # nvidia-smi --format=csv,noheader,nounits


def awk_num(value):
    """awk's print of a number: integers as integers, else OFMT %.6g."""
    return str(int(value)) if value == int(value) and abs(value) < 1e16 else f"{value:.6g}"


def df_human(nbytes):
    """df -h: powers of 1024, rounded UP, one decimal below 10."""
    units = "BKMGTPE"
    value, i = float(nbytes), 0
    while value >= 1024 and i < len(units) - 1:
        value /= 1024
        i += 1
    if i == 0:
        return f"{int(nbytes)}"
    if value < 10:
        value = math.ceil(value * 10) / 10
        if value >= 10:
            return f"{math.ceil(value):d}{units[i]}"
        return f"{value:.1f}{units[i]}"
    return f"{math.ceil(value):d}{units[i]}"


def meminfo():
    out = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, rest = line.split(":", 1)
            out[key] = int(rest.split()[0])
    return out


def block(nvml):
    lines = [nvml.line()]
    with open("/proc/stat") as f:
        cpu = f.readline().split()
    assert cpu[0] == "cpu"
    v = [int(x) for x in cpu[1:8]]
    lines.append(f"{v[3] + v[4]} {sum(v)}")
    mem = meminfo()
    lines.append(f"{100 - mem['MemAvailable'] * 100 / mem['MemTotal']:.0f}")
    st = os.statvfs("/")
    used = (st.f_blocks - st.f_bfree) * st.f_frsize
    avail = st.f_bavail * st.f_frsize
    lines.append(f"{math.ceil(used * 100 / (used + avail))}|{df_human(avail)}")
    rx = tx = 0
    with open("/proc/net/dev") as f:
        for line in f:
            name, sep, rest = line.partition(":")
            if sep and name.strip().startswith(("wl", "en", "eth", "bond")):
                fields = rest.split()
                rx += int(fields[0])
                tx += int(fields[8])
    lines.append(f"{rx} {tx}")
    zd = zc = 0
    for path in glob.glob("/sys/block/zram*/mm_stat"):
        with open(path) as f:
            orig, compr = f.read().split()[:2]
        zd += int(orig)
        zc += int(compr)
    lines.append(f"{zd} {zc}")
    try:
        with open("/sys/module/zswap/parameters/enabled") as f:
            lines.append(f.read().strip())
    except FileNotFoundError:
        lines.append("N")
    lines.append(f"{mem.get('Zswap', 0)} {mem.get('Zswapped', 0)}")
    nv = nvs = sf = sfs = 0
    with open("/proc/swaps") as f:
        for line in f.readlines()[1:]:
            name, kind, size, used_kb = line.split()[:4]
            if name.startswith("/dev/zram"):
                continue
            if kind == "partition":
                nvs += int(size)
                nv += int(used_kb)
            elif kind == "file":
                sfs += int(size)
                sf += int(used_kb)
    lines.append(f"{nv} {nvs} {sf} {sfs}")
    try:
        with open("/tmp/waybar-nvme-cache-dirty") as f:
            first = f.readline().split()
        lines.append(awk_num(float(first[0]) if first else 0))
    except FileNotFoundError:
        lines.append("-1")
    io = "-1"
    with open("/proc/pressure/io") as f:
        for line in f:
            if line.startswith("full "):
                io = awk_num(float(line.split("avg60=")[1].split()[0]))
    lines.append(io)
    # the bcachefs fields of a host without /pool, exactly as the shell probe prints them
    lines += ["-1", "0", "-1", "-1", "0 0 0 0 0 0", "0", "0 0 0 0 0", "-1", "-1", "-1", "0", "PROBE_END"]
    return "\n".join(lines) + "\n"


def main():
    nvml = Nvml()
    if "--loop" not in sys.argv:
        sys.stdout.write(block(nvml))
        return
    while True:
        time.sleep(1 - time.time() % 1)
        sys.stdout.write(block(nvml))
        sys.stdout.flush()


if __name__ == "__main__":
    main()

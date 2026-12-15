#!/usr/bin/env python3
"""spark.sh's row for spark-1/2/3, as ONE long-lived waybar process (no "interval": it prints a line per second).
spark.sh forked ~70 processes per row per second (awk, nvidia-smi, ssh, ...): ~0.45 of spark-1's cores for three
rows (Dec 15 2026). Here the probe runs in-process (spark-probe.py; remote hosts: that file over ONE long-lived
ssh, a block per second) and the rendering below is a line-for-line port of spark.sh's non-NAS path, checked
byte-for-byte against it (tests/spark_row_test.py). Same cache file, so spark.sh can take over again any time.
The NAS row stays on spark.sh (bcachefs probe)."""
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROM = os.path.expanduser("~/.local/share/node_exporter/textfile/pdu.prom")
WATCHDOG = os.path.expanduser("~/.local/state/spark-pdu-watchdog/state.json")


def red(s):
    return f"<span color='#ff5555'>{s}</span>"


def yellow(s):
    return f"<span color='#f1fa8c'>{s}</span>"


def bar(v):
    v = int(v)
    if v < 0 or v > 100:
        v = 0
    return "█" * (v // 10) + "░" * (10 - v // 10)


def fmt(n):
    return f"{(n + 524288) // 1048576:4d}MB" if n > 1048576 else f"{(n + 512) // 1024:4d}KB"


def pad(s, width):  # bash printf %-Ns counts bytes
    return s + " " * max(0, width - len(s.encode()))


def wall(host, now, prom=PROM, max_age=20, stale_max_age=60):
    """pdu-power.sh: '<watts> fresh|stale', None where it exits 1."""
    try:
        lines = Path(prom).read_text().splitlines()
    except OSError:
        return None
    first = lambda name: next((l.split()[1] for l in lines if l.split()[:1] == [name]), "")
    up, updated = first("pdu_up"), first("pdu_last_success_unixtime_seconds").split(".")[0]
    if up not in ("0", "1") or not updated.isdigit():
        return None
    age = now - int(updated)
    if not 0 <= age <= stale_max_age:
        return None
    state = "fresh" if up == "1" and age <= max_age else "stale"
    wanted = f'name="{host}"'
    for l in lines:
        f = l.split()
        if f and f[0].startswith("pdu_outlet_power_watts{") and wanted in f[0]:
            return f"{float(f[1]):.0f}", state
    return None


def cycles(host, now, state_file=WATCHDOG):
    """spark-cycle-count.sh: cycles in the last 24 h, None where it fails."""
    if not os.access(state_file, os.R_OK):
        return 0
    try:
        history = ((json.loads(Path(state_file).read_text()).get("hosts") or {}).get(host) or {}).get("cycle_history") or []
        history = list(history)
    except (OSError, ValueError, TypeError, AttributeError):  # jq fails on these too
        return None
    return sum(1 for t in history if isinstance(t, (int, float)) and not isinstance(t, bool) and now - 86400 <= t <= now)


def render(host, data, cache_text, now, wall_sample, cycle_count):
    """One spark.sh run: (line, new cache text or None)."""
    cached = cache_text.split() if cache_text else []
    if len(cached) == 42:
        g, p, c, m, d, prx, ptx, pt = cached[:8]
        pci, pct = cached[23], cached[24]
    else:
        g = p = c = m = d = prx = ptx = pt = pci = pct = ""
    prev_rx, prev_tx, prev_pt = prx, ptx, pt
    rate_prx, rate_ptx, rate_dt = prx, ptx, 1
    fetch_ok, new_cache = 0, None
    if data and "PROBE_END" in data:
        data = data[:data.index("PROBE_END")]
    else:
        data = ""
    if data:
        v = data.replace(",", " ").split() + [""] * 40
        g, p, ci, ct, m, d, rx, tx, zd, zc, zse, zs, zw, nv, nvs, sf, sfs, ncd, iop = v[:19]
        p = p.split(".")[0]
        rest = v[19:39]
        rate_prx, rate_ptx = prev_rx or rx, prev_tx or tx
        if prev_pt:
            rate_dt = max(1, now - int(prev_pt))
        if pci and pct and int(ci) >= int(pci) and int(ct) > int(pct):
            di, dtc = int(ci) - int(pci), int(ct) - int(pct)
            if 0 < dtc < 100000:
                c = str(min(100, max(0, 100 - di * 100 // dtc)))
        c = c or "0"
        defaults = ["-1", "0", "-1", "-1", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "-1", "-1",
                    "-1", "0"]  # bc_saved du bc_ratio bc_backlog [ci ct here] srd .. promv
        r = [x or dflt for x, dflt in zip(rest, defaults)]
        new_cache = " ".join([g, p, c, m, d, rx, tx, str(now), zd, zc, zse or "N", zs or "0", zw or "0", nv, nvs, sf,
                              sfs, ncd or "-1", iop or "-1", *r[:4], ci, ct, *r[4:], "_"]) + "\n"
        pt, fetch_ok = str(now), 1
    wallv = ""
    if host in ("spark-1", "spark-2", "spark-3"):
        if wall_sample and wall_sample[1] == "fresh":
            wallv = "AC:%3dW" % int(wall_sample[0])
        elif wall_sample and wall_sample[1] == "stale":
            wallv = yellow("AC:%3dW~" % int(wall_sample[0]))
        else:
            wallv = red("AC:---W")
    cyclev = red(f"CYC:{cycle_count}") if host in ("spark-2", "spark-3") and cycle_count else ""
    tail = (" " + wallv if wallv else "") + (" " + cyclev if cyclev else "")
    if not g:
        return red(pad(f"{host} OFFLINE", 20)) + tail, new_cache
    if not fetch_ok:
        last = f"{now - int(pt)}s ago" if pt else "never"
        return red(f"{host}: no data, last probe ok {last}") + tail, new_cache
    age = "%5s" % f"{max(1, now - int(pt))}s"
    rxs = max(0, int(rx) - int(rate_prx or rx)) // rate_dt
    txs = max(0, int(tx) - int(rate_ptx or tx)) // rate_dt
    g, m = int(g), int(m)
    gpuv = "GPU%s%3d%% %3dW" % (bar(g), g, int(p)) if g >= 0 else ""
    cpuv = "CPU%s%3d%%" % (bar(c), int(c))
    memv = pad("MEM%s%3d%%" % (bar(m), m), 17)
    memv = red(memv) if m > 95 else memv
    dpct, _, drest = d.partition("|")
    dfree, _, dssd = drest.partition("|")
    ssdv = "%-7s" % f"SSD:{dssd}%" if dssd else ""
    if dssd == "-1":
        ssdv = red("%-7s" % "SSD:?")
    dpct = int(dpct or -1)
    if dpct < 0:
        dskv = red(pad("DSK NO-POOL", 23))
    else:
        dskv = pad("DSK%s%5s free" % (bar(dpct), dfree) if dfree else "DSK%s%3d%%" % (bar(dpct), dpct), 23)
        dskv = red(dskv) if dpct > 90 else dskv
    iop_pct = -1 if float(iop or -1) < 0 else int(float(iop) + 0.5)
    iopv = ""
    if iop_pct >= 0:
        iopv = "%-7s" % f"IO:{iop_pct}%"
        iopv = red(iopv) if iop_pct >= 20 else iopv
    zd, zc, zs, zw = int(zd), int(zc), int(zs or 0), int(zw or 0)
    zram = "%-15s" % ("Z:%.1fG/%.1fx" % (zd / 1073741824, zd / zc)) if zc > 0 else ""
    zswap = ""
    if (zse or "N") == "Y" or zs > 0 or zw > 0:
        z = "ZS:0" if zw <= 0 and zs <= 0 else ("ZS:%.1fG/%.1fx" % (zw / 1048576, zw / zs) if zs > 0
                                                 else "ZS:%.1fG" % (zw / 1048576))
        zswap = "%-13s" % z
    shown_nv, shown_nvs = int(nv or 0) + int(sf or 0), int(nvs or 0) + int(sfs or 0)
    nvv = ""
    if shown_nv > 1024:
        nvv = "%-9s" % ("NV:%.1fG" % (shown_nv / 1048576) if shown_nv > 1048576 else "NV:%dM" % (shown_nv / 1024))
        nvv = red(nvv) if shown_nvs > 0 and shown_nv * 100 >= shown_nvs * 95 else nvv
    swapv = " ".join(x for x in (zram, zswap, nvv) if x)
    prefix = " ".join(x for x in (host, gpuv, wallv, cyclev) if x)
    line = " ".join(x for x in (prefix, cpuv, memv, iopv, swapv, ssdv) if x)
    return f"{line} {dskv} {fmt(rxs)}↓ {fmt(txs)}↑ {age}", new_cache


def load_probe():
    spec = importlib.util.spec_from_file_location("spark_probe", HERE / "spark-probe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Remote:
    """spark-probe.py --loop on HOST over one ssh; the newest complete block and when it arrived."""

    def __init__(self, host):
        self.host, self.block, self.arrived, self.proc = host, "", 0.0, None

    def start(self):
        self.proc = subprocess.Popen(
            ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=2", "-o", "ControlMaster=no", "-o",
             "ControlPath=none", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3", self.host,
             "python3", "-u", "-", "--loop"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.proc.stdin.write((HERE / "spark-probe.py").read_text())
        self.proc.stdin.close()
        threading.Thread(target=self.read, args=(self.proc,), daemon=True).start()
        self.arrived = time.time()

    def read(self, proc):
        lines = []
        for line in proc.stdout:
            lines.append(line)
            if line.strip() == "PROBE_END":
                self.block, self.arrived, lines = "".join(lines), time.time(), []

    def take(self):
        """The block that arrived since the last call, else '' (= failed probe); restarts a silent ssh."""
        if self.proc is None or self.proc.poll() is not None or time.time() - self.arrived > 5:
            if self.proc is not None and self.proc.poll() is None:
                self.proc.kill()
            self.block = ""
            self.start()
        block, self.block = self.block, ""
        return block


def main():
    host = sys.argv[1]
    cache = Path(f"/tmp/spark_{host}")
    local = host == socket.gethostname()
    probe, nvml, remote = load_probe(), None, None if local else Remote(host)
    while True:
        wait = (0.3 - time.time() % 1) % 1  # tick at x.3 s: remote blocks are printed at x.0
        time.sleep(wait if wait > 0.05 else wait + 1)
        now = int(time.time())
        try:
            if local:
                nvml = nvml or probe.Nvml()
                data = probe.block(nvml)
            else:
                data = remote.take()
        except Exception as error:  # shown as a failed probe; the reason goes to waybar's journal
            print(f"spark-row {host}: probe failed: {error!r}", file=sys.stderr)
            nvml, data = None, ""
        try:
            cache_text = cache.read_text()
        except FileNotFoundError:
            cache_text = ""
        line, new_cache = render(host, data, cache_text, now, wall(host, now), cycles(host, time.time()))
        if new_cache:
            cache.write_text(new_cache)
        print(line, flush=True)


if __name__ == "__main__":
    main()

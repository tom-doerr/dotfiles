"""waybar/spark-row.py renders exactly what waybar/spark.sh renders, given the same probe, cache, clock, PDU file and
watchdog state (spark.sh runs with a fake ssh/date/hostname and its cache redirected). Run: python3 tests/spark_row_test.py"""
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

WAYBAR = Path(__file__).resolve().parent.parent / "waybar"
spec = importlib.util.spec_from_file_location("spark_row", WAYBAR / "spark-row.py")
row = importlib.util.module_from_spec(spec)
spec.loader.exec_module(row)

PROBE = """95, 22.98
{ci} {ct}
{mem}
{disk}
{rx} {tx}
{zram}
{zse}
{zswap}
{swaps}
-1
{io}
-1
0
-1
-1
0 0 0 0 0 0
0
0 0 0 0 0
-1
-1
-1
0
PROBE_END
"""
BASE = dict(ci=3180085956, ct=12688481300, mem=80, disk="75|911G", rx=80437565406981, tx=89389372141282, zram="0 0",
            zse="Y", zswap="8035812 24115820", swaps="0 0 163048664 268435452", io="8.43")
PROM = """pdu_up 1
pdu_last_success_unixtime_seconds {upd}.25
pdu_outlet_power_watts{{name="spark-1",outlet="1"}} 101.6
pdu_outlet_power_watts{{name="spark-2",outlet="2"}} 88.4
pdu_outlet_power_watts{{name="spark-3",outlet="3"}} 7.5
"""
NOW = 1797330000


class SparkRowTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        for name in ("spark.sh", "pdu-power.sh", "spark-cycle-count.sh"):
            shutil.copy(WAYBAR / name, self.dir / name)
        sh = self.dir / "spark.sh"
        sh.write_text(sh.read_text().replace('cache="/tmp/spark_$host"', f'cache="{self.dir}/spark_$host"'))
        fake = self.dir / "bin"
        fake.mkdir()
        for name, body in (("ssh", 'cat "$PROBE_FILE"'), ("date", 'echo "$FAKE_NOW"'), ("hostname", "echo testhost")):
            (fake / name).write_text(f"#!/bin/bash\n{body}\n")
            (fake / name).chmod(0o755)
        self.env = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}", PROBE_FILE=str(self.dir / "probe"),
                        PDU_PROM_FILE=str(self.dir / "pdu.prom"),
                        SPARK_WATCHDOG_STATE_FILE=str(self.dir / "state.json"))

    def check(self, host, probe, now, prom=None, state=None):
        """Run both on the same inputs; the caches must match before and after."""
        (self.dir / "probe").write_text(probe)
        for name, text in (("pdu.prom", prom), ("state.json", state)):
            path = self.dir / name
            path.unlink(missing_ok=True)
            if text is not None:
                path.write_text(text)
        cache = self.dir / f"spark_{host}"
        before = cache.read_text() if cache.exists() else ""
        env = dict(self.env, FAKE_NOW=str(now), SPARK_WATCHDOG_NOW_EPOCH=str(now))
        out = subprocess.run(["bash", str(self.dir / "spark.sh"), host], env=env, capture_output=True, text=True)
        after = cache.read_text() if cache.exists() else ""
        line, new_cache = row.render(host, probe, before, now, row.wall(host, now, prom=self.dir / "pdu.prom"),
                                     row.cycles(host, now, state_file=str(self.dir / "state.json")))
        self.assertEqual(out.stdout, line + "\n")
        self.assertEqual(after, new_cache or before)

    def sequence(self, host, **changes):
        probe = dict(BASE, **changes)
        self.check(host, PROBE.format(**probe), NOW)  # first run: no cache
        probe.update(ci=probe["ci"] + 1500, ct=probe["ct"] + 2000, rx=probe["rx"] + 3_000_000, tx=probe["tx"] + 900)
        self.check(host, PROBE.format(**probe), NOW + 1, PROM.format(upd=NOW - 5))
        probe.update(ci=probe["ci"] + 100, ct=probe["ct"] + 2000, rx=probe["rx"] + 700)
        self.check(host, PROBE.format(**probe), NOW + 3, PROM.format(upd=NOW - 30),
                   '{"hosts": {"%s": {"cycle_history": [%d, %d, true, "x"]}}}' % (host, NOW - 100, NOW - 90000))

    def test_real_rows(self):
        for host in ("spark-1", "spark-2", "spark-3"):
            self.sequence(host)

    def test_red_and_edge_values(self):
        self.sequence("spark-2", mem=97, disk="95|50G", io="25.3", swaps="0 0 260000000 268435452")
        self.sequence("spark-3", zram="5368709120 1073741824", zse="N", zswap="0 2048000", disk="-1", io="0")
        self.sequence("spark-1", zswap="0 0", zse="N", swaps="0 0 900 268435452", disk="12", io="-1")

    def test_failed_probe_and_offline(self):
        self.check("spark-2", "", NOW)  # no cache: OFFLINE
        self.check("spark-2", PROBE.format(**BASE), NOW + 1)
        self.check("spark-2", "95, 22.98\n1 2\n", NOW + 4, PROM.format(upd=NOW - 100))  # cut off: no PROBE_END
        self.check("spark-2", "", NOW + 6, None, "not json")

    def test_no_gpu(self):
        self.sequence("spark-3", ci=5, ct=10)
        self.check("spark-3", PROBE.format(**BASE).replace("95, 22.98", "-1 0"), NOW + 9)


if __name__ == "__main__":
    unittest.main()

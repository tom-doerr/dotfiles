#!/usr/bin/env python3
import importlib.util
import json
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "spark-pdu-watchdog.py"
SPEC = importlib.util.spec_from_file_location("spark_pdu_watchdog", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"cannot load {SCRIPT}")
WATCHDOG = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = WATCHDOG
SPEC.loader.exec_module(WATCHDOG)

METRICS = """
pdu_up 1
pdu_last_success_unixtime_seconds 1786212400.500
pdu_outlet_status{outlet="1",name="spark-1",pdu_name="Outlet1"} 1
pdu_outlet_power_watts{outlet="1",name="spark-1",pdu_name="Outlet1"} 140
pdu_outlet_status{outlet="2",name="spark-2",pdu_name="Outlet2"} 1
pdu_outlet_power_watts{outlet="2",name="spark-2",pdu_name="Outlet2"} 2
pdu_outlet_status{outlet="3",name="spark-3",pdu_name="Outlet3"} 1
pdu_outlet_power_watts{outlet="3",name="spark-3",pdu_name="Outlet3"} 1
"""


class SparkPduWatchdogTest(unittest.TestCase):
    def setUp(self):
        self.settings = WATCHDOG.Settings(
            check_interval_seconds=1,
            startup_grace_seconds=1,
            failures_required=3,
            down_max_watts=5,
            metric_max_age_seconds=30,
            host_cycle_cooldown_seconds=1800,
            global_cycle_gap_seconds=300,
            ping_count=1,
            ping_timeout_seconds=1,
        )
        self.snapshot = WATCHDOG.parse_snapshot(METRICS)
        self.target = WATCHDOG.TARGET_BY_HOST["spark-2"]

    def test_parses_two_watts_as_valid_down_power(self):
        sample = self.snapshot.outlets["spark-2"]
        self.assertEqual(sample.outlet, 2)
        self.assertEqual(sample.pdu_name, "Outlet2")
        self.assertEqual(sample.power_watts, 2)
        self.assertTrue(
            WATCHDOG.snapshot_is_fresh(self.snapshot, 1786212420, 30)
        )

    def test_failed_poll_with_retained_samples_is_never_safe(self):
        snapshot = WATCHDOG.parse_snapshot(
            METRICS.replace("pdu_up 1", "pdu_up 0")
        )
        self.assertEqual(snapshot.outlets["spark-2"].power_watts, 2)
        self.assertFalse(WATCHDOG.snapshot_is_fresh(snapshot, 1786212420, 30))

    def test_requires_consecutive_ping_and_low_power_failures(self):
        state = WATCHDOG.WatchdogState()
        first = WATCHDOG.evaluate_target(
            self.target, self.snapshot, False, state, self.settings, 10, 0
        )
        second = WATCHDOG.evaluate_target(
            self.target, self.snapshot, False, state, self.settings, 11, 0
        )
        third = WATCHDOG.evaluate_target(
            self.target, self.snapshot, False, state, self.settings, 12, 0
        )
        self.assertFalse(first.cycle)
        self.assertFalse(second.cycle)
        self.assertTrue(third.cycle)

    def test_successful_ping_resets_failures(self):
        state = WATCHDOG.WatchdogState()
        state.hosts["spark-2"].failures = 7
        decision = WATCHDOG.evaluate_target(
            self.target, self.snapshot, True, state, self.settings, 10, 0
        )
        self.assertFalse(decision.cycle)
        self.assertEqual(state.hosts["spark-2"].failures, 0)

    def test_high_power_never_qualifies_as_down(self):
        outlets = dict(self.snapshot.outlets)
        outlets["spark-2"] = WATCHDOG.OutletSample(2, "Outlet2", 1, 6)
        snapshot = WATCHDOG.Snapshot(True, self.snapshot.last_success, outlets)
        state = WATCHDOG.WatchdogState()
        state.hosts["spark-2"].failures = 20
        decision = WATCHDOG.evaluate_target(
            self.target, snapshot, False, state, self.settings, 20, 0
        )
        self.assertFalse(decision.cycle)
        self.assertEqual(state.hosts["spark-2"].failures, 0)

    def test_cooldown_resets_confirmation_count(self):
        state = WATCHDOG.WatchdogState()
        state.hosts["spark-2"].failures = 20
        state.hosts["spark-2"].last_cycle = 100
        state.last_any_cycle = 100
        decision = WATCHDOG.evaluate_target(
            self.target, self.snapshot, False, state, self.settings, 110, 0
        )
        self.assertFalse(decision.cycle)
        self.assertEqual(decision.reason, "host cycle cooldown")
        self.assertEqual(state.hosts["spark-2"].failures, 0)

    def test_unconfirmed_cycle_retries_long_before_the_full_cooldown(self):
        """A dropped PDU session must not cost a full 30 min of downtime.

        Regression for Aug 11 2026: the session closed after the attempt
        was recorded, so spark-2 sat down for the whole cooldown.
        """
        state = WATCHDOG.WatchdogState()
        host = state.hosts["spark-2"]
        host.failures = 20
        host.last_cycle = 100
        host.last_cycle_confirmed = False
        # 200s in: past the 120s unconfirmed window, far short of 1800s.
        decision = WATCHDOG.evaluate_target(
            self.target, self.snapshot, False, state, self.settings, 300, 0
        )
        self.assertTrue(decision.cycle)

    def test_unconfirmed_cycle_still_waits_briefly(self):
        """Retry soon, but never hammer the outlet back-to-back."""
        state = WATCHDOG.WatchdogState()
        host = state.hosts["spark-2"]
        host.failures = 20
        host.last_cycle = 100
        host.last_cycle_confirmed = False
        decision = WATCHDOG.evaluate_target(
            self.target, self.snapshot, False, state, self.settings, 160, 0
        )
        self.assertFalse(decision.cycle)
        self.assertEqual(decision.reason, "unconfirmed cycle cooldown")

    def test_confirmed_cycle_keeps_the_full_cooldown(self):
        state = WATCHDOG.WatchdogState()
        host = state.hosts["spark-2"]
        host.failures = 20
        host.last_cycle = 100
        host.last_cycle_confirmed = True
        decision = WATCHDOG.evaluate_target(
            self.target, self.snapshot, False, state, self.settings, 300, 0
        )
        self.assertFalse(decision.cycle)
        self.assertEqual(decision.reason, "host cycle cooldown")

    def test_legacy_state_without_the_flag_is_treated_as_confirmed(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(json.dumps({
                "version": 2, "last_any_cycle": 100,
                "hosts": {"spark-2": {"failures": 0, "last_cycle": 100,
                                      "cycle_history": []}},
            }), encoding="utf-8")
            state = WATCHDOG.load_state(path)
        self.assertTrue(state.hosts["spark-2"].last_cycle_confirmed)

    def test_command_builder_only_allows_literal_outlets_two_and_three(self):
        self.assertEqual(
            WATCHDOG.build_reboot_command(WATCHDOG.TARGET_BY_HOST["spark-2"]),
            "oltctrl index 2 act reboot",
        )
        self.assertEqual(
            WATCHDOG.build_reboot_command(WATCHDOG.TARGET_BY_HOST["spark-3"]),
            "oltctrl index 3 act reboot",
        )
        with self.assertRaises(WATCHDOG.SafetyError):
            WATCHDOG.build_reboot_command(WATCHDOG.Target("spark-2", 1, "Outlet1"))
        with self.assertRaises(WATCHDOG.SafetyError):
            WATCHDOG.build_reboot_command(WATCHDOG.Target("other", 4, "Outlet4"))

    def test_live_validation_rejects_wrong_name_or_power(self):
        row = {
            "outlet": 2,
            "pdu_name": "Outlet2",
            "status": True,
            "power_watts": 2.0,
        }
        self.assertEqual(
            WATCHDOG.validate_live_outlet(self.target, [row], 5), 2.0
        )
        wrong_name = dict(row, pdu_name="Outlet3")
        with self.assertRaises(WATCHDOG.CycleCancelled):
            WATCHDOG.validate_live_outlet(self.target, [wrong_name], 5)
        high_power = dict(row, power_watts=6.0)
        with self.assertRaises(WATCHDOG.CycleCancelled):
            WATCHDOG.validate_live_outlet(self.target, [high_power], 5)

    def test_control_path_sends_only_status_then_allowlisted_reboot(self):
        class FakeSession:
            def __init__(self):
                self.commands = []

            def connect(self):
                pass

            def command(self, value):
                self.commands.append(value)
                if value == "oltsta show":
                    return "2 Outlet2              On     0.01    2\n"
                return "OK"

            def close(self):
                pass

        session = FakeSession()
        attempts = []
        successes = []
        with self.assertLogs(WATCHDOG.LOGGER, level="WARNING"):
            with (
                patch.object(WATCHDOG, "ping_target", return_value=False),
                patch.object(WATCHDOG.PDU, "PduSession", return_value=session),
                patch.object(WATCHDOG.PDU, "pdu_lock", return_value=nullcontext()),
            ):
                WATCHDOG.cycle_target(
                    self.target,
                    self.settings,
                    False,
                    lambda: attempts.append(True),
                    lambda: successes.append(True),
                )
        self.assertEqual(
            session.commands,
            ["oltsta show", "oltctrl index 2 act reboot"],
        )
        self.assertEqual(attempts, [True])
        self.assertEqual(successes, [True])

    def test_rejected_reboot_is_attempted_but_not_counted(self):
        class FakeSession:
            def connect(self):
                pass

            def command(self, value):
                if value == "oltsta show":
                    return "2 Outlet2              On     0.01    2\n"
                return "Error: denied"

            def close(self):
                pass

        attempts = []
        successes = []
        with (
            patch.object(WATCHDOG, "ping_target", return_value=False),
            patch.object(WATCHDOG.PDU, "PduSession", return_value=FakeSession()),
            patch.object(WATCHDOG.PDU, "pdu_lock", return_value=nullcontext()),
        ):
            with self.assertRaises(WATCHDOG.SafetyError):
                WATCHDOG.cycle_target(
                    self.target,
                    self.settings,
                    False,
                    lambda: attempts.append(True),
                    lambda: successes.append(True),
                )
        self.assertEqual(attempts, [True])
        self.assertEqual(successes, [])

    def test_cycle_history_round_trips_in_state(self):
        state = WATCHDOG.WatchdogState()
        state.hosts["spark-3"].cycle_history = [200.5, 100.25]
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "state.json"
            WATCHDOG.save_state(state, path)
            raw = json.loads(path.read_text(encoding="utf-8"))
            loaded = WATCHDOG.load_state(path)
        self.assertEqual(raw["version"], 2)
        self.assertEqual(
            loaded.hosts["spark-3"].cycle_history, [100.25, 200.5]
        )
        self.assertEqual(loaded.hosts["spark-2"].cycle_history, [])

    def test_hung_cycle_history_round_trips_in_state(self):
        state = WATCHDOG.WatchdogState()
        state.hosts["spark-3"].hung_cycle_history = [300.0]
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "state.json"
            WATCHDOG.save_state(state, path)
            loaded = WATCHDOG.load_state(path)
        self.assertEqual(loaded.hosts["spark-3"].hung_cycle_history, [300.0])


# Fake values only (documentation address ranges, example names): this repo is public.
HUNG_FIXTURE = {
    "unreachable_seconds": 900,
    "min_cycle_interval_seconds": 3600,
    "witness_retry_seconds": 300,
    "max_observation_gap_seconds": 90,
    "ping_witnesses": {
        "nas": ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "witness"],
        "router": ["ssh", "-o", "BatchMode=yes", "root@witness-b"],
    },
    "prometheus_url": "http://prometheus.example:9090/api/v1/query",
    "ntfy_url": "http://ntfy.example/topic",
    "maintenance_file": "/nonexistent/maintenance.tsv",
    "hosts": {
        "spark-2": {
            "paths": {"wire": "198.51.100.2", "rdma-a": "198.51.100.12",
                      "tailscale": "203.0.113.2"},
            "witness_addresses": {"lan": "198.51.100.2", "tailscale": "203.0.113.2"},
            "prometheus_instance": "node-b.example:9100",
        },
        "spark-3": {
            "paths": {"wire": "198.51.100.3", "tailscale": "203.0.113.3"},
            "witness_addresses": {"tailscale": "203.0.113.3"},
            "prometheus_instance": "node-c.example:9100",
        },
    },
}

HUNG_SAMPLE = WATCHDOG.OutletSample(3, "Outlet3", 1, 75.0)
SILENT = WATCHDOG.WitnessResult(False, "fake witness: silent")


def write_config(directory, body):
    path = Path(directory) / "hung.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


class HungDecisionTest(unittest.TestCase):
    def setUp(self):
        self.settings = WATCHDOG.Settings()
        with TemporaryDirectory() as tmp:
            self.config = WATCHDOG.load_hung_config(write_config(tmp, HUNG_FIXTURE))
        self.target = WATCHDOG.TARGET_BY_HOST["spark-3"]
        self.state = WATCHDOG.WatchdogState()
        self.witness_calls = []

    def witness(self, result=SILENT):
        def ask(host):
            self.witness_calls.append(host)
            if isinstance(result, Exception):
                raise result
            return result
        return ask

    def decide(self, now, paths_down=True, sample=HUNG_SAMPLE, witness=None,
               maintenance=lambda host, at: None):
        return WATCHDOG.decide_hung(
            self.target, sample, paths_down, self.state, self.settings,
            self.config, now, witness or self.witness(), maintenance,
        )

    def run_until(self, end, start=10_000.0, step=15.0, **kwargs):
        """Observe every `step` seconds from start to end; return the last decision."""
        now = start
        decision = None
        while now <= end:
            decision = self.decide(now, **kwargs)
            now += step
        return decision

    def test_cycles_only_after_fifteen_minutes_of_silence(self):
        before = self.run_until(10_000 + 885)
        self.assertFalse(before.cycle)
        self.assertEqual(self.witness_calls, [])  # witness asked only at the end
        after = self.decide(10_000 + 900)
        self.assertTrue(after.cycle, after.reason)
        self.assertIn("witnesses agree", after.reason)
        self.assertEqual(self.witness_calls, ["spark-3"])

    def test_any_answering_path_resets_the_clock(self):
        self.run_until(10_000 + 600)
        answered = self.decide(10_000 + 615, paths_down=False)
        self.assertFalse(answered.cycle)
        self.assertIsNone(self.state.hung["spark-3"].since)
        later = self.run_until(10_000 + 1200, start=10_000 + 630)
        self.assertFalse(later.cycle)  # only 570 s of silence since the answer

    def test_observation_gap_restarts_the_clock(self):
        self.run_until(10_000 + 300)
        decision = self.decide(10_000 + 1000)  # 700 s without an observation
        self.assertFalse(decision.cycle)
        self.assertEqual(self.state.hung["spark-3"].since, 10_000 + 1000)

    def test_power_at_or_below_down_threshold_is_not_hung(self):
        low = WATCHDOG.OutletSample(3, "Outlet3", 1, 5.0)
        decision = self.run_until(10_000 + 1200, sample=low)
        self.assertFalse(decision.cycle)
        self.assertIn("not above the down threshold", decision.reason)

    def test_outlet_off_or_missing_or_mismatched_is_not_hung(self):
        for sample in (
            WATCHDOG.OutletSample(3, "Outlet3", 0, 75.0),
            None,
            WATCHDOG.OutletSample(2, "Outlet2", 1, 75.0),
        ):
            self.state = WATCHDOG.WatchdogState()
            self.assertFalse(self.run_until(10_000 + 1200, sample=sample).cycle)

    def test_reachable_witness_blocks_the_cycle(self):
        reachable = WATCHDOG.WitnessResult(True, "fake NAS ping answered")
        decision = self.run_until(10_000 + 900, witness=self.witness(reachable))
        self.assertFalse(decision.cycle)
        self.assertEqual(decision.blocked_kind, "witness-reachable")

    def test_no_witness_at_all_waits_for_the_longer_threshold(self):
        nobody = WATCHDOG.WitnessResult(None, "no witness could be asked (fake)")
        early = self.run_until(10_000 + 900, witness=self.witness(nobody))
        self.assertFalse(early.cycle)
        self.assertEqual(early.blocked_kind, "witness-unavailable")
        late = self.run_until(10_000 + 2700, start=10_000 + 915, witness=self.witness(nobody))
        self.assertTrue(late.cycle)
        self.assertIn("spark-1's own view decides", late.reason)

    def test_unavailable_witness_blocks_the_cycle(self):
        for error in (WATCHDOG.WitnessError("ssh failed"), OSError("no ssh")):
            self.state = WATCHDOG.WatchdogState()
            decision = self.run_until(10_000 + 900, witness=self.witness(error))
            self.assertFalse(decision.cycle)
            self.assertEqual(decision.blocked_kind, "witness-unavailable")

    def test_witness_is_not_asked_again_before_the_retry_interval(self):
        reachable = WATCHDOG.WitnessResult(True, "fake")
        self.run_until(10_000 + 1180, witness=self.witness(reachable))
        self.assertEqual(len(self.witness_calls), 1)
        self.run_until(10_000 + 1210, start=10_000 + 1195, witness=self.witness(reachable))
        self.assertEqual(len(self.witness_calls), 2)

    def test_open_maintenance_window_blocks_the_cycle(self):
        decision = self.run_until(
            10_000 + 900, maintenance=lambda host, at: "window for the test"
        )
        self.assertFalse(decision.cycle)
        self.assertEqual(decision.blocked_kind, "maintenance")
        self.assertEqual(self.witness_calls, [])

    def test_unreadable_maintenance_file_blocks_the_cycle(self):
        def broken(host, at):
            raise OSError("missing")
        decision = self.run_until(10_000 + 900, maintenance=broken)
        self.assertFalse(decision.cycle)
        self.assertEqual(decision.blocked_kind, "maintenance-error")

    def test_one_hung_cycle_per_host_per_hour(self):
        host = self.state.hosts["spark-3"]
        host.hung_cycle_history = [10_000 + 900 - 3000]
        host.last_cycle = 10_000 + 900 - 3000
        blocked = self.run_until(10_000 + 900)
        self.assertFalse(blocked.cycle)
        self.assertEqual(blocked.blocked_kind, "hourly-limit")
        host.hung_cycle_history = [10_000 + 900 - 3700]
        host.last_cycle = 10_000 + 900 - 3700
        self.assertTrue(self.decide(10_000 + 915).cycle)

    def test_global_gap_and_host_cooldown_still_apply(self):
        self.state.last_any_cycle = 10_000 + 800
        self.assertEqual(self.run_until(10_000 + 900).blocked_kind, "global-gap")
        self.state = WATCHDOG.WatchdogState()
        self.state.hosts["spark-3"].last_cycle = 10_000
        self.assertEqual(self.run_until(10_000 + 900).blocked_kind, "cooldown")


class HungSafetyAndWitnessTest(unittest.TestCase):
    def setUp(self):
        self.settings = WATCHDOG.Settings()
        with TemporaryDirectory() as tmp:
            self.config = WATCHDOG.load_hung_config(write_config(tmp, HUNG_FIXTURE))
        self.host_cfg = self.config.hosts["spark-3"]

    def assert_config_rejected(self, body):
        with TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                WATCHDOG.load_hung_config(write_config(tmp, body))

    def test_spark_one_is_never_addressable(self):
        body = json.loads(json.dumps(HUNG_FIXTURE))
        body["hosts"]["spark-1"] = body["hosts"]["spark-3"]
        self.assert_config_rejected(body)
        self.assertNotIn("spark-1", WATCHDOG.TARGET_BY_HOST)
        self.assertEqual(WATCHDOG.ALLOWED_OUTLETS, frozenset({2, 3}))
        forged = WATCHDOG.Target("spark-1", 1, "Outlet1")
        with self.assertRaises(WATCHDOG.SafetyError):
            WATCHDOG.build_reboot_command(forged)
        with (
            patch.object(WATCHDOG, "answering_paths") as pinged,
            patch.object(WATCHDOG.PDU, "PduSession") as session,
        ):
            with self.assertRaises(WATCHDOG.SafetyError):
                WATCHDOG.cycle_hung_target(
                    forged, {"wire": "198.51.100.1"}, self.settings, False,
                    lambda: None, lambda: None,
                )
        pinged.assert_not_called()
        session.assert_not_called()
        # The hung state only ever tracks the two allowlisted hosts.
        self.assertEqual(set(WATCHDOG.WatchdogState().hung), {"spark-2", "spark-3"})

    def test_config_rejects_option_like_addresses_and_unknown_keys(self):
        body = json.loads(json.dumps(HUNG_FIXTURE))
        body["hosts"]["spark-3"]["witness_addresses"]["x"] = "-oProxyCommand=evil"
        self.assert_config_rejected(body)
        body = json.loads(json.dumps(HUNG_FIXTURE))
        body["unreachable_second"] = 60
        self.assert_config_rejected(body)
        body = json.loads(json.dumps(HUNG_FIXTURE))
        body["ping_witnesses"] = {"nas": ["sh", "-c", "true"]}
        self.assert_config_rejected(body)
        body = json.loads(json.dumps(HUNG_FIXTURE))
        body["ping_witnesses"] = {}
        self.assert_config_rejected(body)

    def test_prometheus_witness(self):
        def reply(payload):
            return lambda url: json.dumps(payload).encode()
        def series(value):
            return {"status": "success",
                    "data": {"result": [{"metric": {}, "value": [1, value]}]}}
        down = WATCHDOG.prometheus_witness(self.config, self.host_cfg, reply(series("0")))
        self.assertFalse(down.reachable)
        up = WATCHDOG.prometheus_witness(self.config, self.host_cfg, reply(series("1")))
        self.assertTrue(up.reachable)
        for bad in ({"status": "success", "data": {"result": []}},
                    {"status": "error", "error": "bad query"}):
            with self.assertRaises(WATCHDOG.WitnessError):
                WATCHDOG.prometheus_witness(self.config, self.host_cfg, reply(bad))
        def broken(url):
            raise OSError("connection refused")
        with self.assertRaises(WATCHDOG.WitnessError):
            WATCHDOG.prometheus_witness(self.config, self.host_cfg, broken)

    def test_ping_witness(self):
        commands = []
        def run(codes):
            def fake(argvs, timeout):
                commands.extend(argvs)
                return codes
            return fake
        two = self.config.hosts["spark-2"]
        silent = WATCHDOG.ping_witness(self.config, two, "nas", run([1, 1]))
        self.assertFalse(silent.reachable)
        self.assertEqual(
            commands[0],
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "witness",
             "ping", "-n", "-c", "2", "-W", "2", "198.51.100.2"],
        )
        self.assertTrue(WATCHDOG.ping_witness(self.config, two, "router", run([1, 0])).reachable)
        partly = WATCHDOG.ping_witness(self.config, two, "router", run([1, 2]))  # one address untestable
        self.assertFalse(partly.reachable)
        self.assertIn("untested", partly.detail)
        for codes in ([255, 255], [2, None]):
            with self.assertRaises(WATCHDOG.WitnessError):
                WATCHDOG.ping_witness(self.config, two, "nas", run(codes))

    def test_ask_witness_any_reach_vetoes_and_none_required(self):
        silent = WATCHDOG.WitnessResult(False, "silent")
        up = WATCHDOG.WitnessResult(True, "up")
        down = WATCHDOG.WitnessError("cannot ask")
        def pings(nas, router):
            by = {"nas": nas, "router": router}
            def fake(config, host_cfg, name):
                if isinstance(by[name], Exception):
                    raise by[name]
                return by[name]
            return fake
        cases = (
            (silent, silent, silent, False),
            (up, silent, silent, True),
            (silent, silent, up, True),
            (down, down, silent, False),     # the NAS gone: the router alone still confirms
            (down, down, up, True),
            (down, down, down, None),        # nobody: decided by the longer threshold
        )
        for prom, nas, router, reachable in cases:
            prom_patch = ({"side_effect": prom} if isinstance(prom, Exception) else {"return_value": prom})
            with (
                patch.object(WATCHDOG, "prometheus_witness", **prom_patch),
                patch.object(WATCHDOG, "ping_witness", side_effect=pings(nas, router)),
            ):
                result = WATCHDOG.ask_witness(self.config, "spark-3")
            self.assertEqual(result.reachable, reachable, (prom, nas, router))

    def test_maintenance_windows(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "maintenance.tsv"
            path.write_text(
                "# host|all\tfrom (local)\tto (local)\tnote\n"
                "spark-3\t2026-12-19 18:15\t2026-12-19 18:30\tcycle\n"
                "all\t2026-12-20 10:00\t2026-12-20 11:00\tdust\n",
                encoding="utf-8",
            )
            at = lambda text: WATCHDOG.datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()
            self.assertIn("cycle", WATCHDOG.open_maintenance_window(path, "spark-3", at("2026-12-19 18:20")))
            self.assertIsNone(WATCHDOG.open_maintenance_window(path, "spark-2", at("2026-12-19 18:20")))
            self.assertIsNone(WATCHDOG.open_maintenance_window(path, "spark-3", at("2026-12-19 18:31")))
            self.assertIn("dust", WATCHDOG.open_maintenance_window(path, "spark-2", at("2026-12-20 10:30")))
            path.write_text("spark-3\tyesterday\t2026-12-19 18:30\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                WATCHDOG.open_maintenance_window(path, "spark-3", 0)

    def test_live_validation_requires_powered_outlet(self):
        target = WATCHDOG.TARGET_BY_HOST["spark-3"]
        row = {"outlet": 3, "pdu_name": "Outlet3", "status": True, "power_watts": 75.0}
        self.assertEqual(WATCHDOG.validate_hung_live_outlet(target, [row], 5), 75.0)
        for bad in (dict(row, power_watts=5.0), dict(row, status=False),
                    dict(row, pdu_name="Outlet2")):
            with self.assertRaises(WATCHDOG.CycleCancelled):
                WATCHDOG.validate_hung_live_outlet(target, [bad], 5)
        # The down path's check still refuses a powered outlet.
        with self.assertRaises(WATCHDOG.CycleCancelled):
            WATCHDOG.validate_live_outlet(target, [row], 5)


class FakePdu:
    def __init__(self, power="75"):
        self.commands = []
        self.power = power

    def connect(self):
        pass

    def command(self, value):
        self.commands.append(value)
        if value == "oltsta show":
            return f"3 Outlet3              On     0.40    {self.power}\n"
        return "OK"

    def close(self):
        pass


class HungControlPathTest(unittest.TestCase):
    def setUp(self):
        self.settings = WATCHDOG.Settings()
        self.target = WATCHDOG.TARGET_BY_HOST["spark-3"]
        self.paths = {"wire": "198.51.100.3", "tailscale": "203.0.113.3"}
        self.attempts, self.successes = [], []

    def cycle(self, session, answering=(), host_ping=False, dry_run=False):
        with (
            patch.object(WATCHDOG, "answering_paths", return_value=list(answering)),
            patch.object(WATCHDOG, "ping_target", return_value=host_ping),
            patch.object(WATCHDOG.PDU, "PduSession", return_value=session),
            patch.object(WATCHDOG.PDU, "pdu_lock", return_value=nullcontext()),
        ):
            return WATCHDOG.cycle_hung_target(
                self.target, self.paths, self.settings, dry_run,
                lambda: self.attempts.append(True),
                lambda: self.successes.append(True),
            )

    def test_sends_status_then_the_allowlisted_reboot(self):
        session = FakePdu()
        with self.assertLogs(WATCHDOG.LOGGER, level="WARNING"):
            power = self.cycle(session)
        self.assertEqual(power, 75.0)
        self.assertEqual(session.commands, ["oltsta show", "oltctrl index 3 act reboot"])
        self.assertEqual((self.attempts, self.successes), ([True], [True]))

    def test_final_reping_answer_cancels_before_the_pdu(self):
        for answering, host_ping in ((["tailscale"], False), ([], True)):
            session = FakePdu()
            with self.assertRaises(WATCHDOG.CycleCancelled):
                self.cycle(session, answering=answering, host_ping=host_ping)
            self.assertEqual(session.commands, [])
        self.assertEqual(self.attempts, [])

    def test_low_live_power_cancels(self):
        session = FakePdu(power="2")
        with self.assertRaises(WATCHDOG.CycleCancelled):
            self.cycle(session)
        self.assertEqual(session.commands, ["oltsta show"])

    def test_dry_run_sends_no_pdu_command(self):
        session = FakePdu()
        with self.assertLogs(WATCHDOG.LOGGER, level="WARNING") as logs:
            self.cycle(session, dry_run=True)
        self.assertEqual(session.commands, ["oltsta show"])
        self.assertEqual(self.attempts, [])
        self.assertIn("DRY RUN hung", "\n".join(logs.output))


class RunHungCheckTest(unittest.TestCase):
    def setUp(self):
        with TemporaryDirectory() as tmp:
            self.config = WATCHDOG.load_hung_config(write_config(tmp, HUNG_FIXTURE))
        self.settings = WATCHDOG.Settings()
        self.state = WATCHDOG.WatchdogState()
        self.snapshot = WATCHDOG.Snapshot(True, 0, {"spark-3": HUNG_SAMPLE})
        self.target = WATCHDOG.TARGET_BY_HOST["spark-3"]

    def check(self, now, **patches):
        with (
            patch.object(WATCHDOG, "answering_paths", return_value=[]),
            patch.object(WATCHDOG, "open_maintenance_window", return_value=None),
            patch.object(WATCHDOG, "save_state"),
            patch.object(WATCHDOG, "notify") as notify,
            patch.object(WATCHDOG, "cycle_hung_target", return_value=75.0) as cycle,
            patch.object(WATCHDOG, "ask_witness", **patches),
            self.assertLogs(WATCHDOG.LOGGER, level="INFO"),
        ):
            WATCHDOG.run_hung_check(
                self.target, self.snapshot, False, self.state, self.settings,
                self.config, now, False, True,
            )
        return notify, cycle

    def test_cycles_and_notifies_after_the_window(self):
        now = 10_000.0
        while now < 10_900:
            _, cycle = self.check(now, return_value=SILENT)
            cycle.assert_not_called()
            now += 15
        notify, cycle = self.check(10_900, return_value=SILENT)
        cycle.assert_called_once()
        title, message = notify.call_args.args[1:3]
        self.assertIn("power-cycled outlet 3", title)
        self.assertIn("75 W", message)
        self.assertIn("15 min", message)
        self.assertIn("fake witness: silent", message)

    def test_blocked_episode_notifies_once(self):
        reachable = WATCHDOG.WitnessResult(True, "fake NAS ping answered")
        now, notices = 10_000.0, 0
        while now <= 10_000 + 1500:
            notify, cycle = self.check(now, return_value=reachable)
            cycle.assert_not_called()
            notices += notify.call_count
            now += 15
        self.assertEqual(notices, 1)

    def test_witness_crash_is_no_cycle(self):
        self.state.hung["spark-3"].since = 10_000
        self.state.hung["spark-3"].last_seen = 10_885
        notify, cycle = self.check(10_900, side_effect=WATCHDOG.WitnessError("ssh: timeout"))
        cycle.assert_not_called()
        self.assertIn("witness unavailable", notify.call_args.args[2])


if __name__ == "__main__":
    unittest.main()

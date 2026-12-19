#!/usr/bin/env python3
"""Recover powered-down or hung Spark nodes through two allowlisted PDU outlets.

Down path: ping fails and the outlet draws <= down_max_watts (powered off).
Hung path: every configured path from this host is silent for
unreachable_seconds while the outlet is on and draws MORE than down_max_watts,
and no independent witness reaches it either: the NAS Prometheus and ping from
other devices (ping_witnesses: NAS, router, HA VM). Any witness that reaches it
vetoes; one that cannot be asked abstains, so no single device is required; with
NO witness at all spark-1's own view decides after no_witness_seconds (45 min).
The hung path's addresses and witness command live in a private config file
(SPARK_WATCHDOG_HUNG_CONFIG, default ~/.config/spark-pdu-watchdog/hung.json);
without it the hung path is disabled (logged loudly) and the down path runs.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import math
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from types import ModuleType


LOGGER = logging.getLogger("spark-pdu-watchdog")


def load_pdu_module() -> ModuleType:
    path = Path(__file__).with_name("pdu-exporter.py")
    spec = importlib.util.spec_from_file_location("spark_watchdog_pdu", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load PDU support module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


PDU = load_pdu_module()


class SafetyError(RuntimeError):
    """A required watchdog safety invariant was not satisfied."""


class CycleCancelled(SafetyError):
    """A cycle candidate recovered or changed state during final validation."""


@dataclass(frozen=True)
class Target:
    host: str
    outlet: int
    pdu_name: str


# This is deliberately not configurable. Outlet control is limited in code to
# these two literal host/outlet/name triples.
TARGETS = (
    Target(host="spark-2", outlet=2, pdu_name="Outlet2"),
    Target(host="spark-3", outlet=3, pdu_name="Outlet3"),
)
TARGET_BY_HOST = {target.host: target for target in TARGETS}
ALLOWED_OUTLETS = frozenset({2, 3})
CYCLE_HISTORY_LIMIT = 1024


@dataclass(frozen=True)
class Settings:
    check_interval_seconds: float = 15.0
    startup_grace_seconds: float = 120.0
    failures_required: int = 8
    down_max_watts: float = 5.0
    metric_max_age_seconds: float = 30.0
    host_cycle_cooldown_seconds: float = 1800.0
    # An attempt is recorded before the reboot command is acknowledged, so a
    # session that drops mid-command leaves us unsure whether the outlet
    # actually cycled. We still record it (the command may have landed) but
    # retry far sooner — the full cooldown once cost spark-2 30 minutes of
    # downtime after 'PDU SSH session closed unexpectedly'.
    unconfirmed_cycle_cooldown_seconds: float = 120.0
    global_cycle_gap_seconds: float = 300.0
    ping_count: int = 2
    ping_timeout_seconds: int = 2


@dataclass
class HostState:
    failures: int = 0
    last_cycle: float = 0.0
    last_cycle_confirmed: bool = True
    cycle_history: list[float] = field(default_factory=list)
    # Attempt times of hung-path cycles (persisted; drives the hourly limit).
    hung_cycle_history: list[float] = field(default_factory=list)


@dataclass
class HungTrack:
    """In-memory only: a restart starts the unreachable clock again."""

    since: float | None = None
    last_seen: float = 0.0
    next_witness: float = 0.0
    notified: set[str] = field(default_factory=set)

    def reset(self) -> None:
        self.since = None
        self.last_seen = 0.0
        self.next_witness = 0.0
        self.notified = set()


@dataclass
class WatchdogState:
    hosts: dict[str, HostState] = field(
        default_factory=lambda: {target.host: HostState() for target in TARGETS}
    )
    last_any_cycle: float = 0.0
    hung: dict[str, HungTrack] = field(
        default_factory=lambda: {target.host: HungTrack() for target in TARGETS}
    )
    hung_disabled_logged_at: float = 0.0


@dataclass(frozen=True)
class OutletSample:
    outlet: int
    pdu_name: str
    status: int
    power_watts: float


@dataclass(frozen=True)
class Snapshot:
    up: bool
    last_success: float
    outlets: dict[str, OutletSample]


@dataclass(frozen=True)
class Decision:
    cycle: bool
    reason: str
    # Hung path: set when a host past the unreachable threshold is held back
    # (one ntfy per kind per episode).
    blocked_kind: str = ""


PROM_FILE = Path(
    os.environ.get(
        "PDU_PROM_FILE",
        os.path.expanduser("~/.local/share/node_exporter/textfile/pdu.prom"),
    )
)
STATE_FILE = Path(
    os.environ.get(
        "SPARK_WATCHDOG_STATE_FILE",
        os.path.expanduser("~/.local/state/spark-pdu-watchdog/state.json"),
    )
)
INHIBIT_FILE = Path(
    os.environ.get(
        "SPARK_WATCHDOG_INHIBIT_FILE",
        os.path.expanduser("~/.config/spark-pdu-watchdog.disabled"),
    )
)

NUMBER = r"[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?"
OUTLET_METRIC_RE = re.compile(
    rf"^pdu_outlet_(status|power_watts)\{{([^}}]+)\}}\s+({NUMBER})$"
)
LABEL_RE = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)="((?:\\.|[^"\\])*)"')


def load_settings() -> Settings:
    settings = Settings(
        check_interval_seconds=float(
            os.environ.get("SPARK_WATCHDOG_CHECK_INTERVAL", "15")
        ),
        startup_grace_seconds=float(
            os.environ.get("SPARK_WATCHDOG_STARTUP_GRACE", "120")
        ),
        failures_required=int(
            os.environ.get("SPARK_WATCHDOG_FAILURES_REQUIRED", "8")
        ),
        down_max_watts=float(
            os.environ.get("SPARK_WATCHDOG_DOWN_MAX_WATTS", "5")
        ),
        metric_max_age_seconds=float(
            os.environ.get("SPARK_WATCHDOG_METRIC_MAX_AGE", "30")
        ),
        host_cycle_cooldown_seconds=float(
            os.environ.get("SPARK_WATCHDOG_HOST_COOLDOWN", "1800")
        ),
        unconfirmed_cycle_cooldown_seconds=float(
            os.environ.get("SPARK_WATCHDOG_UNCONFIRMED_COOLDOWN", "120")
        ),
        global_cycle_gap_seconds=float(
            os.environ.get("SPARK_WATCHDOG_GLOBAL_GAP", "300")
        ),
        ping_count=int(os.environ.get("SPARK_WATCHDOG_PING_COUNT", "2")),
        ping_timeout_seconds=int(
            os.environ.get("SPARK_WATCHDOG_PING_TIMEOUT", "2")
        ),
    )
    positive_values = (
        settings.check_interval_seconds,
        settings.failures_required,
        settings.down_max_watts,
        settings.metric_max_age_seconds,
        settings.host_cycle_cooldown_seconds,
        settings.unconfirmed_cycle_cooldown_seconds,
        settings.global_cycle_gap_seconds,
        settings.ping_count,
        settings.ping_timeout_seconds,
    )
    if any(value <= 0 for value in positive_values):
        raise ValueError("watchdog timing, threshold, and count settings must be positive")
    if settings.startup_grace_seconds < 0:
        raise ValueError("watchdog startup grace must not be negative")
    return settings


def _scalar(text: str, metric: str) -> float:
    values = []
    prefix = metric + " "
    for line in text.splitlines():
        if line.startswith(prefix):
            values.append(float(line[len(prefix) :]))
    if len(values) != 1 or not math.isfinite(values[0]):
        raise SafetyError(f"expected exactly one finite {metric} sample")
    return values[0]


def _unescape_label(value: str) -> str:
    return value.replace(r"\n", "\n").replace(r'\"', '"').replace(r"\\", "\\")


def parse_snapshot(text: str) -> Snapshot:
    up = _scalar(text, "pdu_up") == 1.0
    last_success = _scalar(text, "pdu_last_success_unixtime_seconds")
    records: dict[str, dict[str, object]] = {}
    for line in text.splitlines():
        match = OUTLET_METRIC_RE.match(line)
        if not match:
            continue
        metric, raw_labels, raw_value = match.groups()
        labels = {
            key: _unescape_label(value) for key, value in LABEL_RE.findall(raw_labels)
        }
        host = labels.get("name")
        if host not in TARGET_BY_HOST:
            continue
        try:
            outlet = int(labels["outlet"])
            pdu_name = labels["pdu_name"]
            value = float(raw_value)
        except (KeyError, ValueError) as exc:
            raise SafetyError(f"invalid outlet labels for {host}") from exc
        if not math.isfinite(value):
            raise SafetyError(f"non-finite outlet metric for {host}")
        identity = (outlet, pdu_name)
        record = records.setdefault(host, {"identity": identity})
        if record["identity"] != identity or metric in record:
            raise SafetyError(f"conflicting outlet metrics for {host}")
        record[metric] = value

    outlets: dict[str, OutletSample] = {}
    for host, record in records.items():
        if "status" not in record or "power_watts" not in record:
            continue
        outlet, pdu_name = record["identity"]
        outlets[host] = OutletSample(
            outlet=int(outlet),
            pdu_name=str(pdu_name),
            status=int(float(record["status"])),
            power_watts=float(record["power_watts"]),
        )
    return Snapshot(up=up, last_success=last_success, outlets=outlets)


def snapshot_is_fresh(snapshot: Snapshot, now: float, max_age: float) -> bool:
    age = now - snapshot.last_success
    return snapshot.up and -5.0 <= age <= max_age


def normalize_cycle_history(raw: object) -> list[float]:
    if not isinstance(raw, list):
        return []
    timestamps = [
        float(value)
        for value in raw
        if isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) >= 0
    ]
    return sorted(timestamps)[-CYCLE_HISTORY_LIMIT:]


def load_state(path: Path = STATE_FILE) -> WatchdogState:
    state = WatchdogState()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return state
    try:
        state.last_any_cycle = max(0.0, float(raw.get("last_any_cycle", 0)))
        raw_hosts = raw.get("hosts", {})
        for target in TARGETS:
            raw_host = raw_hosts.get(target.host, {})
            state.hosts[target.host] = HostState(
                failures=max(0, int(raw_host.get("failures", 0))),
                last_cycle=max(0.0, float(raw_host.get("last_cycle", 0))),
                # Absent in v2 state: assume confirmed, so an upgrade never
                # shortens the cooldown for a cycle that did succeed.
                last_cycle_confirmed=bool(
                    raw_host.get("last_cycle_confirmed", True)
                ),
                cycle_history=normalize_cycle_history(
                    raw_host.get("cycle_history", [])
                ),
                hung_cycle_history=normalize_cycle_history(
                    raw_host.get("hung_cycle_history", [])
                ),
            )
    except (AttributeError, TypeError, ValueError):
        return WatchdogState()
    return state


def save_state(state: WatchdogState, path: Path = STATE_FILE) -> None:
    body = {
        "version": 2,
        "last_any_cycle": state.last_any_cycle,
        "hosts": {
            host: {
                "failures": host_state.failures,
                "last_cycle": host_state.last_cycle,
                "last_cycle_confirmed": host_state.last_cycle_confirmed,
                "cycle_history": normalize_cycle_history(
                    host_state.cycle_history
                ),
                "hung_cycle_history": normalize_cycle_history(
                    host_state.hung_cycle_history
                ),
            }
            for host, host_state in sorted(state.hosts.items())
            if host in TARGET_BY_HOST
        },
    }
    PDU.atomic_write(path, json.dumps(body, sort_keys=True, indent=2) + "\n")


def reset_failures(state: WatchdogState) -> None:
    for host_state in state.hosts.values():
        host_state.failures = 0
    for track in state.hung.values():
        track.reset()


def evaluate_target(
    target: Target,
    snapshot: Snapshot,
    ping_ok: bool,
    state: WatchdogState,
    settings: Settings,
    now: float,
    started_at: float,
) -> Decision:
    host_state = state.hosts[target.host]
    sample = snapshot.outlets.get(target.host)
    if ping_ok:
        host_state.failures = 0
        return Decision(False, "ping healthy")
    if sample is None:
        host_state.failures = 0
        return Decision(False, "missing outlet metrics")
    if sample.outlet != target.outlet or sample.pdu_name != target.pdu_name:
        host_state.failures = 0
        return Decision(False, "outlet identity mismatch")
    if sample.status != 1:
        host_state.failures = 0
        return Decision(False, "outlet is not reported on")
    if sample.power_watts < 0 or sample.power_watts > settings.down_max_watts:
        host_state.failures = 0
        return Decision(False, f"power draw {sample.power_watts:g}W is not down")

    cooldown = (
        settings.host_cycle_cooldown_seconds
        if host_state.last_cycle_confirmed
        else settings.unconfirmed_cycle_cooldown_seconds
    )
    if host_state.last_cycle and (now - host_state.last_cycle < cooldown):
        host_state.failures = 0
        return Decision(
            False,
            "host cycle cooldown" if host_state.last_cycle_confirmed
            else "unconfirmed cycle cooldown",
        )
    if state.last_any_cycle and (
        now - state.last_any_cycle < settings.global_cycle_gap_seconds
    ):
        host_state.failures = 0
        return Decision(False, "global cycle gap")

    host_state.failures += 1
    if now - started_at < settings.startup_grace_seconds:
        return Decision(False, "startup grace")
    if host_state.failures < settings.failures_required:
        return Decision(
            False,
            f"confirmation {host_state.failures}/{settings.failures_required}",
        )
    return Decision(True, "ping down and outlet at down-power threshold")


def ping_target(host: str, settings: Settings) -> bool:
    timeout = settings.ping_count * (settings.ping_timeout_seconds + 1)
    try:
        result = subprocess.run(
            [
                "ping",
                "-n",
                "-c",
                str(settings.ping_count),
                "-W",
                str(settings.ping_timeout_seconds),
                host,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def build_reboot_command(target: Target) -> str:
    if TARGET_BY_HOST.get(target.host) != target:
        raise SafetyError(f"target is not the canonical allowlisted target: {target}")
    if target.outlet not in ALLOWED_OUTLETS:
        raise SafetyError(f"outlet is not allowlisted: {target.outlet}")
    command = f"oltctrl index {target.outlet} act reboot"
    if not re.fullmatch(r"oltctrl index (2|3) act reboot", command):
        raise SafetyError(f"refusing unsafe PDU command: {command}")
    return command


def validate_live_outlet(
    target: Target,
    outlets: list[dict[str, object]],
    down_max_watts: float,
) -> float:
    matches = [row for row in outlets if int(row["outlet"]) == target.outlet]
    if len(matches) != 1:
        raise CycleCancelled(f"expected one live row for outlet {target.outlet}")
    row = matches[0]
    if str(row["pdu_name"]) != target.pdu_name:
        raise CycleCancelled(
            f"outlet {target.outlet} name changed from {target.pdu_name!r}"
        )
    if row["status"] is not True:
        raise CycleCancelled(f"outlet {target.outlet} is no longer on")
    power = float(row["power_watts"])
    if not math.isfinite(power) or power < 0 or power > down_max_watts:
        raise CycleCancelled(
            f"outlet {target.outlet} live power is {power:g}W, not down"
        )
    return power


def cycle_target(
    target: Target,
    settings: Settings,
    dry_run: bool,
    record_attempt: Callable[[], None],
    record_success: Callable[[], None],
) -> None:
    command = build_reboot_command(target)
    if ping_target(target.host, settings):
        raise CycleCancelled(f"{target.host} answered final confirmation ping")

    with PDU.pdu_lock():
        session = PDU.PduSession(PDU.HOST, PDU.AUTH_FILE)
        try:
            session.connect()
            outlets = PDU.parse_outlet_status(session.command("oltsta show"))
            live_power = validate_live_outlet(
                target, outlets, settings.down_max_watts
            )
            if dry_run:
                LOGGER.warning(
                    "DRY RUN host=%s live_power=%gW would_execute=%r",
                    target.host,
                    live_power,
                    command,
                )
                return
            record_attempt()
            response = session.command(command)
            if re.search(r"error|invalid|denied|failed", response, re.IGNORECASE):
                raise SafetyError(
                    f"PDU rejected reboot command for {target.host}: {response.strip()}"
                )
            record_success()
            LOGGER.warning(
                "CYCLED host=%s outlet=%d live_power=%gW command=%r",
                target.host,
                target.outlet,
                live_power,
                command,
            )
        finally:
            session.close()


# ---------------------------------------------------------------------------
# Hung path (powered but unreachable). Addresses are never in this public file.
# ---------------------------------------------------------------------------

HUNG_CONFIG_FILE = Path(
    os.environ.get(
        "SPARK_WATCHDOG_HUNG_CONFIG",
        os.path.expanduser("~/.config/spark-pdu-watchdog/hung.json"),
    )
)
ADDRESS_RE = re.compile(r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}|[A-Za-z0-9][A-Za-z0-9.-]*")
LABEL_NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
INSTANCE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*:[0-9]+")
SSH_ARG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.=_@:/-]*|-[A-Za-z]")
DISABLED_LOG_INTERVAL_SECONDS = 3600.0
HUNG_CONFIG_KEYS = frozenset({
    "_comment", "hosts", "ping_witnesses", "prometheus_url", "ntfy_url", "no_witness_seconds",
    "maintenance_file", "unreachable_seconds", "min_cycle_interval_seconds",
    "witness_retry_seconds", "max_observation_gap_seconds",
})
HUNG_HOST_KEYS = frozenset({"paths", "witness_addresses", "prometheus_instance"})


class WitnessError(RuntimeError):
    """The independent witness could not be asked; never read as 'hung'."""


@dataclass(frozen=True)
class HungHost:
    # label -> address, as pinged from this host (wire, RDMA, WiFi, Tailscale)
    paths: dict[str, str]
    # label -> address, as pinged from the witness host
    witness_addresses: dict[str, str]
    prometheus_instance: str


@dataclass(frozen=True)
class HungConfig:
    hosts: dict[str, HungHost]
    # name -> ssh argv ending in the witness host: independent vantage points (NAS, router, HA VM), so no single
    # one can block recovery (user, Dec 19)
    ping_witnesses: dict[str, tuple[str, ...]]
    prometheus_url: str
    ntfy_url: str
    maintenance_file: Path
    unreachable_seconds: float = 900.0
    min_cycle_interval_seconds: float = 3600.0
    witness_retry_seconds: float = 300.0
    # When NO witness can be asked at all, spark-1's own view (every path silent, outlet powered) decides alone,
    # but only after this much longer silence.
    no_witness_seconds: float = 2700.0
    # A longer gap between two observations (e.g. this host stalled) restarts
    # the unreachable clock, so "continuously" really means observed.
    max_observation_gap_seconds: float = 90.0


@dataclass(frozen=True)
class WitnessResult:
    # True: a witness reaches the host; False: >= 1 witness is silent and none reaches it;
    # None: no witness could be asked.
    reachable: bool | None
    detail: str


def _labelled_addresses(raw: object, what: str) -> dict[str, str]:
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"{what} must be a non-empty object of label -> address")
    out: dict[str, str] = {}
    for label, address in raw.items():
        if not isinstance(label, str) or not LABEL_NAME_RE.fullmatch(label):
            raise ValueError(f"{what}: bad label {label!r}")
        if not isinstance(address, str) or not ADDRESS_RE.fullmatch(address):
            raise ValueError(f"{what}: bad address for {label!r}")
        out[label] = address
    return out


def _positive(raw: dict, key: str, default: float) -> float:
    value = float(raw.get(key, default))
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{key} must be positive")
    return value


def load_hung_config(path: Path = HUNG_CONFIG_FILE) -> HungConfig:
    """Parse the private config; any problem raises (FileNotFoundError, ValueError)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("hung config must be a JSON object")
    unknown = set(raw) - HUNG_CONFIG_KEYS
    if unknown:  # a typo must not silently fall back to a default
        raise ValueError(f"unknown hung config keys: {sorted(unknown)}")
    raw_hosts = raw.get("hosts")
    if not isinstance(raw_hosts, dict) or not raw_hosts:
        raise ValueError("hung config needs a non-empty 'hosts' object")
    hosts: dict[str, HungHost] = {}
    for host, entry in raw_hosts.items():
        # Only the hard-coded targets: spark-1 (or anything else) is refused.
        if host not in TARGET_BY_HOST:
            raise ValueError(f"hung config names a host outside the allowlist: {host!r}")
        if not isinstance(entry, dict):
            raise ValueError(f"hung config entry for {host} must be an object")
        if set(entry) - HUNG_HOST_KEYS:
            raise ValueError(f"{host}: unknown keys {sorted(set(entry) - HUNG_HOST_KEYS)}")
        instance = entry.get("prometheus_instance")
        if not isinstance(instance, str) or not INSTANCE_RE.fullmatch(instance):
            raise ValueError(f"{host}: bad prometheus_instance")
        hosts[host] = HungHost(
            paths=_labelled_addresses(entry.get("paths"), f"{host}.paths"),
            witness_addresses=_labelled_addresses(
                entry.get("witness_addresses"), f"{host}.witness_addresses"
            ),
            prometheus_instance=instance,
        )
    witnesses = raw.get("ping_witnesses")
    if not isinstance(witnesses, dict) or not witnesses:
        raise ValueError("ping_witnesses must be a non-empty object of name -> ssh argv")
    for name, ssh in witnesses.items():
        if (
            not isinstance(name, str)
            or not LABEL_NAME_RE.fullmatch(name)
            or not isinstance(ssh, list)
            or len(ssh) < 2
            or ssh[0] != "ssh"
            or not all(isinstance(a, str) and SSH_ARG_RE.fullmatch(a) for a in ssh)
        ):
            raise ValueError(f"ping_witnesses[{name!r}] must be an ssh argv list ending in the witness host")
    urls = {}
    for key in ("prometheus_url", "ntfy_url"):
        value = raw.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"https?://\S+", value):
            raise ValueError(f"{key} must be an http(s) URL")
        urls[key] = value
    maintenance = raw.get("maintenance_file")
    if not isinstance(maintenance, str) or not os.path.isabs(maintenance):
        raise ValueError("maintenance_file must be an absolute path")
    config = HungConfig(
        hosts=hosts,
        ping_witnesses={name: tuple(ssh) for name, ssh in witnesses.items()},
        prometheus_url=urls["prometheus_url"],
        ntfy_url=urls["ntfy_url"],
        maintenance_file=Path(maintenance),
        unreachable_seconds=_positive(raw, "unreachable_seconds", 900),
        min_cycle_interval_seconds=_positive(raw, "min_cycle_interval_seconds", 3600),
        witness_retry_seconds=_positive(raw, "witness_retry_seconds", 300),
        no_witness_seconds=_positive(raw, "no_witness_seconds", 2700),
        max_observation_gap_seconds=_positive(raw, "max_observation_gap_seconds", 90),
    )
    return config


def open_maintenance_window(path: Path, host: str, now: float) -> str | None:
    """Return the note of a window open for host (or 'all') at now, else None.

    Format (tab-separated): host|all, from, to (local "YYYY-MM-DD HH:MM"), note.
    An unreadable file or a malformed line raises: the caller must not cycle.
    """
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) < 3:
            raise ValueError(f"{path}:{number}: expected host, from, to (tab-separated)")
        try:
            start = datetime.strptime(fields[1].strip(), "%Y-%m-%d %H:%M").timestamp()
            end = datetime.strptime(fields[2].strip(), "%Y-%m-%d %H:%M").timestamp()
        except ValueError as exc:
            raise ValueError(f"{path}:{number}: bad time: {exc}") from exc
        if fields[0].strip() in (host, "all") and start <= now <= end:
            note = fields[3].strip() if len(fields) > 3 else ""
            return f"{fields[1].strip()}-{fields[2].strip()} {note}".strip()
    return None


def run_parallel(argvs: Sequence[Sequence[str]], timeout: float) -> list[int | None]:
    """Run commands concurrently; exit code per command, None on timeout.

    A command that cannot be started raises OSError (never read as 'no answer').
    """
    procs = [
        subprocess.Popen(
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for argv in argvs
    ]
    deadline = time.monotonic() + timeout
    codes: list[int | None] = []
    for proc in procs:
        try:
            codes.append(proc.wait(timeout=max(0.1, deadline - time.monotonic())))
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            codes.append(None)
    return codes


def ping_argv(address: str, settings: Settings) -> list[str]:
    if not ADDRESS_RE.fullmatch(address):
        raise SafetyError(f"refusing to ping a malformed address: {address!r}")
    return [
        "ping", "-n", "-c", str(settings.ping_count),
        "-W", str(settings.ping_timeout_seconds), address,
    ]


def answering_paths(paths: dict[str, str], settings: Settings) -> list[str]:
    """Labels of the paths that answered a ping from this host.

    Exit 1 (no reply), 2 (e.g. network unreachable after the link dropped)
    and a ping that never exits all count as silent.
    """
    labels = list(paths)
    codes = run_parallel(
        [ping_argv(paths[label], settings) for label in labels],
        timeout=settings.ping_count * (settings.ping_timeout_seconds + 1) + 2,
    )
    return [label for label, code in zip(labels, codes) if code == 0]


def prometheus_witness(
    config: HungConfig, host_cfg: HungHost, fetch: Callable[[str], bytes] | None = None
) -> WitnessResult:
    """The NAS Prometheus: was the node exporter up at all over the window?"""
    window = int(math.ceil(config.unreachable_seconds))
    query = (
        f'max_over_time(up{{job="node",instance="{host_cfg.prometheus_instance}"}}'
        f"[{window}s])"
    )
    url = config.prometheus_url + "?" + urllib.parse.urlencode({"query": query})
    try:
        if fetch is None:
            with urllib.request.urlopen(url, timeout=10) as response:
                body = response.read()
        else:
            body = fetch(url)
        payload = json.loads(body)
        if payload.get("status") != "success":
            raise WitnessError(f"Prometheus status {payload.get('status')!r}")
        result = payload["data"]["result"]
    except WitnessError:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise WitnessError(f"Prometheus query failed: {exc}") from exc
    if len(result) != 1:
        raise WitnessError(f"Prometheus returned {len(result)} series for the node exporter")
    try:
        value = float(result[0]["value"][1])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise WitnessError(f"Prometheus returned a malformed sample: {exc}") from exc
    if not math.isfinite(value):
        raise WitnessError("Prometheus returned a non-finite sample")
    minutes = window / 60
    if value != 0:
        return WitnessResult(True, f"NAS Prometheus saw the node exporter up within {minutes:g} min")
    return WitnessResult(False, f"NAS Prometheus: node exporter down for {minutes:g} min")


def ping_witness(
    config: HungConfig,
    host_cfg: HungHost,
    name: str,
    run: Callable[[Sequence[Sequence[str]], float], list[int | None]] = run_parallel,
) -> WitnessResult:
    """Ping each witness address from witness `name` over ssh.

    ping exit 0 = reachable, 1 = no reply; anything else (ssh failure 255,
    ping error 2, timeout) = that address could not be tested. Silent needs at
    least one tested address; none tested means this witness could not be asked.
    """
    labels = list(host_cfg.witness_addresses)
    argvs = [
        [*config.ping_witnesses[name], *ping_argv(host_cfg.witness_addresses[label], Settings())]
        for label in labels
    ]
    codes = run(argvs, 30.0)
    reachable = [label for label, code in zip(labels, codes) if code == 0]
    if reachable:
        return WitnessResult(True, f"{name} ping answered on " + ", ".join(reachable))
    silent = [label for label, code in zip(labels, codes) if code == 1]
    broken = [f"{label}={code}" for label, code in zip(labels, codes) if code != 1]
    if not silent:
        raise WitnessError(f"{name} ping could not be asked: exit " + ", ".join(broken))
    untested = f" (untested: {', '.join(broken)})" if broken else ""
    return WitnessResult(False, f"{name} ping silent on " + ", ".join(silent) + untested)


def ask_witness(config: HungConfig, host: str) -> WitnessResult:
    """Every witness that can be asked must find the host silent; the first that reaches it wins.

    No single witness is required (user, Dec 19: an unreachable NAS must not stop
    recovery): one that cannot be asked abstains. None asked -> reachable None.
    """
    host_cfg = config.hosts[host]
    checks: list[tuple[str, Callable[[], WitnessResult]]] = [
        ("prometheus", lambda: prometheus_witness(config, host_cfg))
    ] + [
        (name, lambda name=name: ping_witness(config, host_cfg, name))
        for name in config.ping_witnesses
    ]
    silent, unavailable = [], []
    for name, check in checks:
        try:
            result = check()
        except (WitnessError, OSError, SafetyError) as exc:
            unavailable.append(f"{name}: {exc}")
            continue
        if result.reachable:
            return result
        silent.append(result.detail)
    if not silent:
        return WitnessResult(None, "no witness could be asked (" + "; ".join(unavailable) + ")")
    not_asked = f" [not asked: {'; '.join(unavailable)}]" if unavailable else ""
    return WitnessResult(False, "; ".join(silent) + not_asked)


def hung_precondition(
    target: Target, sample: OutletSample | None, down_max_watts: float
) -> str | None:
    """None if the outlet looks powered and on; else why the host is no candidate."""
    if sample is None:
        return "missing outlet metrics"
    if sample.outlet != target.outlet or sample.pdu_name != target.pdu_name:
        return "outlet identity mismatch"
    if sample.status != 1:
        return "outlet is not reported on"
    if not math.isfinite(sample.power_watts) or sample.power_watts <= down_max_watts:
        return f"power draw {sample.power_watts:g}W is not above the down threshold"
    return None


def decide_hung(
    target: Target,
    sample: OutletSample | None,
    paths_down: bool,
    state: WatchdogState,
    settings: Settings,
    config: HungConfig,
    now: float,
    witness: Callable[[str], WitnessResult],
    maintenance: Callable[[str, float], str | None],
) -> Decision:
    track = state.hung[target.host]
    if not paths_down:
        track.reset()
        return Decision(False, "a path answers")
    not_candidate = hung_precondition(target, sample, settings.down_max_watts)
    if not_candidate:
        track.reset()
        return Decision(False, not_candidate)

    if track.since is None or now - track.last_seen > config.max_observation_gap_seconds:
        track.reset()
        track.since = now
    track.last_seen = now
    elapsed = now - track.since
    if elapsed < config.unreachable_seconds:
        return Decision(
            False,
            f"unreachable {elapsed / 60:.1f}/{config.unreachable_seconds / 60:g} min",
        )

    host_state = state.hosts[target.host]
    hung_history = host_state.hung_cycle_history
    if hung_history and now - hung_history[-1] < config.min_cycle_interval_seconds:
        return Decision(False, "hung-cycle limit (one per host per hour)", "hourly-limit")
    cooldown = (
        settings.host_cycle_cooldown_seconds
        if host_state.last_cycle_confirmed
        else settings.unconfirmed_cycle_cooldown_seconds
    )
    if host_state.last_cycle and now - host_state.last_cycle < cooldown:
        return Decision(False, "host cycle cooldown", "cooldown")
    if state.last_any_cycle and now - state.last_any_cycle < settings.global_cycle_gap_seconds:
        return Decision(False, "global cycle gap", "global-gap")
    try:
        window = maintenance(target.host, now)
    except (OSError, ValueError) as exc:
        return Decision(False, f"cannot read maintenance windows: {exc}", "maintenance-error")
    if window is not None:
        return Decision(False, f"maintenance window open: {window}", "maintenance")

    if now < track.next_witness:
        return Decision(False, "waiting to ask the witness again")
    track.next_witness = now + config.witness_retry_seconds
    try:
        result = witness(target.host)
    except WitnessError as exc:
        return Decision(False, f"witness unavailable: {exc}", "witness-unavailable")
    except (OSError, SafetyError) as exc:
        return Decision(False, f"witness failed: {exc}", "witness-unavailable")
    if result.reachable:
        return Decision(False, f"witness reaches it: {result.detail}", "witness-reachable")
    if result.reachable is None:
        if elapsed < config.no_witness_seconds:
            return Decision(
                False,
                f"{result.detail}; cycling on spark-1's view alone after "
                f"{config.no_witness_seconds / 60:g} min",
                "witness-unavailable",
            )
        return Decision(
            True,
            f"no answer on any path for {elapsed / 60:.0f} min and {result.detail}: "
            "spark-1's own view decides",
        )
    return Decision(
        True,
        f"no answer on any path for {elapsed / 60:.0f} min; witnesses agree: {result.detail}",
    )


def validate_hung_live_outlet(
    target: Target,
    outlets: list[dict[str, object]],
    down_max_watts: float,
) -> float:
    """Live PDU check for the hung path: same outlet, on, drawing MORE than down."""
    matches = [row for row in outlets if int(row["outlet"]) == target.outlet]
    if len(matches) != 1:
        raise CycleCancelled(f"expected one live row for outlet {target.outlet}")
    row = matches[0]
    if str(row["pdu_name"]) != target.pdu_name:
        raise CycleCancelled(
            f"outlet {target.outlet} name changed from {target.pdu_name!r}"
        )
    if row["status"] is not True:
        raise CycleCancelled(f"outlet {target.outlet} is no longer on")
    power = float(row["power_watts"])
    if not math.isfinite(power) or power <= down_max_watts:
        raise CycleCancelled(
            f"outlet {target.outlet} live power is {power:g}W, not powered (down path's case)"
        )
    return power


def cycle_hung_target(
    target: Target,
    paths: dict[str, str],
    settings: Settings,
    dry_run: bool,
    record_attempt: Callable[[], None],
    record_success: Callable[[], None],
) -> float:
    """Power-cycle a hung target; returns the live power seen just before."""
    command = build_reboot_command(target)
    answered = answering_paths(paths, settings)
    if answered or ping_target(target.host, settings):
        raise CycleCancelled(
            f"{target.host} answered the final re-ping ({', '.join(answered) or 'host name'})"
        )
    with PDU.pdu_lock():
        session = PDU.PduSession(PDU.HOST, PDU.AUTH_FILE)
        try:
            session.connect()
            outlets = PDU.parse_outlet_status(session.command("oltsta show"))
            live_power = validate_hung_live_outlet(
                target, outlets, settings.down_max_watts
            )
            if dry_run:
                LOGGER.warning(
                    "DRY RUN hung host=%s live_power=%gW would_execute=%r",
                    target.host, live_power, command,
                )
                return live_power
            record_attempt()
            response = session.command(command)
            if re.search(r"error|invalid|denied|failed", response, re.IGNORECASE):
                raise SafetyError(
                    f"PDU rejected reboot command for {target.host}: {response.strip()}"
                )
            record_success()
            LOGGER.warning(
                "CYCLED HUNG host=%s outlet=%d live_power=%gW command=%r",
                target.host, target.outlet, live_power, command,
            )
            return live_power
        finally:
            session.close()


def notify(config: HungConfig, title: str, message: str, priority: str, dry_run: bool) -> None:
    """ntfy notice; a failure is logged as an error, never swallowed silently."""
    if dry_run:
        LOGGER.warning("DRY RUN ntfy title=%r message=%r", title, message)
        return
    request = urllib.request.Request(
        config.ntfy_url,
        data=message.encode("utf-8"),
        headers={"Title": title, "Priority": priority, "Tags": "electric_plug"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            response.read()
    except OSError as exc:
        LOGGER.error("ntfy notice failed (%s): %s", title, exc)


def run_hung_check(
    target: Target,
    snapshot: Snapshot,
    ping_ok: bool,
    state: WatchdogState,
    settings: Settings,
    config: HungConfig,
    now: float,
    dry_run: bool,
    verbose: bool,
) -> None:
    host_cfg = config.hosts.get(target.host)
    track = state.hung[target.host]
    if host_cfg is None:
        if verbose:
            LOGGER.info("hung check host=%s: not in the hung config", target.host)
        return
    paths_down = False
    if not ping_ok:
        try:
            paths_down = not answering_paths(host_cfg.paths, settings)
        except (OSError, SafetyError) as exc:
            track.reset()
            LOGGER.error("hung check host=%s: cannot ping its paths: %s", target.host, exc)
            return
    sample = snapshot.outlets.get(target.host)
    decision = decide_hung(
        target, sample, paths_down, state, settings, config, now,
        witness=lambda host: ask_witness(config, host),
        maintenance=lambda host, at: open_maintenance_window(
            config.maintenance_file, host, at
        ),
    )
    labels = ", ".join(host_cfg.paths)
    if track.since is not None:
        LOGGER.warning(
            "hung candidate host=%s power=%gW silent_paths=%s unreachable=%.1fmin cycle=%s reason=%s",
            target.host, sample.power_watts if sample else float("nan"), labels,
            (now - track.since) / 60, decision.cycle, decision.reason,
        )
    elif verbose:
        LOGGER.info("hung check host=%s: no cycle (%s)", target.host, decision.reason)
    if decision.blocked_kind and decision.blocked_kind not in track.notified:
        track.notified.add(decision.blocked_kind)
        notify(
            config,
            f"{target.host} hung recovery held back",
            f"{target.host} has answered on none of its paths ({labels}) for "
            f"{(now - (track.since or now)) / 60:.0f} min while powered "
            f"({sample.power_watts if sample else float('nan'):g} W); no power-cycle: "
            f"{decision.reason}",
            "high" if decision.blocked_kind != "witness-reachable" else "default",
            dry_run,
        )
    if not decision.cycle:
        return

    minutes = (now - (track.since or now)) / 60
    host_state = state.hosts[target.host]

    def record_attempt() -> None:
        attempted_at = time.time()
        host_state.hung_cycle_history.append(attempted_at)
        host_state.hung_cycle_history = normalize_cycle_history(
            host_state.hung_cycle_history
        )
        host_state.failures = 0
        host_state.last_cycle = attempted_at
        host_state.last_cycle_confirmed = False
        state.last_any_cycle = attempted_at
        save_state(state)

    def record_success() -> None:
        host_state.last_cycle_confirmed = True
        host_state.cycle_history.append(time.time())
        host_state.cycle_history = normalize_cycle_history(host_state.cycle_history)
        save_state(state)

    try:
        live_power = cycle_hung_target(
            target, host_cfg.paths, settings, dry_run, record_attempt, record_success
        )
    except CycleCancelled as exc:
        track.reset()
        LOGGER.warning("hung cycle cancelled for %s: %s", target.host, exc)
        notify(config, f"{target.host} hung cycle cancelled",
               f"{target.host}: cancelled at the final check: {exc}", "default", dry_run)
        return
    except (OSError, PDU.PduError, SafetyError, ValueError) as exc:
        LOGGER.error("hung cycle failed for %s: %s", target.host, exc)
        notify(config, f"{target.host} hung cycle FAILED",
               f"{target.host}: {decision.reason}; the PDU cycle failed: {exc}",
               "urgent", dry_run)
        return
    track.reset()
    notify(
        config,
        f"{target.host} hung: power-cycled outlet {target.outlet}"
        + (" (DRY RUN)" if dry_run else ""),
        f"{target.host} answered on none of {labels} for {minutes:.0f} min while the "
        f"outlet drew {live_power:g} W. {decision.reason}.",
        "high",
        dry_run,
    )


def run_check(
    state: WatchdogState,
    settings: Settings,
    started_at: float,
    dry_run: bool,
    hung_config: HungConfig | None = None,
    verbose: bool = False,
) -> None:
    if INHIBIT_FILE.exists():
        reset_failures(state)
        save_state(state)
        LOGGER.warning("watchdog inhibited by %s", INHIBIT_FILE)
        return

    now = time.time()
    try:
        snapshot = parse_snapshot(PROM_FILE.read_text(encoding="utf-8"))
    except (OSError, SafetyError, ValueError) as exc:
        reset_failures(state)
        save_state(state)
        LOGGER.warning("no action: cannot read safe PDU snapshot: %s", exc)
        return
    if not snapshot_is_fresh(snapshot, now, settings.metric_max_age_seconds):
        reset_failures(state)
        save_state(state)
        LOGGER.warning("no action: PDU metrics are down or stale")
        return

    if hung_config is None and (
        verbose or now - state.hung_disabled_logged_at >= DISABLED_LOG_INTERVAL_SECONDS
    ):
        state.hung_disabled_logged_at = now
        LOGGER.error("hung-spark detection is DISABLED (no valid %s)", HUNG_CONFIG_FILE)

    for target in TARGETS:
        ping_ok = ping_target(target.host, settings)
        decision = evaluate_target(
            target, snapshot, ping_ok, state, settings, now, started_at
        )
        if verbose:
            LOGGER.info(
                "down check host=%s ping=%s: %s",
                target.host, "up" if ping_ok else "down", decision.reason,
            )
        if not decision.cycle and hung_config is not None:
            try:
                run_hung_check(
                    target, snapshot, ping_ok, state, settings, hung_config,
                    now, dry_run, verbose,
                )
            except Exception:  # noqa: BLE001 - keep the down path alive, loudly
                state.hung[target.host].reset()
                LOGGER.exception("hung check crashed for %s (no cycle)", target.host)
        host_state = state.hosts[target.host]
        if host_state.failures:
            sample = snapshot.outlets.get(target.host)
            power = sample.power_watts if sample is not None else float("nan")
            LOGGER.warning(
                "candidate host=%s outlet=%d ping=down power=%gW failures=%d reason=%s",
                target.host,
                target.outlet,
                power,
                host_state.failures,
                decision.reason,
            )
        if not decision.cycle:
            continue

        def record_attempt(host_state: HostState = host_state) -> None:
            attempted_at = time.time()
            host_state.failures = 0
            host_state.last_cycle = attempted_at
            host_state.last_cycle_confirmed = False
            state.last_any_cycle = attempted_at
            save_state(state)

        def record_success(host_state: HostState = host_state) -> None:
            host_state.last_cycle_confirmed = True
            host_state.cycle_history.append(time.time())
            host_state.cycle_history = normalize_cycle_history(
                host_state.cycle_history
            )
            save_state(state)

        try:
            cycle_target(
                target, settings, dry_run, record_attempt, record_success
            )
        except CycleCancelled as exc:
            host_state.failures = 0
            LOGGER.warning("cycle cancelled for %s: %s", target.host, exc)
        except (OSError, PDU.PduError, SafetyError, ValueError) as exc:
            LOGGER.error("cycle failed for %s: %s", target.host, exc)
    save_state(state)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="perform one check")
    parser.add_argument(
        "--dry-run", action="store_true", help="validate but never send reboot commands"
    )
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        settings = load_settings()
    except ValueError as exc:
        LOGGER.error("invalid settings: %s", exc)
        return 2
    hung_config: HungConfig | None
    try:
        hung_config = load_hung_config()
    except (OSError, ValueError, TypeError) as exc:
        # The down path keeps running; run_check repeats this error hourly.
        hung_config = None
        LOGGER.error("hung-spark detection DISABLED: %s: %s", HUNG_CONFIG_FILE, exc)
    else:
        LOGGER.info(
            "hung-spark detection on for %s (after %gs unreachable)",
            ", ".join(sorted(hung_config.hosts)), hung_config.unreachable_seconds,
        )
    state = load_state()
    started_at = time.time()
    while True:
        check_started = time.monotonic()
        run_check(
            state, settings, started_at, args.dry_run, hung_config, verbose=args.once
        )
        if args.once:
            return 0
        remaining = settings.check_interval_seconds - (
            time.monotonic() - check_started
        )
        if remaining > 0:
            time.sleep(remaining)


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Read-only generator qualification from netbench v4 raw run evidence.

PASS concerns the average offered UDP rate of every flow, not loss-free delivery,
CPU headroom, packet pacing or a physical measurement beyond the ENA device.
No import of metrics.py: this module is also used by that module.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path


def number(value, name, minimum=0, positive=False):
    if isinstance(value, bool):
        raise ValueError(f"{name}: boolean is not a number")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{name}: missing or invalid number") from None
    if not math.isfinite(result) or result < minimum or (positive and result <= 0):
        raise ValueError(f"{name}: non-finite or out-of-range number")
    return result


def parse_rate(value):
    """iperf3 -b rate in decimal bits/s, without unsupported burst syntax."""
    match = re.fullmatch(r"\s*(\d+(?:\.\d*)?|\.\d+)\s*([kKmMgGtT]?)\s*", str(value))
    if not match:
        raise ValueError(f"Invalid UDP_RATE: {value!r}; use e.g. 200M or 0")
    rate = float(match[1]) * (1000 ** ("kmgt".find(match[2].lower()) + 1) if match[2] else 1)
    return number(rate, "UDP_RATE")


def _load(path):
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path.name}: {exc}") from None
    if not isinstance(value, dict):
        raise ValueError(f"{path.name}: expected JSON object")
    return value


def _midpoint(item):
    return (number(item.get("begin"), "snapshot begin") +
            number(item.get("end"), "snapshot end")) / 2


def _cpu_rows(text):
    rows = {}
    for line in text.splitlines():
        fields = line.split()
        if fields and re.fullmatch(r"cpu\d+", fields[0]):
            values = [int(v) for v in fields[1:]]
            if len(values) < 8:
                raise ValueError("Incomplete CPU counters")
            rows[fields[0]] = values[:8]  # guest times already in user/nice
    if not rows:
        raise ValueError("Missing per-CPU /proc/stat counters")
    return rows


def _cpu_pair(before, after, hz):
    elapsed = _midpoint(after) - _midpoint(before)
    if elapsed <= 0:
        raise ValueError("Invalid CPU snapshot timebase")
    a, b = _cpu_rows(before["text"]), _cpu_rows(after["text"])
    if a.keys() != b.keys():
        raise ValueError("CPU topology changed between snapshots")
    result = {}
    for name in sorted(a, key=lambda key: int(key[3:])):
        delta = [y - x for x, y in zip(a[name], b[name])]
        if any(v < 0 for v in delta):
            raise ValueError("CPU counters moved backwards")
        total_s = sum(delta) / hz
        busy_s = sum(delta[i] for i in (0, 1, 2, 5, 6)) / hz
        ratio = total_s / elapsed
        result[name] = dict(accounted_busy_pct=100 * busy_s / elapsed,
                            accounted_total_to_wall_ratio=ratio,
                            accounting_warning=abs(ratio - 1) > .10,
                            user_pct=100 * delta[0] / hz / elapsed,
                            system_pct=100 * delta[2] / hz / elapsed,
                            softirq_pct=100 * delta[6] / hz / elapsed,
                            steal_pct=100 * delta[7] / hz / elapsed)
    return dict(elapsed_s=elapsed, per_cpu=result)


def _command(snapshot, key):
    item = snapshot.get("commands", {}).get(key, {})
    if item.get("rc") != 0 or not isinstance(item.get("stdout"), str):
        raise ValueError(f"missing/failed generator {key} command")
    return item["stdout"]


def _stats(text):
    return {match[1].strip(): int(match[2]) for match in
            re.finditer(r"^\s*([^:\n]+):\s*(\d+)\s*$", text, re.M)}


def _qdisc(snapshot):
    value = json.loads(_command(snapshot, "qdisc"))
    if not isinstance(value, list):
        raise ValueError("qdisc JSON is not a list")
    return {f"{r.get('kind')}:{r.get('handle')}:{r.get('parent', 'root')}":
            number(r.get("drops"), "qdisc drops") for r in value if "drops" in r}


def _diagnostics(generator, warnings):
    result = dict(cpu_accounting_warning=None, cpu=None, sampled_cpu=None,
                  tx_queue_packets=None, active_tx_queues=None,
                  max_tx_queue_fraction=None, allowance_deltas=None,
                  qdisc_drop_deltas=None)
    before, after = generator.get("before", {}), generator.get("after", {})
    if not isinstance(before, dict) or not isinstance(after, dict):
        warnings.append("Generator before/after snapshot is malformed; diagnostics unavailable")
        return result
    if (before.get("boot_id") != after.get("boot_id") or
            before.get("interface") != after.get("interface")):
        warnings.append("Generator snapshot boot/interface identity changed; diagnostics unavailable")
        return result
    try:
        hz = number(before.get("hz"), "CLK_TCK", positive=True)
        if hz != after.get("hz"):
            raise ValueError("CLK_TCK changed between snapshots")
        cpu = _cpu_pair(before["files"]["procstat"], after["files"]["procstat"], hz)
        result["cpu"] = cpu
        result["cpu_accounting_warning"] = any(r["accounting_warning"] for r in cpu["per_cpu"].values())
        if result["cpu_accounting_warning"]:
            warnings.append("Generator /proc/stat accounting differs from wall time by >10%; this is not proof of CPU overload")
        samples = generator.get("cpu_samples", [])
        maxima, bad, intervals = {}, set(), 0
        for left, right in zip(samples, samples[1:]):
            # Only roughly one-second samples: never turn a tiny final sample
            # into an apparent CPU spike. Endpoint counters are separate.
            delta_s = _midpoint(right) - _midpoint(left)
            if not .5 <= delta_s <= 2.0:
                continue
            pair = _cpu_pair(left, right, hz)
            intervals += 1
            for name, row in pair["per_cpu"].items():
                maxima[name] = max(maxima.get(name, 0), row["accounted_busy_pct"])
                if row["accounting_warning"]:
                    bad.add(name)
        if intervals:
            result["sampled_cpu"] = dict(interval_count=intervals,
                max_accounted_busy_pct=maxima, accounting_warning_cpus=sorted(bad),
                interval_seconds_range=[.5, 2.0])
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        warnings.append(f"Generator CPU diagnostic incomplete: {exc}")
    try:
        a, b = _stats(_command(before, "ethtool")), _stats(_command(after, "ethtool"))
        queue_keys = sorted(k for k in a.keys() & b.keys() if re.fullmatch(r"queue_\d+_tx_cnt", k))
        queues = {re.search(r"\d+", k)[0]: b[k] - a[k] for k in queue_keys}
        if not queues or any(v < 0 for v in queues.values()):
            raise ValueError("missing/reset ENA TX queue counters")
        result["tx_queue_packets"] = queues
        result["active_tx_queues"] = sorted((k for k, v in queues.items() if v > 0), key=int)
        total = sum(queues.values())
        result["max_tx_queue_fraction"] = max(queues.values()) / total if total else None
        # Queue totals include control/other traffic. They do not identify
        # which individual flow used a queue, and are not delivery proof.
        keys = ["pps_allowance_exceeded", "bw_out_allowance_exceeded", "bw_in_allowance_exceeded",
                "conntrack_allowance_exceeded", "linklocal_allowance_exceeded"]
        result["allowance_deltas"] = {k: b[k] - a[k] if k in a and k in b else None for k in keys}
        for key, delta in result["allowance_deltas"].items():
            if delta is not None and delta != 0:
                warnings.append(f"Generator {key} delta={delta}" + (" (counter reset)" if delta < 0 else ""))
    except (ValueError, TypeError) as exc:
        warnings.append(f"Generator ENA diagnostic incomplete: {exc}")
    try:
        a, b = _qdisc(before), _qdisc(after)
        result["qdisc_drop_deltas"] = {k: b[k] - a[k] for k in a.keys() & b.keys()}
        for key, delta in result["qdisc_drop_deltas"].items():
            if delta:
                warnings.append(f"Generator qdisc {key} drops delta={delta}")
    except (ValueError, KeyError, TypeError) as exc:
        warnings.append(f"Generator qdisc diagnostic incomplete: {exc}")
    return result


def _check_tuple(value, expected, meta, server):
    start = value.get("start", {})
    connected = start.get("connected", [])
    local_port = expected["dst_port"] if server else expected["src_port"]
    remote_port = expected["src_port"] if server else expected["dst_port"]
    local_ip = meta.get("dut_ip") if server else meta.get("gen_ip")
    remote_ip = meta.get("gen_ip") if server else meta.get("dut_ip")
    if not local_ip or not remote_ip:
        raise ValueError("missing expected generator/DUT address")
    if len(connected) != 1 or not any(
        c.get("local_port") == local_port and c.get("remote_port") == remote_port
        and c.get("local_host") == local_ip and c.get("remote_host") == remote_ip for c in connected
    ):
        raise ValueError("actual data tuple differs from expected flow")
    test = start.get("test_start", {})
    if (str(test.get("protocol", "")).lower() != str(meta["protocol"]).lower()
            or test.get("num_streams") != 1 or test.get("reverse", 0) != 0
            or test.get("bidir", 0) != 0 or test.get("omit") != 0):
        raise ValueError("protocol/direction/stream count differs from expected flow")
    if number(test.get("duration"), "iperf requested duration", positive=True) != float(meta["duration"]):
        raise ValueError("iperf requested duration differs from metadata")
    if str(meta["protocol"]).lower() == "udp" and test.get("blksize") != meta.get("config", {}).get("UDP_LENGTH"):
        raise ValueError("UDP payload size differs from metadata")


def _intervals(client, target, tolerance):
    rates = []
    for interval in client.get("intervals", []):
        value = interval.get("sum", {})
        if value.get("omitted") or value.get("sender") is not True:
            continue
        try:
            seconds = number(value.get("seconds"), "interval seconds", positive=True)
            count = number(value.get("bytes"), "interval bytes")
            if .5 <= seconds <= 2:
                rates.append(count * 8 / seconds / 1e9)
        except (ValueError, TypeError, AttributeError):
            continue
    return dict(sender_interval_count=len(rates),
                sender_interval_min_gbps=min(rates) if rates else None,
                sender_interval_max_gbps=max(rates) if rates else None,
                sender_intervals_outside_tolerance=(sum(abs(r * 1e9 / target - 1) > tolerance / 100
                                                       for r in rates) if target else None))


def assess(run_dir, tolerance_pct=None):
    """Return diagnostics; never execute commands or mutate run evidence."""
    run = Path(run_dir)
    result = dict(schema="generator-qualification-v1", run_dir=str(run),
                  load_status="FAIL", evidence_status="INVALID", protocol=None,
                  tolerance_pct=None, sender_gbps=None, target_gbps=None,
                  min_rate_ratio=None, max_iperf_cpu_pct=None,
                  errors=[], warnings=[], flows=[], generator={})
    errors, warnings = result["errors"], result["warnings"]
    try:
        meta, generator = _load(run / "meta.json"), _load(run / "generator.json")
        protocol = str(meta.get("protocol", "")).lower()
        if protocol not in ("tcp", "udp"):
            raise ValueError("missing/unsupported protocol")
        result["protocol"] = protocol
        config = meta.get("config", {})
        tolerance = number(config.get("UDP_RATE_TOLERANCE_PCT", 2) if tolerance_pct is None else tolerance_pct,
                           "UDP_RATE_TOLERANCE_PCT")
        if tolerance > 25:
            raise ValueError("UDP_RATE_TOLERANCE_PCT must be between 0 and 25")
        result["tolerance_pct"] = tolerance
        target = parse_rate(config.get("UDP_RATE")) if protocol == "udp" else None
        duration = number(meta.get("duration"), "requested duration", positive=True)
        expected_flows = meta.get("flows")
        if not isinstance(expected_flows, list) or not expected_flows:
            raise ValueError("missing expected flows")
        ids = [flow.get("id") for flow in expected_flows]
        if any(type(i) is not int or i < 0 for i in ids) or len(ids) != len(set(ids)):
            raise ValueError("invalid/duplicate expected flow IDs")
        if meta.get("streams") != len(expected_flows):
            raise ValueError("expected stream count differs from flow count")
        actual_flows = generator.get("flows", [])
        actual_ids = [f.get("flow", {}).get("id") for f in actual_flows]
        if sorted(actual_ids) != sorted(ids):
            raise ValueError("generator flow IDs/count differ from expected flows")
        actual_by_id = {f["flow"]["id"]: f for f in actual_flows}
        if generator.get("event") != "result":
            raise ValueError("generator result is incomplete")
        before, after = generator.get("before", {}), generator.get("after", {})
        if not isinstance(before, dict) or not isinstance(after, dict):
            raise ValueError("missing/malformed generator before/after snapshots")
        for identity in ("boot_id", "interface"):
            if not all(isinstance(s.get(identity), str) and s[identity].strip() for s in (before, after)):
                raise ValueError(f"missing generator {identity} identity")
            if before[identity] != after[identity]:
                raise ValueError(f"generator {identity} changed between snapshots")
        result["target_gbps"] = target * len(ids) / 1e9 if target else None
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        errors.append(str(exc))
        return result

    for flow in expected_flows:
        fid = flow["id"]
        row = dict(id=fid, gen_cpu=flow.get("gen_cpu"), sender_gbps=None, sender_bytes=None,
                   sender_s=None, target_gbps=target / 1e9 if target else None,
                   rate_ratio=None, rate_error_pct=None, client_cpu_pct=None,
                   client_cpu_near_saturation=False, load_status="FAIL", errors=[])
        result["flows"].append(row)
        try:
            raw = actual_by_id[fid]
            if type(flow.get("gen_cpu")) is not int or flow["gen_cpu"] < 0:
                raise ValueError("invalid expected generator CPU")
            if any(type(flow.get(key)) is not int or not 1 <= flow[key] <= 65535
                   for key in ("src_port", "dst_port")):
                raise ValueError("invalid expected data ports")
            if raw.get("rc") != 0:
                raise ValueError(f"generator process rc={raw.get('rc')}")
            for field in ("src_port", "dst_port", "gen_cpu"):
                if raw["flow"].get(field) != flow.get(field):
                    raise ValueError(f"generator {field} differs from expected flow")
            client, server = _load(run / f"client-{fid}.json"), _load(run / f"server-{fid}.json")
            # Verify the extracted client JSON is the saved generator output.
            if json.loads(raw.get("stdout", "")) != client:
                raise ValueError("client JSON differs from saved generator stdout")
            for who, value in (("client", client), ("server", server)):
                if value.get("error") or not isinstance(value.get("end"), dict):
                    raise ValueError(f"{who} incomplete/failed: {value.get('error')}")
                _check_tuple(value, flow, meta, who == "server")
            cookie = client["start"].get("cookie")
            if not isinstance(cookie, str) or not cookie or cookie != server["start"].get("cookie"):
                raise ValueError("missing/mismatched client/server test cookie")
            sender = client["end"].get("sum_sent")
            if not isinstance(sender, dict) or sender.get("sender") is not True:
                raise ValueError("missing explicit sender final result")
            seconds = number(sender.get("seconds"), "sender duration", positive=True)
            count = number(sender.get("bytes"), "sender bytes", positive=True)
            if seconds < .85 * duration:
                raise ValueError(f"short sender duration {seconds:g}s <85% of {duration:g}s")
            if seconds > 1.15 * duration:
                raise ValueError(f"long sender duration {seconds:g}s >115% of {duration:g}s")
            rx = server["end"].get("sum_received", {})
            rx_seconds = number(rx.get("seconds"), "receiver duration", positive=True)
            if rx_seconds < .85 * duration:
                raise ValueError("short receiver duration <85% of requested duration")
            if rx_seconds > 1.15 * duration:
                raise ValueError("long receiver duration >115% of requested duration")
            echoed_rx = client["end"].get("sum_received", {})
            rx_fields = ["bytes", "seconds"] + (["packets", "lost_packets"] if protocol == "udp" else [])
            for field in rx_fields:
                if number(rx.get(field), f"receiver {field}") != number(echoed_rx.get(field), f"echoed receiver {field}"):
                    raise ValueError(f"client/server receiver {field} results differ")
            row.update(sender_s=seconds, sender_bytes=count, sender_gbps=count * 8 / seconds / 1e9)
            if target:
                reported_target = client["start"].get("test_start", {}).get("target_bitrate")
                if number(reported_target, "client target bitrate") != target:
                    raise ValueError("client target bitrate differs from requested UDP_RATE")
                ratio = count * 8 / seconds / target
                row.update(rate_ratio=ratio, rate_error_pct=(ratio - 1) * 100)
                if not 1 - tolerance / 100 - 1e-12 <= ratio <= 1 + tolerance / 100 + 1e-12:
                    row["errors"].append(f"sender rate {ratio * 100:.3f}% of target outside ±{tolerance:g}%")
            else:
                # TCP and explicit UDP_RATE=0 have no fixed rate to qualify.
                row["load_status"] = "UNRATED"
            cpu = client["end"].get("cpu_utilization_percent", {}).get("host_total")
            try:
                row["client_cpu_pct"] = number(cpu, "iperf host CPU")
                row["client_cpu_near_saturation"] = row["client_cpu_pct"] >= 95
                if row["client_cpu_near_saturation"]:
                    warnings.append(f"Flow {fid}: iperf host CPU {row['client_cpu_pct']:.1f}% (>=95%; diagnostic only)")
            except ValueError:
                warnings.append(f"Flow {fid}: iperf CPU measurement unavailable")
            if not row["errors"] and target:
                row["load_status"] = "PASS"
            try:
                row.update(_intervals(client, target, tolerance))
            except (TypeError, AttributeError):
                warnings.append(f"Flow {fid}: interval diagnostics unavailable")
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            row["errors"].append(str(exc))
        errors.extend(f"Flow {fid}: {e}" for e in row["errors"])

    rows = result["flows"]
    values = [r["sender_gbps"] for r in rows]
    if all(v is not None for v in values):
        result["sender_gbps"] = sum(values)
    ratios = [r["rate_ratio"] for r in rows if r["rate_ratio"] is not None]
    cpus = [r["client_cpu_pct"] for r in rows if r["client_cpu_pct"] is not None]
    result["min_rate_ratio"] = min(ratios) if ratios else None
    result["max_iperf_cpu_pct"] = max(cpus) if cpus else None
    result["generator"] = _diagnostics(generator, warnings)
    # Rate mismatch is still valid evidence of under-/over-generation.
    result["evidence_status"] = "INVALID" if any(
        not e.startswith("sender rate ") for r in rows for e in r["errors"]) else "VALID"
    result["load_status"] = "FAIL" if errors else ("PASS" if target else "UNRATED")
    return result


def discover_runs(path):
    path = Path(path)
    if (path / "meta.json").is_file():
        return [path]
    return sorted(p.parent for p in path.rglob("meta.json")
                  if re.fullmatch(r"run-\d+", p.parent.name))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="run, session, or results directory")
    parser.add_argument("--tolerance-pct", type=float, help="override recorded tolerance (default 2%%)")
    parser.add_argument("--json-output", type=Path, help="new JSON file outside supplied evidence directory; never overwritten")
    args = parser.parse_args(argv)
    runs = discover_runs(args.path)
    if not runs:
        parser.error("no run meta.json found")
    reports = [assess(run, args.tolerance_pct) for run in runs]
    for report in reports:
        tx, target = report["sender_gbps"], report["target_gbps"]
        print(f"{report['load_status']:7} {report['run_dir']} sender={tx!s} Gbit/s target={target!s} Gbit/s")
        for error in report["errors"]:
            print(f"  ERROR: {error}")
        for warning in report["warnings"]:
            print(f"  WARNING: {warning}")
    if args.json_output:
        evidence_root = args.path.resolve()
        output = args.json_output.resolve()
        if output == evidence_root or evidence_root in output.parents:
            parser.error("JSON output must be outside supplied evidence directory")
        try:
            with args.json_output.open("x") as stream:
                json.dump(reports, stream, indent=2, allow_nan=False)
                stream.write("\n")
        except OSError as exc:
            parser.error(str(exc))
    return 1 if any(r["load_status"] == "FAIL" for r in reports) else 0


if __name__ == "__main__":
    raise SystemExit(main())

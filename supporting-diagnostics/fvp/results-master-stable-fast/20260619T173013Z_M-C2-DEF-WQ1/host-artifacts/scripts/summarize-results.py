#!/usr/bin/env python3
"""Regenerate wakeup-report/results/summary.csv and summary.md."""

from __future__ import annotations

import argparse
import csv
import json
import statistics
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RESULTS = SCRIPT_DIR / "results"
DEFAULT_SCHEMA = SCRIPT_DIR / "RESULTS_SCHEMA.csv"


def load_schema(path: Path) -> list[str]:
    with path.open(newline="") as f:
        return next(csv.reader(f))


def median(values: list[float]) -> str:
    vals = [v for v in values if v is not None]
    if not vals:
        return ""
    return f"{statistics.median(vals):.3f}"


def fmt(value) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def percentile(block: dict, pct: str) -> float | None:
    percentiles = block.get("percentile") or {}
    if not percentiles:
        return None
    wanted = float(pct)
    for key, value in percentiles.items():
        try:
            if abs(float(key) - wanted) < 0.0001:
                return float(value)
        except ValueError:
            continue
    return None


def clat_us(read: dict, key: str) -> float | None:
    if "clat_ns" in read:
        block = read["clat_ns"]
        if key == "mean":
            return float(block.get("mean", 0.0)) / 1000.0
        value = percentile(block, key)
        return value / 1000.0 if value is not None else None
    if "clat_us" in read:
        block = read["clat_us"]
        if key == "mean":
            return float(block.get("mean", 0.0))
        return percentile(block, key)
    return None


def parse_fio_json(path: Path) -> dict[str, float]:
    try:
        data = json.loads(path.read_text())
    except Exception:
        return {}
    jobs = data.get("jobs") or []
    if not jobs:
        return {}

    iops = 0.0
    bw_mib_s = 0.0
    ios_total = 0
    means = []
    p50s = []
    p99s = []
    p999s = []

    for job in jobs:
        read = job.get("read") or {}
        iops += float(read.get("iops") or 0.0)
        if "bw_bytes" in read:
            bw_mib_s += float(read.get("bw_bytes") or 0.0) / 1024.0 / 1024.0
        else:
            bw_mib_s += float(read.get("bw") or 0.0) / 1024.0
        ios_total += int(read.get("total_ios") or read.get("io_bytes", 0) // 4096)
        for target, bucket in (("mean", means), ("50", p50s), ("99", p99s), ("99.9", p999s)):
            value = clat_us(read, target)
            if value is not None:
                bucket.append(value)

    return {
        "iops": iops,
        "bw_mib_s": bw_mib_s,
        "ios_total": ios_total,
        "clat_mean_us": statistics.mean(means) if means else None,
        "clat_p50_us": statistics.mean(p50s) if p50s else None,
        "clat_p99_us": statistics.mean(p99s) if p99s else None,
        "clat_p999_us": statistics.mean(p999s) if p999s else None,
    }


def parse_perfc_delta(path: Path) -> dict[str, int]:
    if not path.exists():
        return {}
    out = {}
    try:
        rows = csv.DictReader(path.open())
        for row in rows:
            name = (row.get("counter") or "").lower()
            try:
                delta = int(row.get("delta") or 0)
            except ValueError:
                continue
            if "lpi" in name and "trap" in name:
                out["lpi_traps_delta"] = out.get("lpi_traps_delta", 0) + delta
            if "doorbell" in name:
                out["doorbells_delta"] = out.get("doorbells_delta", 0) + delta
            if "inject" in name and "blocked" in name:
                out["inject_blocked_delta"] = out.get("inject_blocked_delta", 0) + delta
            if "inject" in name and "running" in name:
                out["inject_running_delta"] = out.get("inject_running_delta", 0) + delta
            if "inject" in name and "runnable" in name:
                out["inject_runnable_delta"] = out.get("inject_runnable_delta", 0) + delta
            if "wfi" in name and "pending" in name:
                out["wfi_pending_irq_delta"] = out.get("wfi_pending_irq_delta", 0) + delta
            elif "wfi" in name:
                out["wfi_delta"] = out.get("wfi_delta", 0) + delta
            if "kick" in name and "sample" in name:
                out["kick_sched_samples_delta"] = out.get("kick_sched_samples_delta", 0) + delta
            if "kick" in name and ("total" in name or "sum" in name):
                out["kick_sched_total_us_delta"] = out.get("kick_sched_total_us_delta", 0) + delta
            if "kick" in name and "max" in name:
                out["kick_sched_max_us"] = max(out.get("kick_sched_max_us", 0), delta)
            if "10" in name and "ms" in name:
                out["kick_sched_ge_10ms_delta"] = out.get("kick_sched_ge_10ms_delta", 0) + delta
    except Exception:
        return {}
    return out


def parse_irq_delta(path: Path) -> int | None:
    if not path.exists():
        return None
    try:
        rows = csv.DictReader(path.open())
        return sum(int(row.get("delta") or 0) for row in rows)
    except Exception:
        return None


def load_metadata(run_dir: Path) -> dict:
    path = run_dir / "metadata.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}


def summarize_run(run_dir: Path, fields: list[str]) -> dict[str, str]:
    md = load_metadata(run_dir)
    row = {field: "" for field in fields}

    aliases = {
        "runtime_s": ["runtime_s", "runtime"],
        "ramp_s": ["ramp_s", "ramp_time"],
        "fio_device": ["fio_device"],
        "fio_engine": ["fio_engine"],
        "xen_sha": ["xen_sha"],
        "linux_sha": ["linux_sha"],
        "sched_ratelimit_us": ["sched_ratelimit_us"],
    }

    for field in fields:
        keys = aliases.get(field, [field])
        for key in keys:
            if key in md and md[key] not in (None, ""):
                row[field] = fmt(md[key])
                break

    status_file = run_dir / "status.txt"
    if status_file.exists():
        row["status"] = status_file.read_text(errors="ignore").strip().splitlines()[0]

    fio_paths = sorted(run_dir.glob("fio.repeat*.json"))
    if not fio_paths and (run_dir / "fio.json").exists():
        fio_paths = [run_dir / "fio.json"]
    fio = [parse_fio_json(path) for path in fio_paths]
    fio = [item for item in fio if item]
    if fio:
        iops = [item["iops"] for item in fio]
        row["iops_median"] = median(iops)
        row["iops_min"] = fmt(min(iops))
        row["iops_max"] = fmt(max(iops))
        row["bw_mib_s_median"] = median([item["bw_mib_s"] for item in fio])
        row["clat_mean_us_median"] = median([item.get("clat_mean_us") for item in fio])
        row["clat_p50_us_median"] = median([item.get("clat_p50_us") for item in fio])
        row["clat_p99_us_median"] = median([item.get("clat_p99_us") for item in fio])
        row["clat_p999_us_median"] = median([item.get("clat_p999_us") for item in fio])
        row["ios_total"] = fmt(sum(item.get("ios_total", 0) for item in fio))

    irq_total = parse_irq_delta(run_dir / "interrupts-delta.txt")
    if irq_total is not None:
        row["irq_delta_total"] = fmt(irq_total)

    counters = parse_perfc_delta(run_dir / "perfc-delta.txt")
    for key, value in counters.items():
        if key in row:
            row[key] = fmt(value)
    samples = counters.get("kick_sched_samples_delta")
    total = counters.get("kick_sched_total_us_delta")
    if samples and total:
        row["kick_sched_avg_us"] = fmt(total / samples)

    notes = []
    if (run_dir / "perfc-delta.txt").exists() and "UNAVAILABLE" in (run_dir / "perfc-delta.txt").read_text(errors="ignore")[:128]:
        notes.append("perfc unavailable")
    if not fio:
        notes.append("fio json unavailable")
    existing_notes = row.get("notes") or md.get("notes") or ""
    row["notes"] = "; ".join([x for x in [existing_notes, *notes] if x])
    return row


def write_markdown(rows: list[dict[str, str]], path: Path) -> None:
    cols = ["test_id", "status", "scheduler", "sched_ratelimit_us", "workload", "iops_median", "clat_p99_us_median", "kick_sched_avg_us", "kick_sched_max_us", "notes"]
    lines = ["# Wakeup Finding Summary", "", "| " + " | ".join(cols) + " |", "| " + " | ".join(["---"] * len(cols)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join((row.get(col) or "").replace("|", "\\|") for col in cols) + " |")
    path.write_text("\n".join(lines) + "\n")


def row_for(rows: list[dict[str, str]], test_id: str) -> dict[str, str]:
    for row in rows:
        if row.get("test_id") == test_id:
            return row
    return {}


def value(row: dict[str, str], key: str, fallback: str = "[not collected]") -> str:
    item = row.get(key)
    return item if item not in (None, "") else fallback


def short_result(row: dict[str, str]) -> str:
    if not row:
        return "[not collected]"
    parts = []
    if row.get("iops_median"):
        parts.append(f"{float(row['iops_median']):.0f} IOPS")
    if row.get("kick_sched_avg_us"):
        parts.append(f"{float(row['kick_sched_avg_us']):.0f} us kick-to-schedule avg")
    if row.get("kick_sched_max_us"):
        parts.append(f"{float(row['kick_sched_max_us']):.0f} us max")
    if not parts:
        parts.append(value(row, "status"))
    return ", ".join(parts)


def write_matrix_message(rows: list[dict[str, str]], path: Path) -> None:
    c2_default = row_for(rows, "M-C2-DEF-WQ1")
    c2_zero = row_for(rows, "M-C2-0-WQ1")
    rtds = row_for(rows, "M-RTDS-WQ1")
    c2_100 = row_for(rows, "M-C2-100-WQ1")
    master_only = all(
        row.get("xen_ref") == "master" and row.get("gic_mode") == "gicv3"
        for row in rows
        if row.get("test_id")
    )

    lines = [
        "Hi,",
        "",
        "While running a specific wakeup-heavy test, I noticed an interesting",
        "scheduler behavior.",
        "",
        "The test setup is:",
        "",
        "- 1 physical CPU",
        "- 2 Dom0 vCPUs",
        "- fio pinned to vCPU1",
        "- CPU stress pinned to vCPU0",
        "- 4 KiB random read",
        "- iodepth=1",
        "- Credit2 scheduler",
        "",
        "With the default Credit2 settings, an I/O completion wakes the blocked vCPU,",
        "but the vCPU runs again only after about 9-10 ms in the runs checked so far.",
        "Since the workload has only one I/O in flight, this limits throughput to roughly",
        "one I/O per scheduler delay.",
        "",
        "The scheduler comparison from the attached runs is:",
        "",
        f"- Credit2 default: {short_result(c2_default)}",
        f"- Credit2 with `sched_ratelimit_us=0`: {short_result(c2_zero)}",
        f"- RTDS: {short_result(rtds)}",
        f"- Credit2 with `sched_ratelimit_us=100`: {short_result(c2_100)}",
        "",
        *(
            [
                "All runs in this bundle are clean Xen master / GICv3 FVP rows.",
            ]
            if master_only
            else [
                "The matrix also includes clean Xen master/GICv3 rows so that the",
                "observation can be separated from non-master paths.",
            ]
        ),
        "",
        "The attached bundle includes the exact launch environment, Dom0 collection",
        "environment, benchmark scripts, Xen/Linux configs or config references, UART logs,",
        "fio JSON, interrupt snapshots, optional perfc snapshots, and generated summary.csv.",
        "",
        "At this point I do not know whether this is expected Credit2 behavior for this",
        "specific 1-pCPU / 2-vCPU overcommit setup, or whether there is something worth",
        "improving in the wakeup or scheduling path.",
        "",
        "Does this match the expected Credit2 design?",
        "",
    ]
    path.write_text("\n".join(lines))


def write_summary_report(rows: list[dict[str, str]], path: Path) -> None:
    def table_row(test_id: str, label: str) -> str:
        row = row_for(rows, test_id)
        return (
            f"| {label} | {value(row, 'status')} | {value(row, 'scheduler')} | "
            f"{value(row, 'sched_ratelimit_us')} | {value(row, 'iops_median')} | "
            f"{value(row, 'kick_sched_avg_us')} | {value(row, 'kick_sched_max_us')} | "
            f"{value(row, 'notes', '')} |"
        )

    first = next((row for row in rows if row.get("test_id")), {})
    lines = [
        "# Summary: Credit2 wakeup latency in a 1-pCPU / 2-vCPU setup",
        "",
        "## Status",
        "",
        "Observation under investigation. This is not classified as a bug.",
        "",
        "## Test topology",
        "",
        "| Field | Value |",
        "|---|---|",
        "| Physical CPUs available to Xen | 1 for wakeup-overcommit rows; see summary.csv per row |",
        "| Dom0 vCPUs | 2 |",
        "| fio vCPU | 1 for wakeup profiles |",
        "| stress vCPU | 0 for wakeup profiles |",
        "| fio workload | 4 KiB random read; see summary.csv for queue depth/jobs |",
        f"| fio engine | {value(first, 'fio_engine')} |",
        f"| test runtime | {value(first, 'runtime_s')} s |",
        f"| ramp time | {value(first, 'ramp_s')} s |",
        f"| repeats | {value(first, 'repeats')} |",
        "| IRQ target / queue | see metadata.json and interrupt snapshots per run |",
        f"| WFI mode | {value(first, 'wfi_mode')} |",
        "",
        "## Results",
        "",
        "| Case | Status | Scheduler | sched_ratelimit_us | IOPS median | kick avg us | kick max us | Notes |",
        "|---|---|---|---:|---:|---:|---:|---|",
        table_row("M-C2-DEF-WQ1", "FVP clean master / GICv3 / Credit2 default"),
        table_row("M-C2-0-WQ1", "FVP clean master / GICv3 / Credit2 rate limit 0"),
        table_row("M-RTDS-WQ1", "FVP clean master / GICv3 / RTDS"),
        table_row("M-C2-100-WQ1", "FVP clean master / GICv3 / Credit2 rate limit 100"),
        "",
        "## Raw Data",
        "",
        "Each run directory keeps the raw fio JSON, console output, scheduler snapshots,",
        "interrupt snapshots, optional perfc snapshots, Xen/Dom0 command lines, UART logs,",
        "and `host-artifacts/` copies of the scripts and configs used for that run.",
        "",
    ]
    path.write_text("\n".join(lines))


def any_run_file(root: Path, name: str) -> bool:
    if (root / name).exists():
        return True
    return any(path.name == name for path in root.glob(f"*/{name}"))


def any_glob(root: Path, pattern: str) -> bool:
    return any(root.glob(pattern))


def checked(flag: bool, text: str) -> str:
    return f"- [{'x' if flag else ' '}] {text}"


def write_attachment_checklist(root: Path, path: Path) -> None:
    lines = [
        "# Attachment Checklist",
        "",
        "## Required",
        "",
        checked((SCRIPT_DIR / "README.md").exists(), "`README.md` with reproduction instructions"),
        checked((SCRIPT_DIR / "run-fvp-matrix.py").exists(), "FVP matrix runner"),
        checked((SCRIPT_DIR / "collect-dom0.sh").exists(), "Dom0 collector script"),
        checked(any_glob(root, "*/host-artifacts/scripts/run-bench-dom0.sh"), "benchmark script copied into host-artifacts"),
        checked(any_run_file(root, "fio-console.txt"), "complete fio command/console output"),
        checked(any_glob(root, "*/host-artifacts/configs/xen.config") or any_run_file(root, "xen-config.txt"), "Xen config or config reference"),
        checked(any_glob(root, "*/host-artifacts/configs/linux.config") or any_run_file(root, "linux-config.txt"), "Linux config or config reference"),
        checked(any_run_file(root, "xen-command-line.txt"), "complete Xen command line"),
        checked(any_run_file(root, "dom0-command-line.txt"), "complete Dom0 kernel command line"),
        checked(any_glob(root, "*/fvp-uart0.log"), "raw FVP UART boot log"),
        checked(any_run_file(root, "perfc-before.txt") and any_run_file(root, "perfc-after.txt"), "perfc snapshots before/after"),
        checked(any_run_file(root, "interrupts-before.txt") and any_run_file(root, "interrupts-after.txt"), "`/proc/interrupts` snapshots before/after"),
        checked(any_run_file(root, "fio.json"), "fio JSON output"),
        checked((root / "summary.csv").exists(), "generated `summary.csv`"),
        "",
        "## Important Metadata",
        "",
        checked(any_run_file(root, "metadata.json"), "timestamp, run ID, topology, scheduler, pinning, runtime, and fio metadata"),
        checked(any_run_file(root, "launch.env"), "host launch environment"),
        checked(any_run_file(root, "collect.env"), "Dom0 collection environment"),
        checked(any_glob(root, "*/host-artifacts/source-manifest.txt"), "source manifest with git SHAs"),
        "",
    ]
    path.write_text("\n".join(lines))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-root", default=str(DEFAULT_RESULTS))
    parser.add_argument("--schema", default=str(DEFAULT_SCHEMA))
    args = parser.parse_args()

    root = Path(args.results_root)
    fields = load_schema(Path(args.schema))
    if (root / "metadata.json").exists():
        run_dirs = [root]
    else:
        run_dirs = sorted(path for path in root.glob("*") if path.is_dir() and (path / "metadata.json").exists())
    rows = [summarize_run(run_dir, fields) for run_dir in run_dirs]

    root.mkdir(parents=True, exist_ok=True)
    with (root / "summary.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    write_markdown(rows, root / "summary.md")
    write_matrix_message(rows, root / "MATRIX_MESSAGE.md")
    write_summary_report(rows, root / "SUMMARY.md")
    write_attachment_checklist(root, root / "ATTACHMENTS_CHECKLIST.md")
    print(f"wrote {root / 'summary.csv'}")
    print(f"wrote {root / 'summary.md'}")
    print(f"wrote {root / 'MATRIX_MESSAGE.md'}")
    print(f"wrote {root / 'SUMMARY.md'}")
    print(f"wrote {root / 'ATTACHMENTS_CHECKLIST.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

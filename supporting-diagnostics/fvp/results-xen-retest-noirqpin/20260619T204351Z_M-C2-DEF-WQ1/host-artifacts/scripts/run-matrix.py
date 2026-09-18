#!/usr/bin/env python3
"""Generate or execute Xen wakeup-latency finding matrix runs.

Default mode is intentionally non-invasive: it generates per-test launch and
Dom0 collection commands under wakeup-report/results/. Use
--execute-dom0-local only when this script is already running in the target
Dom0 environment.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
REPO_DIR = SCRIPT_DIR.parent
DEFAULT_MATRIX = SCRIPT_DIR / "TEST_MATRIX.csv"
DEFAULT_RESULTS = SCRIPT_DIR / "results"


PROFILE_SETTINGS = {
    "normal_qd1": {"bs": "4k", "iodepth": "1", "numjobs": "1", "stress": "0"},
    "normal_qd4": {"bs": "4k", "iodepth": "4", "numjobs": "1", "stress": "0"},
    "storage_qd64_nj4": {"bs": "4k", "iodepth": "64", "numjobs": "4", "stress": "0"},
    "wakeup_qd1": {"bs": "4k", "iodepth": "1", "numjobs": "1", "stress": "1"},
    "wakeup_qd4": {"bs": "4k", "iodepth": "4", "numjobs": "1", "stress": "1"},
}

REQUIRED_FILES = [
    "xen-command-line.txt",
    "dom0-command-line.txt",
    "xen-config.txt",
    "linux-config.txt",
    "xen-version.txt",
    "linux-version.txt",
    "scheduler-before.txt",
    "scheduler-after.txt",
    "perfc-before.txt",
    "perfc-after.txt",
    "perfc-delta.txt",
    "interrupts-before.txt",
    "interrupts-after.txt",
    "interrupts-delta.txt",
    "fio.json",
    "fio-console.txt",
    "dmesg.txt",
    "xen-dmesg.txt",
]


def shell_assign(key: str, value: str) -> str:
    return f"{key}={shlex.quote(str(value))}"


def git_sha(path: Path) -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return "unknown"


def fvp_gic_mode(matrix_gic: str) -> tuple[str, str]:
    if matrix_gic == "gicv3":
        return "gicv3", ""
    if matrix_gic == "off":
        return "gicv4.1", "0"
    if matrix_gic == "on":
        return "gicv4.1", "1"
    raise ValueError(f"unsupported gic_mode in matrix: {matrix_gic}")


def xen_dir_for(row: dict[str, str], args: argparse.Namespace) -> Path:
    if row["xen_ref"] == "master":
        return Path(args.master_xen_dir).resolve()
    return Path(args.gicv4_xen_dir).resolve()


def read_matrix(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def selected_rows(rows: list[dict[str, str]], args: argparse.Namespace) -> list[dict[str, str]]:
    out = []
    wanted_priorities = None if args.priority == "all" else set(args.priority.split(","))
    wanted_tests = set(args.only.split(",")) if args.only else None
    for row in rows:
        if wanted_priorities and row["priority"] not in wanted_priorities:
            continue
        if wanted_tests and row["test_id"] not in wanted_tests:
            continue
        out.append(row)
    return out


def row_metadata(row: dict[str, str], args: argparse.Namespace, run_id: str, run_dir: Path) -> dict[str, object]:
    profile = PROFILE_SETTINGS[row["workload"]]
    xen_dir = xen_dir_for(row, args)
    fvp_mode, direct_lpi = fvp_gic_mode(row["gic_mode"])
    wfi_mode = args.wfi_mode if "WFI" in row["test_id"] else ""

    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "platform": args.platform,
        "run_id": run_id,
        "test_id": row["test_id"],
        "priority": row["priority"],
        "xen_ref": row["xen_ref"],
        "xen_dir": str(xen_dir),
        "xen_sha": git_sha(xen_dir),
        "linux_dir": str(Path(args.linux_dir).resolve()),
        "linux_sha": git_sha(Path(args.linux_dir).resolve()),
        "gic_mode": row["gic_mode"],
        "fvp_gic_mode": fvp_mode,
        "xen_gicv4_direct_lpi": direct_lpi,
        "scheduler": row["scheduler"],
        "sched_ratelimit_us": row["sched_ratelimit_us"],
        "physical_cpus": int(row["physical_cpus"]),
        "guest_vcpus": int(row["guest_vcpus"]),
        "domain_scope": row["domain_scope"],
        "wfi_mode": wfi_mode,
        "wfi_bootarg": args.wfi_bootarg if wfi_mode else "",
        "workload": row["workload"],
        "purpose": row["purpose"],
        "bench_backend": args.bench_backend,
        "embedded_bench_cmd": args.embedded_bench_cmd,
        "dom0_collector_cmd": args.dom0_collector_cmd,
        "fio_device": args.fio_device,
        "fio_device_auto": args.fio_device_auto,
        "fio_device_wait_seconds": args.fio_device_wait_seconds,
        "fio_engine": args.fio_engine,
        "runtime_s": int(args.runtime),
        "ramp_s": int(args.ramp),
        "repeats": int(args.repeats),
        "fio_cpu": args.fio_cpu if profile["stress"] == "1" else "",
        "stress_cpu": args.stress_cpu if profile["stress"] == "1" else "",
        "irq_target_cpu": args.irq_target_cpu,
        "irq_grep": args.irq_grep,
        "irq_list": args.irq_list,
        "dom0_vcpus_pin": args.dom0_vcpus_pin,
        "profile": profile,
        "result_dir": str(run_dir),
        "status": "INCOMPLETE",
        "notes": "generated launch configuration; workload not executed",
    }


def write_placeholder_files(run_dir: Path) -> None:
    for name in REQUIRED_FILES:
        path = run_dir / name
        if not path.exists():
            path.write_text("UNAVAILABLE: generated configuration only; run collect-dom0.sh in Dom0.\n")
    (run_dir / "status.txt").write_text("INCOMPLETE\n")


def write_launch_env(metadata: dict[str, object], args: argparse.Namespace, run_dir: Path) -> None:
    sched_rate = str(metadata["sched_ratelimit_us"])
    if sched_rate in {"default", "n/a", ""}:
        sched_rate = ""

    values = {
        "XEN_DIR": metadata["xen_dir"],
        "LINUX_DIR": metadata["linux_dir"],
        "FVP_GIC_MODE": metadata["fvp_gic_mode"],
        "XEN_GICV4_DIRECT_LPI": metadata["xen_gicv4_direct_lpi"],
        "NUM_CORES": metadata["physical_cpus"],
        "DOM0_MAX_VCPUS": metadata["guest_vcpus"],
        "DOM0_VCPUS_PIN": metadata["dom0_vcpus_pin"],
        "XEN_SCHED": metadata["scheduler"],
        "XEN_SCHED_RATELIMIT_US": sched_rate,
        "XEN_WFI_BOOTARG": metadata["wfi_bootarg"],
        "XEN_EXTRA_BOOTARGS": args.xen_extra_bootargs,
        "DOM0_EXTRA_BOOTARGS": args.dom0_extra_bootargs,
        "HEADLESS": "1",
        "AUTO_BOOT": "1",
    }

    lines = [shell_assign(k, v) for k, v in values.items()]
    (run_dir / "launch.env").write_text("\n".join(lines) + "\n")

    launch = [
        "#!/usr/bin/env bash",
        "set -Eeuo pipefail",
        f"cd {shlex.quote(str(REPO_DIR))}",
        f"set -a; . {shlex.quote(str(run_dir / 'launch.env'))}; set +a",
        "./run.sh build-xen",
        "./run.sh package",
        "./run.sh run",
        "",
    ]
    (run_dir / "launch.sh").write_text("\n".join(launch))


def write_collect_env(metadata: dict[str, object], args: argparse.Namespace, run_dir: Path) -> None:
    profile = metadata["profile"]
    values = {
        "TEST_ID": metadata["test_id"],
        "RUN_DIR": run_dir,
        "RESULTS_ROOT": run_dir.parent,
        "PLATFORM": metadata["platform"],
        "XEN_REF": metadata["xen_ref"],
        "XEN_SHA": metadata["xen_sha"],
        "LINUX_SHA": metadata["linux_sha"],
        "GIC_MODE": metadata["gic_mode"],
        "SCHEDULER": metadata["scheduler"],
        "SCHED_RATELIMIT_US": metadata["sched_ratelimit_us"],
        "PHYSICAL_CPUS": metadata["physical_cpus"],
        "GUEST_VCPUS": metadata["guest_vcpus"],
        "DOMAIN_SCOPE": metadata["domain_scope"],
        "WFI_MODE": metadata["wfi_mode"],
        "WORKLOAD": metadata["workload"],
        "BENCH_BACKEND": metadata["bench_backend"],
        "EMBEDDED_BENCH_CMD": metadata["embedded_bench_cmd"],
        "FIO_DEVICE": metadata["fio_device"],
        "FIO_DEVICE_AUTO": "1" if metadata["fio_device_auto"] else "0",
        "FIO_DEVICE_WAIT_SECONDS": metadata["fio_device_wait_seconds"],
        "FIO_ENGINE": metadata["fio_engine"],
        "RUNTIME": metadata["runtime_s"],
        "RAMP_TIME": metadata["ramp_s"],
        "REPEATS": metadata["repeats"],
        "BS": profile["bs"],
        "IODEPTH": profile["iodepth"],
        "NUMJOBS": profile["numjobs"],
        "ENABLE_STRESS": profile["stress"],
        "FIO_CPU": metadata["fio_cpu"],
        "STRESS_CPU": metadata["stress_cpu"],
        "IRQ_TARGET_CPU": metadata["irq_target_cpu"],
        "IRQ_GREP": metadata["irq_grep"],
        "IRQ_LIST": metadata["irq_list"],
        "XEN_PERFC_SHOW_CMD": args.xen_perfc_show_cmd,
        "XEN_PERFC_RESET_CMD": args.xen_perfc_reset_cmd,
        "XEN_DMESG_CMD": args.xen_dmesg_cmd,
    }

    lines = [shell_assign(k, v) for k, v in values.items()]
    (run_dir / "collect.env").write_text("\n".join(lines) + "\n")

    command = [
        "#!/usr/bin/env bash",
        "set -Eeuo pipefail",
        f"set -a; . {shlex.quote(str(run_dir / 'collect.env'))}; set +a",
        f"collector={shlex.quote(str(metadata['dom0_collector_cmd']))}",
        "if [[ ! -x \"${collector}\" ]]; then",
        "    echo \"collector not executable: ${collector}\" >&2",
        "    exit 127",
        "fi",
        "\"${collector}\"",
        "",
    ]
    (run_dir / "dom0-command.sh").write_text("\n".join(command))


def generate_run(row: dict[str, str], args: argparse.Namespace) -> Path:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"{ts}_{row['test_id']}"
    run_dir = Path(args.results_root).resolve() / run_id
    run_dir.mkdir(parents=True, exist_ok=False)

    metadata = row_metadata(row, args, run_id, run_dir)
    (run_dir / "metadata.json").write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n")
    write_launch_env(metadata, args, run_dir)
    write_collect_env(metadata, args, run_dir)
    write_placeholder_files(run_dir)
    return run_dir


def execute_dom0_local(run_dir: Path) -> int:
    env = os.environ.copy()
    with (run_dir / "collect.env").open() as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, value = line.split("=", 1)
            env[key] = shlex.split(value)[0] if value else ""
    return subprocess.call([str(SCRIPT_DIR / "collect-dom0.sh")], env=env)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", default=str(DEFAULT_MATRIX))
    parser.add_argument("--results-root", default=str(DEFAULT_RESULTS))
    parser.add_argument("--priority", default="P0", help="P0, P1, P2, comma list, or all")
    parser.add_argument("--only", default="", help="Comma-separated test IDs")
    parser.add_argument("--platform", default="FVP")
    parser.add_argument("--master-xen-dir", default=str(REPO_DIR / "sources" / "xen"))
    parser.add_argument("--gicv4-xen-dir", default=str(REPO_DIR.parent / "xen"))
    parser.add_argument("--linux-dir", default=str(REPO_DIR / "sources" / "linux"))
    parser.add_argument("--bench-backend", choices=["embedded", "collector"], default="embedded")
    parser.add_argument("--embedded-bench-cmd", default="/usr/local/sbin/run-bench-dom0.sh")
    parser.add_argument("--dom0-collector-cmd", default="/usr/local/sbin/wakeup-collect-dom0.sh")
    parser.add_argument("--fio-device", default="", help="Required for execution, optional for config generation")
    parser.add_argument("--fio-device-auto", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--fio-device-wait-seconds", default="30")
    parser.add_argument("--fio-engine", default="libaio")
    parser.add_argument("--runtime", default="90")
    parser.add_argument("--ramp", default="15")
    parser.add_argument("--repeats", default="1")
    parser.add_argument("--fio-cpu", default="1")
    parser.add_argument("--stress-cpu", default="0")
    parser.add_argument("--irq-target-cpu", default="1")
    parser.add_argument("--irq-grep", default="nvme")
    parser.add_argument("--irq-list", default="")
    parser.add_argument("--dom0-vcpus-pin", default="true")
    parser.add_argument("--wfi-mode", default="native")
    parser.add_argument("--wfi-bootarg", default="", help="Optional Xen bootarg for native-WFI experiments")
    parser.add_argument("--xen-extra-bootargs", default="")
    parser.add_argument("--dom0-extra-bootargs", default="")
    parser.add_argument("--xen-perfc-show-cmd", default="timeout 10 xenperf")
    parser.add_argument("--xen-perfc-reset-cmd", default="timeout 10 xenperf -r")
    parser.add_argument("--xen-dmesg-cmd", default="xl dmesg")
    parser.add_argument("--execute-dom0-local", action="store_true")
    args = parser.parse_args()

    rows = selected_rows(read_matrix(Path(args.matrix)), args)
    if not rows:
        print("No matrix rows selected", file=sys.stderr)
        return 1

    Path(args.results_root).mkdir(parents=True, exist_ok=True)

    failures = 0
    for row in rows:
        run_dir = generate_run(row, args)
        print(f"generated {run_dir}")
        print(f"  launch: {run_dir / 'launch.sh'}")
        print(f"  dom0:   {run_dir / 'dom0-command.sh'}")
        if args.execute_dom0_local:
            rc = execute_dom0_local(run_dir)
            failures += int(rc != 0)

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Run the wakeup matrix on FVP and recover Dom0 results from UART logs."""

from __future__ import annotations

import argparse
import base64
import importlib.util
import io
import os
import re
import signal
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
REPO_DIR = SCRIPT_DIR.parent
RUN_MATRIX_PATH = SCRIPT_DIR / "run-matrix.py"
ROOTFS_DIR = REPO_DIR / "out" / "rootfs"
AUTOTEST_RAMDISK = REPO_DIR / "out" / "wakeup-autotest-initramfs.cpio.gz"
TOOLS_OUT_DIR = REPO_DIR / "out" / "wakeup-tools"


def load_run_matrix():
    spec = importlib.util.spec_from_file_location("wakeup_run_matrix", RUN_MATRIX_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"failed to load {RUN_MATRIX_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run_matrix = load_run_matrix()


def read_shell_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = shlex.split(line, comments=True, posix=True)
        if not parts or "=" not in parts[0]:
            continue
        key, value = parts[0].split("=", 1)
        out[key] = value
    return out


def write_shell_env(path: Path, values: dict[str, str]) -> None:
    lines = [run_matrix.shell_assign(key, value) for key, value in values.items()]
    path.write_text("\n".join(lines) + "\n")


def copy_with_mode(src: Path, dst: Path, mode: int) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    dst.chmod(mode)


def build_xenperf_tool() -> Path:
    src = SCRIPT_DIR / "xenperf-mini.c"
    out = TOOLS_OUT_DIR / "xenperf"
    xen_public = REPO_DIR / "sources/xen/xen/include/public"
    xen_tools_include = REPO_DIR / "sources/xen/tools/include"
    cc = os.environ.get("AARCH64_CC", "aarch64-linux-gnu-gcc")

    inputs = [src, xen_public / "sysctl.h", xen_public / "xen.h", xen_tools_include / "xen-sys/Linux/privcmd.h"]
    if out.exists() and out.stat().st_mtime >= max(path.stat().st_mtime for path in inputs):
        return out

    TOOLS_OUT_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [
        cc,
        "-O2",
        "-Wall",
        "-Wextra",
        "-I",
        str(xen_tools_include),
        "-idirafter",
        str(xen_public),
        "-o",
        str(out),
        str(src),
    ]
    subprocess.run(cmd, cwd=REPO_DIR, check=True)
    return out


def install_rootfs_helpers(rootfs: Path) -> None:
    xenperf = build_xenperf_tool()
    copy_with_mode(SCRIPT_DIR / "collect-dom0.sh", rootfs / "usr/local/sbin/wakeup-collect-dom0.sh", 0o755)
    copy_with_mode(SCRIPT_DIR / "wakeup-autostart.sh", rootfs / "usr/local/sbin/wakeup-autostart.sh", 0o755)
    copy_with_mode(xenperf, rootfs / "usr/local/sbin/xenperf", 0o755)
    copy_with_mode(xenperf, rootfs / "usr/local/sbin/xenperf-mini", 0o755)
    init = rootfs / "init"
    text = init.read_text()
    marker = "/usr/local/sbin/wakeup-autostart.sh"
    if marker not in text:
        needle = "export INPUTRC=/root/.inputrc\n"
        insert = """
if [ -x /usr/local/sbin/wakeup-autostart.sh ] && [ -r /etc/wakeup-autostart.env ]; then
  /usr/local/sbin/wakeup-autostart.sh </dev/hvc0 >/dev/hvc0 2>&1 || true
  echo "dom0: wakeup autostart returned; opening shell" > /dev/hvc0 2>/dev/null || true
fi
"""
        init.write_text(text.replace(needle, needle + insert, 1))
        init.chmod(0o750)


def pack_rootfs(rootfs: Path, ramdisk: Path) -> None:
    ramdisk.parent.mkdir(parents=True, exist_ok=True)
    tmp = ramdisk.with_suffix(ramdisk.suffix + ".tmp")
    with tmp.open("wb") as out:
        find = subprocess.Popen(["find", ".", "-print0"], cwd=rootfs, stdout=subprocess.PIPE)
        cpio = subprocess.Popen(
            ["cpio", "--null", "-o", "-H", "newc", "--quiet"],
            cwd=rootfs,
            stdin=find.stdout,
            stdout=subprocess.PIPE,
        )
        assert find.stdout is not None
        find.stdout.close()
        gzip = subprocess.Popen(["gzip", "-9"], stdin=cpio.stdout, stdout=out)
        assert cpio.stdout is not None
        cpio.stdout.close()
        gzip_rc = gzip.wait()
        cpio_rc = cpio.wait()
        find_rc = find.wait()
    if find_rc or cpio_rc or gzip_rc:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"rootfs pack failed: find={find_rc} cpio={cpio_rc} gzip={gzip_rc}")
    tmp.replace(ramdisk)


def run_logged(
    cmd: list[str],
    *,
    env: dict[str, str],
    log_path: Path,
    cwd: Path = REPO_DIR,
    idle_log_path: Path | None = None,
    idle_timeout: int | None = None,
) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w") as log:
        log.write("$ " + " ".join(shlex.quote(part) for part in cmd) + "\n")
        log.flush()
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        last_progress = time.monotonic()
        last_sig: tuple[int, int] | None = None

        try:
            while True:
                rc = proc.poll()
                if rc is not None:
                    log.write(f"\n# exit {rc}\n")
                    return rc

                if idle_log_path is not None and idle_timeout is not None and idle_timeout > 0:
                    try:
                        stat = idle_log_path.stat()
                        sig = (stat.st_size, stat.st_mtime_ns)
                        if sig != last_sig:
                            last_sig = sig
                            last_progress = time.monotonic()
                    except FileNotFoundError:
                        pass

                    if time.monotonic() - last_progress > idle_timeout:
                        log.write(f"\n# uart idle timeout after {idle_timeout}s; terminating process group\n")
                        log.flush()
                        try:
                            os.killpg(proc.pid, signal.SIGTERM)
                        except ProcessLookupError:
                            pass
                        try:
                            rc = proc.wait(timeout=20)
                        except subprocess.TimeoutExpired:
                            try:
                                os.killpg(proc.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                            rc = proc.wait()
                        log.write(f"\n# exit {rc} after uart idle timeout\n")
                        return 124

                time.sleep(5)
        except KeyboardInterrupt:
            log.write("\n# interrupted; terminating process group\n")
            log.flush()
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
            raise


def write_host_env(run_dir: Path, env: dict[str, str]) -> None:
    interesting_keys = [
        "XEN_DIR",
        "LINUX_DIR",
        "FVP_GIC_MODE",
        "XEN_GICV4_DIRECT_LPI",
        "XEN_SCHED",
        "XEN_SCHED_RATELIMIT_US",
        "XEN_WFI_BOOTARG",
        "XEN_XSM_BOOTARG",
        "DOM0_MAX_VCPUS",
        "DOM0_VCPUS_PIN",
        "XEN_LOGLVL",
        "XEN_GUEST_LOGLVL",
        "XEN_SYNC_CONSOLE",
        "XEN_CONSOLE_TIMESTAMPS",
        "DOM0_LOGLEVEL",
        "DOM0_IGNORE_LOGLEVEL",
        "DOM0_RAMDISK",
        "FVP_VIRTIO_BLOCK_ENABLED",
        "FVP_VIRTIO_BLOCK_IMAGE",
        "CAPTURE_TIMEOUT",
        "XEN_CAPTURE_TIMEOUT",
        "WAKEUP_GUEST_TIMEOUT",
        "UART_IDLE_TIMEOUT",
        "LOG_DIR",
        "HEADLESS",
        "RUN_TIMEOUT",
    ]
    lines = [run_matrix.shell_assign(key, env[key]) for key in interesting_keys if key in env]
    (run_dir / "host-run.env").write_text("\n".join(lines) + "\n")


def strip_uart_line(line: str) -> str:
    line = line.replace("\r", "").strip()
    line = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", line)
    if "DOM0:" in line:
        line = line.split("DOM0:", 1)[1].strip()
    return line


def safe_extract_tar_gz(data: bytes, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar.getmembers():
            target = (dest / member.name).resolve()
            if root != target and root not in target.parents:
                raise RuntimeError(f"refusing unsafe tar member: {member.name}")
        tar.extractall(dest)


def extract_uart_result(uart_log: Path, run_dir: Path) -> bool:
    if not uart_log.exists():
        return False
    collecting = False
    payload: list[str] = []
    for raw in uart_log.read_text(errors="ignore").splitlines():
        line = strip_uart_line(raw)
        if "WAKEUP_RESULT_TAR_BEGIN" in line:
            collecting = True
            payload = []
            continue
        if "WAKEUP_RESULT_TAR_END" in line and collecting:
            text = "".join(payload)
            data = base64.b64decode(text, validate=False)
            safe_extract_tar_gz(data, run_dir)
            return True
        if collecting:
            candidate = re.sub(r"[^A-Za-z0-9+/=]", "", line)
            if candidate:
                payload.append(candidate)
    return False


def copy_if_exists(src: Path, dst: Path) -> None:
    if src.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def copy_attachment_context(run_dir: Path, launch_env: dict[str, str]) -> None:
    artifacts = run_dir / "host-artifacts"
    scripts = artifacts / "scripts"
    configs = artifacts / "configs"
    logs = artifacts / "logs"

    for src in [
        REPO_DIR / "run.sh",
        SCRIPT_DIR / "run-matrix.py",
        SCRIPT_DIR / "run-fvp-matrix.py",
        SCRIPT_DIR / "collect-dom0.sh",
        SCRIPT_DIR / "wakeup-autostart.sh",
        SCRIPT_DIR / "summarize-results.py",
        ROOTFS_DIR / "usr/local/sbin/run-bench-dom0.sh",
        ROOTFS_DIR / "init",
    ]:
        copy_if_exists(src, scripts / src.name)

    copy_if_exists(REPO_DIR / "out/source-manifest.txt", artifacts / "source-manifest.txt")
    copy_if_exists(run_dir / "launch.env", configs / "launch.env")
    copy_if_exists(run_dir / "collect.env", configs / "collect.env")
    copy_if_exists(run_dir / "autostart.env", configs / "autostart.env")
    copy_if_exists(run_dir / "host-run.env", configs / "host-run.env")
    copy_if_exists(REPO_DIR / "out/boot/u-boot-xen-boot.cmd", artifacts / "u-boot-xen-boot.cmd")
    copy_if_exists(REPO_DIR / "out/boot/u-boot-xen-boot.scr", artifacts / "u-boot-xen-boot.scr")
    copy_if_exists(REPO_DIR / "out/linux/.config", configs / "linux.config")

    xen_dir = Path(launch_env.get("XEN_DIR", ""))
    copy_if_exists(xen_dir / "xen/.config", configs / "xen.config")

    log_dir = Path(launch_env.get("LOG_DIR", run_dir / "host-logs"))
    for uart in sorted(log_dir.glob("uart*.log")):
        copy_if_exists(uart, logs / uart.name)
        copy_if_exists(uart, run_dir / f"fvp-{uart.name}")


def run_status(run_dir: Path) -> str:
    status = run_dir / "status.txt"
    if not status.exists():
        return ""
    return status.read_text(errors="ignore").strip().splitlines()[0]


def existing_result(root: Path, test_id: str, wanted_statuses: set[str]) -> Path | None:
    matches: list[Path] = []
    for path in root.glob(f"*_{test_id}"):
        if not path.is_dir():
            continue
        if run_status(path) in wanted_statuses:
            matches.append(path)
    if not matches:
        return None
    return sorted(matches)[-1]


def args_for_generator(args: argparse.Namespace, only: str) -> argparse.Namespace:
    return argparse.Namespace(
        matrix=args.matrix,
        results_root=args.results_root,
        priority="all",
        only=only,
        platform=args.platform,
        master_xen_dir=args.master_xen_dir,
        gicv4_xen_dir=args.gicv4_xen_dir,
        linux_dir=args.linux_dir,
        bench_backend=args.bench_backend,
        embedded_bench_cmd=args.embedded_bench_cmd,
        dom0_collector_cmd=args.dom0_collector_cmd,
        fio_device=args.fio_device,
        fio_device_auto=args.fio_device_auto,
        fio_device_wait_seconds=args.fio_device_wait_seconds,
        fio_engine=args.fio_engine,
        runtime=args.runtime,
        ramp=args.ramp,
        repeats=args.repeats,
        fio_cpu=args.fio_cpu,
        stress_cpu=args.stress_cpu,
        irq_target_cpu=args.irq_target_cpu,
        irq_grep=args.irq_grep,
        irq_list=args.irq_list,
        dom0_vcpus_pin=args.dom0_vcpus_pin,
        wfi_mode=args.wfi_mode,
        wfi_bootarg=args.wfi_bootarg,
        xen_extra_bootargs=args.xen_extra_bootargs,
        dom0_extra_bootargs=args.dom0_extra_bootargs,
        xen_perfc_show_cmd=args.xen_perfc_show_cmd,
        xen_perfc_reset_cmd=args.xen_perfc_reset_cmd,
        xen_dmesg_cmd=args.xen_dmesg_cmd,
        execute_dom0_local=False,
    )


def prepare_autostart_env(run_dir: Path, args: argparse.Namespace) -> None:
    env = read_shell_env(run_dir / "collect.env")
    guest_timeout = str(compute_guest_timeout(args))
    env["RUN_ID"] = run_dir.name
    env["RESULTS_ROOT"] = "/run/wakeup-results"
    env["RUN_DIR"] = f"/run/wakeup-results/{run_dir.name}"
    env["WAKEUP_POWEROFF"] = "1"
    env["WAKEUP_GUEST_TIMEOUT"] = guest_timeout
    env.setdefault("CAPTURE_TIMEOUT", str(args.capture_timeout))
    env.setdefault("XEN_CAPTURE_TIMEOUT", str(args.xen_capture_timeout))
    write_shell_env(ROOTFS_DIR / "etc/wakeup-autostart.env", env)
    write_shell_env(run_dir / "autostart.env", env)


def int_arg(value: str, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def compute_guest_timeout(args: argparse.Namespace) -> int:
    runtime = int_arg(args.runtime, 90)
    ramp = int_arg(args.ramp, 15)
    repeats = max(1, int_arg(args.repeats, 1))
    capture = int_arg(args.capture_timeout, 15) + int_arg(args.xen_capture_timeout, 15)
    return max(300, repeats * (runtime + ramp) + capture + 120)


def compute_uart_idle_timeout(args: argparse.Namespace) -> int:
    value = str(args.uart_idle_timeout).strip().lower()
    if value != "auto":
        return int_arg(value, 0)
    runtime = int_arg(args.runtime, 90)
    ramp = int_arg(args.ramp, 15)
    repeats = max(1, int_arg(args.repeats, 1))
    return max(240, repeats * (runtime + ramp) + 120)


def run_one(row: dict[str, str], args: argparse.Namespace) -> tuple[Path, bool]:
    gen_args = args_for_generator(args, row["test_id"])
    run_dir = run_matrix.generate_run(row, gen_args)
    print(f"generated {run_dir}", flush=True)

    if row.get("domain_scope") != "dom0":
        (run_dir / "status.txt").write_text("INCOMPLETE\n")
        metadata = run_dir / "metadata.json"
        if metadata.exists():
            import json

            data = json.loads(metadata.read_text())
            data["status"] = "INCOMPLETE"
            data["notes"] = "domain_scope is not dom0; FVP runner does not automate DomU passthrough yet"
            metadata.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
        with (run_dir / "actions.txt").open("a") as f:
            f.write("skipped: domain_scope is not dom0; FVP runner automates Dom0 only\n")
        copy_attachment_context(run_dir, read_shell_env(run_dir / "launch.env"))
        return run_dir, False

    install_rootfs_helpers(ROOTFS_DIR)
    prepare_autostart_env(run_dir, args)
    try:
        pack_rootfs(ROOTFS_DIR, Path(args.autotest_ramdisk))
    finally:
        (ROOTFS_DIR / "etc/wakeup-autostart.env").unlink(missing_ok=True)

    launch_env = read_shell_env(run_dir / "launch.env")
    env = os.environ.copy()
    env.update(launch_env)
    env["DOM0_RAMDISK"] = str(Path(args.autotest_ramdisk).resolve())
    env["LOG_DIR"] = str((run_dir / "host-logs").resolve())
    env["HEADLESS"] = "1"
    env["RUN_TIMEOUT"] = str(args.run_timeout)
    env["CAPTURE_TIMEOUT"] = str(args.capture_timeout)
    env["XEN_CAPTURE_TIMEOUT"] = str(args.xen_capture_timeout)
    env["WAKEUP_GUEST_TIMEOUT"] = str(compute_guest_timeout(args))
    env["UART_IDLE_TIMEOUT"] = str(compute_uart_idle_timeout(args))
    if not args.verbose_console:
        stable_console = {
            "XEN_LOGLVL": "warning",
            "XEN_GUEST_LOGLVL": "warning",
            "XEN_SYNC_CONSOLE": "0",
            "XEN_CONSOLE_TIMESTAMPS": "",
            "XEN_XSM_BOOTARG": "xsm=dummy",
            "DOM0_LOGLEVEL": "4",
            "DOM0_IGNORE_LOGLEVEL": "0",
        }
        for key, value in stable_console.items():
            env.setdefault(key, value)
    write_host_env(run_dir, env)

    build_rc = 0
    if not args.skip_build_xen:
        build_rc = run_logged([str(REPO_DIR / "run.sh"), "build-xen"], env=env, log_path=run_dir / "host-build-xen.log")
    package_rc = 0
    if build_rc == 0:
        package_rc = run_logged([str(REPO_DIR / "run.sh"), "package"], env=env, log_path=run_dir / "host-package.log")
    run_rc = 1
    if build_rc == 0 and package_rc == 0 and not args.no_run:
        run_rc = run_logged(
            [str(REPO_DIR / "run.sh"), "run"],
            env=env,
            log_path=run_dir / "host-fvp-run.log",
            idle_log_path=Path(env["LOG_DIR"]) / "uart0.log",
            idle_timeout=compute_uart_idle_timeout(args),
        )

    launch_env["LOG_DIR"] = env["LOG_DIR"]
    copy_attachment_context(run_dir, launch_env)

    extracted = False
    if not args.no_run:
        extracted = extract_uart_result(Path(env["LOG_DIR"]) / "uart0.log", run_dir)
    if not extracted:
        status = run_dir / "status.txt"
        if status.exists() and status.read_text(errors="ignore").strip() == "INCOMPLETE":
            status.write_text("INCOMPLETE\n")
        with (run_dir / "actions.txt").open("a") as f:
            f.write(f"host build_rc={build_rc} package_rc={package_rc} run_rc={run_rc} extracted={extracted}\n")
    return run_dir, extracted


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", default=str(SCRIPT_DIR / "TEST_MATRIX.csv"))
    parser.add_argument("--results-root", default=str(SCRIPT_DIR / "results"))
    parser.add_argument("--priority", default="P0", help="P0, P1, P2, comma list, or all")
    parser.add_argument("--only", default="", help="Comma-separated test IDs")
    parser.add_argument("--platform", default="FVP")
    parser.add_argument("--master-xen-dir", default=str(REPO_DIR / "sources/xen"))
    parser.add_argument("--gicv4-xen-dir", default=str(REPO_DIR.parent / "xen"))
    parser.add_argument("--linux-dir", default=str(REPO_DIR / "sources/linux"))
    parser.add_argument("--bench-backend", choices=["embedded", "collector"], default="embedded")
    parser.add_argument("--embedded-bench-cmd", default="/usr/local/sbin/run-bench-dom0.sh")
    parser.add_argument("--dom0-collector-cmd", default="/usr/local/sbin/wakeup-collect-dom0.sh")
    parser.add_argument("--fio-device", default="/dev/vda")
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
    parser.add_argument("--wfi-bootarg", default="")
    parser.add_argument("--xen-extra-bootargs", default="")
    parser.add_argument("--dom0-extra-bootargs", default="")
    parser.add_argument("--xen-perfc-show-cmd", default="timeout 10 xenperf")
    parser.add_argument("--xen-perfc-reset-cmd", default="timeout 10 xenperf -r")
    parser.add_argument("--xen-dmesg-cmd", default="xl dmesg")
    parser.add_argument("--capture-timeout", default="15")
    parser.add_argument("--xen-capture-timeout", default="15")
    parser.add_argument(
        "--uart-idle-timeout",
        default="0",
        help="Seconds of unchanged uart0.log before FVP is terminated; disabled by default because FVP can buffer UART files",
    )
    parser.add_argument("--run-timeout", default="420")
    parser.add_argument("--attempts", type=int, default=1, help="Attempts per executable matrix row")
    parser.add_argument("--autotest-ramdisk", default=str(AUTOTEST_RAMDISK))
    parser.add_argument("--verbose-console", action="store_true", help="Keep run.sh verbose Xen/Dom0 console defaults")
    parser.add_argument("--skip-build-xen", action="store_true")
    parser.add_argument("--skip-existing-pass", action="store_true", help="Resume mode: skip rows that already have a PASS result in results-root")
    parser.add_argument("--no-run", action="store_true")
    args = parser.parse_args()

    rows = run_matrix.selected_rows(run_matrix.read_matrix(Path(args.matrix)), args)
    if not rows:
        print("No matrix rows selected", file=sys.stderr)
        return 1

    Path(args.results_root).mkdir(parents=True, exist_ok=True)
    failures = 0
    for row in rows:
        if args.skip_existing_pass:
            existing = existing_result(Path(args.results_root), row["test_id"], {"PASS"})
            if existing is not None:
                print(f"{row['test_id']}: skip existing PASS {existing}", flush=True)
                continue

        extracted = False
        run_dir = None
        try:
            attempts = 1 if row.get("domain_scope") != "dom0" or args.no_run else max(1, args.attempts)
            for attempt in range(1, attempts + 1):
                if attempt > 1:
                    print(f"{row['test_id']}: retry attempt {attempt}/{attempts}", flush=True)
                run_dir, extracted = run_one(row, args)
                print(f"{row['test_id']}: result={run_dir} extracted={extracted}", flush=True)
                if extracted or args.no_run or row.get("domain_scope") != "dom0":
                    break
            failures += int(not extracted and not args.no_run and row.get("domain_scope") == "dom0")
        except Exception as exc:
            failures += 1
            print(f"{row['test_id']}: FAILED: {exc}", file=sys.stderr, flush=True)
            continue

    subprocess.call([sys.executable, str(SCRIPT_DIR / "summarize-results.py"), "--results-root", args.results_root])
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

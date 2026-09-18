#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE_DIR="${BASE_DIR:-$(cd "${SCRIPT_DIR}/.." && pwd)}"

BASE_FVP_DIR="${BASE_FVP_DIR:-${BASE_DIR}/arm_fvp}"
MAINLINE_SRC_DIR="${MAINLINE_SRC_DIR:-${SCRIPT_DIR}/sources}"
DEFAULT_XEN_DIR="${BASE_DIR}/xen"
DEFAULT_TF_A_DIR="${BASE_FVP_DIR}/arm-trusted-firmware"
DEFAULT_U_BOOT_DIR="${BASE_FVP_DIR}/u-boot"
DEFAULT_LINUX_DIR="${BASE_FVP_DIR}/linux-xlnx"
[[ -d "${MAINLINE_SRC_DIR}/xen" ]] && DEFAULT_XEN_DIR="${MAINLINE_SRC_DIR}/xen"
[[ -d "${MAINLINE_SRC_DIR}/arm-trusted-firmware" ]] && DEFAULT_TF_A_DIR="${MAINLINE_SRC_DIR}/arm-trusted-firmware"
[[ -d "${MAINLINE_SRC_DIR}/u-boot" ]] && DEFAULT_U_BOOT_DIR="${MAINLINE_SRC_DIR}/u-boot"
[[ -d "${MAINLINE_SRC_DIR}/linux" ]] && DEFAULT_LINUX_DIR="${MAINLINE_SRC_DIR}/linux"
XEN_DIR="${XEN_DIR:-${DEFAULT_XEN_DIR}}"
TF_A_DIR="${TF_A_DIR:-${DEFAULT_TF_A_DIR}}"
U_BOOT_DIR="${U_BOOT_DIR:-${DEFAULT_U_BOOT_DIR}}"
LINUX_DIR="${LINUX_DIR:-${DEFAULT_LINUX_DIR}}"
U_BOOT_BIN="${U_BOOT_BIN:-${U_BOOT_DIR}/u-boot.bin}"
FVP_BIN="${FVP_BIN:-${BASE_FVP_DIR}/fvp/Base_RevC_AEMvA_pkg/models/Linux64_GCC-9.3/FVP_Base_RevC-2xAEMvA}"
FASTRAM_CFG="${FASTRAM_CFG:-${BASE_FVP_DIR}/fastram.cfg}"

OUT_DIR="${OUT_DIR:-${SCRIPT_DIR}/out}"
BOOT_DIR="${BOOT_DIR:-${OUT_DIR}/boot}"
LOG_DIR="${LOG_DIR:-${OUT_DIR}/logs}"
U_BOOT_BUILD_DIR="${U_BOOT_BUILD_DIR:-${OUT_DIR}/u-boot}"
TF_A_BUILD_DIR="${TF_A_BUILD_DIR:-${OUT_DIR}/tf-a}"
TF_A_CONFIG_STAMP="${TF_A_CONFIG_STAMP:-${TF_A_BUILD_DIR}/.run-sh-tfa-config}"
LINUX_BUILD_DIR="${LINUX_BUILD_DIR:-${OUT_DIR}/linux}"
SOURCE_MANIFEST="${SOURCE_MANIFEST:-${OUT_DIR}/source-manifest.txt}"
ROOTFS_DIR="${ROOTFS_DIR:-${OUT_DIR}/rootfs}"

CROSS_COMPILE="${CROSS_COMPILE:-aarch64-linux-gnu-}"
ARCH="${ARCH:-arm64}"
JOBS="${JOBS:-$(nproc)}"
REBUILD_UBOOT="${REBUILD_UBOOT:-1}"
AUTO_REBUILD_TFA="${AUTO_REBUILD_TFA:-1}"
ENABLE_XEN_PCI_PASSTHROUGH="${ENABLE_XEN_PCI_PASSTHROUGH:-1}"
FVP_GIC_MODE="${FVP_GIC_MODE:-gicv3}"
FVP_INDIVIDUAL_DOORBELL_NOT_SUPPORTED="${FVP_INDIVIDUAL_DOORBELL_NOT_SUPPORTED-1}"
FVP_GICD_TYPER2="${FVP_GICD_TYPER2-0x8f}"
FVP_GICR_BASES_GICV3="${FVP_GICR_BASES_GICV3:-0.0.0.0=0x2f100000,0.0.1.0=0x2f120000,0.0.2.0=0x2f140000,0.0.3.0=0x2f160000,0.1.0.0=0x2f180000,0.1.1.0=0x2f1a0000,0.1.2.0=0x2f1c0000,0.1.3.0=0x2f1e0000}"
FVP_GICR_BASES_GICV4="${FVP_GICR_BASES_GICV4:-0.0.0.0=0x2f100000,0.0.1.0=0x2f140000,0.0.2.0=0x2f180000,0.0.3.0=0x2f1c0000,0.1.0.0=0x2f200000,0.1.1.0=0x2f240000,0.1.2.0=0x2f280000,0.1.3.0=0x2f2c0000}"
FVP_GICR_BASES="${FVP_GICR_BASES:-}"
BOOT_DTB_BASENAME="${BOOT_DTB_BASENAME:-fvp-base-revc-${FVP_GIC_MODE}}"
BOOT_DTS="${BOOT_DTS:-${BOOT_DIR}/${BOOT_DTB_BASENAME}.dts}"
BOOT_DTB="${BOOT_DTB:-${BOOT_DIR}/${BOOT_DTB_BASENAME}.dtb}"
AUTO_BOOT="${AUTO_BOOT:-1}"
U_BOOT_BOOTDELAY="${U_BOOT_BOOTDELAY:-5}"
U_BOOT_BOOT_SCRIPT_ADDR="${U_BOOT_BOOT_SCRIPT_ADDR:-0x80200000}"
U_BOOT_BOOTCOMMAND="${U_BOOT_BOOTCOMMAND:-source ${U_BOOT_BOOT_SCRIPT_ADDR}}"
U_BOOT_BOOT_CMD="${U_BOOT_BOOT_CMD:-${BOOT_DIR}/u-boot-xen-boot.cmd}"
U_BOOT_BOOT_SCRIPT="${U_BOOT_BOOT_SCRIPT:-${BOOT_DIR}/u-boot-xen-boot.scr}"
U_BOOT_EXTRA_COMMANDS_FILE="${U_BOOT_EXTRA_COMMANDS_FILE:-}"

NUM_CORES="${NUM_CORES:-1}"
DOM0_MAX_VCPUS="${DOM0_MAX_VCPUS:-2}"
DOM0_VCPUS_PIN="${DOM0_VCPUS_PIN:-}"
XEN_SCHED="${XEN_SCHED:-}"
XEN_SCHED_RATELIMIT_US="${XEN_SCHED_RATELIMIT_US:-}"
XEN_WFI_BOOTARG="${XEN_WFI_BOOTARG:-}"
XEN_XSM_BOOTARG="${XEN_XSM_BOOTARG:-}"
DOM0_MEM="${DOM0_MEM:-2048M}"
XEN_GICV4_DIRECT_LPI="${XEN_GICV4_DIRECT_LPI:-0}"
XEN_IOMMU_BOOTARGS="${XEN_IOMMU_BOOTARGS:-}"
XEN_EXTRA_BOOTARGS="${XEN_EXTRA_BOOTARGS:-}"
DOM0_EXTRA_BOOTARGS="${DOM0_EXTRA_BOOTARGS:-}"
XEN_LOGLVL="${XEN_LOGLVL:-all}"
XEN_GUEST_LOGLVL="${XEN_GUEST_LOGLVL:-all}"
XEN_SYNC_CONSOLE="${XEN_SYNC_CONSOLE:-yes}"
XEN_CONSOLE_TIMESTAMPS="${XEN_CONSOLE_TIMESTAMPS:-boot}"
DOM0_LOGLEVEL="${DOM0_LOGLEVEL:-8}"
DOM0_IGNORE_LOGLEVEL="${DOM0_IGNORE_LOGLEVEL:-1}"

XEN_ADDR="${XEN_ADDR:-0x80400000}"
DTB_ADDR="${DTB_ADDR:-0x80100000}"
DOM0_KERNEL_ADDR="${DOM0_KERNEL_ADDR:-0x80800000}"
RAMDISK_ADDR="${RAMDISK_ADDR:-0xe0000000}"

XEN_BIN="${XEN_BIN:-${XEN_DIR}/xen/xen}"
XEN_UB="${XEN_UB:-${BOOT_DIR}/xen-fvp.ub}"
DOM0_KERNEL="${DOM0_KERNEL:-${LINUX_BUILD_DIR}/arch/arm64/boot/Image}"
BASE_DTB="${BASE_DTB:-${LINUX_BUILD_DIR}/arch/arm64/boot/dts/arm/fvp-base-revc.dtb}"
DOM0_RAMDISK="${DOM0_RAMDISK:-${BASE_DIR}/initramfs.cpio.gz}"
AHCI_IMG="${AHCI_IMG:-${BASE_FVP_DIR}/empty-disk.img}"
FVP_VIRTIO_BLOCK_ENABLED="${FVP_VIRTIO_BLOCK_ENABLED:-1}"
FVP_VIRTIO_BLOCK_IMAGE="${FVP_VIRTIO_BLOCK_IMAGE:-${AHCI_IMG}}"

TELNET_PORT="${TELNET_PORT:-5000}"
HEADLESS="${HEADLESS:-0}"
RUN_TIMEOUT="${RUN_TIMEOUT:-0}"

usage() {
    cat <<EOF
Usage: $(basename "$0") <command>

Commands:
  status       Print resolved paths and current Xen branch/config hints
  source-status
              Print git provenance for source trees used by the build
  build-uboot  Build U-Boot into out/u-boot
  build-tfa    Build TF-A for the selected FVP_GIC_MODE without OP-TEE into out/tf-a
  build-bootloader
              Build U-Boot and TF-A/FIP
  build-linux  Build mainline Linux Image and FVP RevC DTB into out/linux
  build-xen    Build xen/xen from the current Xen worktree
  package      Create xen-fvp.ub and the Xen multiboot DTB under out/boot
  unpack-rootfs
              Unpack DOM0_RAMDISK into ROOTFS_DIR for editing
  pack-rootfs Repack ROOTFS_DIR into DOM0_RAMDISK and refresh package
  build        Run build-uboot, build-tfa, build-linux, build-xen, package
  run          Run FVP
  clean-logs   Remove FVP/UART logs under out/logs

Useful overrides:
  HEADLESS=1 RUN_TIMEOUT=120 ./run.sh run
  AUTO_BOOT=0 ./run.sh build-bootloader
  U_BOOT_BOOTDELAY=10 ./run.sh build-bootloader
  U_BOOT_EXTRA_COMMANDS_FILE=./my-u-boot-commands.txt ./run.sh package
  FVP_GIC_MODE=gicv3 ./run.sh run
  FVP_GIC_MODE=gicv4.0 ./run.sh run
  FVP_GIC_MODE=gicv4.1 FVP_INDIVIDUAL_DOORBELL_NOT_SUPPORTED=0 ./run.sh run
  AUTO_REBUILD_TFA=0 ./run.sh run
  XEN_GICV4_DIRECT_LPI=0 ./run.sh package
  XEN_IOMMU_BOOTARGS= ./run.sh package
  NUM_CORES=2 DOM0_MAX_VCPUS=2 ./run.sh package
  XEN_SCHED=credit2 XEN_SCHED_RATELIMIT_US=0 ./run.sh package
  XEN_XSM_BOOTARG=xsm=dummy ./run.sh package
  XEN_LOGLVL=warning XEN_GUEST_LOGLVL=warning XEN_SYNC_CONSOLE=0 DOM0_IGNORE_LOGLEVEL=0 DOM0_LOGLEVEL=4 ./run.sh package
  ROOTFS_DIR=./out/rootfs ./run.sh unpack-rootfs
  ROOTFS_DIR=./out/rootfs ./run.sh pack-rootfs
  ENABLE_XEN_PCI_PASSTHROUGH=0 ./run.sh build-xen
  REBUILD_UBOOT=0 ./run.sh build-uboot
  XEN_DIR=../xen FVP_GIC_MODE=gicv4.1 ./run.sh build-xen
  TELNET_PORT=5001 ./run.sh run
EOF
}

die() {
    echo "error: $*" >&2
    exit 1
}

need_file() {
    [[ -e "$1" ]] || die "missing required file: $1"
}

need_dir() {
    [[ -d "$1" ]] || die "missing required directory: $1"
}

mkdirs() {
    mkdir -p "${OUT_DIR}" "${BOOT_DIR}" "${LOG_DIR}" \
        "${U_BOOT_BUILD_DIR}" "${TF_A_BUILD_DIR}" "${LINUX_BUILD_DIR}"
}

stat_size_hex() {
    printf '0x%x\n' "$(stat -c '%s' "$1")"
}

git_repo_manifest() {
    local name="$1"
    local dir="$2"
    local upstream="${3:-}"
    local head branch dirty

    echo "[${name}]"
    echo "dir=${dir}"

    if ! git -C "${dir}" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        echo "git=no"
        echo
        return
    fi

    head="$(git -C "${dir}" rev-parse HEAD)"
    branch="$(git -C "${dir}" branch --show-current || true)"
    dirty="$(git -C "${dir}" status --short)"

    echo "git=yes"
    echo "head=${head}"
    echo "branch=${branch:-detached}"
    if [[ -n "${upstream}" ]] &&
       git -C "${dir}" rev-parse --verify "${upstream}" >/dev/null 2>&1; then
        echo "upstream=${upstream}"
        echo "ahead_behind=$(git -C "${dir}" rev-list --left-right --count HEAD...${upstream})"
    fi
    if [[ -n "${dirty}" ]]; then
        echo "dirty=yes"
        git -C "${dir}" status --short
    else
        echo "dirty=no"
    fi
    echo
}

source_status() {
    mkdirs

    {
        echo "generated_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        echo "fvp_gic_mode=${FVP_GIC_MODE}"
        echo
        git_repo_manifest "xen" "${XEN_DIR}" "xen/master"
        git_repo_manifest "linux" "${LINUX_DIR}" "origin/master"
        git_repo_manifest "tf-a" "${TF_A_DIR}" "origin/master"
        git_repo_manifest "u-boot" "${U_BOOT_DIR}" "origin/master"
        echo "[external-binaries]"
        echo "fvp_bin=${FVP_BIN}"
        echo "dom0_ramdisk=${DOM0_RAMDISK}"
        echo "ahci_img=${AHCI_IMG}"
    } > "${SOURCE_MANIFEST}"

    cat "${SOURCE_MANIFEST}"
}

show_status() {
    cat <<EOF
BASE_DIR=${BASE_DIR}
BASE_FVP_DIR=${BASE_FVP_DIR}
MAINLINE_SRC_DIR=${MAINLINE_SRC_DIR}
XEN_DIR=${XEN_DIR}
TF_A_DIR=${TF_A_DIR}
U_BOOT_DIR=${U_BOOT_DIR}
U_BOOT_BIN=${U_BOOT_BIN}
LINUX_DIR=${LINUX_DIR}
LINUX_BUILD_DIR=${LINUX_BUILD_DIR}
OUT_DIR=${OUT_DIR}
SOURCE_MANIFEST=${SOURCE_MANIFEST}
FVP_BIN=${FVP_BIN}
DOM0_KERNEL=${DOM0_KERNEL}
BASE_DTB=${BASE_DTB}
BOOT_DTB=${BOOT_DTB}
DOM0_RAMDISK=${DOM0_RAMDISK}
AHCI_IMG=${AHCI_IMG}
FVP_VIRTIO_BLOCK_ENABLED=${FVP_VIRTIO_BLOCK_ENABLED}
FVP_VIRTIO_BLOCK_IMAGE=${FVP_VIRTIO_BLOCK_IMAGE}
ROOTFS_DIR=${ROOTFS_DIR}
NUM_CORES=${NUM_CORES}
DOM0_MAX_VCPUS=${DOM0_MAX_VCPUS}
DOM0_VCPUS_PIN=${DOM0_VCPUS_PIN}
FVP_GIC_MODE=${FVP_GIC_MODE}
FVP_INDIVIDUAL_DOORBELL_NOT_SUPPORTED=${FVP_INDIVIDUAL_DOORBELL_NOT_SUPPORTED}
FVP_GICD_TYPER2=${FVP_GICD_TYPER2}
FVP_GICR_BASES=$(fvp_gicr_bases)
AUTO_BOOT=${AUTO_BOOT}
U_BOOT_BOOTDELAY=${U_BOOT_BOOTDELAY}
U_BOOT_BOOTCOMMAND=${U_BOOT_BOOTCOMMAND}
U_BOOT_BOOT_SCRIPT_ADDR=${U_BOOT_BOOT_SCRIPT_ADDR}
U_BOOT_BOOT_CMD=${U_BOOT_BOOT_CMD}
U_BOOT_BOOT_SCRIPT=${U_BOOT_BOOT_SCRIPT}
U_BOOT_EXTRA_COMMANDS_FILE=${U_BOOT_EXTRA_COMMANDS_FILE}
TF_A_CONFIG_STAMP=${TF_A_CONFIG_STAMP}
AUTO_REBUILD_TFA=${AUTO_REBUILD_TFA}
TF_A_GIC_ENABLE_V4_EXTN=$(tfa_gic_enable_v4_extn)
TF_A_GIC_EXT_INTID=$(tfa_gic_ext_intid)
XEN_GICV4_DIRECT_LPI=${XEN_GICV4_DIRECT_LPI}
XEN_IOMMU_BOOTARGS=${XEN_IOMMU_BOOTARGS}
XEN_SCHED=${XEN_SCHED}
XEN_SCHED_RATELIMIT_US=${XEN_SCHED_RATELIMIT_US}
XEN_WFI_BOOTARG=${XEN_WFI_BOOTARG}
XEN_XSM_BOOTARG=${XEN_XSM_BOOTARG}
XEN_LOGLVL=${XEN_LOGLVL}
XEN_GUEST_LOGLVL=${XEN_GUEST_LOGLVL}
XEN_SYNC_CONSOLE=${XEN_SYNC_CONSOLE}
XEN_CONSOLE_TIMESTAMPS=${XEN_CONSOLE_TIMESTAMPS}
DOM0_LOGLEVEL=${DOM0_LOGLEVEL}
DOM0_IGNORE_LOGLEVEL=${DOM0_IGNORE_LOGLEVEL}
ENABLE_XEN_PCI_PASSTHROUGH=${ENABLE_XEN_PCI_PASSTHROUGH}
EOF

    if git -C "${XEN_DIR}" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        git -C "${XEN_DIR}" status --short --branch
    fi

    if [[ -f "${XEN_DIR}/xen/.config" ]]; then
        grep -E 'CONFIG_(GICV3|GICV4|HAS_ITS|DOM0LESS_BOOT|ARM_SMMU|PCI_PASSTHROUGH|EXPERT)' \
            "${XEN_DIR}/xen/.config" || true
    fi
}

build_uboot() {
    need_dir "${U_BOOT_DIR}"
    mkdirs

    if [[ "${REBUILD_UBOOT}" != "1" ]]; then
        need_file "${U_BOOT_BIN}"
        cp "${U_BOOT_BIN}" "${U_BOOT_BUILD_DIR}/u-boot.bin"
        return
    fi

    make -C "${U_BOOT_DIR}" O="${U_BOOT_BUILD_DIR}" \
        ARCH=arm CROSS_COMPILE="${CROSS_COMPILE}" V=1 \
        vexpress_aemv8a_semi_defconfig
    need_file "${U_BOOT_DIR}/scripts/config"

    "${U_BOOT_DIR}/scripts/config" --file "${U_BOOT_BUILD_DIR}/.config" \
        --set-val BOOTDELAY "${U_BOOT_BOOTDELAY}" \
        -e CMD_SOURCE

    if [[ "${AUTO_BOOT}" == "1" ]]; then
        "${U_BOOT_DIR}/scripts/config" --file "${U_BOOT_BUILD_DIR}/.config" \
            -e USE_BOOTCOMMAND \
            --set-str BOOTCOMMAND "${U_BOOT_BOOTCOMMAND}"
    else
        "${U_BOOT_DIR}/scripts/config" --file "${U_BOOT_BUILD_DIR}/.config" \
            -d USE_BOOTCOMMAND
    fi

    make -C "${U_BOOT_DIR}" O="${U_BOOT_BUILD_DIR}" \
        ARCH=arm CROSS_COMPILE="${CROSS_COMPILE}" \
        olddefconfig
    make -j "${JOBS}" -C "${U_BOOT_DIR}" O="${U_BOOT_BUILD_DIR}" \
        ARCH=arm CROSS_COMPILE="${CROSS_COMPILE}"
}

tfa_gic_enable_v4_extn() {
    case "${FVP_GIC_MODE}" in
        gicv3)
            printf '0\n'
            ;;
        gicv4.0|gicv4.1)
            printf '1\n'
            ;;
        *)
            die "unsupported FVP_GIC_MODE=${FVP_GIC_MODE} (expected gicv3, gicv4.0 or gicv4.1)"
            ;;
    esac
}

tfa_gic_ext_intid() {
    if [[ "$(tfa_gic_enable_v4_extn)" == "1" ]]; then
        printf '1\n'
    else
        printf '0\n'
    fi
}

fvp_gicr_bases() {
    if [[ -n "${FVP_GICR_BASES}" ]]; then
        printf '%s\n' "${FVP_GICR_BASES}"
        return
    fi

    case "${FVP_GIC_MODE}" in
        gicv3)
            printf '%s\n' "${FVP_GICR_BASES_GICV3}"
            ;;
        gicv4.0|gicv4.1)
            printf '%s\n' "${FVP_GICR_BASES_GICV4}"
            ;;
        *)
            die "unsupported FVP_GIC_MODE=${FVP_GIC_MODE} (expected gicv3, gicv4.0 or gicv4.1)"
            ;;
    esac
}

write_tfa_config_stamp() {
    local stamp_file="$1"
    local bl33_sha tfa_head
    bl33_sha="$(sha256sum "${U_BOOT_BUILD_DIR}/u-boot.bin" | awk '{print $1}')"
    tfa_head="$(git -C "${TF_A_DIR}" rev-parse HEAD 2>/dev/null || printf 'unknown')"

    mkdir -p "$(dirname "${stamp_file}")"
    cat > "${stamp_file}" <<EOF
TF_A_DIR=${TF_A_DIR}
TF_A_HEAD=${tfa_head}
CROSS_COMPILE=${CROSS_COMPILE}
DEBUG=1
LOG_LEVEL=40
BUILD_BASE=${TF_A_BUILD_DIR}
PLAT=fvp
FVP_GIC_MODE=${FVP_GIC_MODE}
GIC_ENABLE_V4_EXTN=$(tfa_gic_enable_v4_extn)
GIC_EXT_INTID=$(tfa_gic_ext_intid)
BL33=${U_BOOT_BUILD_DIR}/u-boot.bin
BL33_SHA256=${bl33_sha}
EOF
}

tfa_config_matches() {
    local tmp

    [[ -f "${TF_A_CONFIG_STAMP}" ]] || return 1
    need_file "${U_BOOT_BUILD_DIR}/u-boot.bin"

    tmp="$(mktemp "${OUT_DIR}/tfa-config.XXXXXX")"
    write_tfa_config_stamp "${tmp}"
    if cmp -s "${tmp}" "${TF_A_CONFIG_STAMP}"; then
        local matched=0
    else
        local matched=$?
    fi
    rm -f "${tmp}"
    return "${matched}"
}

build_tfa() {
    local gic_enable_v4_extn gic_ext_intid

    need_dir "${TF_A_DIR}"
    need_file "${U_BOOT_BUILD_DIR}/u-boot.bin"
    mkdirs

    gic_enable_v4_extn="$(tfa_gic_enable_v4_extn)"
    gic_ext_intid="$(tfa_gic_ext_intid)"

    make realclean -C "${TF_A_DIR}" BUILD_BASE="${TF_A_BUILD_DIR}" PLAT=fvp

    make -j "${JOBS}" -C "${TF_A_DIR}" \
        CROSS_COMPILE="${CROSS_COMPILE}" \
        DEBUG=1 \
        LOG_LEVEL=40 \
        BUILD_BASE="${TF_A_BUILD_DIR}" \
        PLAT=fvp \
        GIC_ENABLE_V4_EXTN="${gic_enable_v4_extn}" \
        GIC_EXT_INTID="${gic_ext_intid}" \
        BL33="${U_BOOT_BUILD_DIR}/u-boot.bin" \
        all fip

    write_tfa_config_stamp "${TF_A_CONFIG_STAMP}"
}

ensure_tfa_current() {
    mkdirs

    if [[ "${AUTO_REBUILD_TFA}" != "1" ]]; then
        return
    fi

    if [[ ! -f "${U_BOOT_BUILD_DIR}/u-boot.bin" ]]; then
        echo "U-Boot BL33 is missing; building it before TF-A"
        build_uboot
    fi

    if [[ ! -f "${TF_A_BUILD_DIR}/fvp/debug/bl1.bin" ]] ||
       [[ ! -f "${TF_A_BUILD_DIR}/fvp/debug/fip.bin" ]] ||
       ! tfa_config_matches; then
        echo "TF-A config changed or artifacts are missing; rebuilding for FVP_GIC_MODE=${FVP_GIC_MODE}"
        build_tfa
    fi
}

build_linux() {
    need_dir "${LINUX_DIR}"
    mkdirs

    if [[ ! -f "${LINUX_BUILD_DIR}/.config" ]]; then
        make -C "${LINUX_DIR}" O="${LINUX_BUILD_DIR}" \
            ARCH="${ARCH}" CROSS_COMPILE="${CROSS_COMPILE}" \
            defconfig
    fi

    make -C "${LINUX_DIR}" O="${LINUX_BUILD_DIR}" \
        ARCH="${ARCH}" CROSS_COMPILE="${CROSS_COMPILE}" \
        olddefconfig
    make -j "${JOBS}" -C "${LINUX_DIR}" O="${LINUX_BUILD_DIR}" \
        ARCH="${ARCH}" CROSS_COMPILE="${CROSS_COMPILE}" \
        Image arm/fvp-base-revc.dtb
}

xen_config_symbol_exists() {
    local symbol="$1"

    grep -Rqs "^[[:space:]]*config[[:space:]]\\+${symbol}\\>" \
        "${XEN_DIR}/xen" 2>/dev/null
}

configure_xen() {
    need_dir "${XEN_DIR}/xen"

    if [[ ! -f "${XEN_DIR}/xen/.config" ]]; then
        make -C "${XEN_DIR}/xen" \
            XEN_TARGET_ARCH="${ARCH}" \
            CROSS_COMPILE="${CROSS_COMPILE}" \
            defconfig
    fi

    need_file "${XEN_DIR}/xen/scripts/config"
    "${XEN_DIR}/xen/scripts/config" --file "${XEN_DIR}/xen/.config" \
        -e ACPI \
        -e EXPERT \
        -e DOM0LESS_BOOT \
        -e ARM_SMMU_V3 \
        -e UNSUPPORTED \
        -e PERF_COUNTERS \
        -e PERF_ARRAYS \
        -e HAS_ITS

    if [[ "$(tfa_gic_enable_v4_extn)" == "1" ]]; then
        if ! xen_config_symbol_exists GICV4; then
            die "FVP_GIC_MODE=${FVP_GIC_MODE} needs Xen GICv4 support, but ${XEN_DIR} has no CONFIG_GICV4"
        fi
        "${XEN_DIR}/xen/scripts/config" --file "${XEN_DIR}/xen/.config" \
            -e GICV4
    elif xen_config_symbol_exists GICV4; then
        "${XEN_DIR}/xen/scripts/config" --file "${XEN_DIR}/xen/.config" \
            -d GICV4
    fi

    if [[ "${ENABLE_XEN_PCI_PASSTHROUGH}" == "1" ]]; then
        "${XEN_DIR}/xen/scripts/config" --file "${XEN_DIR}/xen/.config" \
            -e PCI_PASSTHROUGH
    else
        "${XEN_DIR}/xen/scripts/config" --file "${XEN_DIR}/xen/.config" \
            -d PCI_PASSTHROUGH
    fi
}

build_xen() {
    need_dir "${XEN_DIR}/xen"
    configure_xen
    make -C "${XEN_DIR}/xen" \
        XEN_TARGET_ARCH="${ARCH}" \
        CROSS_COMPILE="${CROSS_COMPILE}" \
        olddefconfig
    make -j "${JOBS}" -C "${XEN_DIR}/xen" \
        XEN_TARGET_ARCH="${ARCH}" \
        CROSS_COMPILE="${CROSS_COMPILE}"
}

check_rootfs_dir() {
    local rootfs_path out_path

    [[ -n "${ROOTFS_DIR}" ]] || die "ROOTFS_DIR must not be empty"
    [[ "${ROOTFS_DIR}" != "/" ]] || die "ROOTFS_DIR must not be /"

    rootfs_path="$(realpath -m "${ROOTFS_DIR}")"
    out_path="$(realpath -m "${OUT_DIR}")"

    case "${rootfs_path}" in
        "${out_path}"/*)
            ;;
        *)
            [[ "${ROOTFS_ALLOW_OUTSIDE:-0}" == "1" ]] ||
                die "ROOTFS_DIR must be under OUT_DIR unless ROOTFS_ALLOW_OUTSIDE=1: ${ROOTFS_DIR}"
            ;;
    esac
}

rootfs_nonempty() {
    [[ -d "${ROOTFS_DIR}" ]] && find "${ROOTFS_DIR}" -mindepth 1 -print -quit | grep -q .
}

unpack_rootfs() {
    need_file "${DOM0_RAMDISK}"
    mkdirs
    check_rootfs_dir

    if rootfs_nonempty; then
        if [[ "${ROOTFS_OVERWRITE:-0}" != "1" ]]; then
            die "ROOTFS_DIR is not empty: ${ROOTFS_DIR} (set ROOTFS_OVERWRITE=1 to replace it)"
        fi
        rm -rf "${ROOTFS_DIR}"
    fi

    mkdir -p "${ROOTFS_DIR}"
    (
        cd "${ROOTFS_DIR}"
        gzip -dc "${DOM0_RAMDISK}" | cpio -idm --quiet
    )

    cat <<EOF
rootfs unpacked at:
  ${ROOTFS_DIR}

Edit files there, then repack with:
  ROOTFS_DIR="${ROOTFS_DIR}" ./run.sh pack-rootfs
EOF
}

pack_rootfs() {
    local tmp backup

    need_dir "${ROOTFS_DIR}"
    need_file "${DOM0_RAMDISK}"
    mkdirs
    check_rootfs_dir

    tmp="$(mktemp "${OUT_DIR}/initramfs.cpio.gz.XXXXXX")"
    backup="${DOM0_RAMDISK}.bak-$(date +%Y%m%d-%H%M%S)"

    (
        cd "${ROOTFS_DIR}"
        find . -print0 | cpio --null -o -H newc --quiet | gzip -9 > "${tmp}"
    )

    cp -a "${DOM0_RAMDISK}" "${backup}"
    mv "${tmp}" "${DOM0_RAMDISK}"

    echo "rootfs repacked: ${DOM0_RAMDISK}"
    echo "backup: ${backup}"

    if [[ "${PACKAGE_AFTER_ROOTFS_PACK:-1}" == "1" ]]; then
        package_boot
    else
        echo "skipped package refresh; run ./run.sh package before booting"
    fi
}

package_boot() {
    need_file "${XEN_BIN}"
    need_file "${DOM0_KERNEL}"
    need_file "${BASE_DTB}"
    need_file "${DOM0_RAMDISK}"
    mkdirs

    mkimage -A arm64 -O linux -T kernel -C none \
        -a "${XEN_ADDR}" -e "${XEN_ADDR}" \
        -n "Xen FVP ${FVP_GIC_MODE}" \
        -d "${XEN_BIN}" "${XEN_UB}"

    local kernel_size ramdisk_size xen_bootargs dom0_bootargs
    kernel_size="$(stat_size_hex "${DOM0_KERNEL}")"
    ramdisk_size="$(stat_size_hex "${DOM0_RAMDISK}")"

    xen_bootargs="console=dtuart dom0_mem=${DOM0_MEM} maxcpus=${NUM_CORES} dom0_max_vcpus=${DOM0_MAX_VCPUS}"
    dom0_bootargs="earlycon=pl011,0x1c090000 console=hvc0 root=/dev/ram0 rw rdinit=/init init=/init clk_ignore_unused iommu.passthrough=1"

    if [[ -n "${XEN_LOGLVL}" ]]; then
        xen_bootargs="${xen_bootargs} loglvl=${XEN_LOGLVL}"
    fi
    if [[ -n "${XEN_GUEST_LOGLVL}" ]]; then
        xen_bootargs="${xen_bootargs} guest_loglvl=${XEN_GUEST_LOGLVL}"
    fi
    if [[ -n "${XEN_SYNC_CONSOLE}" && "${XEN_SYNC_CONSOLE}" != "0" ]]; then
        xen_bootargs="${xen_bootargs} sync_console=${XEN_SYNC_CONSOLE}"
    fi
    if [[ -n "${XEN_CONSOLE_TIMESTAMPS}" ]]; then
        xen_bootargs="${xen_bootargs} console_timestamps=${XEN_CONSOLE_TIMESTAMPS}"
    fi
    if [[ -n "${DOM0_IGNORE_LOGLEVEL}" && "${DOM0_IGNORE_LOGLEVEL}" != "0" ]]; then
        dom0_bootargs="${dom0_bootargs} ignore_loglevel"
    fi
    if [[ -n "${DOM0_LOGLEVEL}" ]]; then
        dom0_bootargs="${dom0_bootargs} loglevel=${DOM0_LOGLEVEL}"
    fi
    if [[ -n "${DOM0_VCPUS_PIN}" ]]; then
        xen_bootargs="${xen_bootargs} dom0_vcpus_pin=${DOM0_VCPUS_PIN}"
    fi
    if [[ -n "${XEN_SCHED}" ]]; then
        xen_bootargs="${xen_bootargs} sched=${XEN_SCHED}"
    fi
    if [[ -n "${XEN_SCHED_RATELIMIT_US}" ]]; then
        xen_bootargs="${xen_bootargs} sched_ratelimit_us=${XEN_SCHED_RATELIMIT_US}"
    fi
    if [[ -n "${XEN_WFI_BOOTARG}" ]]; then
        xen_bootargs="${xen_bootargs} ${XEN_WFI_BOOTARG}"
    fi
    if [[ -n "${XEN_XSM_BOOTARG}" ]]; then
        xen_bootargs="${xen_bootargs} ${XEN_XSM_BOOTARG}"
    fi
    if [[ "$(tfa_gic_enable_v4_extn)" == "1" ]]; then
        xen_bootargs="${xen_bootargs} gicv4_direct_lpi=${XEN_GICV4_DIRECT_LPI}"
    fi
    if [[ -n "${XEN_IOMMU_BOOTARGS}" ]]; then
        xen_bootargs="${xen_bootargs} ${XEN_IOMMU_BOOTARGS}"
    fi
    if [[ -n "${XEN_EXTRA_BOOTARGS}" ]]; then
        xen_bootargs="${xen_bootargs} ${XEN_EXTRA_BOOTARGS}"
    fi
    if [[ -n "${DOM0_EXTRA_BOOTARGS}" ]]; then
        dom0_bootargs="${dom0_bootargs} ${DOM0_EXTRA_BOOTARGS}"
    fi

    dtc -I dtb -O dts -o "${BOOT_DTS}" "${BASE_DTB}"
    cat >> "${BOOT_DTS}" <<EOF
/ {
    chosen {
        #address-cells = <2>;
        #size-cells = <2>;
        xen,xen-bootargs = "${xen_bootargs}";
        xen,dom0-bootargs = "${dom0_bootargs}";
        dom0@${DOM0_KERNEL_ADDR#0x} {
            compatible = "xen,linux-zimage", "xen,multiboot-module", "multiboot,module";
            reg = <0x0 ${DOM0_KERNEL_ADDR} 0x0 ${kernel_size}>;
        };
        dom0-ramdisk@${RAMDISK_ADDR#0x} {
            compatible = "xen,linux-initrd", "xen,multiboot-module", "multiboot,module";
            reg = <0x0 ${RAMDISK_ADDR} 0x0 ${ramdisk_size}>;
        };
    };
};
EOF
    dtc -I dts -O dtb -p 0x10000 -o "${BOOT_DTB}" "${BOOT_DTS}"

    cp "${DOM0_KERNEL}" "${BOOT_DIR}/Image"
    package_uboot_script
    source_status >/dev/null
}

write_uboot_commands() {
    # Keep all U-Boot commands here; package_uboot_script() wraps them into
    # a legacy script image and FVP preloads it at U_BOOT_BOOT_SCRIPT_ADDR.
    echo "setenv fdt_high 0xffffffffffffffff"

    if [[ -n "${U_BOOT_EXTRA_COMMANDS_FILE}" ]]; then
        need_file "${U_BOOT_EXTRA_COMMANDS_FILE}"
        cat "${U_BOOT_EXTRA_COMMANDS_FILE}"
    fi

    echo "bootm ${XEN_ADDR} - ${DTB_ADDR}"
}

package_uboot_script() {
    mkdirs

    [[ "${AUTO_BOOT}" == "1" ]] || return 0

    write_uboot_commands > "${U_BOOT_BOOT_CMD}"
    mkimage -A arm64 -O linux -T script -C none \
        -n "Xen FVP boot script" \
        -d "${U_BOOT_BOOT_CMD}" "${U_BOOT_BOOT_SCRIPT}"
}

run_fvp() {
    need_file "${FVP_BIN}"
    need_file "${FASTRAM_CFG}"
    need_file "${XEN_UB}"
    need_file "${BOOT_DIR}/Image"
    need_file "${BOOT_DTB}"
    need_file "${DOM0_RAMDISK}"
    need_file "${AHCI_IMG}"
    if [[ "${FVP_VIRTIO_BLOCK_ENABLED}" == "1" ]]; then
        need_file "${FVP_VIRTIO_BLOCK_IMAGE}"
    fi

    ensure_tfa_current
    need_file "${TF_A_BUILD_DIR}/fvp/debug/bl1.bin"
    need_file "${TF_A_BUILD_DIR}/fvp/debug/fip.bin"
    mkdirs

    local dtb="${BOOT_DTB}"
    local fvp_gicr_bases
    local telnet_port1=$((TELNET_PORT + 1))
    local telnet_port2=$((TELNET_PORT + 2))
    local telnet_port3=$((TELNET_PORT + 3))
    local -a terminal_args=()
    local -a gic_args=()
    local -a cmd=()
    fvp_gicr_bases="$(fvp_gicr_bases)"

    case "${FVP_GIC_MODE}" in
        gicv4.1)
            gic_args+=(
                -C has-gicv4.1=1
                -C gic_distributor.virtual-lpi-support=1
            )
            if [[ -n "${FVP_INDIVIDUAL_DOORBELL_NOT_SUPPORTED}" ]]; then
                gic_args+=(
                    -C "gic_distributor.individual-doorbell-not-supported=${FVP_INDIVIDUAL_DOORBELL_NOT_SUPPORTED}"
                )
            fi
            if [[ -n "${FVP_GICD_TYPER2}" ]]; then
                gic_args+=(
                    -C "gic_distributor.GICD_TYPER2=${FVP_GICD_TYPER2}"
                )
            fi
            ;;
        gicv4.0)
            gic_args+=(
                -C gic_distributor.virtual-lpi-support=1
            )
            ;;
        gicv3)
            ;;
        *)
            die "unsupported FVP_GIC_MODE=${FVP_GIC_MODE} (expected gicv3, gicv4.0 or gicv4.1)"
            ;;
    esac

    terminal_args+=(
        -C bp.terminal_0.start_telnet=0
        -C "bp.terminal_0.start_port=${TELNET_PORT}"
        -C bp.terminal_0.terminal_command=/bin/true
        -C bp.terminal_1.start_telnet=0
        -C "bp.terminal_1.start_port=${telnet_port1}"
        -C bp.terminal_1.terminal_command=/bin/true
        -C bp.terminal_2.start_telnet=0
        -C "bp.terminal_2.start_port=${telnet_port2}"
        -C bp.terminal_2.terminal_command=/bin/true
        -C bp.terminal_3.start_telnet=0
        -C "bp.terminal_3.start_port=${telnet_port3}"
        -C bp.terminal_3.terminal_command=/bin/true
    )

    if [[ "${HEADLESS}" == "1" ]]; then
        terminal_args+=(
            -C "bp.pl011_uart0.out_file=${LOG_DIR}/uart0.log"
            -C "bp.pl011_uart1.out_file=${LOG_DIR}/uart1.log"
            -C "bp.pl011_uart2.out_file=${LOG_DIR}/uart2.log"
            -C "bp.pl011_uart3.out_file=${LOG_DIR}/uart3.log"
        )
    fi

    if [[ "${AUTO_BOOT}" == "1" ]]; then
        package_uboot_script
        need_file "${U_BOOT_BOOT_SCRIPT}"
    fi

    cmd=(
        "${FVP_BIN}"
        --quantum=50000 --min-sync-latency=100
        --fast-ram "${FASTRAM_CFG}"
        -C bp.vis.disable_visualisation=1
        -C bp.secure_memory=0
        -C bp.virtio_net.enabled=1
        -C bp.virtio_net.hostbridge.userNetworking=1
        -C "bp.virtioblockdevice.enabled=${FVP_VIRTIO_BLOCK_ENABLED}"
        -C "bp.virtioblockdevice.image_path=${FVP_VIRTIO_BLOCK_IMAGE}"
        -C bp.refcounter.non_arch_start_at_default=1
        -C bp.pl011_uart0.unbuffered_output=0
        -C bp.pl011_uart1.unbuffered_output=0
        -C bp.ve_sysregs.exit_on_shutdown=1
        "${gic_args[@]}"
        -C "gic_distributor.reg-base-per-redistributor=${fvp_gicr_bases}"
        -C "pci.pcie_rc.ahci0.ahci.image_path=${AHCI_IMG}"
        -C cache_state_modelled=0
        -C cluster0.NUM_CORES=4
        -C cluster1.NUM_CORES=4
        -C cci550.addr_width=48
        -C "bp.secureflashloader.fname=${TF_A_BUILD_DIR}/fvp/debug/bl1.bin"
        -C "bp.flashloader0.fname=${TF_A_BUILD_DIR}/fvp/debug/fip.bin"
        "${terminal_args[@]}"
        --data "cluster0.cpu0=${XEN_UB}@${XEN_ADDR}"
        --data "cluster0.cpu0=${BOOT_DIR}/Image@${DOM0_KERNEL_ADDR}"
        --data "cluster0.cpu0=${dtb}@${DTB_ADDR}"
        --data "cluster0.cpu0=${DOM0_RAMDISK}@${RAMDISK_ADDR}"
    )

    if [[ "${HEADLESS}" != "1" ]]; then
        cat <<EOF

FVP console:
  telnet localhost ${TELNET_PORT}

EOF
        if [[ "${AUTO_BOOT}" == "1" ]]; then
            cat <<EOF
Boot script:
  ${U_BOOT_BOOT_SCRIPT}@${U_BOOT_BOOT_SCRIPT_ADDR}

EOF
        fi
        if [[ "${AUTO_BOOT}" != "1" ]]; then
            echo "Auto boot is disabled in the U-Boot build."
            echo
        fi
    fi

    if [[ "${AUTO_BOOT}" == "1" ]]; then
        cmd+=(--data "cluster0.cpu0=${U_BOOT_BOOT_SCRIPT}@${U_BOOT_BOOT_SCRIPT_ADDR}")
    fi

    if [[ "${RUN_TIMEOUT}" == "0" ]]; then
        "${cmd[@]}"
    else
        timeout --foreground "${RUN_TIMEOUT}" "${cmd[@]}"
    fi
}

clean_logs() {
    rm -f "${LOG_DIR}/uart0.log" "${LOG_DIR}/uart1.log" "${LOG_DIR}/fvp.log"
}

cmd="${1:-}"
case "${cmd}" in
    status)
        show_status
        ;;
    source-status)
        source_status
        ;;
    build-uboot)
        build_uboot
        ;;
    build-tfa)
        build_tfa
        ;;
    build-bootloader)
        build_uboot
        build_tfa
        ;;
    build-linux)
        build_linux
        ;;
    build-xen)
        build_xen
        ;;
    package)
        package_boot
        ;;
    unpack-rootfs|rootfs-unpack)
        unpack_rootfs
        ;;
    pack-rootfs|rootfs-pack)
        pack_rootfs
        ;;
    build)
        build_uboot
        build_tfa
        build_linux
        build_xen
        package_boot
        ;;
    run)
        run_fvp
        ;;
    clean-logs)
        clean_logs
        ;;
    ""|-h|--help|help)
        usage
        ;;
    *)
        usage >&2
        die "unknown command: ${cmd}"
        ;;
esac

#!/usr/bin/env bash
# =============================================================================
# EVACTIS SECURE — Phase 1 Jetson hardware & OS inspection (READ-ONLY)
#
# This script only READS system information. It never writes to, partitions,
# formats, mounts, unmounts or opens any block device for writing, never
# installs packages and never changes configuration.
#
# Usage (on the Jetson):
#   bash scripts/jetson-inspect.sh            # unprivileged: most sections
#   sudo bash scripts/jetson-inspect.sh       # adds udev/USB serials and kernel config detail
#
# Output: evactis-inspect-<hostname>-<UTC timestamp>.txt in the current
# directory. Send that file back for the Phase 1 hardware findings.
#
# Plug in ONE disposable USB flash drive before running, so USB identification
# can be checked. Do not plug in drives holding data you care about.
# =============================================================================
set -u
export LC_ALL=C

TS="$(date -u +%Y%m%dT%H%M%SZ)"
HOST="$(hostname 2>/dev/null || echo unknown)"
OUT="${EVACTIS_INSPECT_OUT:-./evactis-inspect-${HOST}-${TS}.txt}"

have() { command -v "$1" >/dev/null 2>&1; }

# Run a read-only command with a timeout, capturing output into the report.
run() {
  local title="$1"; shift
  {
    echo
    echo "### ${title}"
    echo "\$ $*"
    if have timeout; then
      timeout 60 "$@" 2>&1
    else
      "$@" 2>&1
    fi
    echo "[exit=$?]"
  } >>"$OUT"
}

# Read a file if it exists.
show() {
  local title="$1" file="$2"
  {
    echo
    echo "### ${title}"
    if [ -r "$file" ]; then
      tr -d '\000' <"$file"
      echo
    else
      echo "(not present or not readable: $file)"
    fi
  } >>"$OUT"
}

section() { printf '\n\n==================== %s ====================\n' "$1" >>"$OUT"; }

: >"$OUT" || { echo "cannot write $OUT" >&2; exit 1; }
{
  echo "EVACTIS SECURE — Jetson inspection report"
  echo "generated_utc=${TS}"
  echo "host=${HOST}"
  echo "euid=$(id -u)"
  echo "script_version=1"
} >>"$OUT"

# -----------------------------------------------------------------------------
section "1. BOARD IDENTITY"
show "Device-tree model"            /proc/device-tree/model
show "Device-tree compatible"       /proc/device-tree/compatible
show "L4T release (nv_tegra_release)" /etc/nv_tegra_release
run  "L4T / JetPack packages" sh -c "dpkg-query -W -f='\${Package} \${Version}\n' 'nvidia-l4t-core' 'nvidia-jetpack' 'nvidia-l4t-kernel' 2>/dev/null || true"
run  "Power model" sh -c "command -v nvpmodel >/dev/null && nvpmodel -q 2>&1 || echo 'nvpmodel not found'"
show "Module serial (if exposed)"    /proc/device-tree/serial-number

# -----------------------------------------------------------------------------
section "2. CPU / MEMORY"
run  "uname" uname -a
run  "CPU summary" sh -c "lscpu 2>/dev/null || cat /proc/cpuinfo"
run  "CPU crypto features (want: aes pmull sha1 sha2)" sh -c "grep -m1 -i '^Features' /proc/cpuinfo || true"
run  "Memory" free -h
run  "Swap devices (zram / swapfile)" sh -c "swapon --show 2>/dev/null || cat /proc/swaps"

# -----------------------------------------------------------------------------
section "3. OPERATING SYSTEM"
show "os-release" /etc/os-release
run  "lsb_release" sh -c "lsb_release -a 2>/dev/null || echo 'lsb_release not found'"
run  "glibc" sh -c "ldd --version 2>&1 | head -n1"
run  "Ubuntu Pro / ESM status" sh -c "command -v pro >/dev/null && pro status 2>&1 || echo 'ubuntu-advantage (pro) client not installed'"
run  "Pending security updates (simulated, nothing installed)" sh -c "apt-get -s -o Debug::NoLocking=1 upgrade 2>/dev/null | grep -c '^Inst' || true"
run  "Unattended upgrades enabled?" sh -c "cat /etc/apt/apt.conf.d/20auto-upgrades 2>/dev/null || echo 'not configured'"

# -----------------------------------------------------------------------------
section "4. STORAGE (system disk identification)"
run  "Block devices" lsblk -o NAME,KNAME,TYPE,SIZE,RO,RM,TRAN,VENDOR,MODEL,SERIAL,FSTYPE,MOUNTPOINT
run  "Root filesystem source" findmnt -n -o SOURCE,FSTYPE,OPTIONS /
run  "All mounts on block devices" sh -c "findmnt -rn -o SOURCE,TARGET,FSTYPE | grep '^/dev/' || true"
run  "Disk usage" df -h -x tmpfs -x devtmpfs
run  "Persistent by-id names" sh -c "ls -l /dev/disk/by-id/ 2>/dev/null || true"
run  "Boot config (extlinux)" sh -c "cat /boot/extlinux/extlinux.conf 2>/dev/null || echo 'not readable'"

# -----------------------------------------------------------------------------
section "5. USB CONTROLLER & ATTACHED DEVICES"
run  "USB topology (speed per port)" sh -c "lsusb -t 2>/dev/null || echo 'lsusb not found (usbutils)'"
run  "USB devices" sh -c "lsusb 2>/dev/null || true"
run  "USB host controllers (dmesg excerpt)" sh -c "dmesg 2>/dev/null | grep -iE 'xhci|tegra-xusb|usb [0-9-]+: new' | tail -n 40 || echo 'dmesg not readable (run with sudo)'"
for dev in /sys/block/sd*; do
  [ -e "$dev" ] || continue
  name="$(basename "$dev")"
  run "udev properties for /dev/${name}" sh -c "udevadm info --query=property --name=/dev/${name} 2>/dev/null | grep -E '^(ID_BUS|ID_VENDOR|ID_VENDOR_ID|ID_MODEL|ID_MODEL_ID|ID_SERIAL|ID_SERIAL_SHORT|ID_USB_DRIVER|ID_PATH|DEVTYPE|ID_PART_TABLE_TYPE|ID_FS_TYPE)='"
  show "/sys removable flag for ${name}" "$dev/removable"
  show "/sys size (512-byte sectors) for ${name}" "$dev/size"
  show "/sys logical block size for ${name}" "$dev/queue/logical_block_size"
  show "/sys max_sectors_kb for ${name}" "$dev/queue/max_sectors_kb"
done

# -----------------------------------------------------------------------------
section "6. KERNEL CRYPTO & DEVICE-MAPPER SUPPORT"
run  "Kernel crypto drivers for AES/XTS" sh -c "grep -E '^(name|driver|module)' /proc/crypto | paste - - - | grep -iE 'aes|xts' || true"
run  "Kernel config: dm-crypt, crypto, FUSE, filesystems" sh -c "
  if [ -r /proc/config.gz ]; then
    zcat /proc/config.gz | grep -E '^(CONFIG_DM_CRYPT|CONFIG_BLK_DEV_DM|CONFIG_CRYPTO_XTS|CONFIG_CRYPTO_AES_ARM64|CONFIG_CRYPTO_AES_ARM64_CE|CONFIG_CRYPTO_AES_ARM64_CE_BLK|CONFIG_CRYPTO_SHA512|CONFIG_CRYPTO_USER_API_SKCIPHER|CONFIG_FUSE_FS|CONFIG_EXFAT_FS|CONFIG_NTFS_FS|CONFIG_NTFS3_FS|CONFIG_VFAT_FS|CONFIG_BLK_DEV_LOOP)=' || echo 'none of the checked options set'
  else
    echo '/proc/config.gz not available'
  fi"
run  "Loaded modules of interest" sh -c "lsmod 2>/dev/null | grep -iE 'dm_crypt|dm_mod|fuse|exfat|ntfs|aes|xts|sha512' || echo 'none listed (may be built-in)'"

# -----------------------------------------------------------------------------
section "7. ENCRYPTION TOOLING (presence + versions only)"
run  "cryptsetup version" sh -c "cryptsetup --version 2>&1 || echo 'cryptsetup not installed'"
run  "cryptsetup VeraCrypt (tcrypt) option support" sh -c "cryptsetup --help 2>&1 | grep -iE 'veracrypt|tcrypt' || echo 'no tcrypt/veracrypt options listed'"
run  "cryptsetup benchmark (in-memory only, touches no device)" sh -c "cryptsetup benchmark -c aes-xts-plain64 -s 512 2>&1; cryptsetup benchmark -h sha512 2>&1 | tail -n 3"
run  "VeraCrypt version (if installed)" sh -c "veracrypt --text --version 2>&1 || echo 'veracrypt not installed'"
run  "FUSE" sh -c "ls -l /dev/fuse 2>&1; fusermount -V 2>&1 || true; pkg-config --modversion fuse 2>&1 || true"
run  "Filesystem tools" sh -c "for t in mkfs.exfat exfatfsck fsck.exfat mkfs.ntfs ntfsfix mkfs.vfat fsck.vfat sgdisk sfdisk wipefs blkid; do printf '%-12s ' \$t; command -v \$t || echo MISSING; done"
run  "Candidate packages in apt cache (not installed by this script)" sh -c "apt-cache policy cryptsetup exfat-fuse exfat-utils exfatprogs ntfs-3g libfuse-dev libwxgtk3.0-dev libpcsclite-dev yasm python3.8 python3.8-venv 2>/dev/null | grep -E '^[a-z0-9.-]+:|Installed|Candidate' || true"

# -----------------------------------------------------------------------------
section "8. BUILD TOOLCHAIN (for building VeraCrypt from source)"
run  "Compilers" sh -c "gcc --version 2>&1 | head -n1; g++ --version 2>&1 | head -n1; make --version 2>&1 | head -n1"
run  "wxWidgets" sh -c "wx-config --version 2>&1 || echo 'wx-config not found'"
run  "Python interpreters" sh -c "for p in python3 python3.6 python3.8 python3.9 python3.10 python3.11; do command -v \$p >/dev/null && echo \"\$p: \$(\$p --version 2>&1)\"; done"
run  "Node (optional, frontend tooling)" sh -c "node --version 2>&1 || echo 'node not installed'"

# -----------------------------------------------------------------------------
section "9. SECURITY POSTURE"
run  "Listening sockets" sh -c "ss -tulpn 2>/dev/null || netstat -tulpn 2>/dev/null || true"
run  "SSH service" sh -c "systemctl is-enabled ssh 2>&1; systemctl is-active ssh 2>&1"
run  "Firewall" sh -c "ufw status 2>&1 || echo 'ufw not installed'"
run  "Auto-mount daemons (udisks2 / desktop automount)" sh -c "systemctl is-active udisks2 2>&1; gsettings get org.gnome.desktop.media-handling automount 2>&1 || true"
run  "Users with login shells" sh -c "awk -F: '\$7 !~ /(nologin|false)\$/ {print \$1\":\"\$3\":\"\$7}' /etc/passwd"
run  "Clock / NTP (needed for audit timestamps)" sh -c "timedatectl 2>&1 || date -u"

{
  echo
  echo "==================== END OF REPORT ===================="
  echo "This report contains hardware serial numbers of attached devices."
  echo "Review it before sharing outside your team."
} >>"$OUT"

echo "Inspection complete: $OUT"

#!/usr/bin/env bash
# Build a pinned Debian guest rootfs for Firecracker. Run only in a disposable
# dedicated-host image-builder; this script never boots or executes guest code.
set -Eeuo pipefail
umask 077

if [[ ${EUID} -ne 0 ]]; then
  echo "must run as root in an isolated image-builder" >&2
  exit 2
fi
for tool in debootstrap chroot dracut mke2fs tune2fs truncate sha256sum install mountpoint umount systemctl curl tar xz; do
  command -v "$tool" >/dev/null 2>&1 || { echo "missing required tool: $tool" >&2; exit 2; }
done

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
OUT_DIR="${1:-$REPO_ROOT/build/firecracker-guest}"
OUT_DIR="$(mkdir -p "$OUT_DIR" && cd "$OUT_DIR" && pwd -P)"
ROOTFS="$OUT_DIR/rootfs"
ROOTFS_IMAGE="$OUT_DIR/rootfs.ext4"
SNAPSHOT="https://snapshot.debian.org/archive/debian/20261215T000000Z"
SUITE="forky"
ARCH="amd64"
JARVIS_UID="10001"
BUILD_FAILED=1
JARVIS_GID="10001"
SOURCE_DATE_EPOCH="1797292800"
export SOURCE_DATE_EPOCH

if [[ -e "$ROOTFS" || -e "$ROOTFS_IMAGE" ]]; then
  echo "refusing to overwrite existing guest build output" >&2
  exit 2
fi
if [[ ! -d "$REPO_ROOT/sandbox/firecracker_host" ]]; then
  echo "repository guest package not found" >&2
  exit 2
fi

mkdir -p "$ROOTFS"
cleanup() {
  if mountpoint -q "$ROOTFS/dev"; then umount -l "$ROOTFS/dev"; fi
  if mountpoint -q "$ROOTFS/proc"; then umount -l "$ROOTFS/proc"; fi
  if [[ "${BUILD_FAILED:-0}" == "1" ]]; then
    echo "guest image build failed; partial output retained for diagnosis" >&2
    if [[ -s "$ROOTFS/debootstrap/debootstrap.log" ]]; then
      echo "---- debootstrap failure details (last 160 lines) ----" >&2
      tail -n 160 "$ROOTFS/debootstrap/debootstrap.log" >&2
    fi
  fi
}
trap cleanup EXIT

debootstrap --arch="$ARCH" --variant=minbase \
  --components=main \
  --include=systemd,systemd-sysv,python3,libstdc++6,libgcc-s1,libatomic1,linux-image-cloud-amd64,dracut,iproute2,kmod,util-linux,e2fsprogs,ca-certificates \
  "$SUITE" "$ROOTFS" "$SNAPSHOT"

# Use the official upstream Node binary: Debian's package is built without
# Node TypeScript support, so --experimental-strip-types fails at runtime.
NODE_VERSION="24.22.2"
NODE_ARCHIVE="node-v${NODE_VERSION}-linux-x64.tar.xz"
NODE_SHA256="48cc0e21e048790e54c0cf5749c2725005313d652651c40b7a21feb9697aaf75"
curl --fail --location --silent --show-error \
  "https://nodejs.org/dist/v${NODE_VERSION}/${NODE_ARCHIVE}" -o "$OUT_DIR/$NODE_ARCHIVE"
printf '%s  %s\n' "$NODE_SHA256" "$OUT_DIR/$NODE_ARCHIVE" | sha256sum --check --status
install -d "$ROOTFS/usr/local/lib"
tar -xJf "$OUT_DIR/$NODE_ARCHIVE" -C "$ROOTFS/usr/local/lib"
ln -s "/usr/local/lib/node-v${NODE_VERSION}-linux-x64/bin/node" "$ROOTFS/usr/bin/node"
NODE_VERSION="$(chroot "$ROOTFS" /usr/bin/node --version)"
if [[ "$NODE_VERSION" != "v24.22.2" ]]; then
  echo "Pinned upstream Node.js runtime mismatch: expected v24.22.2, got $NODE_VERSION" >&2
  exit 1
fi

printf 'const jarvisTypeStripCheck: string = "node-typescript-ok"; console.log(jarvisTypeStripCheck);\n' > "$ROOTFS/tmp/jarvis-node-typescript-smoke.ts"
NODE_TS_CHECK="$(chroot "$ROOTFS" /usr/bin/node --experimental-strip-types /tmp/jarvis-node-typescript-smoke.ts)"
if [[ "$NODE_TS_CHECK" != "node-typescript-ok" ]]; then
  echo "Pinned Node.js runtime failed the TypeScript stripping smoke test" >&2
  exit 1
fi
rm -f "$ROOTFS/tmp/jarvis-node-typescript-smoke.ts"

install -d "$ROOTFS/usr/lib/python3/dist-packages/sandbox/firecracker_host"
install -m 0644 "$REPO_ROOT/sandbox/__init__.py" "$ROOTFS/usr/lib/python3/dist-packages/sandbox/__init__.py"
install -m 0644 "$REPO_ROOT/sandbox/firecracker_host/"*.py "$ROOTFS/usr/lib/python3/dist-packages/sandbox/firecracker_host/"
install -d "$ROOTFS/etc/systemd/system" "$ROOTFS/etc/modules-load.d" "$ROOTFS/etc/tmpfiles.d" "$ROOTFS/workspace" "$ROOTFS/output"
install -m 0644 "$REPO_ROOT/sandbox/firecracker_host/jarvis-guest.service" "$ROOTFS/etc/systemd/system/jarvis-guest.service"
cat > "$ROOTFS/etc/tmpfiles.d/jarvis-credentials.conf" <<'TMPFILES'
d /run/jarvis 0755 root root -
d /run/jarvis/credentials 0755 root root -
TMPFILES
printf '%s\n' 'vsock' 'vmw_vsock_virtio_transport' > "$ROOTFS/etc/modules-load.d/jarvis-vsock.conf"

install -d "$ROOTFS/etc/dracut.conf.d"
cat > "$ROOTFS/etc/dracut.conf.d/90-jarvis-firecracker.conf" <<'DRACUT'
hostonly="no"
add_drivers+=" virtio virtio_pci virtio_mmio virtio_blk ext4 vsock vmw_vsock_virtio_transport "
DRACUT

cat > "$ROOTFS/etc/fstab" <<'FSTAB'
/dev/vdb /workspace ext4 ro,nosuid,nodev,noexec 0 2
/dev/vdc /output ext4 rw,nosuid,nodev,noexec 0 2
/dev/vdd /run/jarvis/credentials ext4 ro,nosuid,nodev,noexec 0 2
FSTAB

cat > "$ROOTFS/etc/hostname" <<'HOSTNAME'
jarvis-firecracker-guest
HOSTNAME

chroot "$ROOTFS" /usr/sbin/groupadd --gid "$JARVIS_GID" jarvis
chroot "$ROOTFS" /usr/sbin/useradd --uid "$JARVIS_UID" --gid "$JARVIS_GID" --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin jarvis
systemctl --root="$ROOTFS" enable jarvis-guest.service
systemctl --root="$ROOTFS" mask getty@ttyS0.service serial-getty@ttyS0.service
KERNEL_CANDIDATE="$(find "$ROOTFS/boot" -maxdepth 1 -type f -name 'vmlinuz-*' -printf '%f\n' | sort -V | tail -n 1)"
if [[ -z "$KERNEL_CANDIDATE" ]]; then
  echo "Debian guest kernel package did not provide a bootable kernel" >&2
  exit 1
fi
KERNEL_VERSION="${KERNEL_CANDIDATE#vmlinuz-}"
KERNEL_CONFIG="$ROOTFS/boot/config-$KERNEL_VERSION"
if [[ ! -s "$KERNEL_CONFIG" ]]; then
  echo "Debian guest kernel config is missing" >&2
  exit 1
fi
for option in CONFIG_VIRTIO_MMIO CONFIG_VIRTIO_BLK CONFIG_EXT4_FS CONFIG_VSOCKETS CONFIG_VIRTIO_VSOCKETS; do
  if ! grep -Eq "^${option}=(y|m)$" "$KERNEL_CONFIG"; then
    echo "Guest kernel lacks required Firecracker driver: $option" >&2
    exit 1
  fi
done
install -m 0444 "$KERNEL_CONFIG" "$OUT_DIR/kernel.config"

chroot "$ROOTFS" /usr/bin/dracut --force --no-hostonly "/boot/initrd.img-$KERNEL_VERSION" "$KERNEL_VERSION"
install -m 0444 "$ROOTFS/boot/$KERNEL_CANDIDATE" "$OUT_DIR/vmlinux"
INITRD_CANDIDATE="initrd.img-$KERNEL_VERSION"
if [[ ! -s "$ROOTFS/boot/$INITRD_CANDIDATE" ]]; then
  echo "Debian guest initramfs was not generated for the selected kernel" >&2
  exit 1
fi
install -m 0444 "$ROOTFS/boot/$INITRD_CANDIDATE" "$OUT_DIR/initrd.img"

# Normalize file timestamps and ext4 metadata before producing the immutable
# base artifact. The guest root disk is attached read-only; only the dedicated
# output data disk is writable inside the VM.
find "$ROOTFS" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
truncate -s 2G "$ROOTFS_IMAGE"
E2FSPROGS_FAKE_TIME="$SOURCE_DATE_EPOCH" mke2fs -q -F -t ext4 -b 4096 \
  -U 7cbbf8e4-4a22-4f4c-9e8e-1b0f4d9f7c01 \
  -E hash_seed=7cbbf8e4-4a22-4f4c-9e8e-1b0f4d9f7c01,lazy_itable_init=0,lazy_journal_init=0 \
  -d "$ROOTFS" "$ROOTFS_IMAGE"
tune2fs -c 0 -i 0 "$ROOTFS_IMAGE" >/dev/null
chmod 0444 "$OUT_DIR/vmlinux" "$OUT_DIR/initrd.img" "$ROOTFS_IMAGE"
(
  cd "$OUT_DIR"
  sha256sum vmlinux initrd.img rootfs.ext4 > SHA256SUMS
)
KERNEL_CONFIG_SHA256="$(sha256sum "$OUT_DIR/kernel.config" | awk '{print $1}')"
printf 'suite=%s\nsnapshot=%s\narchitecture=%s\nkernel=%s\nnode=%s\nkernel_config_sha256=%s\n' "$SUITE" "$SNAPSHOT" "$ARCH" "$KERNEL_CANDIDATE" "$NODE_VERSION" "$KERNEL_CONFIG_SHA256" > "$OUT_DIR/BUILD-METADATA"
chmod 0444 "$OUT_DIR/SHA256SUMS" "$OUT_DIR/BUILD-METADATA" "$OUT_DIR/kernel.config"
chmod 0755 "$OUT_DIR"
BUILD_FAILED=0
echo "guest image artifacts built in $OUT_DIR (not yet KVM-qualified)"

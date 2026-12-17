#!/usr/bin/env bash
# For locally built/trusted images only. Never mount someone else's image as root.
set -euo pipefail
export LC_ALL=C.UTF-8
[[ $EUID == 0 && $# == 1 && -s $1 ]] || { echo "Usage: sudo bash $0 IMAGE.iso" >&2; exit 2; }
image=$(realpath -e -- "$1")
here=$(dirname -- "$(realpath -e -- "$0")")
tmp=$(mktemp -d -- "${LARP_TMPDIR:-/var/tmp}/larp-verify.XXXXXXXX")
cleanup() {
    if mountpoint -q "$tmp/root"; then umount "$tmp/root" || return; fi
    rm -rf --one-file-system -- "$tmp"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
xorriso -no_rc -indev "$image" -report_el_torito plain > "$tmp/boot-report"
grep -Eq 'El Torito boot img.*UEFI.*y' "$tmp/boot-report"
xorriso -no_rc -osirrox on -indev "$image" -extract / "$tmp/iso"
root=$tmp/iso
[[ -s $root/EFI/BOOT/BOOTx64.EFI || -s $root/EFI/BOOT/BOOTX64.EFI ]]
[[ -s $root/larp/boot/x86_64/vmlinuz-linux-cachyos ]]
for file in "$root"/loader/entries/*.conf; do
    grep -q 'vmlinuz-linux-cachyos' "$file"
    grep -q 'initramfs-linux-cachyos.img' "$file"
    grep -q 'checksum=y' "$file"
    ! grep -Eq '(%[A-Z_]+%|debug_shell|init=/bin/)' "$file" || exit 1
done
for package in linux-cachyos cachyos-keyring archlinux-keyring xfce4-session networkmanager nftables pyside6; do
    grep -q "^$package " "$root/larp/pkglist.x86_64.txt"
done
! grep -q '^linux ' "$root/larp/pkglist.x86_64.txt" || exit 1
(cd "$root/larp/x86_64" && sha512sum -c airootfs.sha512)
initramfs=$root/larp/boot/x86_64/initramfs-linux-cachyos.img
lsinitcpio "$initramfs" > "$tmp/initramfs-files"
grep -q 'hooks/archiso$' "$tmp/initramfs-files"
if grep -Eq '(^|/)(\.ssh|\.gnupg|private-keys-v1.d|ssh_host_.*_key|id_rsa|id_ed25519|[^/]*\.key)(/|$)' "$tmp/initramfs-files"; then
    echo "Unexpected sensitive path in initramfs" >&2
    exit 1
fi
mkdir "$tmp/root"
mount -t squashfs -o ro,loop,noexec,nodev,nosuid "$root/larp/x86_64/airootfs.sfs" "$tmp/root"
cmp -- "$root/larp/boot/x86_64/vmlinuz-linux-cachyos" "$tmp/root"/usr/lib/modules/*-cachyos/vmlinuz
python -IB "$here/check_root.py" "$tmp/root"
if [[ ${LARP_DEEP_CHECK:-0} == 1 ]]; then
    mkdir "$tmp/ramfs"
    (cd "$tmp/ramfs" && lsinitcpio --extract "$initramfs" >/dev/null)
    python -IB "$here/deep_scan.py" "$tmp/ramfs"
    python -IB "$here/deep_scan.py" "$tmp/iso"
    python -IB "$here/deep_scan.py" "$tmp/root"
fi
printf 'OK: UEFI, CachyOS kernel, initramfs, package manifest and SquashFS\n'

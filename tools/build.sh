#!/usr/bin/env bash
# Usage: sudo bash tools/build.sh [--offline /path/to/verified-mirror]
set -euo pipefail
umask 022
export LC_ALL=C.UTF-8
export PATH=/usr/local/sbin:/usr/local/bin:/usr/bin
unset CDPATH BASH_ENV ENV PYTHONHOME PYTHONPATH
cd -- "$(dirname -- "$0")/.."
project=$PWD
offline=
if (($#)); then
    [[ $# == 2 && $1 == --offline ]] || { echo "Usage: $0 [--offline MIRROR]" >&2; exit 2; }
    offline=$(realpath -e -- "$2")
    [[ $offline =~ ^/[a-zA-Z0-9._/-]+$ ]] || exit 2
    for repo in core extra cachyos; do
        [[ -s "$offline/$repo/$repo.db" ]] || { echo "Missing mirror database: $repo" >&2; exit 2; }
    done
fi
[[ $EUID == 0 && $(uname -m) == x86_64 && -e /etc/arch-release ]] ||
    { echo 'Build as root on a current Arch Linux x86_64 host.' >&2; exit 1; }
for tool in mkarchiso python pacman-key gpg gpgconf curl bsdtar xorriso unsquashfs sha256sum; do
    command -v "$tool" >/dev/null || { echo "Missing program: $tool" >&2; exit 1; }
done
python -IB tools/audit.py
python -IB -m unittest discover -s tests
base=$(realpath -e -- "${LARP_TMPDIR:-/var/tmp}")
[[ $base =~ ^/[a-zA-Z0-9._/-]+$ && $base != "$project" && $base != "$project/"* ]] ||
    { echo 'Choose an external Linux directory without spaces for LARP_TMPDIR.' >&2; exit 1; }
scratch=$(mktemp -d -- "$base/larplinux.XXXXXXXX")
trust=$(mktemp -d /run/larp-trust.XXXXXXXX)
cleanup() {
    gpgconf --homedir "$trust/gnupg" --kill all >/dev/null 2>&1 || true
    rm -rf --one-file-system -- "$trust"
    # Never descend through mounts left by an interrupted pacstrap.
    if findmnt -rn -o TARGET | grep -F "$scratch/" >/dev/null; then
        echo "Mounts still present, inspect $scratch before cleanup." >&2
    else
        rm -rf --one-file-system -- "$scratch"
    fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM
python -IB tools/audit.py --stage "$scratch/profile"
bash tools/trust.sh "$trust/gnupg" "$offline"
profile=$scratch/profile
config=$profile/pacman.conf
{
    echo '[options]'
    echo 'Architecture = auto'
    echo 'SigLevel = Required DatabaseOptional'
    echo 'LocalFileSigLevel = Required'
    echo 'RemoteFileSigLevel = Required'
    echo 'NoExtract = usr/bin/mbedtls3_* usr/bin/xdg-email'
    echo 'ParallelDownloads = 5'
    echo "GPGDir = $trust/gnupg"
    echo "CacheDir = $scratch/cache"
    for repo in core extra cachyos; do
        echo "[$repo]"
        if [[ -n $offline ]]; then
            echo "Server = file://$offline/$repo/"
        elif [[ $repo == cachyos ]]; then
            echo 'Server = https://mirror.cachyos.org/repo/$arch/$repo'
            echo 'Server = https://cdn77.cachyos.org/repo/$arch/$repo'
        else
            cat "$profile/airootfs/usr/local/lib/larplinux/live/mirrorlist"
        fi
    done
} > "$config"
mkdir "$scratch/cache" "$scratch/out"
mkarchiso -v -w "$scratch/work" -o "$scratch/out" "$profile"
images=("$scratch/out/"*.iso)
[[ ${#images[@]} == 1 && -s ${images[0]} ]]
image=${images[0]}
bash tools/verify-iso.sh "$image"
dest=$project/out
[[ ! -L "$dest" ]] || exit 1
mkdir -p -- "$dest"
filename=${image##*/}
[[ ! -e "$dest/$filename" && ! -L "$dest/$filename" ]] ||
    { echo "File exists: $dest/$filename. Move the old build before rebuilding." >&2; exit 1; }
(
    cd "$scratch/out"
    sha256sum -- "$filename" > "$filename.sha256"
    cp -- "$scratch/work/iso/larp/pkglist.x86_64.txt" "$filename.packages.txt"
    for f in "$filename" "$filename.sha256" "$filename.packages.txt"; do
        [[ ! -e "$dest/$f" && ! -L "$dest/$f" ]] || exit 1
        mv -n -- "$f" "$dest/"
    done
    cd "$dest"
    sha256sum -c "$filename.sha256"
)
printf 'Ready: %s/%s\n' "$dest" "$filename"

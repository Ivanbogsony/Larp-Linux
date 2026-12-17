#!/usr/bin/env bash
# Executed by build.sh in a private, disposable directory. Never touch the
# host's pacman trust database or read its secret keys.
set -euo pipefail
export LC_ALL=C
readonly fingerprint=882DCFE48E2051D48E2562ABF3B607488DB35A47
readonly package=cachyos-keyring-20240331-1-any.pkg.tar.zst
readonly digest=a0df7a06ddd0f315b46ca9353886f786922083d0a4a4502e440473005a20d6a4
export GNUPGHOME=$1
offline=${2:-}
mkdir -m 700 -- "$GNUPGHOME"
cd "$GNUPGHOME"
if [[ -n $offline ]]; then
    cp -- "$offline/cachyos/$package" bootstrap.pkg
else
    curl -fsSL --proto '=https' --proto-redir '=https' --retry 3 --connect-timeout 15 \
        "https://mirror.cachyos.org/repo/x86_64/cachyos/$package" -o bootstrap.pkg
fi
printf '%s  bootstrap.pkg\n' "$digest" | sha256sum --check -
bsdtar -xOf bootstrap.pkg usr/share/pacman/keyrings/cachyos.gpg > signing.pub
actual=$(gpg --batch --with-colons --show-keys signing.pub |
    awk -F: '$1=="pub"{next_is_primary=1} $1=="fpr" && next_is_primary {print $10; next_is_primary=0}')
if [[ $actual != "$fingerprint" ]]; then
    echo 'Unexpected CachyOS signing fingerprint.' >&2
    exit 1
fi
pacman-key --gpgdir "$GNUPGHOME" --init
pacman-key --gpgdir "$GNUPGHOME" --populate archlinux
pacman-key --gpgdir "$GNUPGHOME" --add signing.pub
pacman-key --gpgdir "$GNUPGHOME" --lsign-key "$fingerprint"

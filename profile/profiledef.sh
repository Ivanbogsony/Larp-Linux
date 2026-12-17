#!/usr/bin/env bash
# shellcheck disable=SC2034
iso_name="larplinux"
iso_label="LARP_$(date -u --date="@${SOURCE_DATE_EPOCH:-$(date +%s)}" +%Y%m)"
iso_publisher="Иван Бог Сони"
iso_application="LarpLinux Live and Installer"
iso_version="$(date -u --date="@${SOURCE_DATE_EPOCH:-$(date +%s)}" +%Y.%m.%d)"
install_dir="larp"
bootmodes=('uefi.systemd-boot')
pacman_conf="pacman.conf"
airootfs_image_type="squashfs"
airootfs_image_tool_options=('-comp' 'zstd' '-Xcompression-level' '5' '-b' '256K')
file_permissions=(
    ["/usr/local/bin/larp"]="0:0:755"
    ["/usr/local/lib/larplinux/live/install"]="0:0:755"
    ["/usr/local/lib/larplinux/live/start"]="0:0:755"
    ["/usr/local/lib/larplinux/live/prepare"]="0:0:755"
)

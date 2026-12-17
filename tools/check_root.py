#!/usr/bin/env python3
"""Check an unmodified, read-only LarpLinux root from the finished ISO."""
import hashlib
import os
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit import Problem, check_file, require, raise_error


def verify(root):
    def read(rel):
        p = root / rel
        require(p.is_file() and p.resolve().is_relative_to(root), f"{rel}: file missing or external")
        return p.read_text(encoding="utf-8")

    def empty(rel):
        directory = root / rel
        if directory.exists():
            require(not directory.is_symlink() and directory.is_dir(), f"{rel}: not a local directory")
            require(not any(directory.iterdir()), f"{rel}: should be empty")

    for path in ("etc/pacman.d/gnupg", "etc/NetworkManager/system-connections", "home",
                 "var/lib/iwd", "var/lib/bluetooth", "var/cache/pacman/pkg", "var/tmp",
                 "root/.ssh", "root/.gnupg", "etc/wireguard"):
        empty(path)
    for path in ("usr/bin/xdg-email", "etc/lightdm/lightdm.conf.d/90-live.conf", "var/lib/systemd/credential.secret",
                 "var/lib/systemd/random-seed", "etc/pacman.d/hooks/zz-larplinux.hook",
                 "etc/polkit-1/rules.d/20-larp-installer.rules", "etc/crypttab.initramfs"):
        require(not os.path.lexists(root / path), f"{path}: must not be in the image")
    require(not list((root / "usr/bin").glob("mbedtls3_*")), "mbedTLS sample programs in image")
    require(read("etc/machine-id").strip() in {"", "uninitialized"}, "machine ID baked into the image")
    require("ID=larplinux\n" in read("etc/os-release"), "wrong release name")
    require(read("usr/local/share/larplinux/ready").strip() == "LarpLinux", "preparation hook failed")
    require("larp:" not in read("etc/passwd"), "live account embedded in image")
    for line in read("etc/shadow").splitlines():
        require(line.split(":")[1] in ("!", "*", "!!", "!*", "!*LOCK*"), "unlocked account or password hash")
    require(not (root / "etc/shadow").stat().st_mode & 0o007, "world-readable shadow file")
    config = read("etc/pacman.conf")
    require("SigLevel = Required DatabaseOptional" in config and "LocalFileSigLevel = Required" in config,
            "package signature policy missing")
    require(not re.search(r"(?mi)^(?:.*SigLevel.*(?:Never|TrustAll)|GPGDir\s*=|.*file://)", config),
            "unsafe or build-only package settings")
    require(config.index("[core]") < config.index("[extra]") < config.index("[cachyos]"),
            "unexpected repository order")
    for config_text in (config, read("etc/pacman.d/mirrorlist")):
        for line in config_text.splitlines():
            if line.lstrip().startswith("Server"):
                require(line.split("=", 1)[-1].strip().startswith("https://"), "non-HTTPS mirror")
    keys = root / "usr/share/pacman/keyrings/cachyos.gpg"
    require(hashlib.sha256(keys.read_bytes()).hexdigest() ==
            "7f17cd0469e2b986d6c11ad8481a67705a20c5f968b198321a603567c4005576",
            "CachyOS public keyring changed; verify the new fingerprint before updating the pin")
    require(read("usr/share/pacman/keyrings/cachyos-trusted").strip() ==
            "882DCFE48E2051D48E2562ABF3B607488DB35A47:4:", "unexpected CachyOS trust root")
    require(read("etc/nftables.conf").count("policy drop;") >= 2, "firewall is permissive")
    resolver = read("etc/systemd/resolved.conf.d/60-larp.conf").splitlines()
    require("LLMNR=no" in resolver and "MulticastDNS=no" in resolver, "multicast resolver enabled")
    system = root / "etc/systemd/system"
    for name in ("multi-user.target.wants/NetworkManager.service", "multi-user.target.wants/nftables.service",
                 "graphical.target.wants/larp-live.service", "display-manager.service"):
        unit = system / name
        require(unit.is_symlink(), f"{name}: not enabled")
        if name == "display-manager.service":
            require(os.readlink(unit).endswith("/lightdm.service"), "unexpected display manager")
    for name in ("sshd.service", "sshd.socket", "sshd@.service", "sshdgenkeys.service",
                 "../system-generators/systemd-ssh-generator"):
        unit = system / name
        require(unit.is_symlink() and os.readlink(unit) == "/dev/null", f"{name}: not masked")
    for name in ("usr/local/bin/larp", "usr/local/lib/larplinux/live/install",
                 "usr/local/lib/larplinux/live/start", "usr/local/lib/larplinux/hub.py"):
        file = root / name
        info = file.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                f"{name}: wrong owner or mode")
        if not name.endswith(".py"):
            require(info.st_mode & 0o111 == 0o111, f"{name}: not executable")
    for item in [root / "etc/sudoers", *(root / "etc/sudoers.d").glob("*")]:
        if item.is_file():
            require(not re.search(r"(?m)^[^#\n]*NOPASSWD", item.read_text()), "password-free sudo")
    sensitive = re.compile(r"^(?:id_(?:rsa|ed25519|ecdsa|dsa)|authorized_keys\d*|ssh_host_.*_key|"
                           r"\.env(?:\..*)?|\.netrc|\.git-credentials|.*\.(?:p12|pfx|ppk|kdbx|nmconnection|key))$", re.I)
    count = 0
    for folder in ("etc", "usr/local", "root", "home", "var/lib", "opt"):
        for directory, _, files in os.walk(root / folder, onerror=raise_error):
            for name in files:
                p = Path(directory) / name
                rel = p.relative_to(root)
                require(not sensitive.fullmatch(name), f"{rel}: sensitive path")
                info = p.lstat()
                if not stat.S_ISREG(info.st_mode):
                    continue
                # pacman's installed-package metadata is not a user configuration.
                if rel.parts[:3] == ("var", "lib", "pacman"):
                    continue
                if folder == "usr/local":
                    require(info.st_uid == 0 and not info.st_mode & 0o022, f"{rel}: writable by non-root")
                check_file(p, rel)
                count += 1
    print(f"OK: checked {count} local and configuration files, accounts, units and package policy")


if __name__ == "__main__":
    try:
        verify(Path(sys.argv[1]).resolve(strict=True))
    except (OSError, Problem, ValueError) as error:
        sys.exit(f"Root audit failed: {error}")

"""Read-only local checks. Run as the desktop user, no shell and no network."""
import os
from pathlib import Path
import platform
import subprocess

from storage import INSTALLER, live_session


def query(*command):
    try:
        result = subprocess.run(["/usr/bin/" + command[0], *command[1:]], timeout=4,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, errors="replace",
                                env={"PATH": "/usr/bin", "LC_ALL": "C", "SYSTEMD_COLORS": "0"})
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode and not (command[0] == "systemctl" and result.stdout.strip() == "masked"):
        return None
    return result.stdout.strip()


def signature_policy():
    def required(value):
        flags = set(value.split())
        return (bool(flags & {"PackageRequired", "Required"})
                and not (flags & {"Never", "PackageNever", "Optional", "PackageOptional",
                                  "TrustAll", "PackageTrustAll"}))

    defaults = query("pacman-conf", "SigLevel")
    repos = query("pacman-conf", "--repo-list")
    if not defaults or not repos or not required(defaults):
        return False
    for repo in repos.splitlines():
        flags = query("pacman-conf", "--repo", repo, "SigLevel")
        if flags is None or not required(flags or defaults):
            return False
    return True


def root_volume():
    source = query("findmnt", "-rn", "-o", "SOURCE", "-M", "/")
    if not source or not source.startswith("/dev/"):
        return "Не удалось определить устройство"
    layers = query("lsblk", "-snro", "TYPE", source)
    if not layers:
        return "Не удалось определить устройство"
    return "dm-crypt" if "crypt" in layers.split() else "Шифрование dm-crypt не обнаружено"


def inspect():
    live = live_session()
    kernel = platform.release()
    yield "Ядро", kernel, kernel.endswith("-cachyos")
    active = query("systemctl", "is-active", "nftables.service") == "active"
    yield "Межсетевой экран", "Служба nftables активна" if active else "Проверь службу nftables", active
    generator = Path("/etc/systemd/system-generators/systemd-ssh-generator")
    masked = (generator.is_symlink() and generator.readlink() == Path("/dev/null") and
              all(query("systemctl", "is-enabled", name) == "masked"
                  for name in ("sshd.service", "sshd.socket", "sshd@.service")))
    yield "SSH-сервер", "Автозапуск заблокирован" if masked else "Проверь настройки sshd", masked
    signed = signature_policy()
    yield "Пакеты", "Подписи обязательны" if signed else "Проверь SigLevel в pacman.conf", signed
    if live:
        yield "Системный раздел", "Live с установочного носителя", None
    else:
        protected = not os.path.lexists(INSTALLER) and not Path("/etc/lightdm/lightdm.conf.d/90-live.conf").exists()
        yield "Режим работы", "Установленная система" if protected else "Обнаружена конфигурация Live", protected
        yield "Системный раздел", root_volume(), None


def summary():
    checks = list(inspect())
    for name, value, state in checks:
        status = {True: "OK", False: "!", None: "i"}[state]
        print(f"[{status:>2}]  {name:<20}  {value}")
    return int(any(state is False for _, _, state in checks))

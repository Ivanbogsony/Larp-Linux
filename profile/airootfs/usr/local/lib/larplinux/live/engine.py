"""LarpLinux offline installation. Accepts secrets only via a private stdin pipe."""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid

from storage import SOURCE, Refused, disks, live_session, select, validate

BASE = Path("/usr/local/lib/larplinux/live")
BOOT = Path("/run/archiso/bootmnt")
ESP_TYPE = "C12A7328-F81F-11D2-BA4B-00A0C93EC93B"
LINUX_TYPE = "0FC63DAF-8483-4772-8E79-3D69D8477DE4"
LUKS_TYPE = "CA7D7CCB-63ED-4C53-861C-1742536059CC"
# This source is the read-only, pre-login squashfs. Live writes are on a different mount.
OMIT = (
    "boot/*", "run/*", "sys/*", "dev/*", "proc/*", "tmp/*", "home/*", "root/*",
    "version", "var/log/*", "var/lib/systemd/random-seed", "var/lib/systemd/credential.secret",
    "etc/machine-id", "etc/pacman.d/gnupg", "etc/NetworkManager/system-connections/*",
    "etc/mkinitcpio.conf.d/90-larp-live.conf", "etc/systemd/system/larp-live.service",
    "etc/systemd/system/graphical.target.wants/larp-live.service", "usr/local/lib/larplinux/live",
    "etc/pacman.d/hooks/zz-larplinux.hook", "usr/local/share/larplinux/ready",
)
BINARIES = ("sfdisk", "wipefs", "udevadm", "mkfs.fat", "mkfs.ext4", "cryptsetup", "rsync",
            "mount", "umount", "findmnt", "blkid", "blockdev", "arch-chroot", "bootctl",
            "systemctl", "chpasswd", "useradd", "pacman-key", "mkinitcpio", "visudo")


def report(percent, message):
    try:
        print(json.dumps({"percent": percent, "message": message}, ensure_ascii=False), flush=True)
    except BrokenPipeError:
        # A lost graphical session must not stop a write halfway through.
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())


def run(*arguments, data=b"", capture=False, timeout=600):
    # Exceptions and stderr from PAM/cryptsetup must never be shown verbatim.
    args = [os.fspath(a) for a in arguments]
    try:
        result = subprocess.run(args, input=data, timeout=timeout, check=False,
                                stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise Refused("Превышено время ожидания. Проверь носитель и питание.") from None
    if result.returncode:
        # Only names from constant program lists, never arguments or the input buffer.
        command = args[3] if args[0] == "arch-chroot" else args[0]
        raise Refused(f"Ошибка {command} (код {result.returncode}).")
    if capture:
        return result.stdout.decode("utf-8", "replace").strip()


def check_source(caller):
    if not live_session() or caller != str(pwd.getpwnam("larp").pw_uid):
        raise Refused("Запуск разрешён только из активного Live-сеанса LarpLinux.")
    if not Path("/sys/firmware/efi/efivars").is_dir():
        raise Refused("Перезагрузи компьютер в режиме UEFI.")
    if not BOOT.is_mount() or not (SOURCE / "usr/local/share/larplinux/ready").is_file():
        raise Refused("Исходный носитель LarpLinux недоступен.")
    details = run("findmnt", "-rn", "-o", "FSTYPE,OPTIONS", "-M", SOURCE, capture=True).split()
    if len(details) != 2 or details[0] != "squashfs" or "ro" not in details[1].split(","):
        raise Refused("Нужен оригинальный неизменяемый образ LarpLinux.")
    flags = Path("/proc/cmdline").read_text().split()
    if "checksum=y" not in flags or "copytoram=n" not in flags:
        raise Refused("Для установки нужна штатная загрузка ISO с проверкой целостности.")
    if any(not os.access("/usr/bin/" + name, os.X_OK) for name in BINARIES):
        raise Refused("На Live-носителе отсутствуют необходимые инструменты.")
    kernels = list((SOURCE / "usr/lib/modules").glob("*-cachyos/vmlinuz"))
    if len(kernels) != 1 or not kernels[0].is_file():
        raise Refused("В образе не найдено единственное ядро CachyOS.")
    return kernels[0]


def verify_node(disk):
    info = os.lstat(disk.path)
    sysfs = Path("/sys/class/block") / disk.name
    if (not stat.S_ISBLK(info.st_mode)
            or f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}" != disk.devno
            or int((sysfs / "diskseq").read_text()) != disk.sequence
            or int((sysfs / "size").read_text()) * 512 != disk.size):
        raise Refused("Носитель изменился во время проверки. Установка остановлена.")


def check_samples(fd, size):
    # Sample the GPT, common partition starts and spaced regions in between. This
    # deliberately rejects more disks, but cannot prove a whole disk is empty.
    mib = 1024**2
    zero = bytes(mib)
    offsets = {0, mib, 1024 * mib, 1025 * mib, size - mib}
    offsets.update(size * n // (8 * mib) * mib for n in range(1, 8))
    for offset in sorted(offsets):
        if os.pread(fd, mib, offset) != zero:
            raise Refused("В проверенных областях диска есть данные. Выбери пустой диск.")


def blank_only(disk):
    verify_node(disk)
    if run("blockdev", "--getro", disk.path, capture=True) != "0":
        raise Refused("Носитель недоступен для записи.")
    signatures = json.loads(run("wipefs", "--no-act", "--json", disk.path, capture=True))
    if signatures.get("signatures") != []:
        raise Refused("Найдены сигнатуры данных. Выбери пустой диск.")
    live_dev = run("findmnt", "-rn", "-o", "SOURCE", "-M", BOOT, capture=True)
    if not live_dev.startswith("/dev/"):
        raise Refused("Не удалось определить загрузочный носитель.")
    ancestors = run("lsblk", "-srn", "-o", "NAME", live_dev, capture=True).splitlines()
    if not ancestors or disk.name in ancestors:
        raise Refused("Нельзя перезаписывать загрузочный носитель.")
    fd = os.open(disk.path, os.O_RDONLY | os.O_EXCL | os.O_NOFOLLOW)
    try:
        check_samples(fd, disk.size)
    finally:
        os.close(fd)


def partition(disk, encrypted):
    root_type = LUKS_TYPE if encrypted else LINUX_TYPE
    table = (f"label: gpt\n\nsize=1GiB, type={ESP_TYPE}, name=LARP-EFI\n"
             f"type={root_type}, name=LARP-ROOT\n")
    verify_node(disk)
    run("sfdisk", "--lock=nonblock", "--wipe=never", "--wipe-partitions=never",
        disk.path, data=table.encode("ascii"))
    run("udevadm", "settle", "--timeout=30")
    for number in (1, 2):
        part = Path(disk.part(number))
        sysfs = Path("/sys/class/block") / part.name
        for _ in range(50):
            if part.is_block_device() and (sysfs / "partition").is_file():
                break
            time.sleep(0.1)
        else:
            raise Refused("Ядро не обнаружило новый раздел.")
        verify_node(disk)
        if (part.is_symlink() or sysfs.resolve().parent.name != disk.name
                or int((sysfs / "partition").read_text()) != number
                or any((sysfs / "holders").iterdir())
                or run("lsblk", "-dnro", "MOUNTPOINTS", part, capture=True)):
            raise Refused("Новый раздел уже занят или относится к другому устройству.")


def identifier(path, *, fat=False):
    value = run("blkid", "-p", "-s", "UUID", "-o", "value", path, capture=True)
    pattern = r"[\dA-F]{4}-[\dA-F]{4}" if fat else r"[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}"
    if not re.fullmatch(pattern, value, re.ASCII | re.I):
        raise Refused("Не удалось получить UUID файловой системы.")
    return value


def create_volumes(disk, obj, cleanup):
    esp, raw = disk.part(1), disk.part(2)
    verify_node(disk)
    run("mkfs.fat", "-F", "32", "-n", "LARPEFI", esp)
    verify_node(disk)
    if obj["encrypted"]:
        report(20, "Создаю зашифрованный том LUKS2")
        phrase = obj.pop("passphrase").encode("ascii")
        mapper = "larp-" + uuid.uuid4().hex[:12]
        run("cryptsetup", "luksFormat", "--type", "luks2", "--pbkdf", "argon2id",
            "--batch-mode", "--key-file", "-", raw, data=phrase)
        luks = identifier(raw)
        run("cryptsetup", "open", "--type", "luks2", "--key-file", "-", raw, mapper, data=phrase)
        del phrase
        cleanup.callback(run, "cryptsetup", "close", mapper)
        device = "/dev/mapper/" + mapper
        options = f"rd.luks.name={luks}=larproot root=/dev/mapper/larproot"
    else:
        device = raw
        options = ""
    verify_node(disk)
    run("mkfs.ext4", "-q", "-L", "LarpLinux", device)
    filesystem = identifier(device)
    return esp, device, filesystem, options or "root=UUID=" + filesystem


def copy_progress(lines):
    """Translate only byte/percentage counters. Never forward filenames or stderr."""
    previous = -1
    for line in lines:
        match = re.match(r"^\s*([0-9,]{1,24})\s+(\d{1,3})%\s", line, re.ASCII)
        if not match:
            continue
        amount = match[1].replace(",", "")
        percent = int(match[2])
        if not amount or not previous < percent <= 100:
            continue
        previous = percent
        copied = f"{int(amount) / 1024**3:.2f}".replace(".", ",")
        report(30 + percent * 24 // 100, f"Копирую систему с ISO   ·   {copied} ГиБ   ·   {percent}% данных")


def run_copy(*args):
    def expired(*_):
        raise TimeoutError

    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, encoding="ascii",
                          errors="replace", start_new_session=True) as proc:
        handler = signal.signal(signal.SIGALRM, expired)
        try:
            signal.alarm(5400)
            copy_progress(proc.stdout)
            code = proc.wait()
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            raise Refused("Время копирования истекло. Проверь носитель и диск.") from None
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, handler)
    if code:
        raise Refused(f"Ошибка копирования с ISO (rsync, код {code}).")


def copy_root(target):
    exclusions = ["--exclude=/" + pattern for pattern in OMIT]
    run_copy("rsync", "-aHAXx", "--numeric-ids", "--no-inc-recursive",
             "--info=progress2,name0", "--outbuf=N", *exclusions,
             SOURCE.as_posix() + "/", target.as_posix() + "/")


def write(target, name, text, mode=0o644):
    path = target / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise Refused("Отказ записи по символической ссылке.")
    path.write_text(text, encoding="utf-8")
    if not name.startswith("boot/"):
        path.chmod(mode)


def chroot(target, *command, **kwargs):
    run("arch-chroot", "-r", target, *command, **kwargs)


def configure(target, obj, filesystem, efi_uuid):
    user, host = obj["username"], obj["hostname"]
    write(target, "etc/hostname", host + "\n")
    write(target, "etc/hosts", f"127.0.0.1 localhost\n::1 localhost\n127.0.1.1 {host}.localdomain {host}\n")
    write(target, "etc/fstab",
          f"UUID={filesystem} / ext4 defaults,noatime 0 1\n"
          f"UUID={efi_uuid} /boot vfat umask=0077,nodev,nosuid,noexec 0 2\n")
    write(target, "etc/machine-id", "", 0o444)
    write(target, "etc/mkinitcpio.conf.d/90-larp.conf", (BASE / "target.conf").read_text())
    # No account, policy, keyring or network profiles from the running session.
    chroot(target, "useradd", "--create-home", "--user-group", "--groups", "wheel",
           "--shell", "/bin/bash", user)
    chroot(target, "chpasswd", data=(user + ":" + obj.pop("password") + "\n").encode())
    chroot(target, "passwd", "-l", "root")
    write(target, "etc/sudoers.d/10-larp-wheel", "%wheel ALL=(ALL:ALL) ALL\n", 0o440)
    chroot(target, "visudo", "-c")
    # Use a new local trust database on each installation, not the builder's.
    report(62, "Создаю локальную связку ключей для pacman")
    chroot(target, "pacman-key", "--init", timeout=900)
    report(68, "Импортирую открытые ключи Arch Linux и CachyOS")
    chroot(target, "pacman-key", "--populate", "archlinux", "cachyos", timeout=1800)


def make_bootable(target, kernel, options):
    report(78, "Собираю initramfs для этого компьютера")
    shutil.copyfile(kernel, target / "boot/vmlinuz-linux-cachyos")
    chroot(target, "mkinitcpio", "-p", "linux-cachyos", timeout=1800)
    report(91, "Устанавливаю systemd-boot на выбранный диск")
    chroot(target, "bootctl", "--esp-path=/boot", "--variables=no", "install")
    run("systemctl", "--root=" + str(target), "enable", "systemd-boot-update.service")
    write(target, "boot/loader/loader.conf",
          "default larplinux.conf\ntimeout 3\neditor no\nconsole-mode keep\n")
    write(target, "boot/loader/entries/larplinux.conf",
          "title LarpLinux\nlinux /vmlinuz-linux-cachyos\ninitrd /initramfs-linux-cachyos.img\n"
          f"options {options} rw rootfstype=ext4\n")
    for path in ("boot/EFI/BOOT/BOOTX64.EFI", "boot/initramfs-linux-cachyos.img",
                 "boot/vmlinuz-linux-cachyos", "boot/loader/entries/larplinux.conf"):
        if not (target / path).is_file() or (target / path).stat().st_size == 0:
            raise Refused("Не хватает файлов загрузки. Не загружайся с этого диска.")
    for path in ("etc/lightdm/lightdm.conf.d/90-live.conf", "usr/local/lib/larplinux/live",
                 "etc/mkinitcpio.conf.d/90-larp-live.conf", "home/larp"):
        if (target / path).exists():
            raise Refused("В целевой системе остались настройки Live-режима.")


def install(obj, caller):
    validate(obj)
    report(2, "Проверяю носитель и режим UEFI")
    kernel = check_source(caller)
    for db in ("passwd", "group"):
        lines = (SOURCE / "etc" / db).read_text().splitlines()
        if any(line.startswith(obj["username"] + ":") for line in lines):
            raise Refused("Имя уже занято системной учётной записью.")
    os.unshare(os.CLONE_NEWNS)
    run("mount", "--make-rprivate", "/")
    run("udevadm", "settle", "--timeout=30")
    disk = select(disks(), obj)
    blank_only(disk)
    report(6, "Создаю GPT, раздел EFI и системный раздел")
    disk = select(disks(), obj)
    partition(disk, obj["encrypted"])
    with contextlib.ExitStack() as stack:
        esp, device, filesystem, options = create_volumes(disk, obj, stack)
        target = Path(tempfile.mkdtemp(prefix="larp-", dir="/run"))
        stack.callback(target.rmdir)
        run("mount", "-t", "ext4", device, target)
        stack.callback(run, "umount", target)
        report(30, "Копирую систему с ISO. Это может занять несколько минут")
        copy_root(target)
        (target / "boot").mkdir(exist_ok=True)
        run("mount", "-t", "vfat", "-o", "umask=0077,nodev,nosuid,noexec", esp, target / "boot")
        stack.callback(run, "umount", target / "boot")
        report(55, "Настраиваю пользователя, доступ и файловые системы")
        configure(target, obj, filesystem, identifier(esp, fat=True))
        make_bootable(target, kernel, options)
        report(97, "Записываю изменения и отключаю разделы")
        run("sync", "-f", target)
        run("sync", "-f", target / "boot")
    report(100, "Установка завершена")


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise Refused("Повторяющиеся поля в запросе.")
    return fields


def main(caller):
    try:
        signal.alarm(30)
        raw = sys.stdin.buffer.read(8193)
        signal.alarm(0)
        if len(raw) > 8192:
            raise Refused("Слишком большой запрос.")
        obj = json.loads(raw, object_pairs_hook=unique_fields)
        validate(obj)
        del raw
        with open("/run/larp-install.lock", "a", encoding="ascii") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            install(obj, caller)
        return 0
    except Refused as error:
        report(-1, str(error))
    except BlockingIOError:
        report(-1, "Установка уже выполняется.")
    except Exception as error:
        # Never serialize exceptions containing user data or tracebacks.
        report(-1, f"Остановка установки ({type(error).__name__}).")
    return 1

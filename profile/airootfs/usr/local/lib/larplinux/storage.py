"""Shared, non-privileged disk discovery and validation. No writes in this module."""
from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
import sys

GIB = 1024**3
MIN_SIZE = 24 * GIB
SOURCE = Path("/run/archiso/airootfs")
INSTALLER = Path("/usr/local/lib/larplinux/live/install")
DISK_NAME = re.compile(r"(?:[sv]d[a-z]{1,3}|xvd[a-z]{1,3}|nvme\d+n\d+|mmcblk\d+)", re.ASCII)
RESERVED = {"root", "larp", "nobody", "daemon", "admin", "systemd", "bin", "sys", "wheel"}
CONFIG_KEYS = {"disk", "identity", "confirmation", "username", "hostname", "password",
               "encrypted", "passphrase", "acknowledged"}


class Refused(ValueError):
    """Only these public, fixed messages may be forwarded by the root process."""


def live_session():
    if sys.platform != "linux" or not INSTALLER.is_file() or not SOURCE.is_mount():
        return False
    return "larp.live=1" in Path("/proc/cmdline").read_text().split()


@dataclass(frozen=True)
class Disk:
    name: str
    model: str
    size: int
    devno: str
    sequence: int
    reason: str = ""

    @property
    def path(self):
        return "/dev/" + self.name

    @property
    def identity(self):
        return f"{self.name}/{self.devno}/{self.sequence}/{self.size}"

    @property
    def confirmation(self):
        return "ERASE " + self.name

    @property
    def description(self):
        return f"{self.path}   ·   {self.size / GIB:.1f} ГиБ   ·   {self.model or 'Диск'}"

    def part(self, number):
        if number not in (1, 2):
            raise Refused("Неверный номер раздела.")
        return self.path + ("p" if self.name[-1].isdigit() else "") + str(number)


def classify(row, sequence, busy):
    """Unknown or missing safety data must not silently become 'empty'."""
    name = row.get("name", "")
    if row.get("type") != "disk" or not DISK_NAME.fullmatch(name):
        return None
    size = int(row.get("size") or 0)
    devno = row.get("maj:min") or ""
    if (row.get("path") != "/dev/" + name or not re.fullmatch(r"[0-9]+:[0-9]+", devno)
            or sequence <= 0 or not {"mountpoints", "fstype", "pttype", "tran"} <= row.keys()):
        reason = "Не удалось подтвердить устройство"
    elif row.get("ro") not in (0, False, "0"):
        reason = "Только для чтения"
    elif row.get("rm") not in (0, False, "0") or row["tran"] in {"usb", "iscsi", "fc"}:
        reason = "Съёмный или внешний носитель"
    elif busy or any(row["mountpoints"] or ()):
        reason = "Используется системой"
    elif row.get("children") or row["pttype"] or row["fstype"]:
        reason = "Есть разделы или файловая система"
    elif size < MIN_SIZE:
        reason = "Нужно не менее 24 ГиБ"
    else:
        reason = ""
    model = " ".join((row.get("model") or "").split())[:46]
    model = "".join(c for c in model if c.isprintable() and c != "&")
    suffix = re.sub(r"[^a-zA-Z0-9]", "", str(row.get("serial") or ""))[-6:]
    if suffix:
        model = f"{model or 'Диск'}   ·   S/N …{suffix}"
    return Disk(name, model, size, devno, sequence, reason)


def disks():
    fields = "NAME,PATH,TYPE,SIZE,RO,RM,TRAN,MODEL,SERIAL,MAJ:MIN,MOUNTPOINTS,FSTYPE,PTTYPE"
    data = subprocess.run(
        ["/usr/bin/lsblk", "--json", "--tree", "--bytes", "--output", fields],
        check=True, capture_output=True, timeout=15, encoding="utf-8", errors="replace")
    found = []
    for row in json.loads(data.stdout)["blockdevices"]:
        name = row.get("name", "")
        if not DISK_NAME.fullmatch(name):
            continue
        root = Path("/sys/class/block") / name
        try:
            seq = int((root / "diskseq").read_text())
            busy = any((root / "holders").iterdir()) or any(
                (p / "partition").is_file() for p in root.iterdir())
        except (OSError, ValueError):
            seq, busy = 0, True
        disk = classify(row, seq, busy)
        if disk:
            found.append(disk)
    return found


def select(candidates, obj):
    selected = [d for d in candidates if d.name == obj["disk"] and d.identity == obj["identity"]]
    if len(selected) != 1 or selected[0].reason:
        raise Refused("Диск занят, изменился или непригоден. Обнови список.")
    disk = selected[0]
    if obj["acknowledged"] is not True or obj["confirmation"] != disk.confirmation:
        raise Refused("Требуется точное подтверждение выбранного диска.")
    return disk


def check_user(username, hostname, password, encrypted, passphrase):
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", username) or username in RESERVED:
        raise Refused("Логин должен начинаться с латинской буквы. Допустимы a–z, 0–9, _ и -.")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", hostname) or hostname == "localhost":
        raise Refused("Для имени ПК используй строчные латинские буквы, цифры и дефис внутри имени.")
    if (len(password) < 12 or len(password.encode()) > 128 or not password.isprintable()
            or ":" in password or password != password.strip() or len(set(password)) < 4):
        raise Refused("Пароль должен содержать от 12 символов, без двоеточия и пробелов по краям.")
    if type(encrypted) is not bool:
        raise Refused("Укажи режим шифрования.")
    if encrypted:
        if (not re.fullmatch(r"[\x20-\x7e]{12,128}", passphrase)
                or passphrase != passphrase.strip() or len(set(passphrase)) < 4):
            raise Refused("Для LUKS2 введи 12–128 символов в английской раскладке, без пробелов по краям.")
        if passphrase == password:
            raise Refused("Для диска и пользователя нужны разные пароли.")
    elif passphrase:
        raise Refused("Отключено шифрование, но указан пароль диска.")


def validate(obj):
    if not isinstance(obj, dict) or set(obj) != CONFIG_KEYS:
        raise Refused("Неверный формат запроса.")
    for key in CONFIG_KEYS - {"encrypted", "acknowledged"}:
        if not isinstance(obj[key], str) or len(obj[key]) > 160:
            raise Refused("Неверный формат данных.")
    if not DISK_NAME.fullmatch(obj["disk"]):
        raise Refused("Недопустимый диск.")
    check_user(obj["username"], obj["hostname"], obj["password"], obj["encrypted"], obj["passphrase"])

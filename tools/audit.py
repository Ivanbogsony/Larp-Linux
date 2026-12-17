#!/usr/bin/env python3
"""Fail closed on sensitive files, surprising build inputs and common secret formats."""
import argparse
import hashlib
from pathlib import Path
import os
import re
import shutil
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "profile/airootfs/usr/local/lib/larplinux"))
from catalog import MOVIES, PICTURES, TOPICS, matching_header

MIB = 1024**2
OUTPUT = re.compile(r"larplinux-[0-9]{4}\.[0-9]{2}\.[0-9]{2}-x86_64\.iso(?:\.sha256|\.packages\.txt)?")
BAD_COMPONENTS = {".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".pki",
                  "private-keys-v1.d", "openpgp-revocs.d", "gnupg", ".secrets", ".password-store"}
BAD_NAME = re.compile(
    r"^(?:\.env(?:\..*)?|id_(?:rsa|dsa|ecdsa|ed25519).*|ssh_host_.*|authorized_keys.*|"
    r"\.netrc|\.npmrc|\.pypirc|\.git-credentials|\.bash_history|\.zsh_history|"
    r"credentials?(?:\..*)?|secrets?(?:\..*)?|.*(?:credentials|secrets)\.(?:json|ya?ml|toml)|"
    r"shadow-?|gshadow-?|machine-id|random-seed|credential\.secret|wpa_supplicant\.conf|"
    r".*\.(?:key|pem|pfx|p12|p7b|ppk|kdbx|asc|gpg|jks|ovpn|nmconnection|der|crt|csr))$", re.I)
PRIVATE = re.compile(rb"-----BEGIN (?:[A-Z0-9 -]{1,32} )?PRIVATE KEY(?: BLOCK)?-----")
RULES = (
    ("private key", PRIVATE),
    ("access token", re.compile(
        rb"(?<![A-Za-z0-9])(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|"
        rb"glpat-[A-Za-z0-9_-]{18,}|xox[baprs]-[A-Za-z0-9-]{15,}|AKIA[A-Z0-9]{16}|"
        rb"ASIA[A-Z0-9]{16}|AIza[0-9A-Za-z_-]{35}|sk-(?:proj-)?[A-Za-z0-9_-]{30,}|"
        rb"[0-9]{8,12}:A[A-Za-z0-9_-]{33,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{15,})")),
    ("URL credentials", re.compile(rb"(?i)\b(?:https?|ssh|s?ftp)://[^/\s@]+:[^/\s@]+@")),
    ("authorization header", re.compile(rb"(?i)authorization:\s*(?:basic|bearer)\s+[a-z0-9_/.+=-]{12,}")),
    ("password hash", re.compile(rb"\$(?:[156]|2[aby]|y|argon2id)\$[./a-zA-Z0-9=,+$-]{18,}")),
    ("literal credential", re.compile(
        rb"""(?im)^[ \t]*(?:export\s+)?["']?(?:[\w-]*[_-])?(?:pass(?:word|wd|phrase)|secret|api[_-]?key|token|psk|client_secret)["']?\s*[:=]\s*["']?[A-Za-z0-9_+./!=@%~-]{8,}["']?[,;]?[ \t]*$""")),
)


class Problem(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Problem(message)


def check_name(rel):
    bad = {part.casefold() for part in rel.parts} & BAD_COMPONENTS
    require(not bad and not BAD_NAME.fullmatch(rel.name), f"{rel}: sensitive path")


def check_data(data, rel):
    data = data.removeprefix(b"\xef\xbb\xbf")
    for reason, pattern in RULES:
        if pattern.search(data):
            raise Problem(f"{rel}: {reason}")
    if b"\x00" in data and (data.startswith((b"\xff\xfe", b"\xfe\xff")) or data[:1024].count(0) > 160):
        # Catch common UTF-16 exports, too.
        normalized = data.removeprefix(b"\xff\xfe").removeprefix(b"\xfe\xff").replace(b"\x00", b"")
        for reason, pattern in RULES:
            if pattern.search(normalized):
                raise Problem(f"{rel}: {reason}")


def check_file(path, rel):
    tail = b""
    with path.open("rb") as stream:
        while part := stream.read(MIB):
            sample = tail + part
            check_data(sample, rel)
            tail = sample[-2048:]


def regular_files(base):
    for directory, folders, files in os.walk(base, onerror=raise_error):
        here = Path(directory)
        if here == base and ".git" in folders:
            folders.remove(".git")
        for name in folders + files:
            path = here / name
            rel = path.relative_to(base)
            info = path.lstat()
            require(not stat.S_ISLNK(info.st_mode) and not path.is_junction(), f"{rel}: link")
            check_name(rel)
            if stat.S_ISDIR(info.st_mode):
                continue
            require(stat.S_ISREG(info.st_mode), f"{rel}: unexpected file type")
            yield path, rel


def check_image(image):
    """Validate a prior build stored in out/. The Linux build also inspects its contents."""
    digest_file = image.with_name(image.name + ".sha256")
    packages = image.with_name(image.name + ".packages.txt")
    for path in (digest_file, packages):
        require(not path.is_symlink() and path.is_file() and path.stat().st_size <= MIB,
                f"Missing or invalid build metadata: {path.name}")
    with image.open("rb") as stream:
        stream.seek(16 * 2048)
        pvd = stream.read(2048)
        require(pvd.startswith(b"\x01CD001\x01") and pvd[40:45] == b"LARP_"
                and pvd[574:702].rstrip() == b"LARPLINUX LIVE AND INSTALLER",
                f"{image.name}: invalid LarpLinux ISO header")
        require(int.from_bytes(pvd[80:84], "little") * 2048 == image.stat().st_size,
                f"{image.name}: ISO length mismatch")
        stream.seek(0)
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    require(digest_file.read_text(encoding="ascii").strip() == f"{digest}  {image.name}",
            f"{image.name}: SHA-256 mismatch")
    require(any(s.startswith("linux-cachyos ") for s in packages.read_text(encoding="utf-8").splitlines()),
            f"{image.name}: unexpected package list")
    print(f"OK: ISO header, size, manifest and SHA-256 for {image.name}")


def raise_error(error):
    raise error


def media_type(path, rel):
    ext = path.suffix.casefold()
    size = path.stat().st_size
    with path.open("rb") as stream:
        header = stream.read(32)
    require(ext in MOVIES | PICTURES and matching_header(ext, header), f"{rel}: unexpected media format")
    require(0 < size <= (24 if ext in PICTURES else 200) * MIB, f"{rel}: media too large")
    return size


def media_plan(root):
    total = 0
    background = False
    counters = {name: 0 for name in TOPICS}
    for path in sorted((root / "media").rglob("*"), key=lambda p: p.as_posix().casefold()):
        if path.is_dir():
            require(path.name in TOPICS and path.parent == root / "media", f"Unexpected folder: {path.name}")
            continue
        rel = path.relative_to(root / "media")
        if rel.as_posix() == "README.md":
            continue
        if rel.as_posix() in ("wallpaper.jpg", "wallpaper.png"):
            require(not background, "Choose only one wallpaper")
            background = True
            target = path.name
        else:
            require(len(rel.parts) == 2 and rel.parts[0] in TOPICS, f"{rel}: unknown topic")
            if rel.name == ".gitkeep":
                continue
            topic = rel.parts[0]
            counters[topic] += 1
            target = f"{topic}/{counters[topic]:04d}{path.suffix.lower()}"
        total += media_type(path, rel)
        require(total <= 1024 * MIB, "Media exceeds 1 GiB")
        yield path, Path("airootfs/usr/local/share/larplinux/media") / target


def check_history(root):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.DEVNULL)
    config = root / ".git/config"
    if config.is_file():
        check_file(config, ".git/config")
    # Inspect reachable local blobs, including files removed in a later commit.
    ids = git("rev-list", "--objects", "--all", "--no-object-names").splitlines()
    if not ids:
        return 0
    rows = subprocess.check_output(
        ["git", "-C", str(root), "cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)"],
        input=b"\n".join(ids) + b"\n").splitlines()
    count = 0
    for row in rows:
        digest, kind, size = row.decode("ascii").split()
        if kind != "blob":
            continue
        require(int(size) <= 200 * MIB, f"Git blob {digest[:12]} too large to inspect")
        check_data(git("cat-file", "blob", digest), "Git blob " + digest[:12])
        count += 1
    return count


def project(root, stage=None):
    manifest = (root / "tools/profile.list").read_text(encoding="utf-8").splitlines()
    expected = set(manifest)
    actual = set()
    count = 0
    for path, rel in regular_files(root):
        if rel.parts[0] == "out":
            require(len(rel.parts) == 2 and OUTPUT.fullmatch(rel.name), f"{rel}: unexpected build output")
            if rel.suffix == ".iso":
                check_image(path)
                continue
            require(path.stat().st_size <= MIB, f"{rel}: invalid metadata")
        if rel.parts[0] == "profile":
            if "__pycache__" in rel.parts and rel.suffix == ".pyc":
                check_file(path, rel)
                continue
            actual.add(Path(*rel.parts[1:]).as_posix())
            require(b"\r" not in path.read_bytes(), f"{rel}: use LF line endings")
        check_file(path, rel)
        count += 1
    require(actual == expected and len(manifest) == len(expected),
            "Profile manifest mismatch: " + ", ".join(sorted(actual ^ expected)))
    transfers = list(media_plan(root))
    history = check_history(root) if (root / ".git").exists() else 0
    if stage is not None:
        require(not stage.resolve().is_relative_to(root.resolve()), "Use a separate build directory")
        stage.mkdir(mode=0o755)
        for path, dest in [(root / "profile" / name, Path(name)) for name in manifest] + transfers:
            output = stage / dest
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, output)
            output.chmod(0o644)
            check_file(output, dest)
    print(f"OK: {count} source files, {history} Git blobs, {len(expected)} profile files, {len(transfers)} media files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", type=Path)
    args = parser.parse_args()
    try:
        project(ROOT, args.stage)
    except (OSError, Problem, subprocess.CalledProcessError) as error:
        sys.exit(f"Audit failed: {error}")

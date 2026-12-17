#!/usr/bin/env python3
"""Read every regular file of an extracted, trusted ISO component without following links."""
import hashlib
import os
from pathlib import Path
import re
import stat
import sys

# These are SHA-256 digests of the WHOLE binaries in the signed Arch package
# gnutls 3.8.14-1. All 12 embedded PEM fixtures match the public sources:
# gnutls-3.8.14/lib/crypto-selftests-pk.c and src/benchmark-tls.c. Do not ignore
# new versions until the source and corresponding package have been reviewed.
PUBLIC_FIXTURES = {
    "usr/lib/libgnutls.so.30.43.0": "fe0b720fe3f0b160708a471a6fb3c786fd98f3d23d3e34ca64d8db7629aea97a",
    "usr/bin/gnutls-cli": "288989d59d1c90cd509b40503db7be56426b6dacc0c02008966f5894fd8e2b94",
}
BAD_PART = {".ssh", ".gnupg", ".aws", ".kube", "private-keys-v1.d", "openpgp-revocs.d"}
BAD_FILE = re.compile(
    r"^(?:id_(?:rsa|ed25519|ecdsa|dsa)(?:_sk)?|authorized_keys\d*|ssh_host_.*_key|\.netrc|"
    r"\.git-credentials|\.env(?:\..*)?|.*\.(?:p12|pfx|ppk|kdbx|nmconnection|key|jks|ovpn))$", re.I)
# Require plausible payload bytes as well as a PEM heading. Crypto tools and
# format detectors contain the heading string by itself.
PAYLOAD = re.compile(
    rb"-----BEGIN (?:[A-Z0-9 -]{1,32} )?PRIVATE KEY(?: BLOCK)?-----"
    rb"(?:\r?\n[^\r\n:]{1,35}:[^\r\n]{1,240}){0,3}\s+[a-zA-Z0-9+/]{36,}")


def has_payload(stream):
    tail = b""
    while part := stream.read(1024 * 1024):
        sample = tail + part
        if b"PRIVATE KEY" in sample and PAYLOAD.search(sample):
            return True
        tail = sample[-2048:]
    return False


def fail(error):
    raise error


def scan(root):
    root = root.resolve(strict=True)
    if root == Path(root.anchor) or not root.is_dir():
        raise ValueError("An extracted ISO tree is required")
    root_device = root.stat().st_dev
    checked = 0
    size = 0
    known = 0
    for folder, dirs, files in os.walk(root, followlinks=False, onerror=fail):
        for name in dirs + files:
            path = Path(folder) / name
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                continue
            if (info.st_dev != root_device or name.casefold() in BAD_PART
                    or BAD_FILE.fullmatch(name)):
                raise ValueError(f"{path.relative_to(root)}: suspicious path or nested mount")
            if stat.S_ISDIR(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"{path.relative_to(root)}: unexpected special file")
            checked += 1
            size += info.st_size
            with path.open("rb") as stream:
                if has_payload(stream):
                    rel = path.relative_to(root).as_posix()
                    stream.seek(0)
                    if PUBLIC_FIXTURES.get(rel) != hashlib.file_digest(stream, "sha256").hexdigest():
                        raise ValueError(f"{rel}: possible private key material")
                    known += 1
                    print(f"Reviewed public self-test/benchmark data: {rel}", flush=True)
            if checked % 20000 == 0:
                print(f"Scanned {checked} files, {size // 2**20} MiB", flush=True)
    if not checked:
        raise ValueError("No files to inspect")
    print(f"OK: scanned {checked} regular files ({size} bytes), {known} reviewed GnuTLS binaries")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python -IB tools/deep_scan.py PATH")
    try:
        scan(Path(sys.argv[1]))
    except (OSError, ValueError) as error:
        sys.exit(f"Deep scan failed: {error}")

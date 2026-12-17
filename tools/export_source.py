#!/usr/bin/env python3
"""Make a portable source archive without copying .git, the ISO, or local files."""
import argparse
import hashlib
from pathlib import Path
import sys
import tarfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit

SOURCES = (
    "README.md", ".gitattributes", ".gitignore", "media/README.md",
    "docs/BUILD.md", "docs/SECURITY.md",
    "tests/test_project.py", "tests/test_safety.py", "tests/test_ui.py",
    "tools/audit.py", "tools/build.sh", "tools/check_root.py", "tools/deep_scan.py",
    "tools/export_source.py", "tools/profile.list", "tools/trust.sh", "tools/verify-iso.sh",
)


def inputs(root):
    for name in SOURCES:
        yield root / name, name
    for name in (root / "tools/profile.list").read_text(encoding="utf-8").splitlines():
        yield root / "profile" / name, "profile/" + name
    for name in audit.TOPICS:
        path = root / "media" / name / ".gitkeep"
        if path.is_file():
            yield path, f"media/{name}/.gitkeep"
    for path, dest in audit.media_plan(root):
        # The builder uses numbered names as well. Keep personal file names private.
        yield path, "media/" + dest.relative_to("airootfs/usr/local/share/larplinux/media").as_posix()


def export(root, destination):
    destination = destination.absolute()
    audit.require(not destination.resolve().is_relative_to(root.resolve()),
                  "Choose a destination outside the project")
    audit.require(destination.name.lower().endswith(".tar.gz"), "Use a .tar.gz file name")
    audit.project(root)
    entries = list(inputs(root))
    for source, name in entries:
        audit.require(source.is_file() and not source.is_symlink() and source.resolve().is_relative_to(root)
                      and ".." not in name.split("/") and not name.startswith("/") and "\\" not in name,
                      f"Expected a local source file: {name}")
    with destination.open("xb") as output:
        try:
            with tarfile.open(fileobj=output, mode="w:gz", compresslevel=3) as archive:
                for source, name in entries:
                    entry = tarfile.TarInfo("LarpLinux/" + name)
                    entry.mode = 0o644
                    entry.size = source.stat().st_size
                    with source.open("rb") as stream:
                        archive.addfile(entry, stream)
        except BaseException:
            output.close()
            destination.unlink(missing_ok=True)
            raise
    with destination.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    print(f"{digest}  {destination.name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    try:
        export(audit.ROOT, parser.parse_args().destination)
    except (OSError, audit.Problem, tarfile.TarError) as error:
        sys.exit(f"Source export failed: {error}")

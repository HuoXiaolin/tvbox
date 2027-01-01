"""Build local Windows migration kits, excluding all accounts and runtime state."""

import argparse
import zipfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
ASSETS = [
    "ffprobe.exe",
    "ffmpeg.exe",
    "alpine.tar.gz",
    "linux/media/boot/vmlinuz-virt",
    "linux/ml/modules/6.12.115-0-virt",
    "linux/qemu",
    "linux/main/x86_64",
    "linux/community/x86_64",
    "android/platform",
    "android/jdk21",
    "android/build35",
    "android/adb",
    "android/emulator",
    "android/system",
    "android/deps",
    "android/sdk-original.jar",
    "android/logger.aar",
    "android/adb.checked",
    "android/platform.checked",
    "android/jdk21.checked",
    "android/build35.checked",
    "android/system.checked",
    "android/emulator.checked",
]


def assets(folder):
    for name in ASSETS:
        root = folder / name
        if not root.exists():
            raise FileNotFoundError(name)
        for path in sorted(root.rglob("*")) if root.is_dir() else [root]:
            if path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()):
                raise ValueError("工具路径必须位于本机安装目录")
            if path.is_file():
                yield path, path.relative_to(folder).as_posix()


def source_files():
    for p in SOURCE.glob("*"):
        if p.is_file() and p.suffix in (".py", ".txt", ".json", ".md", ".ps1"):
            yield p, "auto/" + p.name
    for p in (SOURCE / "guest").glob("*"):
        if p.is_file() and not p.name.startswith("."):
            yield p, "auto/guest/" + p.name
    entry = SOURCE / "windows" if (SOURCE / "windows").is_dir() else SOURCE.parent
    for p in entry.glob("*"):
        if p.is_file() and p.name in ("AGENTS.md", "HANDOFF.txt"):
            yield p, p.name
    workflow = SOURCE.parent / ".github/workflows/tvbox-auto.yml"
    if not workflow.exists():
        workflow = SOURCE.parent / "workflow/tvbox-auto.yml"
    if workflow.is_file():
        yield workflow, "workflow/tvbox-auto.yml"


def write_files(archive, entries):
    for file, name in entries:
        if file.is_symlink() or name in archive.namelist():
            raise ValueError(name)
        archive.write(file, name)


def build(home, dest, portable):
    # Never copy the AVD, Git checkouts, signing keys or per-run files.
    with zipfile.ZipFile(
        dest, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True
    ) as z:
        if portable:
            for file, name in assets(home):
                z.write(
                    file,
                    name,
                    compress_type=(
                        zipfile.ZIP_STORED
                        if file.suffix in (".apk", ".jar", ".gz", ".zip", ".xz", ".png")
                        else zipfile.ZIP_DEFLATED
                    ),
                )
        write_files(z, source_files())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", type=Path, default=SOURCE.parent)
    parser.add_argument("--portable", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build(args.home, args.output, args.portable)

"""Install the pinned Windows x64 toolchain locally from a source-only Agent kit."""

from __future__ import annotations

import concurrent.futures
import contextlib
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

from windows_weekly import require_agent

SOURCE = Path(__file__).resolve().parent
HOME = SOURCE.parent
LOCK = json.loads((SOURCE / "windows_deps.json").read_bytes())
CACHE = HOME / ".downloads"
LIMIT = 850 * 1024 * 1024
FIRST = {
    "adb": "android-adb.zip",
    "platform": "android-api34.zip",
    "build35": "android-build35.zip",
    "jdk21": "java.zip",
    "system": "android-image33.zip",
    "emulator": "emulator.zip",
}


def hash_file(path, algorithm="sha256"):
    with path.open("rb") as src:
        return hashlib.file_digest(src, algorithm).hexdigest()


def valid(path, expected):
    return (
        path.is_file()
        and not path.is_symlink()
        and path.stat().st_size <= LIMIT
        and hash_file(path, "sha512" if len(expected) == 128 else "sha256") == expected
    )


def within(root, relative):
    if (
        not relative
        or ":" in relative
        or "\\" in relative
        or any(part in ("", ".", "..") or part.endswith((" ", ".")) for part in relative.split("/"))
    ):
        raise ValueError("非法安装路径")
    result = root / relative
    if result.is_symlink() or not result.resolve().is_relative_to(root.resolve()):
        raise ValueError("安装路径越界")
    return result


def fetch(name):
    url, digest = LOCK[name]
    if (
        not re.fullmatch(r"[\w.+~-]+", name)
        or not url.startswith("https://")
        or not re.fullmatch(r"[a-f0-9]{64}(?:[a-f0-9]{64})?", digest)
    ):
        raise ValueError("下载清单无效")
    dest = within(CACHE, name)
    if valid(dest, digest):
        return dest
    temp = within(CACHE, name + ".part")
    mirrors = [url]
    if name == "ffmpeg.zip":
        mirrors.insert(
            0,
            "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip",
        )
    elif name == "qemu.exe":
        mirrors.append("https://qemu.weilnetz.de/w64/2026/qemu-w64-setup-20261218.exe")
    for attempt in range(4):
        url = mirrors[attempt % len(mirrors)]
        try:
            offset = temp.stat().st_size if temp.exists() else 0
            headers = {"User-Agent": "TVBox-Local-Setup/1", "Accept-Encoding": "identity"}
            if offset:
                headers["Range"] = f"bytes={offset}-"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=55) as response:
                if urlsplit(response.url).scheme != "https":
                    raise ValueError("下载发生了非 HTTPS 跳转")
                if response.status == 200:
                    offset = 0
                elif response.status != 206 or not response.headers.get("Content-Range", "").startswith(
                    f"bytes {offset}-"
                ):
                    raise ValueError("续传范围不符")
                if int(response.headers.get("Content-Length", 0)) + offset > LIMIT:
                    raise ValueError("下载包过大")
                with temp.open("ab" if offset else "wb") as output:
                    while chunk := response.read(1024 * 1024):
                        if output.tell() + len(chunk) > LIMIT:
                            raise ValueError("下载超限")
                        output.write(chunk)
            if not valid(temp, digest):
                temp.unlink()
                raise ValueError("文件校验未通过")
            temp.replace(dest)
            if not name.endswith(".apk"):
                print("已验证", name, flush=True)
            return dest
        except (OSError, http.client.HTTPException, ValueError) as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 416:
                temp.unlink(missing_ok=True)
            if attempt == 3:
                raise RuntimeError(
                    f"{name} 下载或校验失败，请重试。来源 {urlsplit(url).hostname}"
                ) from exc
            time.sleep(2**attempt)
    raise RuntimeError(name)


def transfer(names):
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(fetch, sorted(set(names))))


def unpack(archive, dest, strip=True, only=None):
    with zipfile.ZipFile(archive) as z:
        for item in z.infolist():
            if item.is_dir():
                continue
            rel = item.filename.partition("/")[2] if strip else item.filename
            if only and rel not in only:
                continue
            target = within(dest, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(item) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)


def command(*args, timeout=180, cwd=None):
    return subprocess.run(
        [str(arg) for arg in args],
        cwd=cwd or HOME,
        check=True,
        timeout=timeout,
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )


def extract(tool, archive, target, *names):
    command(tool, "x", "-y", "-o" + str(target), archive, *names)


def tree(path):
    if path.is_file():
        return hash_file(path)
    if not path.is_dir():
        return None
    summed = hashlib.sha256()
    for f in sorted(path.rglob("*"), key=lambda x: x.relative_to(path).as_posix()):
        if not f.is_file():
            continue
        rel = f.relative_to(path).as_posix()
        if within(path, rel) != f:
            raise ValueError(rel)
        summed.update((rel + "\0" + hash_file(f) + "\n").encode())
    return summed.hexdigest()


def put(src, relative, expected):
    if tree(src) != expected:
        raise ValueError("安装内容校验失败 " + relative)
    dst = within(HOME, relative)
    dst.parent.mkdir(exist_ok=True, parents=True)
    if not dst.exists() or src.is_file():
        src.replace(dst)
        return
    # Replace only our own known files, leaving unrelated user files alone.
    for p in src.rglob("*"):
        if p.is_file():
            file = within(dst, p.relative_to(src).as_posix())
            file.parent.mkdir(exist_ok=True, parents=True)
            p.replace(file)
    if tree(dst) != expected:
        raise ValueError("安装目录包含其他文件，请改用全新目录 " + relative)


EXPECTED = json.loads((SOURCE / "windows_trees.json").read_bytes())
KERNEL = "linux/media/boot/vmlinuz-virt"
MODULES = "linux/ml/modules/6.12.115-0-virt"


def materialize(needed, stage):
    # Extract only the assets used by the disposable guests.
    for component, filename in FIRST.items():
        rel = "android/" + component
        if rel in needed:
            unpack(
                CACHE / filename, stage / rel, only={"android.jar"} if component == "platform" else None
            )
            put(stage / rel, rel, EXPECTED[rel])
        stamp = within(HOME, rel + ".checked")
        stamp.write_text(LOCK[filename][1], encoding="ascii")

    if "portable-git" in needed:
        unpack(CACHE / "git.zip", stage / "portable-git", False)
        put(stage / "portable-git", "portable-git", EXPECTED["portable-git"])

    for filename in ("ffmpeg.exe", "ffprobe.exe"):
        if filename in needed:
            with zipfile.ZipFile(CACHE / "ffmpeg.zip") as z:
                (member,) = [n for n in z.namelist() if n.endswith("/bin/" + filename)]
                with z.open(member) as src, (stage / filename).open("wb") as out:
                    shutil.copyfileobj(src, out)
            put(stage / filename, filename, EXPECTED[filename])

    if "alpine.tar.gz" in needed:
        shutil.copyfile(CACHE / "alpine.tar.gz", stage / "alpine.tar.gz")
        put(stage / "alpine.tar.gz", "alpine.tar.gz", EXPECTED["alpine.tar.gz"])

    if needed.intersection({"linux/qemu", KERNEL, MODULES}):
        seven = stage / "seven"
        extract(CACHE / "7zr.exe", CACHE / "7zip.exe", seven, "7z.exe", "7z.dll")
        tool = seven / "7z.exe"
        if "linux/qemu" in needed:
            extract(
                tool,
                CACHE / "qemu.exe",
                stage / "linux/qemu",
                "*.dll",
                "qemu-system-x86_64.exe",
                "share/*",
            )
            put(stage / "linux/qemu", "linux/qemu", EXPECTED["linux/qemu"])
        if KERNEL in needed or MODULES in needed:
            extract(
                tool,
                CACHE / "alpine.iso",
                stage / "linux/media",
                "boot/vmlinuz-virt",
                "boot/modloop-virt",
            )
            if KERNEL in needed:
                put(stage / KERNEL, KERNEL, EXPECTED[KERNEL])
            if MODULES in needed:
                extract(
                    tool,
                    stage / "linux/media/boot/modloop-virt",
                    stage / "linux/ml",
                    "modules/6.12.115-0-virt/*",
                )
                put(stage / MODULES, MODULES, EXPECTED[MODULES])


def java_dependencies():
    # Reuse the same pinned JARs as the cloud guest. SDK is transformed during compilation.
    from guest import deps

    base = HOME / "android"
    folder = within(base, "deps")
    folder.mkdir(exist_ok=True)
    jobs = [(base / "sdk-original.jar", deps.SDK_DIGEST, [deps.SDK])]
    for line in (SOURCE / "guest/android-deps.sha256").read_text().splitlines():
        digest, path = line.split()
        dest = base / "logger.aar" if path.endswith(".aar") else folder / Path(path).name
        jobs.append((dest, digest, [host + path for host in deps.MAVEN]))

    def install(job):
        dest, digest, urls = job
        if valid(dest, digest):
            return
        within(HOME, dest.relative_to(HOME).as_posix())
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            staged = Path(tmp) / dest.name
            deps.acquire(CACHE, staged, digest, urls)
            put(staged, dest.relative_to(HOME).as_posix(), digest)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(install, jobs))


def apk_path(url):
    part = urlsplit(url).path.split("/v3.22/")[-1]
    if not re.fullmatch(r"(main|community)/x86_64/[A-Za-z0-9.+_~-]+\.apk", part):
        raise ValueError("无效的 Linux 包路径")
    return "linux/" + part


def plan():
    expected = dict(EXPECTED)
    codex = (
        Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/native/git/cmd/git.exe"
    )
    if not (HOME / "portable-git").exists() and (shutil.which("git") or codex.is_file()):
        expected.pop("portable-git")
    needed = {rel for rel, h in expected.items() if tree(within(HOME, rel)) != h}
    archives = {name for key, name in FIRST.items() if "android/" + key in needed}
    if needed.intersection({"ffmpeg.exe", "ffprobe.exe"}):
        archives.add("ffmpeg.zip")
    if "portable-git" in needed:
        archives.add("git.zip")
    if "alpine.tar.gz" in needed:
        archives.add("alpine.tar.gz")
    if needed.intersection({KERNEL, MODULES, "linux/qemu"}):
        archives.update({"7zip.exe", "7zr.exe"})
    if needed.intersection({KERNEL, MODULES}):
        archives.add("alpine.iso")
    if "linux/qemu" in needed:
        archives.add("qemu.exe")
    for name, (url, digest) in LOCK.items():
        if name.endswith(".apk") and not valid(within(HOME, apk_path(url)), digest):
            archives.add(name)
    return needed, archives


def install():
    if os.name != "nt" or sys.maxsize <= 2**32 or sys.version_info < (3, 11):
        raise RuntimeError("需要 Windows x64 和 64 位 Python 3.11 或更高版本")
    if HOME.is_symlink() or CACHE.is_symlink() or CACHE.resolve().parent != HOME:
        raise ValueError("安装目录异常")
    CACHE.mkdir(exist_ok=True)
    needed, archives = plan()
    print("需要安装或修复", sorted(needed), "依赖包数", len(archives), flush=True)
    if "android/system" in needed and shutil.disk_usage(HOME).free < 12 * 1024**3:
        raise RuntimeError("请预留至少 12 GiB 空间，建议 20 GB")
    transfer(archives)
    with tempfile.TemporaryDirectory(dir=CACHE, prefix="stage-") as tmp:
        stage = Path(tmp)
        materialize(needed, stage)
        for name in sorted(archives):
            if name.endswith(".apk"):
                url, digest = LOCK[name]
                staged = stage / name
                shutil.copyfile(CACHE / name, staged)
                put(staged, apk_path(url), digest)
    java_dependencies()
    if any(plan()):
        raise RuntimeError("安装后校验不一致")
    print("运行工具已就绪，未试播、未发布、未创建计划任务。", flush=True)


def main():
    import msvcrt

    require_agent()
    if not __debug__:
        raise RuntimeError("请使用标准 Python 模式")
    with (HOME / "weekly.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        install()
    command(sys.executable, "-B", "-X", "utf8", SOURCE / "windows_weekly.py", "--check")
    # Only discard downloads owned by this installer after validation succeeds.
    from guest import deps

    for name in (
        list(LOCK)
        + [deps.SDK_DIGEST]
        + [s.split()[0] for s in (SOURCE / "guest/android-deps.sha256").read_text().splitlines()]
    ):
        within(CACHE, name).unlink(missing_ok=True)
    with contextlib.suppress(OSError):
        CACHE.rmdir()
    print("Agent 环境检查通过")


if __name__ == "__main__":
    main()

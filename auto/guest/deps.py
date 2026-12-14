"""Fetch only pinned test-client libraries. Do not cache upstream Spiders."""
import hashlib
import os
from pathlib import Path
import re
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import urlopen

SDK = "https://raw.githubusercontent.com/FongMi/CatVodSpider/fc5c71e6853c92c399bd3655937d8b15924f5cf0/app/libs/catvod-api.jar"
SDK_DIGEST = "71d7a1d6038edf5b19e8806dc769526037d4568b9a4b757ddbf96c4ee20623cd"
MAVEN = ("https://maven-central.storage-download.googleapis.com/maven2/",
         "https://repo.maven.apache.org/maven2/")
LIMIT = 10 * 1024 * 1024


def valid(data, digest):
    return len(data) <= LIMIT and hashlib.sha256(data).hexdigest() == digest


def acquire(cache, dest, digest, urls):
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("无效的依赖校验值")
    entry = cache / digest
    if entry.is_file() and not entry.is_symlink() and entry.stat().st_size <= LIMIT:
        data = entry.read_bytes()
        if valid(data, digest):
            dest.write_bytes(data)
            print("缓存校验通过", dest.name, flush=True)
            return
    for attempt in range(2):
        if attempt:
            time.sleep(8)
        for url in urls:
            try:
                with urlopen(url, timeout=18) as response:
                    data = response.read(LIMIT + 1)
                    if response.status != 200 or not valid(data, digest):
                        raise ValueError("依赖内容校验失败")
            except (OSError, HTTPException, ValueError) as exc:
                code = exc.code if isinstance(exc, HTTPError) else type(exc).__name__
                print("下载未成功", dest.name, url.split("/")[2], code, flush=True)
                continue
            dest.write_bytes(data)
            if entry.is_symlink():
                raise ValueError("缓存文件类型异常")
            entry.write_bytes(data)
            print("下载校验通过", dest.name, url.split("/")[2], flush=True)
            return
    raise RuntimeError(f"无法取得已校验的依赖 {dest.name}")


def prepare():
    cache = Path(os.environ["RUNNER_TEMP"]) / "tvbox-android-deps"
    cache.mkdir(exist_ok=True)
    acquire(cache, Path("deps/sdk.jar"), SDK_DIGEST, [SDK])
    for line in Path(__file__).with_name("android-deps.sha256").read_text().splitlines():
        digest, path = line.split()
        dest = Path("logger.aar") if path.endswith(".aar") else Path("deps") / Path(path).name
        acquire(cache, dest, digest, [host+path for host in MAVEN])


if __name__ == "__main__":
    prepare()

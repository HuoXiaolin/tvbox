"""Build the TVBox feeds with the Python standard library and FFprobe."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import build_opener, HTTPRedirectHandler, Request
import guests
import vod

from channels import order, parse_playlist, playlists, usable_url
from media_http import playback_headers
from streamcheck import rank_sources

HERE = Path(__file__).resolve().parent
FEED_BRANCH = "tvbox-feed"
RAW = "https://raw.githubusercontent.com/"
REPO = r"[\w.-]+/[\w.-]+"
MiB = 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def download(url, limit=4*MiB):
    if not url.startswith("https://") or not usable_url(url):
        raise ValueError("需要公开 HTTPS 地址")
    for attempt in range(2):
        try:
            request = Request(url, headers={"User-Agent": "TVBoxSubscription/1.0"})
            with build_opener(NoRedirect).open(request, timeout=10) as response:
                content = response.read(limit + 1)
                if response.status != 200 or not content or len(content) > limit:
                    raise ValueError("响应为空、过大或不完整")
                return content
        except (OSError, HTTPError) as exc:
            if attempt or (isinstance(exc, HTTPError) and exc.code < 500):
                raise
            time.sleep(1)


def snapshot(repo, branch):
    """Get just the Git tree, so a missing script is caught before publishing."""
    if not re.fullmatch(REPO, repo) or not re.fullmatch(r"[\w.-]+", branch):
        raise ValueError("仓库或分支格式无效")
    with tempfile.TemporaryDirectory() as tmp:
        def git(*args):
            return subprocess.check_output(
                ["git", "-c", "credential.helper=", "-C", tmp, *args],
                timeout=80, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}
            )
        git("init", "-q")
        ref = branch if re.fullmatch("[a-f0-9]{40}", branch) else f"refs/heads/{branch}"
        git("fetch", "-q", "--depth=1", "--filter=blob:none", "--no-tags",
            f"https://github.com/{repo}.git", ref)
        sha = git("rev-parse", "FETCH_HEAD").decode().strip()
        tree = set(git("ls-tree", "-r", "--name-only", "-z", sha).decode().split("\0"))
    return sha, tree


def resolve(value, base, tree):
    if isinstance(value, dict):
        return {k: resolve(v, base, tree) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, base, tree) for v in value]
    if isinstance(value, str) and value.startswith(("./", "../")):
        path, suffix = re.match(r"^([^;?#]+)(.*)$", value).groups()
        path = path.removeprefix("./")
        if path not in tree or ".." in path.split("/"):
            raise ValueError(f"上游缺少相对路径依赖 {path}")
        return base + quote(path) + suffix
    return value


def verify_jar(config, base):
    url, sep, digest = config.get("spider", "").partition(";md5;")
    if url != base + "jar/spider.jar" or not sep or not re.fullmatch("[a-fA-F0-9]{32}", digest):
        raise ValueError("spider 路径或校验值异常")
    jar = download(url, 12*MiB)
    if not jar.startswith(b"PK") or hashlib.md5(jar, usedforsecurity=False).hexdigest() != digest.lower():
        raise ValueError("spider.jar 与配置校验值不一致")
    return jar


def contains_credentials(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key.lower() in ("authorization", "cookie", "token", "password", "sk", "secret", "api_key"):
                if item and not str(item).startswith("http://127.0.0.1:9978/"):
                    return True
            if contains_credentials(item):
                return True
    if isinstance(value, list):
        return any(map(contains_credentials, value))
    return False


def get_lines(source):
    try:
        content = download(source["url"]).decode("utf-8-sig")
        rows = list(parse_playlist(content))
        if not rows:
            raise ValueError("没有可识别的频道")
        return rows
    except Exception as exc:
        print("跳过直播列表", source["name"], type(exc).__name__)
        return []


def check_counts(status, settings, previous=None):
    for field, minimum in (("cms", settings["minCms"]), ("channels", settings["minChannels"]),
                           ("sites", settings["minCms"]), ("lines", settings["minChannels"])):
        # Pre-migration counts included untested URLs and cannot be used as a baseline.
        if field in ("cms", "sites"):
            comparable = previous and previous.get("vodCheck", {}).get("mode") == "playback"
        else:
            comparable = previous and previous.get("liveCheck", {}).get("mode") == "full"
        # A small CMS subset fluctuates by one or two entries between regions.
        # Keep the absolute minimum and the full feed's protection in force.
        if field == "cms" and comparable and previous[field] - status[field] <= 2:
            comparable = False
        if status[field] < minimum or (comparable and status[field] < 0.6 * previous[field]):
            raise ValueError(f"{field} 数量异常 ({status[field]})，保留已发布版本")


def dumps(doc):
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def build_live(settings, base, tree):
    sources = resolve(settings["playlists"], base, tree)
    custom = list(parse_playlist((HERE / "extra.txt").read_text(encoding="utf-8-sig")))
    with ThreadPoolExecutor(max_workers=6) as pool:
        lists = [[row for row in rows if row[0] not in settings["excludeGroups"]]
                 for rows in pool.map(get_lines, sources)]
    ranked, stats, report = rank_sources([custom] + lists, settings)
    txt, m3u, channels, lines = playlists([ranked], settings["maxLinesPerChannel"])
    report.sort(key=lambda r: (order((r["group"], r["name"])), r["rank"]))
    rows = list(parse_playlist(txt))
    if (len(rows) != lines or rows != list(parse_playlist(m3u)) or
            [hashlib.sha256(url.encode()).hexdigest()[:16] for _, _, url in rows] !=
            [item["id"] for item in report]):
        raise ValueError("两种直播格式与测速结果的线路顺序不一致")
    counts = {"channels": channels, "lines": lines, "customLines": len(custom), "liveCheck": stats,
              "playlists": {src["name"]: len(rows) for src, rows in zip(sources, lists)}}
    return counts, {"live.m3u": m3u, "live.txt": txt, "quality.json": dumps(report)}


def build(settings, target, previous, *, vod_only=False, retry=None):
    if not re.fullmatch(REPO, target):
        raise ValueError("目标仓库格式无效")
    upstream = settings["upstream"]
    branch = settings["branch"]
    if retry is not None:
        if (not previous or previous.get("upstream") != upstream or
                previous.get("vodCheck", {}).get("mode") != "playback" or
                not re.fullmatch("[a-f0-9]{40}", previous.get("revision", ""))):
            raise ValueError("无法确认上次点播检测版本，请运行全检")
        branch = previous["revision"]
        vod_only = True
    sha, tree = snapshot(upstream, branch)
    base = f"{RAW}{upstream}/{sha}/"
    dest = f"{RAW}{target}/{FEED_BRANCH}/"
    config = json.loads(download(base + "jsm.json").decode("utf-8-sig"))
    config.pop("lives", None)
    config = resolve(config, base, tree)
    jar = verify_jar(config, base)
    items = vod.classify(config["sites"], settings, contains_credentials)
    pending = items
    if retry is not None:
        if sha != branch or hashlib.sha256(jar).hexdigest() != previous["jarSha256"]:
            raise ValueError("上游版本不匹配，请运行全检")
        pending = vod.prepare_retry(items, *retry, previous["vodCheck"])
    flags = [x for x in config.get("flags", []) if isinstance(x, str) and len(x) <= 80]
    runtime = guests.collect(pending, base, tree, jar, download, flags)
    retained, stats, report = vod.assess(items, settings, runtime, pending=pending)
    cms = [s for s in retained if s["type"] in (0, 1)]
    if stats["evaluated"] != stats["candidates"] or len(cms) < settings["minCms"]:
        raise ValueError("点播全检未完成或没有足够可播放的 CMS，保留已发布版本")
    if vod_only:
        if not previous or previous.get("liveCheck", {}).get("mode") != "full":
            raise ValueError("没有已验证的直播版本，请先完整运行")
        counts = {field: previous[field] for field in ("channels", "lines", "customLines",
                                                        "liveCheck", "playlists")}
        counts["liveRevision"] = previous.get("liveRevision", previous["revision"])
        files = {}
    else:
        counts, files = build_live(settings, base, tree)
        counts["liveRevision"] = sha
    status = {
        "repository": target, "upstream": upstream, "revision": sha,
        "jarSha256": hashlib.sha256(jar).hexdigest(), "sites": len(retained),
        "cms": len(cms), "vodCheck": stats, **counts
    }
    print(dumps(status))
    check_counts(status, settings, previous)
    lives = [{"name": "自动更新 · 电视直播", "type": 0, "url": dest + "live.txt",
              "playerType": 1, "timeout": 15}]
    config.update(sites=retained, lives=lives)
    if not any(s["type"] == 3 for s in retained):
        config.pop("spider", None)
    if contains_credentials(config):
        raise ValueError("配置含疑似凭据，停止发布")
    safe_keys = ("name", "type", "key", "api", "categories", "searchable", "quickSearch",
                 "filterable", "playerType")
    lite = {"sites": [{k: s[k] for k in safe_keys if k in s} for s in cms],
            "lives": lives, "parses": [], "flags": [], "ads": []}
    for src, dest_site in zip(cms, lite["sites"]):
        if headers := playback_headers(src.get("header")):
            dest_site["header"] = headers
    if [s["key"] for s in retained] != [r["key"] for r in report if r["state"] == "passed"]:
        raise ValueError("点播排序不一致")
    files.update({"config.json": dumps(config), "lite.json": dumps(lite),
                  "vod-quality.json": dumps(report), "status.json": dumps(status)})
    for data in files.values():
        if len(data.encode()) > 8*MiB or "\x00" in data:
            raise ValueError("生成文件无效")
    return files


def main():
    parser = argparse.ArgumentParser(description="更新 TVBox 双端订阅")
    parser.add_argument("--vod-only", action="store_true")
    parser.add_argument("--retry-unverified", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repository", default=os.getenv("GITHUB_REPOSITORY", "HuoXiaolin/tvbox"))
    args = parser.parse_args()
    settings = json.loads((HERE / "settings.json").read_text(encoding="utf-8-sig"))
    out = args.output
    state = out / "status.json"
    previous = json.loads(state.read_text(encoding="utf-8")) if state.exists() else None
    if previous and previous["repository"] != args.repository:
        raise ValueError("已有成品属于其他仓库")
    retry = None
    if args.retry_unverified:
        retry = (json.loads((out / "vod-quality.json").read_text(encoding="utf8")),
                 json.loads((out / "config.json").read_text(encoding="utf8"))["sites"])
    files = build(settings, args.repository, previous, vod_only=args.vod_only, retry=retry)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (out / name).write_text(data, encoding="utf-8", newline="\n")
    print("已生成", ", ".join(files))


if __name__ == "__main__":
    main()

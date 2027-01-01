"""Build the TVBox feeds with the Python standard library and FFprobe."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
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
from library import Library
import vod

from channels import order, parse_playlist, playlists, usable_url
from media_http import playback_headers
from streamcheck import rank_sources

HERE = Path(__file__).resolve().parent
FEED_BRANCH = "tvbox-feed"
RAW = "https://raw.githubusercontent.com/"
REPO = r"[\w.-]+/[\w.-]+"
MiB = 1024 * 1024
COUNT_RETRY_DELAYS = (60, 180)


class CountGuardError(ValueError):
    """Only a completed measurement below the publication threshold is retryable."""

    def __init__(self, field, actual, previous):
        self.field = field
        self.actual = actual
        self.previous = previous
        super().__init__(f"{field} 数量异常，本次 {actual}，上次 {previous if previous is not None else '无'}")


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


def check_counts(status, settings, previous=None, *, part=None):
    if settings.get("localPrimary") and previous and previous.get("beforeCloud"):
        # A large fallback-only expansion must not prevent the next local ranking.
        previous = {**previous, **{k: previous["beforeCloud"][k] for k in ("sites", "cms", "channels", "lines")}}
    for field, minimum in (("cms", settings["minCms"]), ("channels", settings["minChannels"]),
                           ("sites", settings["minCms"]), ("lines", settings["minChannels"])):
        if part and field not in FIELDS[part]:
            continue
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
            raise CountGuardError(field, status[field], previous.get(field) if previous else None)


def dumps(doc):
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def build_live(settings, base, tree, library=None):
    custom = list(parse_playlist((HERE / "extra.txt").read_text(encoding="utf-8-sig")))
    if library:
        lists = [[tuple(row) for row in library.index["live"] if row[0] not in settings["excludeGroups"]]]
        sources = []
    else:
        sources = resolve(settings["playlists"], base, tree)
        with ThreadPoolExecutor(max_workers=6) as pool:
            lists = [[row for row in rows if row[0] not in settings["excludeGroups"]]
                     for rows in pool.map(get_lines, sources)]
    profile = HERE / "live-local.json"
    local = json.loads(profile.read_bytes()) if profile.exists() and not settings.get("localPrimary") else None
    ranked, stats, report = rank_sources([custom] + lists, settings, local)
    channels, lines, files = render_live(settings, ranked, report)
    counts = {"channels": channels, "lines": lines, "customLines": len(custom), "liveCheck": stats,
              "playlists": {src["name"]: len(rows) for src, rows in zip(sources, lists)}}
    if library:
        counts["playlists"] = library.index["playlists"]
        stats["archivedCandidates"] = len(library.index["live"])
        stats["historyOnly"] = len(library.index["live"]) - library.index["freshLive"]
    return counts, files


def render_live(settings, ranked, report):
    txt, m3u, channels, lines = playlists([ranked], settings["maxLinesPerChannel"])
    report.sort(key=lambda r: (order((r["group"], r["name"])), r["rank"]))
    rows = list(parse_playlist(txt))
    if (len(rows) != lines or rows != list(parse_playlist(m3u)) or
            [(g, n, hashlib.sha256(url.encode()).hexdigest()[:16]) for g, n, url in rows] !=
            [(item["group"], item["name"], item["id"]) for item in report]):
        raise ValueError("两种直播格式与测速结果的线路顺序不一致")
    return channels, lines, {"live.m3u": m3u, "live.txt": txt, "quality.json": dumps(report)}


def build_vod(settings, target, previous, retry, library=None):
    upstream = settings["upstream"]
    branch = settings["branch"]
    if retry is not None:
        if (not previous or previous.get("upstream") != upstream or
                previous.get("vodCheck", {}).get("mode") != "playback" or
                not re.fullmatch("[a-f0-9]{40}", previous.get("revision", ""))):
            raise ValueError("无法确认上次点播检测版本，请运行全检")
        branch = previous["revision"]
    archived, records = 0, {}
    if library:
        sha = library.index["packs"][0]["revision"]
        tree, base, read = library.tree, library.base, library.read
        profile = vod.local_profile(HERE / "vod-local.json", settings["vodCheck"])
        config, archived = library.catalog(settings, resolve, profile)
        records = {} if settings.get("localPrimary") or settings.get("appendOnly") else library.local_records
        jar = read(config["spider"].split(";")[0], 12*MiB)
        if retry is not None and previous["vodCheck"].get("backupRevision") != library.sha:
            raise ValueError("复查必须使用上次发布时的备份")
    else:
        sha, tree = snapshot(upstream, branch)
        base = f"{RAW}{upstream}/{sha}/"
        read = download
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
    if settings.get("localPrimary"):
        import windows_guests
        runtime = windows_guests.collect(pending, library, config)
    else:
        runtime = guests.collect(pending, base, tree, jar, read, flags)
    measured = vod.assess(items, settings, runtime, pending=pending, local=records)
    return render_vod(settings, target, config, items, measured, sha, jar, library, archived)


def render_vod(settings, target, config, items, measured, sha, jar, library, archived):
    """Use the same validation and publishing format for both cloud and local results."""
    upstream = settings["upstream"]
    base = library.base if library else f"{RAW}{upstream}/{sha}/"
    dest = f"{RAW}{target}/{FEED_BRANCH}/"
    retained, stats, report = measured
    logins = vod.account_entries(items, base)
    tools = vod.tool_entries(items, base)
    separate = {"spider": config["spider"], "parses": [], "flags": [], "ads": []}
    stats["loginEntries"] = len(logins)
    stats["toolEntries"] = len(tools)
    cms = [s for s in retained if s["type"] in (0, 1)]
    if stats["evaluated"] != stats["candidates"]:
        raise ValueError("点播全检未完成，保留已发布版本")
    if library:
        stats["historyOnly"] = archived
    counts = {"revision": sha, "jarSha256": hashlib.sha256(jar).hexdigest(),
              "sites": len(retained), "cms": len(cms), "vodCheck": stats}
    lives = [{"name": "自动更新 · 电视直播", "type": 0, "url": dest + "live.txt",
              "playerType": 1, "timeout": 15}]
    config.update(sites=retained + logins + tools, lives=lives)
    if len({s["key"] for s in config["sites"]}) != len(config["sites"]):
        raise ValueError("点播、登录或客户端工具入口重名")
    if not any(s["type"] == 3 for s in config["sites"]):
        config.pop("spider", None)
    if library and upstream.lower() in dumps(config).lower():
        raise ValueError("发布结果仍包含原仓库依赖")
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
    return counts, {"config.json": dumps(config), "lite.json": dumps(lite),
                    "cloud.json": dumps(dict(separate, sites=logins)),
                    "tools.json": dumps(dict(separate, sites=tools)),
                    "vod-quality.json": dumps(report)}


FILES = {"live": ("live.m3u", "live.txt", "quality.json"),
         "vod": ("config.json", "lite.json", "cloud.json", "tools.json", "vod-quality.json")}
OPTIONAL_LEGACY = {"cloud.json": "loginEntries", "tools.json": "toolEntries"}
FIELDS = {"live": ("liveRevision", "channels", "lines", "playlists", "customLines", "liveCheck"),
          "vod": ("revision", "jarSha256", "sites", "cms", "vodCheck")}


def timestamp():
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def check_files(files):
    for data in files.values():
        if not data.strip() or len(data.encode()) > 8*MiB or "\x00" in data:
            raise ValueError("生成文件无效")


def measure_part(part, settings, target, previous, retry, library):
    if part == "live":
        upstream = settings["upstream"]
        if library:
            sha = library.index["liveRevision"]
            counts, files = build_live(settings, None, None, library)
        else:
            sha, tree = snapshot(upstream, settings["branch"])
            counts, files = build_live(settings, f"{RAW}{upstream}/{sha}/", tree)
        counts["liveRevision"] = sha
    else:
        counts, files = build_vod(settings, target, previous, retry, library)
    return counts, files


def build_part(part, settings, target, previous, retry=None, library=None):
    if not re.fullmatch(REPO, target):
        raise ValueError("目标仓库格式无效")
    # Only retry a pinned set of candidates. Never use a rejected round as the baseline.
    delays = COUNT_RETRY_DELAYS if library else ()
    history = []
    for attempt in range(len(delays) + 1):
        counts, files = measure_part(part, settings, target, previous, retry, library)
        if settings.get("appendOnly"):
            # Only the merged total can be compared with the previous local publication.
            break
        try:
            check_counts(counts, settings, previous, part=part)
            break
        except CountGuardError as exc:
            if attempt == len(delays):
                print(f"{part} {exc}，不发布该侧结果，保留已发布版本", flush=True)
                raise
            delay = delays[attempt]
            history.append({"field": exc.field, "actual": exc.actual, "previous": exc.previous,
                            "delaySeconds": delay})
            print(f"{part} {exc}，{delay} 秒后自动复测 ({len(history)}/{len(delays)})", flush=True)
            time.sleep(delay)
    check_files(files)
    stats = counts[part+"Check"]
    if library:
        stats.update(library.status())
    stats.update(checkedAt=timestamp(), runId=os.getenv("GITHUB_RUN_ID"), countRetries=history)
    if history:
        print(f"{part} 第 {len(history)} 次自动复测通过，交付本轮结果", flush=True)
    return counts, files


def combine(settings, target, previous, parts):
    """Publish complete validated halves only, preserving other files verbatim."""
    if not parts or not parts.keys() <= FILES.keys():
        raise ValueError("没有通过检查的订阅，保留已有版本")
    status = {"repository": target, "upstream": settings["upstream"]}
    result = {}
    for part, fields in FIELDS.items():
        if part in parts:
            counts, files = parts[part]
            if set(counts) != set(fields) or set(files) != set(FILES[part]):
                raise ValueError("检测结果不完整")
            result.update(files)
        else:
            mode = "full" if part == "live" else "playback"
            if (not previous or previous.get("repository") != target or
                    previous.get("upstream") != settings["upstream"] or
                    previous.get(part+"Check", {}).get("mode") != mode):
                raise ValueError("找不到已验证的历史版本，需要两边均通过")
            counts = previous.copy()
            counts.setdefault("liveRevision", previous["revision"])
        status.update({k: counts[k] for k in fields})
    check_counts(status, settings, previous)
    status["update"] = {"checked": sorted(parts), "kept": sorted(FILES.keys()-parts.keys()),
                        "runId": os.getenv("GITHUB_RUN_ID"), "event": os.getenv("GITHUB_EVENT_NAME")}
    result["status.json"] = dumps(status)
    check_files(result)
    return result


def build(settings, target, previous, *, vod_only=False, retry=None):
    kinds = ("vod",) if vod_only or retry is not None else ("live", "vod")
    parts = {k: build_part(k, settings, target, previous, retry) for k in kinds}
    return combine(settings, target, previous, parts)


def baseline(path):
    if not (path / ".git").exists():
        return ""
    return subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()


def gather(folder, out, target):
    expected = baseline(out)
    parts = {}
    locations = {k: folder / ("checked-" + k) for k in FILES}
    # download-artifact v8 extracts a single match straight into the destination.
    single = folder / "result.json"
    if single.is_file():
        key = json.loads(single.read_text(encoding="utf8")).get("part")
        if key not in FILES or any(path.exists() for path in locations.values()):
            raise ValueError("检测文件目录结构异常")
        locations[key] = folder
    for part, names in FILES.items():
        source = locations[part]
        if not source.exists():
            for name in names:
                if name in OPTIONAL_LEGACY and not (out/name).exists() and (out/"status.json").exists():
                    prior = json.loads((out/"status.json").read_bytes())
                    if OPTIONAL_LEGACY[name] not in prior.get("vodCheck", {}):
                        continue
                if not (out/name).is_file() or (out/name).is_symlink() or not (out/name).stat().st_size:
                    raise ValueError("缺少上次发布的文件")
            continue
        meta = json.loads((source / "result.json").read_text(encoding="utf8"))
        if (meta["part"] != part or meta["repository"] != target or meta["base"] != expected or
                meta["run"] != os.getenv("GITHUB_RUN_ID")):
            raise ValueError("检测期间订阅版本发生变化，停止发布")
        files = {name: (source/name).read_text(encoding="utf8") for name in names}
        if meta["checksums"] != checksums(files):
            raise ValueError("检测结果的文件摘要不匹配")
        parts[part] = meta["counts"], files
    return parts


def checksums(files):
    return {name: hashlib.sha256(data.encode()).hexdigest() for name, data in files.items()}


def main():
    parser = argparse.ArgumentParser(description="更新 TVBox 双端订阅")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--part", choices=tuple(FILES))
    group.add_argument("--assemble", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--library", type=Path)
    parser.add_argument("--backup-mode", choices=("synced", "fallback", "backup-only"), default="backup-only")
    parser.add_argument("--vod-only", action="store_true")
    parser.add_argument("--retry-unverified", action="store_true")
    parser.add_argument("--append-only", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repository", default=os.getenv("GITHUB_REPOSITORY", "HuoXiaolin/tvbox"))
    args = parser.parse_args()
    settings = json.loads((HERE / "settings.json").read_text(encoding="utf-8-sig"))
    if args.append_only:
        settings.update(appendOnly=True, maxLinesPerChannel=1000000)
    out = args.output
    source = args.previous or out
    state = source / "status.json"
    previous = json.loads(state.read_text(encoding="utf-8")) if state.exists() else None
    if previous and previous["repository"] != args.repository:
        raise ValueError("已有成品属于其他仓库")
    retry = None
    if args.retry_unverified and previous.get("update", {}).get("mode") != "cloud-append":
        retry = (json.loads((source / "vod-quality.json").read_text(encoding="utf8")),
                 json.loads((source / "config.json").read_text(encoding="utf8"))["sites"])
    if args.part:
        library = (Library(args.library, settings, args.repository, baseline(args.library), args.backup_mode)
                   if args.library else None)
        counts, files = build_part(args.part, settings, args.repository, previous, retry, library)
        files["result.json"] = dumps({"part": args.part, "repository": args.repository,
                                     "base": baseline(source), "run": os.getenv("GITHUB_RUN_ID"),
                                     "counts": counts, "checksums": checksums(files)})
    elif args.assemble:
        parts = gather(args.assemble, out, args.repository)
        if args.append_only:
            import weekly
            files = weekly.assemble(out, parts, previous, settings, args.repository,
                                    os.getenv("GITHUB_EVENT_NAME") == "schedule")
        else:
            files = combine(settings, args.repository, previous, parts)
    else:
        files = build(settings, args.repository, previous, vod_only=args.vod_only, retry=retry)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        if (out / name).is_symlink():
            raise ValueError("拒绝覆盖符号链接")
        (out / name).write_text(data, encoding="utf-8", newline="\n")
    print("已生成", ", ".join(files))


if __name__ == "__main__":
    main()

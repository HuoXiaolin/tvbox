"""Build the two TVBox feeds. Only data is read from upstream. No third-party runtime."""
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
from urllib.parse import quote, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
import xml.etree.ElementTree as ET

from channels import parse_playlist, playlists, usable_url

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
        git("fetch", "-q", "--depth=1", "--filter=blob:none", "--no-tags",
            f"https://github.com/{repo}.git", f"refs/heads/{branch}")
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
    return hashlib.sha256(jar).hexdigest()


def cms_ok(kind, data):
    if kind == 1:
        doc = json.loads(data)
        return bool(isinstance(doc, dict) and isinstance(doc.get("class"), list) and
                    doc["class"] and isinstance(doc.get("list"), list) and
                    any(isinstance(row, dict) and row.get("vod_name") and row.get("vod_id")
                        for row in doc["list"]))
    if kind == 0 and b"<!DOCTYPE" not in data.upper():
        doc = ET.fromstring(data)
        return doc.find(".//ty") is not None and doc.find(".//video/name") is not None
    return False


def probe(site):
    try:
        return cms_ok(site["type"], download(site["api"], 2*MiB))
    except Exception as exc:
        print("点播检查未通过", site["key"], type(exc).__name__)
        return False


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


def prepare_sites(sites, settings, pool):
    checked, plugins, keys = [], [], set()
    for site in settings["extraSites"] + sites:
        key, name, api = (site.get(k) for k in ("key", "name", "api"))
        if not all(isinstance(s, str) and s.strip() for s in (key, name, api)):
            continue
        if key in keys or key in settings["excludeSites"] or contains_credentials(site):
            continue
        keys.add(key)
        if site.get("type") == 3:
            plugins.append(site)
        elif (site.get("type") in (0, 1) and api.startswith("https://") and usable_url(api)
              and urlsplit(api).hostname in settings["cmsHosts"] and urlsplit(api).port in (None, 443)):
            checked.append(site)
    cms = [s for s, ok in zip(checked, pool.map(probe, checked)) if ok]
    cms.sort(key=lambda s: s["key"] != settings["preferredSite"])
    return cms, plugins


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


def manifest_ok(row):
    try:
        url = row[2]
        with build_opener(NoRedirect).open(url, timeout=5) as response:
            data = response.read(32768).lstrip()
            return (response.status == 200 and data.startswith(b"#EXTM3U") and
                    (b"#EXTINF:" in data or b"#EXT-X-STREAM-INF:" in data))
    except Exception:
        return False


def sample_hls(lists, hosts, pool):
    # Only check a small sample of public HLS manifests. No media or IP scans.
    counts, sample = {}, {}
    for rows in lists:
        for row in rows:
            url = row[2]
            p = urlsplit(url)
            if (p.scheme == "https" and p.hostname in hosts and p.port in (None, 443)
                    and p.path.endswith(".m3u8") and url not in sample
                    and counts.get(p.hostname, 0) < 2 and len(sample) < 20):
                sample[url] = row
                counts[p.hostname] = counts.get(p.hostname, 0) + 1
    good = [r for r, ok in zip(sample.values(), pool.map(manifest_ok, sample.values())) if ok]
    return len(sample), good


def check_counts(status, settings, previous=None):
    for field, minimum in (("cms", settings["minCms"]), ("channels", settings["minChannels"]),
                           ("sites", settings["minCms"]), ("lines", settings["minChannels"])):
        if status[field] < minimum or (previous and status[field] < 0.6 * previous[field]):
            raise ValueError(f"{field} 数量异常 ({status[field]})，保留已发布版本")


def dumps(doc):
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def build(settings, target, previous):
    if not re.fullmatch(REPO, target):
        raise ValueError("目标仓库格式无效")
    upstream = settings["upstream"]
    sha, tree = snapshot(upstream, settings["branch"])
    base = f"{RAW}{upstream}/{sha}/"
    dest = f"{RAW}{target}/{FEED_BRANCH}/"
    config = json.loads(download(base + "jsm.json").decode("utf-8-sig"))
    del config["lives"]
    config = resolve(config, base, tree)
    jar_sha = verify_jar(config, base)
    sources = resolve(settings["playlists"], base, tree)
    custom = list(parse_playlist((HERE / "extra.txt").read_text(encoding="utf-8-sig")))
    with ThreadPoolExecutor(max_workers=6) as pool:
        lists = [[row for row in rows if row[0] not in settings["excludeGroups"]]
                 for rows in pool.map(get_lines, sources)]
        cms, plugins = prepare_sites(config["sites"], settings, pool)
        sampled, good = sample_hls(lists, settings["hlsSampleHosts"], pool)
    txt, m3u, channels, lines = playlists([custom, good] + lists, settings["maxLinesPerChannel"])
    status = {
        "repository": target, "upstream": upstream, "revision": sha,
        "jarSha256": jar_sha, "sites": len(cms) + len(plugins), "cms": len(cms),
        "channels": channels, "lines": lines,
        "playlists": {src["name"]: len(rows) for src, rows in zip(sources, lists)},
        "customLines": len(custom), "hlsSampled": sampled, "hlsPassed": len(good)
    }
    print(dumps(status))
    check_counts(status, settings, previous)
    lives = [{"name": "自动更新 · 电视直播", "type": 0, "url": dest + "live.txt",
              "playerType": 1, "timeout": 15}]
    config.update(sites=cms + plugins, lives=lives)
    if contains_credentials(config):
        raise ValueError("配置含疑似凭据，停止发布")
    # Only copy data fields into the no-plugin profile.
    safe_keys = ("name", "type", "key", "api", "categories", "searchable", "quickSearch", "filterable")
    lite = {"sites": [{k: s[k] for k in safe_keys if k in s} for s in cms],
            "lives": lives, "parses": [], "flags": [], "ads": []}
    files = {"config.json": dumps(config), "lite.json": dumps(lite),
             "live.m3u": m3u, "live.txt": txt, "status.json": dumps(status)}
    for data in files.values():
        if len(data.encode()) > 8*MiB or "\x00" in data:
            raise ValueError("生成文件无效")
    if len(list(parse_playlist(txt))) != lines or len(list(parse_playlist(m3u))) != lines:
        raise ValueError("两种直播格式的线路数量不一致")
    return files


def main():
    parser = argparse.ArgumentParser(description="更新 TVBox 双端订阅")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repository", default=os.getenv("GITHUB_REPOSITORY", "HuoXiaolin/tvbox"))
    args = parser.parse_args()
    settings = json.loads((HERE / "settings.json").read_text(encoding="utf-8-sig"))
    out = args.output
    state = out / "status.json"
    previous = json.loads(state.read_text(encoding="utf-8")) if state.exists() else None
    if previous and previous["repository"] != args.repository:
        raise ValueError("已有成品属于其他仓库")
    files = build(settings, args.repository, previous)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (out / name).write_text(data, encoding="utf-8", newline="\n")
    print("已生成", ", ".join(files))


if __name__ == "__main__":
    main()

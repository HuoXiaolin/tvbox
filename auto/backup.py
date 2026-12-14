"""Collect TVBox data without checking out or executing any upstream source code."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import posixpath
import re
import subprocess
import tempfile

from channels import parse_playlist, usable_url
from library import (INDEX, SHA, MiB, Library, asset_path, canonical, check_jar, digest,
                     load_index)
from update import HERE, REPO, contains_credentials, dumps, get_lines, resolve


def git(where, *args, timeout=30):
    return subprocess.check_output(
        ["git", "-c", "credential.helper=", "-C", str(where), *args],
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, timeout=timeout,
        stderr=subprocess.PIPE)


class Source:
    def __init__(self, cache, repo, ref):
        if not re.fullmatch(REPO, repo) or not re.fullmatch(r"[\w.-]+", ref):
            raise ValueError("资源库名称或版本不合法")
        if not re.fullmatch(SHA, ref):
            ref = "refs/heads/" + ref
        git(cache, "fetch", "-q", "--depth=1", "--no-tags", "--filter=blob:limit=12582913",
            f"https://github.com/{repo}.git", ref, timeout=155)
        self.rev = git(cache, "rev-parse", "FETCH_HEAD").decode().strip()
        self.root = cache
        self.files = {}
        for entry in git(cache, "ls-tree", "-r", "-z", self.rev).split(b"\0"):
            if not entry:
                continue
            meta, name = entry.split(b"\t", 1)
            mode, kind, oid = meta.split()
            if mode in (b"100644", b"100755") and kind == b"blob":
                self.files[name.decode("utf8")] = oid.decode()

    def read(self, name):
        oid = self.files[name]
        limit = 12*MiB if name == "jar/spider.jar" else 4*MiB
        if not 0 < int(git(self.root, "cat-file", "-s", oid)) <= limit:
            raise ValueError("资源大小异常")
        return git(self.root, "cat-file", "blob", oid)


def normalize(value, upstream):
    if isinstance(value, dict):
        return {k: normalize(v, upstream) for k, v in value.items()}
    if isinstance(value, list):
        return [normalize(x, upstream) for x in value]
    if isinstance(value, str):
        repo = re.escape(upstream)
        value = re.sub(r"^https://raw\.githubusercontent\.com/" + repo +
                       r"/(?:refs/heads/)?(?:master|main|[a-f0-9]{40})/", "./", value)
        if upstream.lower() in value.lower() or value.startswith("../"):
            raise ValueError("上游绝对引用未转换")
    return value


def relative_files(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from relative_files(item)
    elif isinstance(value, list):
        for item in value:
            yield from relative_files(item)
    elif isinstance(value, str) and value.startswith("./"):
        yield re.split("[;?#]", value[2:], maxsplit=1)[0]


def modules(name, raw, available):
    """Include statically referenced relative helper modules, preserving their paths."""
    if name.endswith((".js", ".mjs")):
        text = raw.decode("utf-8-sig", "replace")
        for token in re.findall(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)['"](\.{1,2}/[^'"]+)['"]""", text):
            path = posixpath.normpath(posixpath.join(posixpath.dirname(name), token))
            match = next((p for p in (path, path+".js", path+"/index.js") if p in available), None)
            if match is None:
                raise ValueError("脚本依赖缺失")
            yield match
    if name.endswith(".py"):
        text = raw.decode("utf-8-sig", "replace")
        for token in re.findall(r"(?m)^\s*(?:from|import)\s+\.?([\w.]+)", text):
            path = posixpath.join(posixpath.dirname(name), token.replace(".", "/") + ".py")
            if path in available:
                yield path


def sanitize(config, upstream):
    config.pop("lives", None)
    if not isinstance(config.get("sites"), list) or not config["sites"]:
        raise ValueError("缺少有效站点")
    for i, site in enumerate(config["sites"]):
        if any(not isinstance(site.get(k), str) or not site[k] for k in ("key", "name", "api")):
            raise ValueError("站点结构异常")
        if (contains_credentials(site) or
                re.search(rb'(?i)[?&](?:token|auth|password|signature|cookie|access_key|api_key)=', canonical(site))):
            # Keep a countable placeholder, never copy the account configuration.
            config["sites"][i] = {"key": site["key"], "name": site["name"],
                                  "type": site.get("type"), "api": "csp_Protected",
                                  "backupBlocked": True}
        elif site.get("jar"):
            raise ValueError("上游有未校验的独立插件")
    if contains_credentials(config):
        raise ValueError("不备份可能含凭据的配置")
    return normalize(config, upstream)


def collect_pack(source, upstream):
    config = sanitize(json.loads(source.read("jsm.json").decode("utf-8-sig")), upstream)
    files = {"jsm.json": dumps(config).encode()}
    pending = set(relative_files(config))
    pending.update(p for p in ("lib/dual.js", "lib/gbk.js", "js/_shanglei.js") if p in source.files)
    while pending:
        name = pending.pop()
        if name in files:
            continue
        if not asset_path(name):
            raise ValueError("备份路径或类型不合法")
        raw = source.read(name)
        if name != "jar/spider.jar" and upstream.lower().encode() in raw.lower():
            raise ValueError("脚本含无法独立运行的上游地址")
        if name.endswith(".json"):
            if contains_credentials(json.loads(raw.decode("utf-8-sig"))):
                raise ValueError("配套文件含疑似凭据")
        files[name] = raw
        pending.update(modules(name, raw, source.files))
        if len(files) > 300 or sum(map(len, files.values())) > 48*MiB:
            raise ValueError("依赖数量或大小异常")
    check_jar(config, files["jar/spider.jar"])
    resolve(config, "https://example.org/", set(files))
    hashes = {k: digest(v) for k, v in sorted(files.items())}
    record = {"revision": source.rev, "id": digest(canonical(hashes)), "files": hashes}
    return record, files


def store_pack(root, record, files):
    for name, raw in files.items():
        dest = root / "packs" / record["id"] / name
        if dest.is_symlink() or not dest.resolve().is_relative_to(root.resolve()):
            raise ValueError("备份路径非法")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            if dest.read_bytes() != raw:
                raise ValueError("同名资源摘要冲突")
        else:
            dest.write_bytes(raw)


def seed(feed):
    """Recover the entire pre-migration feed, even URLs dropped before the first full check."""
    revisions, lines = [], []
    for commit in git(feed, "rev-list", "HEAD", "--", "status.json").decode().splitlines():
        state = json.loads(git(feed, "show", commit+":status.json"))
        sha = state.get("revision", "")
        if re.fullmatch(SHA, sha) and sha not in revisions:
            revisions.append(sha)
        text = git(feed, "show", commit+":live.txt").decode("utf-8-sig")
        lines.extend(parse_playlist(text))
    return revisions, lines


def merge_lines(lists, excluded):
    rows = {}
    for group in lists:
        for g, n, url in group:
            if g not in excluded and usable_url(url):
                rows.setdefault(url, [g, n, url])
    return list(rows.values())


def read_lists(source, settings):
    result = {}
    for src in settings["playlists"]:
        if not src["url"].startswith("./"):
            continue
        path = src["url"][2:]
        if not re.fullmatch(r"[\w.-]+\.(?:txt|m3u)", path):
            raise ValueError("直播列表名称无效")
        if path in source.files:
            rows = list(parse_playlist(source.read(path).decode("utf-8-sig")))
            if rows:
                result[src["name"]] = rows
    return result

def refresh(root, feed, settings, target, cache, *, offline=False):
    """Never replace a verified VOD snapshot with an incomplete one."""
    upstream = settings["upstream"]
    exists = (root/INDEX).exists()
    if exists:
        old = load_index(root, target, upstream)
        records = list(old["packs"])
        history = old["live"]
        live_sha = old["liveRevision"]
        revisions = []
    else:
        records, live_sha = [], ""
        revisions, history = seed(feed)
    if offline:
        if not exists:
            raise ValueError("尚未建立本仓库备份")
        return "backup-only"

    errors = (KeyError, ValueError, OSError, subprocess.SubprocessError, TypeError, AttributeError)
    synced = False
    latest, older = {}, []
    sources = [(upstream, settings["branch"], True)]
    if not exists:
        sources += [(upstream, sha, False) for sha in revisions]
        # The user's own fork is a final bootstrap source even if qist has gone.
        sources.append((target, "master", False))
    fetched = set()
    for repo, ref, current in sources:
        if ref in fetched:
            continue
        try:
            source = Source(cache, repo, ref)
        except errors as exc:
            print("上游暂不可读，使用已有候选", ref, type(exc).__name__, flush=True)
            continue
        fetched.add(source.rev)
        try:
            lists = read_lists(source, settings)
            if lists and (current or not live_sha):
                latest, live_sha = lists, source.rev
            elif lists:
                older.extend(lists.values())
        except errors as exc:
            print("直播来源不完整，保留历史", type(exc).__name__, flush=True)
        try:
            record, files = collect_pack(source, upstream)
        except errors as exc:
            reason = str(exc)[:100] if type(exc) is ValueError else type(exc).__name__
            print("放弃不完整的资源包", source.rev, reason, flush=True)
            continue
        store_pack(root, record, files)
        if current:
            records = [record] + [p for p in records if p["id"] != record["id"]]
            synced = True
        elif not any(r["id"] == record["id"] for r in records):
            records.append(record)
        print("已核对资源", source.rev, len(files), "个文件", flush=True)
    if not records:
        raise ValueError("未取得完整插件及脚本，不能建立首次备份")
    if not live_sha:
        live_sha = records[0]["revision"]
    extra = list(parse_playlist((HERE/"extra.txt").read_text(encoding="utf-8-sig")))
    public = [s for s in settings["playlists"] if not s["url"].startswith("./")]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for s, rows in zip(public, pool.map(get_lines, public)):
            latest[s["name"]] = rows
    fresh = [extra] + [latest.get(s["name"], []) for s in settings["playlists"]]
    # Preserve history before exclusions. An exclusion controls publication, not retention.
    live = merge_lines(fresh + [history] + older, [])
    if not live:
        raise ValueError("直播候选为空")
    index = {"version": 1, "repository": target, "upstream": upstream,
             "liveRevision": live_sha, "packs": records, "live": live,
             "playlists": {name: len(rows) for name, rows in latest.items()},
             "freshLive": len(merge_lines(fresh, [])), "liveSha256": digest(canonical(live))}
    (root/INDEX).write_text(dumps(index), encoding="utf8", newline="\n")
    load_index(root, target, upstream)
    return "synced" if synced else "fallback"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--feed", type=Path, required=True)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", "HuoXiaolin/tvbox"))
    args = parser.parse_args()
    root = args.root
    root.mkdir(exist_ok=True)
    settings = json.loads((HERE/"settings.json").read_bytes())
    with tempfile.TemporaryDirectory() as tmp:
        git(tmp, "init", "-q", "--bare")
        mode = refresh(root, args.feed, settings, args.repository, tmp, offline=args.offline)
    # Reopen the candidate pool without access to the source (or any remote URL).
    lib = Library(root, settings, args.repository, "0"*40, mode)
    config, archived = lib.catalog(settings, resolve)
    print("备份状态", mode, "资源包", len(lib.index["packs"]), "文件", len(lib.tree),
          "直播候选", len(lib.index["live"]), "点播候选", len(config["sites"]), "历史补充", archived)
    if dest := os.environ.get("GITHUB_OUTPUT"):
        with open(dest, "a", encoding="utf8") as handle:
            print("mode="+mode, file=handle)


if __name__ == "__main__":
    main()

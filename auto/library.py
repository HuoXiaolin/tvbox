"""Read-only access to versioned TVBox assets. Never run a downloaded plugin here."""
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import unquote

from channels import usable_url

INDEX = "pool.json"
BRANCH = "tvbox-backup"
SHA = r"[0-9a-f]{40}"
MiB = 1024 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def asset_path(name):
    if name in ("jar/spider.jar", "jsm.json"):
        return True
    return (bool(re.fullmatch(r"(?:js|py|lib|json)/(?:[\w-][\w .-]*/)*[\w-][\w .-]*\.(?:js|mjs|py|json)", name))
            and not re.search(r"(?i)(?:token|password|cookie|secret|credential|private[._-]?key)", name)
            and ".." not in name)


def check_jar(config, blob):
    value = config.get("spider", "")
    match = re.fullmatch(r"\./jar/spider\.jar;md5;([0-9a-fA-F]{32})", value)
    if (not match or not blob.startswith(b"PK") or len(blob) > 12*MiB or
            hashlib.md5(blob, usedforsecurity=False).hexdigest() != match[1].lower()):
        raise ValueError("插件路径或校验值异常")


def load_index(root, target, upstream):
    root = Path(root)
    index = json.loads((root / INDEX).read_bytes())
    if (index.get("version") != 1 or index.get("repository") != target or
            index.get("upstream") != upstream or not index["packs"] or not index["live"]):
        raise ValueError("备份来源不匹配或内容不完整")
    if not re.fullmatch(SHA, index["liveRevision"]):
        raise ValueError("直播来源版本无效")
    for record in index["packs"]:
        if not re.fullmatch(SHA, record["revision"]) or record["id"] != digest(canonical(record["files"])):
            raise ValueError("备份清单校验失败")
        base = root / "packs" / record["id"]
        if base.is_symlink() or (root / "packs").is_symlink():
            raise ValueError("拒绝读取符号链接")
        for name, expected in record["files"].items():
            path = base / name
            if (not asset_path(name) or path.is_symlink() or not path.resolve().is_relative_to(base.resolve())
                    or not path.is_file() or path.stat().st_size > 12*MiB or digest(path.read_bytes()) != expected):
                raise ValueError("备份文件缺失或校验失败")
        if not {"jsm.json", "jar/spider.jar"} <= record["files"].keys():
            raise ValueError("缺少配置或插件")
        check_jar(json.loads((base/"jsm.json").read_bytes()), (base/"jar/spider.jar").read_bytes())
    if (not all(isinstance(g, str) and isinstance(n, str) and usable_url(u) for g, n, u in index["live"])
            or len(set(r[2] for r in index["live"])) != len(index["live"])
            or digest(canonical(index["live"])) != index["liveSha256"]):
        raise ValueError("直播备份无效")
    return index


class Library:
    """A checked-out backup pinned to a commit in the subscription owner's repo."""
    def __init__(self, root, settings, target, sha, mode):
        if not re.fullmatch(SHA, sha):
            raise ValueError("需要固定的备份提交")
        self.root = Path(root)
        self.index = load_index(self.root, target, settings["upstream"])
        self.sha = sha
        self.mode = mode
        self.base = f"https://raw.githubusercontent.com/{target}/{sha}/"
        self.tree = {f"packs/{p['id']}/{name}" for p in self.index["packs"] for name in p["files"]}

    def read(self, url, limit=4*MiB):
        path = unquote(url.removeprefix(self.base))
        if not url.startswith(self.base) or path not in self.tree:
            raise ValueError("拒绝读取备份清单外的文件")
        data = (self.root / path).read_bytes()
        if not data or len(data) > limit:
            raise ValueError("备份文件大小异常")
        return data

    def status(self):
        return {"backupRevision": self.sha, "backupMode": self.mode,
                "backupPacks": len(self.index["packs"])}

    def catalog(self, settings, resolve, local=None):
        """New definitions take precedence. Different endpoints remain independent trials."""
        active, sites, seen, keys = None, [], {}, set()
        pins = dict(local or {})
        self.origins, self.local_records = {}, {}
        archive_count = 0
        for p in self.index["packs"]:
            base = self.base + "packs/" + p["id"] + "/"
            doc = json.loads(self.read(base+"jsm.json"))
            config = resolve(doc, base, set(p["files"]))
            if active is None:
                active = config
            for raw, site in zip(doc["sites"], config["sites"]):
                key = raw["key"]
                origin = (p["id"], key)
                record = pins.pop(origin, None)
                if key in settings["excludeSites"]:
                    continue
                script = raw["api"].removeprefix("./")
                identity = digest(canonical([key, raw.get("type"), raw.get("api"),
                                             raw.get("ext"), raw.get("header"), p["files"].get(script)]))
                # Only transfer a local trial to the same resolved playback definition.
                # A replaced JAR or a script from a new pack needs its own trial.
                binding = digest(canonical([
                    {k: v for k, v in site.items() if k not in ("name", "key", "style")},
                    p["files"]["jar/spider.jar"] if raw["api"].startswith("csp_") else None]))
                if identity in seen:
                    if record is None:
                        continue
                    old_binding, old_key = seen[identity]
                    if binding == old_binding:
                        self.local_records[old_key] = record
                        continue
                    identity = digest(canonical([identity, binding, p["id"]]))
                if key in keys:
                    site["key"] = key + "_bak_" + identity[:12]
                    site["name"] += " · 备选"
                seen[identity] = binding, site["key"]
                self.origins[site["key"]] = origin
                if record is not None:
                    self.local_records[site["key"]] = record
                keys.add(site["key"])
                if active is not config:
                    archive_count += 1
                    if site["api"].startswith("csp_") and config["spider"].split(";")[-1] != active["spider"].split(";")[-1]:
                        site["jar"] = config["spider"]
                sites.append(site)
        if pins:
            raise ValueError("本机验证过的点播备份缺失，保留上次发布")
        active["sites"] = sites
        if not sites:
            raise ValueError("备份中没有可检测的站点")
        return active, archive_count

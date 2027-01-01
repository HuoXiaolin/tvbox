"""Anonymous, end-to-end video-on-demand checks. Never publish episode URLs."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime
import http.client
import json
import math
import re
import shutil
import statistics
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import xml.etree.ElementTree as ET

from channels import usable_url
from media_http import Rejected, fetch
from streamcheck import Result, check_url

TOOLS = {
    "csp_Config": ("配置中心", "配置中心"),
    "csp_LocalFile": ("本地", "本地视频"),
    "csp_Push": ("push_agent", "手机推送"),
}
ACCOUNT = {
    "csp_PanAli": "阿里云盘", "csp_PanQuark": "夸克网盘", "csp_PanUC": "UC网盘",
    "csp_PanBaidu": "百度网盘", "csp_PanXunlei": "迅雷云盘", "csp_PanGuangya": "光鸭云盘",
    "csp_PanTianyi": "天翼云盘", "csp_Pan123": "123云盘",
}
REASONS = {"noCatalog", "noEpisodes", "noDirectMedia", "timeout", "runtimeError",
           "clientRequired", "noVideo", "unsupported", "loadError", "initError",
           "needsParser", "localPlayer", "protected", "noDetails", "emptyPlayer",
           "nonHttp", "emptyCategory", "folderOnly", "noResults"}
TRANSIENT = {"timeout", "network", "http5xx", "shortRead"}


def requires_login(site):
    """Do not mistake public PanWebShare / PanSou search plugins for personal drives."""
    api, name = site.get("api", ""), site.get("name", "")
    if not isinstance(api, str) or not isinstance(name, str):
        return False
    return (api in ACCOUNT or
            any(str(site.get(k, "")).lower() in ("1", "true", "required")
                for k in ("loginRequired", "requiresLogin", "needLogin", "accountRequired", "needAuth")) or
            bool(re.search(r"需(?:要)?登[录陆]|请先登录|登录后使用", name)) or
            (api.startswith("csp_Pan") and bool(re.search("网盘|云盘", name))
             and not api.startswith(("csp_PanWebShare", "csp_PanSou"))))


def attach_archived_jar(entry, site, base):
    jar = site.get("jar")
    if isinstance(jar, str) and re.fullmatch(
            re.escape(base) + r"packs/[0-9a-f]{64}/jar/spider\.jar;md5;[0-9a-fA-F]{32}", jar):
        entry["jar"] = jar


def tool_entries(items, base):
    """Keep one entry per client API, including TVBox's special push_agent key."""
    entries = {}
    for row, site in items:
        if row.get("reason") != "clientTool" or site.get("type") != 3 or site.get("backupBlocked"):
            continue
        api = site["api"]
        if api not in TOOLS or api in entries:
            continue
        key, name = TOOLS[api]
        entry = {"key": key, "name": "【客户端工具】" + name, "type": 3, "api": api,
                 "searchable": 0, "quickSearch": 0, "filterable": 0, "changeable": 0}
        if api == "csp_Config":
            entry.update(indexs=0, style={"type": "rect", "ratio": 1.597})
        attach_archived_jar(entry, site, base)
        entries[api] = entry
    return [entries[api] for api in TOOLS if api in entries]


def account_entries(items, base):
    """Keep login entry points apart from anonymous results. Never export session data."""
    entries = {}
    for row, site in items:
        if row.get("reason") != "accountRequired" or site.get("backupBlocked"):
            continue
        api = site["api"]
        kind = site["type"]
        if kind == 3:
            if not (re.fullmatch(r"csp_[A-Za-z0-9_]+", api) or
                    (api.startswith(base+"packs/") and api.endswith((".js", ".py")) and usable_url(api))):
                continue
        elif kind not in (0, 1) or not usable_url(api):
            continue
        key = ACCOUNT.get(api, site["key"])
        name = ACCOUNT.get(api, site["name"])
        label = "【网盘·需登录】" if api in ACCOUNT or re.search("网盘|云盘", name) else "【需登录】"
        entry = {"key": key, "name": label + name, "type": kind,
                 "api": api, "searchable": 0, "quickSearch": 0, "filterable": 0, "changeable": 0}
        attach_archived_jar(entry, site, base)
        entries.setdefault(key, entry)
    order = {name: i for i, name in enumerate(ACCOUNT.values())}
    return sorted(entries.values(), key=lambda s: (order.get(s["key"], len(order)), s["key"]))


def address(url, **query):
    p = urlsplit(url)
    old = dict(parse_qsl(p.query, keep_blank_values=True))
    old.update(query)
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(old), ""))


def catalog(data, kind):
    if kind == 0:
        if b"<!DOCTYPE" in data.upper():
            raise Rejected("invalidXml")
        root = ET.fromstring(data)
        return [{"id": node.findtext("id"), "name": node.findtext("name"),
                 "play": "$$$".join(d.text or "" for d in node.findall(".//dd"))}
                for node in root.findall(".//video")], bool(root.findall(".//ty"))
    doc = json.loads(data)
    if not isinstance(doc, dict) or not isinstance(doc.get("list"), list):
        raise Rejected("invalidJson")
    return [{"id": item.get("vod_id"), "name": item.get("vod_name"),
             "play": item.get("vod_play_url")} for item in doc["list"] if isinstance(item, dict)], bool(doc.get("class"))


def links(text):
    if not isinstance(text, str):
        return []
    out = []
    for group in text.split("$$$")[:12]:
        for item in group.split("#")[:6]:
            item = item.strip()
            url = item if item.startswith(("https://", "http://")) else item.partition("$")[2].strip()
            if not url.startswith(("https://", "http://")) or len(url) > 4096:
                continue
            try:
                path = urlsplit(url).path.lower()
            except ValueError:
                continue
            if path.endswith((".html", ".htm")) or "/share/" in path:
                continue
            if url not in out:
                out.append(url)
            break
    out.sort(key=lambda u: not urlsplit(u).path.lower().endswith((".m3u8", ".mp4", ".mpd", ".flv", ".ts")))
    return out[:2]


def cms_examples(site, limit):
    deadline = time.monotonic()+48
    def read(**params):
        url = address(site["api"], **params)
        data = fetch(url, deadline, limit=4*1024*1024, headers=site.get("header"), catalog=True)
        return catalog(data.body, site["type"])

    # Some providers only return the category list at the configured root.
    home, classes = read()
    if not home or not classes:
        home, classes = read(ac="list", pg=1)
    ids = list(dict.fromkeys(str(r["id"]) for r in home if r.get("id") and r.get("name")
                             and re.fullmatch(r"[\w.-]{1,80}", str(r["id"]))))
    if not ids or not classes:
        raise Rejected("noCatalog")
    chosen = ids[:12]
    docs = list(home)
    # A number of feeds accept just one id even though batch requests return
    # a successful status. Count distinct titles and fill only missing slots.
    queries = [dict(ac="detail", ids=",".join(chosen)), dict(ac="videolist", pg=1)]
    if len(chosen)>1:
        queries.extend(dict(ac="detail", ids=value) for value in chosen[:limit+1])
    for args in queries:
        found = {str(v["id"]) for v in docs if v.get("id") and links(v.get("play"))}
        if len(found) >= limit or time.monotonic() >= deadline:
            break
        if args.get("ids") in found:
            continue
        try:
            more, _ = read(**args)
            docs.extend(more)
        except Rejected as exc:
            if str(exc) == "http4xx":
                break
        except (OSError, http.client.HTTPException, ValueError, ET.ParseError):
            continue
    groups, seen = [], set()
    for row in docs:
        media = links(row["play"])
        if not media or not row["id"] or str(row["id"]) in seen:
            continue
        seen.add(str(row["id"]))
        groups.append([{"url": url, "headers": site.get("header", {})} for url in media])
        if len(groups) == limit:
            break
    if not groups:
        raise Rejected("noDirectMedia")
    return groups


def score(row):
    # Median of wall-clock observations, not catalog response time or advertised bitrate.
    return (row.get("media") != "audio", row["smoothHd"], row["smooth"], row["hd"],
            row["decoded"]/row["tested"], row["mbps"], -row["startupMs"], row["height"])


def trial(row, examples, options):
    successes, errors, seen = [], Counter(), set()
    audio = row.get("key") in options.get("audioSites", [])
    if audio:
        row["media"] = "audio"
    pending = []
    tested = 0
    for choices in examples:
        if not isinstance(choices, list):
            continue
        attempted = False
        retry = None
        for choice in choices[:2]:
            if not isinstance(choice, dict):
                continue
            url = choice.get("url")
            if (not isinstance(url, str) or not url.startswith(("https://", "http://"))
                    or len(url) > 4096 or url in seen):
                continue
            attempted = True
            seen.add(url)
            headers = choice.get("headers")
            metric = check_url(url, options["timeoutSeconds"], vod=True, audio=audio,
                               headers=headers if isinstance(headers, dict) else {})
            if isinstance(metric, Result):
                successes.append(metric)
                retry = None
                break
            errors[metric] += 1
            if metric in TRANSIENT and retry is None:
                retry = (url, headers, metric)
        if retry is not None:
            pending.append(retry)
        tested += int(attempted)
        if tested >= options["titles"]:
            break
    # A transport failure may be short-lived. Retry at most once per failed
    # title, after trying its alternatives. Do not count a retry as a new title.
    if pending:
        time.sleep(1)
        row["retried"] = len(pending)
        for url, headers, previous in pending:
            metric = check_url(url, options["timeoutSeconds"], vod=True, audio=audio,
                               headers=headers if isinstance(headers, dict) else {})
            errors[previous] -= 1
            if isinstance(metric, Result):
                successes.append(metric)
            else:
                errors[metric] += 1
        errors = +errors
    finish_trial(row, tested, successes, errors, options)


def finish_trial(row, tested, successes, errors, options):
    """Compute a site score from the successfully decoded samples."""
    audio = row.get("media") == "audio"
    row.update(tested=tested, decoded=len(successes), failures=dict(errors))
    if not tested:
        row.update(state="unverified", reason="noDirectMedia")
        return
    if len(successes) < (options["minDecoded"] if audio else min(tested, options["minDecoded"])):
        row.update(state="rejected", reason="unstable" if successes else "noPlayback")
        return
    needed = tested // 2 + 1
    median = statistics.median
    row.update(state="passed", mbps=round(median(x.mbps for x in successes), 3),
               startupMs=round(median(x.startup_ms for x in successes)),
               height=min(x.height for x in sorted(successes, key=lambda x: -x.height)[:needed]),
               headroom=round(median(x.margin for x in successes), 3),
               hd=sum(x.hd for x in successes) >= needed,
               smooth=sum(x.smooth for x in successes) >= needed,
               samples=[asdict(x) for x in successes])
    # Both conditions must hold on the same titles for the highest priority.
    row["smoothHd"] = sum(x.smooth and x.hd for x in successes) >= needed


def evaluate(item, settings, results):
    row, site = item
    if "reason" in row:
        return
    try:
        if site["type"] in (0, 1):
            try:
                examples = cms_examples(site, settings["vodCheck"]["titles"])
            except (OSError, http.client.HTTPException, Rejected) as exc:
                if isinstance(exc, Rejected) and str(exc) not in TRANSIENT:
                    raise
                time.sleep(1)
                row["catalogRetried"] = True
                examples = cms_examples(site, settings["vodCheck"]["titles"])
        else:
            response = results.get(site["key"])
            if not isinstance(response, dict):
                raise Rejected("runtimeMissing")
            examples = response.get("examples")
            if not isinstance(examples, list) or not examples:
                error = response.get("reason")
                raise Rejected(error if isinstance(error, str) and error in REASONS else "noDirectMedia")
        trial(row, examples, settings["vodCheck"])
    except Rejected as exc:
        row.update(state="unverified", reason=str(exc))
    except (OSError, http.client.HTTPException):
        row.update(state="unverified", reason="catalogNetwork")
    except (ValueError, KeyError, TypeError, IndexError, ET.ParseError, RecursionError):
        row.update(state="unverified", reason="invalidCatalog")


def classify(sites, settings, has_credentials):
    seen, items = set(), []
    for site in settings["extraSites"] + sites:
        key, name, api = (site.get(k) for k in ("key", "name", "api"))
        kind = site.get("type")
        engine = {0: "XML", 1: "JSON"}.get(kind, "unknown")
        if kind == 3 and isinstance(api, str):
            engine = "JAR" if api.startswith("csp_") else "JS" if api.endswith(".js") else "Python" if api.endswith(".py") else "unknown"
        row = {"key": key, "name": name, "engine": engine, "tested": 0, "decoded": 0}
        items.append((row, site))
        reason = ""
        if not all(isinstance(v, str) and v.strip() for v in (key, name, api)):
            reason = "invalidConfig"
        elif key in seen or key in settings["excludeSites"]:
            reason = "excluded"
        elif site.get("backupBlocked") or has_credentials(site):
            reason = "sensitiveConfig"
        elif api in TOOLS:
            reason = "clientTool"
        elif requires_login(site):
            reason = "accountRequired"
        elif kind in (0, 1):
            if not usable_url(api):
                reason = "unsafeUrl"
        elif kind != 3 or engine == "unknown":
            reason = "unsupported"
        if reason:
            row.update(state="unverified", reason=reason)
        if isinstance(key, str):
            seen.add(key)
    return items


def prepare_retry(items, report, published, counts):
    """Only reuse a measured result for an unchanged site in the same snapshot."""
    before = {r["key"]: r for r in report}
    accepted = {s["key"]: s for s in published
                if s.get("api") not in TOOLS and not requires_login(s)}
    if (len(before) != len(report) or len(items) != len(report) or
            set(before) != {r["key"] for r, _ in items} or len(items) != counts["evaluated"] or
            len(accepted) != counts["passed"] or
            set(accepted) != {k for k, v in before.items() if v["state"] == "passed"}):
        raise ValueError("点播条目与上次发布不匹配，请运行全检")
    pending = []
    for row, site in items:
        key = row["key"]
        old = before[key]
        if old["engine"] != row["engine"] or old["name"] != row["name"]:
            raise ValueError("站点配置发生变化，请运行全检")
        if old["state"] == "unverified":
            row["previousReason"] = old["reason"]
            pending.append((row, site))
        elif old["state"] in ("passed", "rejected"):
            if key in accepted and ("reason" in row or site != accepted[key] or
                                    old["decoded"] < 1 or len(old["samples"]) != old["decoded"]):
                raise ValueError("上次通过的站点或样片发生变化，请运行全检")
            row.update(old)
            row.pop("previousReason", None)
        else:
            raise ValueError("未知的站点状态")
    if len(pending) != counts["unverified"]:
        raise ValueError("上次未验证数量不匹配")
    return pending


def local_profile(path, options):
    """Load measurements only. The verified archive supplies all playback settings."""
    if not path.is_file():
        return {}
    doc = json.loads(path.read_bytes())
    if doc.get("version") != 1 or not isinstance(doc.get("entries"), list):
        raise ValueError("本机点播记录格式错误")
    records = {}
    for entry in doc["entries"]:
        origin = entry["pack"], entry["sourceKey"]
        tested = entry["tested"]
        samples = [Result(**s) for s in entry["samples"]]
        if (set(entry) != {"pack", "sourceKey", "checkedAt", "tested", "samples"} or
                not re.fullmatch("[a-f0-9]{64}", origin[0]) or not origin[1] or origin in records or
                datetime.fromisoformat(entry["checkedAt"]).tzinfo is None or
                type(tested) is not int or not 1 <= tested <= options["titles"] or
                not min(tested, options["minDecoded"]) <= len(samples) <= tested):
            raise ValueError("本机点播记录不完整或重复")
        for m in samples:
            if (m.kind not in ("HLS", "DASH", "mov", "flv", "mpegts", "audio") or
                    any(type(n) is not int for n in (m.width, m.height, m.startup_ms)) or
                    (m.kind != "audio" and min(m.width, m.height) < 1) or m.startup_ms < 1 or
                    not all(type(n) in (int, float) and math.isfinite(n) and n > 0
                            for n in (m.mbps, m.margin))):
                raise ValueError("本机点播测量值异常")
        records[origin] = entry
    return records


def keep_local(items, records, options):
    """Use the last local success only for this binding, after the regular cloud trials."""
    for row, site in items:
        entry = records.get(row["key"])
        if (not entry or row.get("reason") in {"invalidConfig", "excluded", "sensitiveConfig",
                "clientTool", "accountRequired", "unsafeUrl", "unsupported"} or
                site.get("backupBlocked") or requires_login(site) or site.get("api") in TOOLS):
            continue
        if row["state"] != "passed":
            prior = {k: row[k] for k in ("key", "name", "engine", "previousReason") if k in row}
            samples = [Result(**s) for s in entry["samples"]]
            audio = entry["sourceKey"] in options.get("audioSites", [])
            if any((s.kind == "audio") != audio for s in samples):
                raise ValueError("本机点播记录媒体类型不匹配")
            if audio:
                prior["media"] = "audio"
            finish_trial(prior, entry["tested"], samples, {}, options)
            if prior["state"] != "passed":
                raise ValueError("本机点播记录未通过解码门槛")
            prior.update(localFallback=True, cloudState=row["state"], cloudReason=row["reason"])
            row.clear()
            row.update(prior)
        row["localVerifiedAt"] = entry["checkedAt"]


def assess(items, settings, results, *, pending=None, local=None):
    if not shutil.which("ffprobe"):
        raise RuntimeError("未找到 FFprobe")
    if pending is None:
        pending = items
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(lambda item: evaluate(item, settings, results), pending))
    if local:
        keep_local(items, local, settings["vodCheck"])
    return summarize(items, pending)


def summarize(items, pending):
    """Rank all sites while counting partial rechecks separately."""
    if any(r.get("state") not in ("passed", "rejected", "unverified") for r, _ in items):
        raise RuntimeError("点播条目未全部处理")
    passed = [(r, s) for r, s in items if r.get("state") == "passed"]
    passed.sort(key=lambda pair: score(pair[0]), reverse=True)
    for rank, (row, _) in enumerate(passed, 1):
        row["rank"] = rank
    rows = [r for r, _ in passed] + [r for r, _ in items if r.get("state") != "passed"]
    assert len(rows) == len(items)
    retained = [s for _, s in passed]
    stats = {
        "mode": "playback", "candidates": len(items), "evaluated": len(rows),
        "byEngine": dict(Counter(r["engine"] for r in rows)),
        "tested": sum(r["tested"] > 0 for r in rows), "passed": len(passed),
        "audio": sum(r.get("media") == "audio" for r, _ in passed),
        "rejected": sum(r["state"] == "rejected" for r in rows),
        "unverified": sum(r["state"] == "unverified" for r in rows),
        "hd": sum(r["hd"] for r, _ in passed), "smoothHd": sum(r["smoothHd"] for r, _ in passed),
        "titlesTested": sum(r["tested"] for r in rows), "titlesDecoded": sum(r["decoded"] for r in rows),
        "titlesRetried": sum(r.get("retried", 0) for r in rows),
        "reasons": dict(Counter(r["reason"] for r in rows if "reason" in r)),
    }
    if any("localVerifiedAt" in r for r in rows):
        stats["localVerified"] = sum("localVerifiedAt" in r for r in rows)
        stats["localFallback"] = sum(bool(r.get("localFallback")) for r in rows)
    if pending is not items:
        rechecked = [r for r, _ in pending]
        stats["recheck"] = {
            "entries": len(rechecked), "tested": sum(r["tested"] > 0 for r in rechecked),
            "recovered": sum(r["state"] == "passed" for r in rechecked),
            "rejected": sum(r["state"] == "rejected" for r in rechecked),
            "unverified": sum(r["state"] == "unverified" for r in rechecked),
        }
        for row in rechecked:
            print("复查", json.dumps([row["key"], row["previousReason"], row.get("reason", "passed"),
                                    row.get("failures", {})], ensure_ascii=False))
    print("点播检测", json.dumps(stats, ensure_ascii=False), flush=True)
    return retained, stats, rows

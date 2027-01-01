"""Weekly arbitration. A cloud job may append new sources, never evict local ones."""

import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import channels
import streamcheck


def week(now=None):
    local = (now or datetime.now(timezone.utc)).astimezone(timezone(timedelta(hours=8)))
    local -= timedelta(hours=2, minutes=23)
    return (local.date() - timedelta(days=local.weekday())).isoformat()


def due(status, now=None):
    return status.get("localWeek") != week(now)


def read(path, name):
    return json.loads((path / name).read_bytes())


def append_live(folder, part, settings):
    import update

    counts, files = part
    old = list(channels.parse_playlist((folder / "live.txt").read_text(encoding="utf8")))
    fresh = list(channels.parse_playlist(files["live.txt"]))
    if old != list(channels.parse_playlist((folder / "live.m3u").read_text(encoding="utf8"))):
        raise ValueError("原直播订阅格式不一致")
    seen, combined, report, ranks = set(), [], [], {}
    for source, rows in [
        (old, read(folder, "quality.json")),
        (fresh, json.loads(files["quality.json"])),
    ]:
        for (group, name, url), row in zip(source, rows, strict=True):
            if (row["group"], row["name"], row["id"]) != (group, name, streamcheck.line_id(url)):
                raise ValueError("直播报告不匹配")
            if url in seen:
                continue
            seen.add(url)
            key = group, name
            ranks[key] = ranks.get(key, 0) + 1
            combined.append((group, name, url))
            report.append(dict(row, rank=ranks[key]))
    # In fallback mode even a full channel keeps all of its existing URLs.
    n, lines, output = update.render_live(
        dict(settings, maxLinesPerChannel=len(combined)), combined, report
    )
    counts.update(channels=n, lines=lines)
    counts["liveCheck"].update(added=lines - len(old), retainedLines=len(old), publishedLines=lines)
    return counts, output


def identity(site):
    # A new backup commit alone does not turn an old interface into a new site.
    api = re.sub(r"/[0-9a-f]{40}/packs/[0-9a-f]{64}/", "/packs/", site["api"])
    return (site["key"].split("_bak_")[0], api, str(site.get("ext", "")))


def append_vod(folder, part):
    import update

    counts, files = part
    current = read(folder, "config.json")
    incoming = json.loads(files["config.json"])
    oldrows = read(folder, "vod-quality.json")
    rows = json.loads(files["vod-quality.json"])
    previous = {s["key"]: s for s in current["sites"]}
    retained = [r for r in oldrows if r["state"] == "passed"]
    if len(previous) != len(current["sites"]) or any(r["key"] not in previous for r in retained):
        raise ValueError("原点播订阅不完整")
    known = set(previous)
    bindings = {identity(site) for site in previous.values()}

    def add(site):
        if site["key"] in known or identity(site) in bindings:
            return None
        known.add(site["key"])
        bindings.add(identity(site))
        site = dict(site)
        if site["api"].startswith("csp_") and current.get("spider") != incoming.get("spider"):
            site.setdefault("jar", incoming["spider"])
        return site

    titles = [previous[r["key"]] for r in retained]
    count = len(titles)
    lite = read(folder, "lite.json")
    simple = {s["key"]: s for s in json.loads(files["lite.json"])["sites"]}
    sites = {s["key"]: s for s in incoming["sites"]}
    for row in rows:
        if row["state"] != "passed" or row.get("localFallback"):
            continue
        site = add(sites[row["key"]])
        if not site:
            continue
        titles.append(site)
        retained.append(dict(row, rank=len(titles)))
        if site["type"] in (0, 1):
            lite["sites"].append(simple[row["key"]])
    output = {"lite.json": update.dumps(lite)}
    oldextras = [s for s in current["sites"] if s["key"] not in {t["key"] for t in titles}]
    added_extras = []
    for name, field in [("cloud.json", "loginEntries"), ("tools.json", "toolEntries")]:
        extra = read(folder, name)
        for item in json.loads(files[name])["sites"]:
            entry = add(item)
            if entry:
                extra["sites"].append(entry)
                added_extras.append(entry)
        counts["vodCheck"][field] = len(extra["sites"])
        output[name] = update.dumps(extra)
    current["sites"] = titles + oldextras + added_extras
    if not previous.keys() <= {s["key"] for s in current["sites"]} or update.contains_credentials(
        current
    ):
        raise ValueError("云端合并校验失败")
    passed = {r["key"] for r in retained}
    report = retained + [r for r in rows if r["state"] != "passed" and r["key"] not in passed]
    output.update({"config.json": update.dumps(current), "vod-quality.json": update.dumps(report)})
    counts.update(sites=len(titles), cms=len(lite["sites"]))
    stats = counts["vodCheck"]
    # Preserve the actual probe totals separately from the merged publication.
    stats["cloudEvaluated"] = stats["evaluated"]
    stats["cloudTitlesTested"] = stats.get("titlesTested", 0)
    stats.update(
        added=len(titles) - count,
        retainedSites=count,
        cloudPassed=stats["passed"],
        publishedSites=len(titles),
        passed=len(titles),
        evaluated=len(report),
        candidates=len(report),
        rejected=sum(r["state"] == "rejected" for r in report),
        unverified=sum(r["state"] == "unverified" for r in report),
        byEngine=dict(Counter(r.get("engine", "unknown") for r in report)),
        reasons=dict(Counter(r["reason"] for r in report if "reason" in r)),
        tested=sum(r.get("tested", 0) > 0 for r in report),
        titlesTested=sum(r.get("tested", 0) for r in report),
        titlesDecoded=sum(r.get("decoded", 0) for r in report),
        hd=sum(bool(r.get("hd")) for r in retained),
        smoothHd=sum(bool(r.get("smoothHd")) for r in retained),
        audio=sum(r.get("media") == "audio" for r in retained),
    )
    return counts, output


def assemble(folder, parts, previous, settings, target, scheduled):
    import update

    if scheduled and not due(previous):
        return {}
    if "live" in parts:
        parts["live"] = append_live(folder, parts["live"], settings)
    if "vod" in parts:
        parts["vod"] = append_vod(folder, parts["vod"])
    files = update.combine(settings, target, previous, parts)
    state = json.loads(files["status.json"])
    for key in ("localWeek", "lastLocalAt"):
        if key in previous:
            state[key] = previous[key]
    state["beforeCloud"] = previous.get("beforeCloud") or {
        k: previous[k] for k in ("sites", "cms", "channels", "lines")
    }
    state["update"].update(mode="cloud-append", week=week())
    files["status.json"] = update.dumps(state)
    return files


if __name__ == "__main__":
    import sys

    print("true" if due(read(Path(sys.argv[1]), "status.json")) else "false")

"""Bounded catalogue and player callbacks shared by the two script guests."""
import json
import re
import time
from urllib.parse import urlsplit


def unpack(value):
    if isinstance(value, str) and value.lstrip().startswith(("[", "{")):
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value


def rows(value):
    value = unpack(value)
    if isinstance(value, dict):
        return [value]
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def header(value):
    data = unpack(value)
    if not isinstance(data, dict):
        return {}
    return {k.title(): v for k, v in data.items() if k.lower() in ("referer", "user-agent")
            and isinstance(v, str) and v.isprintable() and v.isascii() and len(v) <= 512}


def choices(data, source, issues):
    """Only explicit video choices. Never follow parser, DRM or proxy instructions."""
    found = {}

    def read(value, headers, depth=0):
        if depth > 3 or len(found) >= 2:
            return
        value = unpack(value)
        if isinstance(value, list):
            for entry in value[:32]:
                read(entry, headers, depth+1)
        elif isinstance(value, dict):
            if value.get("drm"):
                issues.add("protected")
                return
            if (str(value.get("parse") or 0) != "0" or str(value.get("jx") or 0) != "0"
                    or value.get("playUrl")):
                issues.add("needsParser")
                return
            h = header(value.get("header") or value.get("headers")) or headers
            for k, v in value.items():
                if k in ("url", "urls") or re.fullmatch(r"(?i)([0-9]{3,4}p?|[248]k|超清|高清|标清|原画|流畅)", k):
                    read(v, h, depth+1)
        elif isinstance(value, str):
            url = value.strip()
            if not url or len(url) > 4096:
                return
            try:
                parsed = urlsplit(url)
                if parsed.scheme == "proxy" or parsed.hostname in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
                    issues.add("localPlayer")
                elif parsed.scheme in ("http", "https") and parsed.hostname and parsed.username is None:
                    found.setdefault(url, {"url": url, "headers": headers})
                elif "://" in url:
                    issues.add("nonHttp")
            except ValueError:
                pass

    read(data, {})
    if not data and re.match(r"(?i)https?://.+\.(m3u8|mp4|mpd|flv)(?:\?|$)", source):
        read(source, {})
    return list(found.values())


def explore(invoke, progress=lambda samples: None, ext="", flags=None):
    end = time.monotonic()+56
    samples, seen, folders, issues = [], set(), [], set()
    calls = 0

    def active():
        return time.monotonic() < end and len(seen)<8 and len(samples)<3 and calls<16

    def call(name, *args):
        if time.monotonic() >= end:
            return {}
        try:
            value = unpack(invoke(name, *args))
            if isinstance(value, list):
                return {"list": value}
            return value if isinstance(value, dict) else {}
        except Exception:
            return {}

    def play(title):
        nonlocal calls
        groups = str(title.get("vod_play_url") or "").split("$$$", 8)
        names = str(title.get("vod_play_from") or "").split("$$$", 8)
        media, tried = {}, set()
        for i, line in enumerate(groups[:6]):
            if calls >= 16 or time.monotonic() >= end or len(media) >= 2:
                break
            flag = names[i] if i < len(names) else ""
            for ep in line.split("#", 4)[:4]:
                value = ep.split("$", 1)[-1].strip()
                if not value or (flag, value) in tried:
                    continue
                tried.add((flag, value))
                calls += 1
                answer = call("playerContent", flag, value, flags or [])
                for option in choices(answer, value, issues):
                    media.setdefault(option["url"], option)
                break
        if media:
            samples.append(list(media.values())[:2])
            progress(samples)
        else:
            issues.add("emptyPlayer" if tried else "noEpisodes")

    def visit(doc, limit):
        start = len(seen)
        for item in rows(doc.get("list"))[:30]:
            if not active() or len(seen) >= start + limit:
                return
            key = str(item.get("vod_id") or "")
            if not key or len(key) > 4096 or key in seen:
                continue
            if str(item.get("vod_tag")).lower() == "folder":
                if key not in folders:
                    folders.append(key)
                continue
            seen.add(key)
            if not item.get("vod_play_url"):
                detail = call("detailContent", [key])
                details = rows(detail.get("list"))
                item = details[0] if details else detail
            if item:
                play(item)
            else:
                issues.add("noDetails")

    call("init", ext)
    home = call("homeContent", False)
    visit(home, 4)
    if active():
        visit(call("homeVideoContent"), 4)
    if active() and not seen and not home.get("class"):
        home = call("homeContent", True)
        visit(home, 3)
    classes = rows(home.get("class"))
    for category in classes[:3]:
        if active() and category.get("type_id") is not None:
            visit(call("categoryContent", str(category["type_id"]), "1", False, {}), 3)
    for folder in folders[:2]:
        if active():
            visit(call("categoryContent", folder, "1", False, {}), 3)
    if active() and not samples:
        visit(call("searchContent", "纪录片", False, "1"), 3)
        if active() and not seen:
            visit(call("searchContent", "电影", False), 3)
    if samples:
        return {"examples": samples}
    for reason in ("protected", "needsParser", "localPlayer", "nonHttp", "emptyPlayer", "noEpisodes", "noDetails"):
        if reason in issues:
            return {"reason": reason}
    return {"reason": "folderOnly" if folders else "emptyCategory" if classes else "noCatalog"}

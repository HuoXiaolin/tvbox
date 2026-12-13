"""Read TVBox TXT and extended M3U files. Never request a channel URL."""

from collections import defaultdict
import ipaddress
import re
from urllib.parse import parse_qsl, urlsplit


def usable_url(url):
    # Drop local endpoints and links containing credentials or temporary signatures.
    if not url or re.search(r'[\s\x00-\x1f#|$"\\]', url):
        return False
    try:
        p = urlsplit(url)
        host = p.hostname or ""
        if p.scheme not in ("http", "https") or not host or p.username is not None or p.port == 0:
            return False
        try:
            ip = ipaddress.ip_address(host)
            if not ip.is_global or ip.is_multicast:
                return False
        except ValueError:
            if not re.fullmatch(r"[a-zA-Z0-9.-]+\.[a-zA-Z]{2,63}", host):
                return False
            if host.endswith((".local", ".internal", ".localhost", ".lan", ".home")):
                return False
        return not any(
            re.search(r"token|auth|secret|passw|session|signature|cookie|^sign$|key$|^_upt$|stbid|devid",
                      key, re.I)
            for key, _ in parse_qsl(p.query, keep_blank_values=True, max_num_fields=80)
        )
    except ValueError:
        return False


def clean(s):
    return re.sub(r"\s+", " ", re.sub(r'[\x00-\x1f",#]', "", s)).strip()[:96]


def parse_playlist(text):
    """Yield group, name and URL in preferred order. A TXT line may have mirrors."""
    group, item = "其他", None
    m3u = False
    for raw in text.lstrip("\ufeff").splitlines():
        line = raw.strip()
        if not line or len(line) > 4096:
            continue
        if line.startswith("#EXTM3U"):
            m3u = True
        elif line.startswith("#EXTINF:"):
            m3u = True
            info, _, name = line.rpartition(",")
            match = re.search(r'group-title="([^"]*)"', info, re.I)
            item = (match[1] if match else "其他", name)
        elif line.startswith(("#EXTVLCOPT:", "#KODIPROP:")):
            # These streams require per-player options that TXT cannot express.
            item = None
        elif line.startswith("#"):
            continue
        elif m3u:
            if item:
                yield from records(*item, line)
            item = None
        elif "," in line:
            name, _, urls = line.partition(",")
            if urls.strip() == "#genre#":
                group = name
            elif not name.startswith(("http:", "https:")):
                yield from records(group, name, urls)


def records(group, name, urls):
    group, name = clean(group) or "其他", clean(name)
    if not name or re.search(r"支持作者|扫码|加群|关注公众号|成人频道", name):
        return
    match = re.fullmatch(r"CCTV[- ]?(\d{1,2})(\+)?(?:\s*(?:高清|HD))?(?:\s*\(\d+[pi]\))?", name, re.I)
    if match:
        name = "CCTV" + match[1] + (match[2] or "")
        group = "央视"
    elif group in ("CCTV", "央视频道"):
        group = "央视"
    elif "卫视" in name or group == "卫视频道":
        group = "卫视"
    for url in urls.split("#"):
        url = url.strip()
        if usable_url(url):
            if not urlsplit(url).path.lower().endswith((".mp4", ".mkv", ".avi", ".m3u")):
                yield group, name, url


def order(key):
    group, name = key
    priority = {"央视": 0, "卫视": 1, "地方频道": 2, "地方": 3}.get(group, 4)
    match = re.fullmatch(r"CCTV(\d+)(\+)?", name)
    number = int(match[1]) if match else 999
    return priority, group, number, name


def playlists(sources, limit):
    lines = defaultdict(list)
    seen = set()
    for rows in sources:
        for group, name, url in rows:
            key = (group, name)
            if url not in seen:
                lines[key].append(url)
                seen.add(url)
    txt, m3u = [], ["#EXTM3U"]
    last = None
    for group, name in sorted(lines, key=order):
        if last != group:
            txt.append(group + ",#genre#")
            last = group
        # A second host is usually more helpful than five variants on one host.
        main, mirrors, hosts = [], [], set()
        for url in lines[group, name]:
            host = urlsplit(url).hostname
            (mirrors if host in hosts else main).append(url)
            hosts.add(host)
        urls = (main + mirrors)[:limit]
        txt.append(name + "," + "#".join(urls))
        for url in urls:
            m3u.extend([f'#EXTINF:-1 group-title="{group}",{name}', url])
    return "\n".join(txt) + "\n", "\n".join(m3u) + "\n", len(lines), (len(m3u)-1)//2

"""Measure every unique live source using bounded samples, never a player-supplied label."""
from collections import Counter, defaultdict, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
import hashlib
import http.client
import json
import math
import os
import re
import shutil
import ssl
import subprocess
import time
from urllib.parse import urljoin, urlsplit

from media_http import CHUNK, Rejected, fetch, remaining


@dataclass(frozen=True)
class Result:
    width: int
    height: int
    mbps: float
    startup_ms: int
    margin: float
    kind: str

    @property
    def hd(self):
        return self.height >= 720

    @property
    def smooth(self):
        # Continuous HTTP sources can be paced by a live encoder.
        target = 1.25 if self.kind in ("HLS", "DASH", "mov") else 0.95
        return self.margin >= target and self.startup_ms <= 4000

    def priority(self):
        # Prefer adequate delivery headroom first. Within a tier reward fast startup,
        # real throughput and higher resolution without letting 4K mask a slow stream.
        speed = math.log2(1 + self.mbps) / (1 + self.startup_ms / 2000)
        return self.smooth, self.hd, speed * min(1.45, (self.height / 720) ** 0.5), self.margin


def media_format(data):
    if data.startswith(b"FLV"):
        return "flv"
    if data[4:8] in (b"ftyp", b"styp", b"moof", b"sidx", b"moov"):
        return "mov"
    if any(data[i:i+377:188] == b"\x47\x47\x47" for i in range(min(2048, len(data)))):
        return "mpegts"
    raise Rejected("notVideo")


def decode(data, fmt, deadline, *, audio=False):
    # Give ffprobe bytes only, never a remote URL or a playlist with external paths.
    command = [
        "ffprobe", "-v", "error", "-max_alloc", "67108864", "-threads", "1",
        "-protocol_whitelist", "pipe", "-f", fmt, "-analyzeduration", "1500000",
        "-select_streams", "a:0" if audio else "v:0", "-show_frames",
        "-show_entries", "frame=width,height,nb_samples,best_effort_timestamp_time",
        "-of", "json", "-i", "pipe:0",
    ]
    proc = subprocess.run(command, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env={k: os.environ[k] for k in ("PATH", "SystemRoot") if k in os.environ},
                          timeout=remaining(deadline))
    if proc.returncode:
        raise Rejected("decode")
    frames = json.loads(proc.stdout).get("frames", [])
    if len(frames) < 2:
        raise Rejected("noFrames")
    if audio:
        times = [float(f["best_effort_timestamp_time"]) for f in frames
                 if f.get("nb_samples", 0) > 0 and "best_effort_timestamp_time" in f]
        if len(times) < 16 or max(times)-min(times) < 1:
            raise Rejected("tooShort")
        return 0, 0, max(times)-min(times)
    w, h = int(frames[0]["width"]), int(frames[0]["height"])
    if not (32 <= w <= 8192 and 32 <= h <= 8192):
        raise Rejected("dimensions")
    times = [float(f["best_effort_timestamp_time"]) for f in frames if "best_effort_timestamp_time" in f]
    duration = max(times) - min(times) if times else 0
    return w, h, duration


def attributes(tag):
    return {k: v.strip('"') for k, v in re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', tag)}


def parse_range(value, previous=0):
    length, sep, offset = value.partition("@")
    result = (int(offset) if sep else previous, int(length))
    if result[0] < 0 or result[1] <= 0:
        raise Rejected("byteRange")
    return result


def parse_hls(sample, vod=False):
    lines = [l.strip() for l in sample.body.decode("utf-8-sig").splitlines() if l.strip()]
    if not lines or lines[0] != "#EXTM3U":
        raise Rejected("notMedia")
    if not vod and ("#EXT-X-ENDLIST" in lines or "#EXT-X-PLAYLIST-TYPE:VOD" in lines):
        raise Rejected("recorded")
    variants, segments = [], []
    variant = duration = init = span = None
    gap = encrypted = False
    for line in lines:
        if line.startswith("#EXT-X-STREAM-INF:"):
            variant = attributes(line)
        elif line.startswith("#EXT-X-KEY:"):
            encrypted = attributes(line).get("METHOD") != "NONE"
        elif line.startswith("#EXT-X-MAP:"):
            attrs = attributes(line)
            init = (urljoin(sample.url, attrs["URI"]),
                    parse_range(attrs["BYTERANGE"]) if "BYTERANGE" in attrs else None)
        elif line.startswith("#EXT-X-BYTERANGE:"):
            last = segments[-1][2] if segments else None
            span = parse_range(line.split(":", 1)[1], sum(last) if last else 0)
        elif line.startswith("#EXTINF:"):
            duration = float(line.split(":", 1)[1].split(",")[0])
        elif line == "#EXT-X-GAP":
            gap = True
        elif line.startswith("#"):
            continue
        elif variant is not None:
            h = int(variant.get("RESOLUTION", "0x0").split("x")[-1])
            bw = int(variant.get("AVERAGE-BANDWIDTH", variant.get("BANDWIDTH", 0)))
            variants.append((h, bw, urljoin(sample.url, line)))
            variant = None
        elif duration is not None:
            if encrypted:
                raise Rejected("encrypted")
            if not gap and math.isfinite(duration) and duration > 0:
                segments.append((urljoin(sample.url, line), duration, span, init))
            duration, span, gap = None, None, False
    return sorted(variants, reverse=True), segments


def result(width, height, speed, first, start, margin, kind):
    if not math.isfinite(margin) or not math.isfinite(speed) or speed <= 0 or margin <= 0:
        raise Rejected("measurement")
    return Result(width, height, round(speed/1e6, 3), max(1, round(1000 * (first-start))),
                  round(margin, 3), kind)


def measure_segments(segments, start, deadline, bandwidth=0, kind="HLS", *, vod=False, headers=None):
    if len(segments) < 2:
        raise Rejected("tooFewSegments")
    # The last entry may still be propagating to the CDN.
    if vod:
        # Probe the start and the body of the programme, not just a pre-roll.
        pair = (segments[0], segments[len(segments)//2])
    else:
        pair = segments[-3:-1] if len(segments) >= 3 else segments[-2:]
    if (pair[0][0], pair[0][2]) == (pair[1][0], pair[1][2]):
        raise Rejected("repeatedSegment")
    maps, sizes, speeds, ratios = {}, [], [], []
    first_byte, previous = None, None
    for url, duration, span, init in pair:
        if init and init not in maps:
            maps[init] = fetch(init[0], deadline, limit=128*1024, byte_range=init[1], headers=headers).body
        piece = fetch(url, deadline, byte_range=span, headers=headers)
        first_byte = first_byte or piece.first_byte
        if piece.body == previous:
            raise Rejected("repeatedSegment")
        previous = piece.body
        fmt = media_format(piece.body)
        w, h, seconds = decode(maps.get(init, b"") + piece.body, fmt, deadline)
        sizes.append((h, w))
        speeds.append(piece.bps)
        # Prefer the segment's actual size over a nominal master playlist bitrate.
        if piece.size and duration:
            bitrate = 8 * piece.size / duration
        elif bandwidth:
            bitrate = bandwidth
        elif seconds > 0:
            bitrate = len(piece.body) * 8 / seconds
        else:
            raise Rejected("noTiming")
        ratios.append(piece.bps / bitrate)
    height, width = min(sizes)
    return result(width, height, min(speeds), first_byte, start, min(ratios), kind)


def measure(sample, start, deadline, depth=0, bandwidth=0, *, vod=False, headers=None):
    data = sample.body.lstrip(b"\xef\xbb\xbf \r\n\t")
    if data.startswith(b"#EXTM3U"):
        variants, segments = parse_hls(sample, vod)
        if not variants:
            return measure_segments(segments, start, deadline, bandwidth, vod=vod, headers=headers)
        if depth >= 2:
            raise Rejected("playlistLoop")
        # Keep the original adaptive URL; test the highest rendition, with one fallback.
        for _, rate, child in variants[:2]:
            try:
                return measure(fetch(child, deadline, limit=2*CHUNK if vod else CHUNK, headers=headers),
                               start, deadline, depth+1, rate, vod=vod, headers=headers)
            except (OSError, Rejected, ValueError, http.client.HTTPException) as exc:
                last = exc
        raise last
    if b"<MPD" in data[:2048]:
        from dash import dash_segments
        segments, bandwidth = dash_segments(sample, vod=vod)
        return measure_segments(segments, start, deadline, bandwidth, "DASH", vod=vod, headers=headers)
    fmt = media_format(sample.body)
    width, height, duration = decode(sample.body, fmt, deadline)
    if duration <= 0 or (not sample.midpoint and not (vod and len(sample.body) >= 65536)):
        raise Rejected("tooShort")
    if not sample.midpoint:
        return result(width, height, sample.bps, sample.first_byte, start, duration/sample.seconds, fmt)
    slow_half = max(sample.midpoint, sample.seconds-sample.midpoint, 0.001)
    return result(width, height, len(sample.body)*4 / slow_half, sample.first_byte,
                  start, duration / sample.seconds, fmt)


def measure_audio(sample, start, deadline):
    # Only explicitly designated DJ/audiobook sites may use this path.
    data = sample.body
    if data.startswith(b"ID3") or data[:1] == b"\xff":
        fmt = "aac" if len(data)>1 and data[0]==255 and data[1]&0xf6 == 0xf0 else "mp3"
    elif data.startswith(b"OggS"):
        fmt = "ogg"
    elif data.startswith(b"fLaC"):
        fmt = "flac"
    else:
        fmt = media_format(data)
    _, _, seconds = decode(data, fmt, deadline, audio=True)
    return result(0, 0, sample.bps, sample.first_byte, start, seconds/sample.seconds, "audio")


def check_url(url, seconds, *, vod=False, headers=None, audio=False):
    start = time.monotonic()
    deadline = start + seconds
    try:
        sample = fetch(url, deadline, limit=2*CHUNK, headers=headers)
        if vod and audio:
            return measure_audio(sample, start, deadline)
        return measure(sample, start, deadline, vod=vod, headers=headers)
    except Rejected as exc:
        return str(exc)
    except (TimeoutError, subprocess.TimeoutExpired):
        return "timeout"
    except ssl.SSLError:
        return "tls"
    except (OSError, http.client.HTTPException):
        return "network"
    except (ValueError, KeyError, IndexError, OverflowError, RecursionError):
        return "invalidMedia"


def inspect_all(urls, options):
    """Round-robin scheduling prevents a large host from filling all worker slots."""
    if not shutil.which("ffprobe"):
        raise RuntimeError("未找到 ffprobe，保留上次发布的版本")
    queues = defaultdict(deque)
    for url in urls:
        queues[urlsplit(url).hostname].append(url)
    workers = min(24, max(1, options["workers"]))
    per_host = min(3, max(1, options["perHost"]))
    pending = deque(sorted(queues, key=lambda h: -len(queues[h])))
    active, futures, results = Counter(), {}, {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while pending or futures:
            while pending and len(futures) < workers:
                host = pending.popleft()
                url = queues[host].popleft()
                active[host] += 1
                if queues[host] and active[host] < per_host:
                    pending.append(host)
                futures[pool.submit(check_url, url, options["timeoutSeconds"])] = (host, url)
            done, _ = wait(futures, return_when=FIRST_COMPLETED)
            for future in done:
                host, url = futures.pop(future)
                results[url] = future.result()
                if queues[host] and active[host] == per_host:
                    pending.append(host)
                active[host] -= 1
                if len(results) % 100 == 0 or len(results) == len(urls):
                    print(f"直播检测 {len(results)}/{len(urls)}，"
                          f"通过 {sum(isinstance(r, Result) for r in results.values())}", flush=True)
    return results


def line_id(url):
    return hashlib.sha256(url.encode()).hexdigest()[:16]


def rank_sources(sources, settings, local=None):
    unique = {}
    for rows in sources:
        for g, n, url in rows:
            unique.setdefault(url, (g, n))
    checked = inspect_all(unique, settings["liveCheck"])
    return rank_checked(unique, checked, settings, local)


def rank_checked(unique, checked, settings, local=None):
    """Local playback evidence changes order only. Always filter on this run first."""
    if checked.keys() != unique.keys():
        raise RuntimeError("未完成全部线路检测，停止发布")
    failures = Counter(v for v in checked.values() if isinstance(v, str))
    valid = [u for u in unique if isinstance(checked[u], Result)]
    if len(valid) + sum(failures.values()) != len(checked):
        raise RuntimeError("直播检测结果异常，停止发布")
    # A newly discovered line ranks above a known local failure.
    tiers = {"passed": 2, "intermittent": 1, "untested": 0, "failed": -1}
    states = {}
    if local:
        for state in ("passed", "intermittent", "failed"):
            for key in local[state]:
                if not re.fullmatch(r"[0-9a-f]{16}", key) or key in states:
                    raise ValueError("本机直播检测记录无效或重复")
                states[key] = state
    labels = {u: states.get(line_id(u), "untested") for u in valid}
    local_hd = set(local["smoothHd"]) if local else set()
    if any(states.get(key) != "passed" for key in local_hd):
        raise ValueError("本机高清记录与试播结果不一致")
    valid.sort(key=lambda u: (tiers[labels[u]], line_id(u) in local_hd,
                              checked[u].priority()), reverse=True)
    ranks, kept, report = Counter(), [], []
    for url in valid:
        key = unique[url]
        if ranks[key] >= settings["maxLinesPerChannel"]:
            continue
        ranks[key] += 1
        m = checked[url]
        kept.append((*key, url))
        report.append({"group": key[0], "name": key[1], "rank": ranks[key],
                       "id": line_id(url),
                       "format": m.kind, "width": m.width, "height": m.height,
                       "mbps": m.mbps, "startupMs": m.startup_ms,
                       "headroom": m.margin, "smooth": m.smooth})
        if local:
            report[-1]["localPlayback"] = labels[url]
            report[-1]["localSmoothHd"] = line_id(url) in local_hd
    stats = {
        "mode": "full", "candidates": len(unique), "checked": len(checked),
        "passed": len(valid), "rejected": sum(failures.values()),
        "overLimit": len(valid)-len(kept), "reasons": dict(sorted(failures.items())),
        "hd": sum(r["height"] >= 720 for r in report),
        "smoothHd": sum(r["height"] >= 720 and r["smooth"] for r in report)
    }
    if local:
        stats["localCheckedAt"] = local["checkedAt"]
        stats["localPlayback"] = dict(Counter(row["localPlayback"] for row in report))
    return kept, stats, report

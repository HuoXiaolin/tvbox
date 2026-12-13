"""Select recent live segments or the opening and middle of a clear DASH video."""
from datetime import datetime
import math
import re
import time
from urllib.parse import urljoin
import xml.etree.ElementTree as ET

from media_http import Rejected


def seconds(text):
    match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?", text)
    if not match:
        raise Rejected("dashTiming")
    h, m, s = match.groups("0")
    return int(h)*3600 + int(m)*60 + float(s)


def dash_segments(sample, vod=False):
    if b"<!DOCTYPE" in sample.body.upper():
        raise Rejected("invalidMedia")
    try:
        root = ET.fromstring(sample.body)
    except ET.ParseError as exc:
        raise Rejected("invalidMedia") from exc
    for elem in root.iter():
        elem.tag = elem.tag.rsplit("}", 1)[-1]
    dynamic = root.get("type") == "dynamic"
    if not dynamic and not vod:
        raise Rejected("recorded")
    period = root.findall("Period")[-1]
    choices = []
    for group in period.findall("AdaptationSet"):
        for rep in group.findall("Representation"):
            if group.find("ContentProtection") is not None or rep.find("ContentProtection") is not None:
                continue
            if not ("video" in (rep.get("mimeType") or group.get("mimeType", "")) or
                    group.get("contentType") == "video" or rep.get("height")):
                continue
            choices.append((int(rep.get("height", 0)), int(rep.get("bandwidth", 0)), group, rep))
    if not choices:
        raise Rejected("dashNoClearVideo")
    _, rate, group, rep = max(choices, key=lambda c: c[:2])
    base, attrs, timeline, segment_list = sample.url, {}, None, None
    for item in (root, period, group, rep):
        if item.findtext("BaseURL"):
            base = urljoin(base, item.findtext("BaseURL").strip())
        template = item.find("SegmentTemplate")
        if template is not None:
            attrs.update(template.attrib)
            if template.find("SegmentTimeline") is not None:
                timeline = template.find("SegmentTimeline")
        if item.find("SegmentList") is not None:
            segment_list = item.find("SegmentList")
    if segment_list is not None:
        init = segment_list.find("Initialization")
        if init is None or "sourceURL" not in init.attrib:
            raise Rejected("dashInit")
        first = urljoin(base, init.get("sourceURL")), None
        length = int(segment_list.get("duration", 0)) / max(1, int(segment_list.get("timescale", 1)))
        entries = segment_list.findall("SegmentURL")
        if not dynamic and len(entries) >= 2:
            entries = [entries[0], entries[len(entries)//2]]
        return [(urljoin(base, s.attrib["media"]), length, None, first) for s in entries[-3:]], rate

    def expand(pattern, n=0, t=0):
        text = pattern.replace("$RepresentationID$", rep.get("id", "")).replace("$Bandwidth$", str(rate))
        def replace(m):
            value = n if m[1] == "Number" else t
            return str(value).zfill(min(32, int(m[2] or 0)))
        return urljoin(base, re.sub(r"\$(Number|Time)(?:%0(\d+)d)?\$", replace, text))

    first = expand(attrs["initialization"]), None
    scale = max(1, int(attrs.get("timescale", 1)))
    number = int(attrs.get("startNumber", 1))
    points = []
    if timeline is not None:
        runs = []
        t = 0
        for s in timeline.findall("S"):
            t, d = int(s.get("t", t)), int(s.attrib["d"])
            count = 1 + int(s.get("r", 0))
            if count <= 0 or d <= 0:
                raise Rejected("dashTiming")
            if dynamic:
                for i in range(max(0, count-3), count):
                    points.append((number+i, t+i*d, d/scale))
                points = points[-3:]
            else:
                runs.append((number, t, d, count))
            number, t = number+count, t+count*d
        # Avoid expanding thousands of repeats just to find two fragments.
        if runs:
            middle = (runs[0][1] + t) // 2
            points.append((runs[0][0], runs[0][1], runs[0][2]/scale))
            for n, start, d, count in runs:
                if start+count*d > middle:
                    i = max(0, (middle-start)//d)
                    points.append((n+i, start+i*d, d/scale))
                    break
    else:
        duration = int(attrs["duration"])
        if duration <= 0:
            raise Rejected("dashTiming")
        if dynamic:
            start = datetime.fromisoformat(root.attrib["availabilityStartTime"].replace("Z", "+00:00"))
            elapsed = time.time() - start.timestamp() - seconds(period.get("start", "PT0S"))
            count = int(elapsed * scale / duration)
            indices = range(max(0, count-3), count)
        else:
            length = seconds(period.get("duration") or root.attrib["mediaPresentationDuration"])
            count = math.ceil(length * scale / duration)
            indices = (0, count//2) if count > 1 else ()
        points = [(number+i, i*duration, duration/scale) for i in indices]
    return [(expand(attrs["media"], n, t), length, None, first) for n, t, length in points], rate

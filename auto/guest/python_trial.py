"""Invoked only in a disposable, unprivileged container with no credentials."""
import importlib.util
import json
import sys


def call(fn, *args):
    try:
        value = getattr(spider, fn)(*args)
        return json.loads(value) if isinstance(value, str) else value or {}
    except Exception:
        return {}


def test():
    call("init", "")
    home = call("homeContent", False)
    rows = list(home.get("list") or [])
    if len(rows) < 3:
        rows += call("homeVideoContent").get("list") or []
    if len(rows) < 3 and home.get("class"):
        rows += call("categoryContent", home["class"][0]["type_id"], "1", False, {}).get("list") or []
    if not rows:
        rows = call("searchContent", "纪录片", False, "1").get("list") or []
    if not rows:
        return {"reason": "noCatalog"}
    examples, seen = [], set()
    for item in rows[:6]:
        mid = item.get("vod_id")
        if not mid or mid in seen:
            continue
        seen.add(mid)
        detail = call("detailContent", [str(mid)]).get("list")
        if not detail:
            continue
        choices = []
        flags = str(detail[0].get("vod_play_from", "")).split("$$$")
        for j, line in enumerate(str(detail[0].get("vod_play_url", "")).split("$$$")[:2]):
            value = line.split("#", 1)[0].split("$", 1)[-1]
            res = call("playerContent", flags[j] if j < len(flags) else "", value, [])
            if str(res.get("parse", 0)) != "0" or str(res.get("jx", 0)) != "0" or res.get("drm"):
                continue
            url = res.get("url") or (value if ".m3u8" in value or ".mp4" in value else "")
            if isinstance(url, str) and url.startswith(("https://", "http://")):
                h = res.get("header") or {}
                choices.append({"url": url, "headers": {k: h[k] for k in ("User-Agent", "Referer") if k in h}})
        if choices:
            examples.append(choices)
        if len(examples) == 3:
            break
    return {"examples": examples}


try:
    spec = importlib.util.spec_from_file_location("source", sys.argv[1])
    module = importlib.util.module_from_spec(spec)
    sys.modules["source"] = module
    spec.loader.exec_module(module)
    spider = module.Spider()
    answer = test()
except Exception:
    answer = {"reason": "runtimeError"}
print("\nTVBOX_TRIAL=" + json.dumps(answer, ensure_ascii=True))

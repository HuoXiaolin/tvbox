"""Recheck a local copy of the published playlist. No Git operations or uploads."""
import argparse
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path

from channels import parse_playlist
from streamcheck import Result, inspect_all, line_id

HERE = Path(__file__).resolve().parent


def profile(samples, checked_at):
    """Only line IDs and outcomes leave the machine. No URLs or device data."""
    groups = {"passed": [], "intermittent": [], "failed": [], "smoothHd": []}
    for url, values in samples.items():
        if not values or not all(isinstance(x, (Result, str)) for x in values):
            raise ValueError("缺少线路实测结果")
        count = sum(isinstance(x, Result) for x in values)
        state = "passed" if count == len(values) else "intermittent" if count else "failed"
        groups[state].append(line_id(url))
        if state == "passed" and all(x.smooth and x.hd for x in values):
            groups["smoothHd"].append(line_id(url))
    if not groups["passed"] and not groups["intermittent"]:
        raise ValueError("没有线路通过本机试播，保留原排序记录")
    return {"checkedAt": checked_at, **{k: sorted(v) for k, v in groups.items()}}


def main():
    parser = argparse.ArgumentParser(description="本机试播直播列表，更新线路排序依据")
    parser.add_argument("playlist", type=Path, help="已下载的 live.txt 或 live.m3u")
    args = parser.parse_args()
    options = json.loads((HERE / "settings.json").read_bytes())["liveCheck"]
    options.update(workers=min(8, options["workers"]), perHost=min(2, options["perHost"]))
    urls = dict.fromkeys(u for p in (args.playlist, HERE / "extra.txt")
                         for _, _, u in parse_playlist(p.read_text(encoding="utf-8-sig")))
    samples = defaultdict(list)
    for _ in range(2):
        checked = inspect_all(urls, options)
        if checked.keys() != urls.keys():
            raise RuntimeError("未完成本机全量检测")
        for url, value in checked.items():
            samples[url].append(value)
    data = profile(samples, datetime.now().astimezone().isoformat(timespec="seconds"))
    output = HERE / "live-local.json"
    staging = output.with_suffix(".tmp")
    staging.write_text(json.dumps(data, indent=2) + "\n", encoding="utf8", newline="\n")
    staging.replace(output)
    print("已更新本机排序记录", {k: len(v) for k, v in data.items() if isinstance(v, list)})


if __name__ == "__main__":
    main()

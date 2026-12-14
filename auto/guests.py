"""Launch anonymous test clients on a temporary, read-only GitHub-hosted runner."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from library import digest
import re
import subprocess
import tempfile
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent / "guest"
IMAGE = "tvbox-vod-trial"
LIMIT = 128 * 1024


def android(sites, work, jar, flags, archived=None):
    assets = work / "assets"
    assets.mkdir(parents=True)
    (assets / "spider.jar").write_bytes(jar)
    for name, blob in (archived or {}).items():
        (assets/name).write_bytes(blob)
    (assets / "player-flags.json").write_text(json.dumps(flags), encoding="utf8")
    (assets / "sites.json").write_text(json.dumps(sites, ensure_ascii=False), encoding="utf8")
    subprocess.run(["bash", str(HERE / "android.sh"), str(work)], timeout=1050, check=True)
    result = json.loads((work / "guest.json").read_text(encoding="utf8"))
    if not isinstance(result, dict) or any(site["key"] not in result for site in sites):
        raise RuntimeError("Android 测试未完成")
    print("Android guest", len(sites), "项，取得媒体候选",
          sum(bool(r.get("examples")) for r in result.values()), flush=True)
    issues = Counter(r["issue"] for r in result.values() if isinstance(r.get("issue"), str)
                     and re.fullmatch(r"[A-Za-z0-9.$_]{1,150}", r["issue"]))
    if issues:
        print("Android guest diagnostics", issues.most_common(12), flush=True)
    if all(r.get("reason") == "loadError" for r in result.values()):
        raise RuntimeError("Android 插件未能加载")
    return result


def stop_guest(label):
    # Both guests also have their own time limit and --rm. Slow daemon cleanup
    # must not turn one script timeout into a failure of an entire daily check.
    try:
        subprocess.run(["docker", "stop", "-t", "1", label], capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        print("临时容器清理超时，等待容器内置时限或托管运行器回收", flush=True)


def run_script(job):
    i, site, scripts, network, name = job
    label = "vod-test-%d" % i
    command = [
        "docker", "run", "--rm", "--name", label, "--log-driver=none",
        "--network", "container:" + network, "--user=65534:65534", "--read-only",
        "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=64",
        "--cpus=0.75", "--memory=256m", "--tmpfs=/tmp:rw,noexec,nosuid,size=12m",
        "--mount", f"type=bind,source={scripts},target=/check/scripts,readonly",
        IMAGE, "timeout", "-k", "2", "70", "python", "python_trial.py", "/check/scripts/" + name,
    ]
    try:
        with tempfile.TemporaryFile() as out:
            proc = subprocess.run(command, timeout=100, stdout=out, stderr=subprocess.DEVNULL)
            if proc.returncode == 125:
                raise RuntimeError("脚本隔离环境不可用")
            out.seek(max(0, out.tell() - LIMIT))
            parts = out.read().rsplit(b"\nTVBOX_TRIAL=", 1)
            if len(parts) < 2 and proc.returncode in (124, 137):
                return {"reason": "timeout"}
            value = json.loads(parts[1].splitlines()[0])
            if not isinstance(value, dict):
                raise ValueError
            return value
    except subprocess.TimeoutExpired:
        stop_guest(label)
        return {"reason": "timeout"}
    except (IndexError, ValueError, RecursionError):
        return {"reason": "runtimeError"}


def scripts(sites, work, base, tree, download, flags):
    work.mkdir()
    (work / "player-flags.json").write_text(json.dumps(flags), encoding="utf8")
    subprocess.run(["docker", "build", "-q", "-t", IMAGE, str(HERE)], check=True, timeout=300)
    jobs, result = [], {}
    imports = {"lib/dual.js", "lib/gbk.js", "js/_shanglei.js"}
    versions = set()
    for i, site in enumerate(sites):
        path = unquote(site["api"].removeprefix(base))
        if (not site["api"].startswith(base) or path not in tree or
                not re.fullmatch(r"(?:packs/[a-f0-9]{64}/)?(js|py)/[\w .-]+\.(?:py|js)", path)):
            result[site["key"]] = {"reason": "unsupported"}
            continue
        imports.add(path)
        if path.startswith("packs/"):
            versions.add(path.split("/")[1])
        jobs.append((i, site, path))
    for version in versions:
        folder = work / "packs" / version
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "player-flags.json").write_text(json.dumps(flags), encoding="utf8")
        imports.update(name for name in tree if name.startswith(f"packs/{version}/")
                       and name.endswith((".js", ".mjs", ".py")))

    def copy(name):
        if name not in tree:
            return
        from urllib.parse import quote
        file = work / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(download(base + quote(name), 3*1024*1024))

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(copy, sorted(imports)))
    # Egress rules apply inside an empty container's network namespace only.
    net = subprocess.check_output(["docker", "run", "-d", "--rm", "--cap-drop=ALL", "--read-only",
                                   IMAGE, "sleep", "900"], text=True).strip()
    try:
        pid = subprocess.check_output(["docker", "inspect", "-f", "{{.State.Pid}}", net], text=True).strip()
        prefix = ["sudo", "nsenter", "-t", pid, "-n", "--"]
        rules = ["*filter", ":OUTPUT DROP [0:0]", "-A OUTPUT -p udp --dport 53 -j ACCEPT"]
        for block in ("0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "168.63.129.16/32",
                      "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16", "198.18.0.0/15", "224.0.0.0/3"):
            rules.append(f"-A OUTPUT -d {block} -j REJECT")
        rules += ["-A OUTPUT -p tcp -m multiport --dports 80,443 -j ACCEPT", "COMMIT", ""]
        subprocess.run(prefix + ["iptables-restore"], text=True, input="\n".join(rules), check=True)
        subprocess.run(prefix + ["ip6tables", "-P", "OUTPUT", "DROP"], check=True)
        with ThreadPoolExecutor(max_workers=3) as pool:
            tasks = [(i, site, work, net, path) for i, site, path in jobs]
            for (_, site, _), reply in zip(jobs, pool.map(run_script, tasks)):
                result[site["key"]] = reply
    finally:
        stop_guest(net)
    print("Script guest", len(sites), "项，取得媒体候选",
          sum(bool(r.get("examples")) for r in result.values()), flush=True)
    return result


def collect(items, base, tree, jar, download, flags=()):
    if os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
        raise RuntimeError("扩展试播需使用 GitHub 托管的临时运行器")
    eligible = [(row, site) for row, site in items if site.get("type") == 3 and "reason" not in row]
    jars = []
    archived = {}
    for row, site in eligible:
        if row["engine"] != "JAR":
            continue
        local = dict(site)
        local.pop("_probeJar", None)
        if alt := site.get("jar"):
            # Only use archived per-site JARs read by Library.read, never an external URL.
            addr = alt.partition(";")[0]
            path = addr.removeprefix(base)
            if not re.fullmatch(r"packs/[a-f0-9]{64}/jar/spider.jar", path) or path not in tree:
                raise ValueError("历史插件未归档")
            data = download(addr, 12*1024*1024)
            name = digest(data) + ".jar"
            archived[name] = data
            local["_probeJar"] = name
        jars.append(local)
    files = [s for r, s in eligible if r["engine"] in ("JS", "Python")]
    results = {}
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=2) as pool:
        tasks = []
        if jars:
            tasks.append(pool.submit(android, jars, Path(tmp)/"device", jar, flags, archived))
        if files:
            tasks.append(pool.submit(scripts, files, Path(tmp)/"scripts", base, tree, download, flags))
        for task in tasks:
            results.update(task.result())
    if any(s["key"] not in results for _, s in eligible):
        raise RuntimeError("扩展检查有遗漏")
    print("扩展测试", len(eligible), "项，取得媒体候选",
          sum(bool(r.get("examples")) for r in results.values()), flush=True)
    return results

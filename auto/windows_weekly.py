"""Agent-initiated primary scans on the local Windows computer."""

import argparse
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import library
import update
import weekly

ROOT = Path(__file__).resolve().parent.parent
REPO = "HuoXiaolin/tvbox"
REMOTE = "https://github.com/" + REPO + ".git"
FAILED = "最近一次本机提交未完成，保留线上版本，等待重试或云端补充"


def git(folder, *args, attempts=1, timeout=240):
    for i in range(attempts):
        p = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-c", "core.longpaths=true", "-C", str(folder), *args],
            capture_output=True,
            timeout=timeout,
        )
        if not p.returncode:
            return p.stdout.decode("utf8", errors="replace").strip()
        if i + 1 < attempts:
            time.sleep(4 * (i + 1))
    raise RuntimeError(f"Git {args[0]} 失败 ({p.returncode})，检查网络或该账号的 GitHub 仓库权限")


def clone(path, branch):
    # Fresh private workspace. No reset or force push in any user checkout.
    path.mkdir()
    git(path, "init", "-q")
    git(path, "remote", "add", "origin", REMOTE)
    git(
        path, "fetch", "--quiet", "--no-tags", "--depth=1", "origin", "refs/heads/" + branch, attempts=3
    )
    git(path, "checkout", "--detach", "-q", "FETCH_HEAD")
    return git(path, "rev-parse", "HEAD")


def publish(path, branch, files, preview=False):
    git(path, "add", "--", *files)
    if git(path, "diff", "--cached", "--name-only"):
        if preview:
            raise RuntimeError("预览禁止写入远端")
        git(
            path,
            "-c",
            "user.name=TVBox Local",
            "-c",
            "user.email=codex@users.noreply.github.com",
            "commit",
            "-qm",
            "本机周更 " + update.timestamp(),
        )
        git(path, "push", "origin", "HEAD:refs/heads/" + branch, attempts=3)
    return git(path, "rev-parse", "HEAD")


def baseline_check(path, head):
    ref = git(path, "ls-remote", "--heads", "origin", "refs/heads/tvbox-feed", attempts=3)
    return ref.split()[0] == head


def verify_files(files, state):
    cfg = json.loads(files["config.json"])
    report = json.loads(files["vod-quality.json"])
    keys = [r["key"] for r in report if r["state"] == "passed"]
    if [s["key"] for s in cfg["sites"][: len(keys)]] != keys or len(keys) != state["sites"]:
        raise ValueError("点播顺序与检测报告不一致")
    if state["update"]["checked"] != ["live", "vod"]:
        raise ValueError("未完成全部检测")
    if state["vodCheck"]["evaluated"] != state["vodCheck"]["candidates"]:
        raise ValueError("点播项目有遗漏")
    if state["liveCheck"]["checked"] != state["liveCheck"]["candidates"]:
        raise ValueError("直播项目有遗漏")


def run(work, preview):
    settings = json.loads((update.HERE / "settings.json").read_bytes())
    settings["localPrimary"] = True
    feed, vault = work / "feed", work / "vault"
    head = clone(feed, "tvbox-feed")
    previous = weekly.read(feed, "status.json")
    if not preview and not weekly.due(previous):
        print("本周本机已经完成发布")
        return
    start = weekly.week()
    sha = clone(vault, "tvbox-backup")
    mode = "backup-only"
    if not preview:
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-X",
                "utf8",
                str(update.HERE / "backup.py"),
                "--root",
                str(vault),
                "--feed",
                str(feed),
                "--repository",
                REPO,
            ],
            check=True,
            timeout=1100,
            stdout=sys.stdout,
            stderr=sys.stderr,
        )
        mode = "synced" if git(vault, "status", "--porcelain") else "backup-only"
        sha = publish(vault, "tvbox-backup", ["pool.json", "packs"])
    checked = library.Library(vault, settings, REPO, sha, mode)
    print("开始本机检测", start, sha)
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = {
            part: pool.submit(update.build_part, part, settings, REPO, previous, None, checked)
            for part in ("live", "vod")
        }
        parts = {k: t.result() for k, t in tasks.items()}
    if weekly.week() != start:
        raise RuntimeError("检测跨周，保留原订阅")
    # Cloud may have appended entries while the computer was measuring.
    if not preview and not baseline_check(feed, head):
        feed = work / "latest"
        head = clone(feed, "tvbox-feed")
        previous = weekly.read(feed, "status.json")
        if not weekly.due(previous):
            return
        if previous.get("update", {}).get("mode") != "cloud-append":
            raise RuntimeError("检测期间有其他发布，重新检测")
        if any(previous[k + "Check"]["backupRevision"] != sha for k in previous["update"]["checked"]):
            raise RuntimeError("云端新增了未被本机测过的备份，稍后重试")
    files = update.combine(settings, REPO, previous, parts)
    state = json.loads(files["status.json"])
    state.update(localWeek=start, lastLocalAt=update.timestamp())
    state["update"].update(mode="local-primary", week=start, event="agent")
    files["status.json"] = update.dumps(state)
    verify_files(files, state)
    dest = ROOT / "preview" if preview else feed
    dest.mkdir(exist_ok=True)
    for name, data in files.items():
        if (dest / name).is_symlink():
            raise ValueError("输出不能是链接")
        (dest / name).write_text(data, encoding="utf8", newline="\n")
    print("点播", state["sites"], "直播频道", state["channels"], "直播线路", state["lines"])
    if not preview:
        revision = publish(feed, "tvbox-feed", sorted(files))
        if not baseline_check(feed, revision):
            raise RuntimeError("发布后远端版本不同")
        (ROOT / "last-success.json").write_text(
            update.dumps({"week": start, "at": state["lastLocalAt"], "revision": revision}),
            encoding="utf8",
        )
        print("本机发布成功", revision)


def require_agent():
    # An accidental-launch guard, not a cryptographic identity check.
    if not (os.getenv("CODEX_THREAD_ID") and os.getenv("CODEX_TOOL_CALL_ID")):
        raise RuntimeError("请由本机 Codex Agent 发起检测或发布")


def main():
    import msvcrt

    parser = argparse.ArgumentParser()
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--preview", action="store_true", help="完整试播，仅写本机预览")
    action.add_argument("--check", action="store_true", help="检查环境和任务状态，不试播、不发布")
    action.add_argument("--agent-run", action="store_true", help="本机 Agent 执行本周检测并发布")
    opts = parser.parse_args()
    require_agent()
    alt_git = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/native/git/cmd"
    os.environ.update(
        TVBOX_HOME=str(ROOT),
        GIT_TERMINAL_PROMPT="0",
        GCM_INTERACTIVE="Never",
        PATH=os.pathsep.join([str(ROOT), os.environ["PATH"], str(alt_git), str(ROOT / "portable-git/cmd")]),
    )
    if opts.agent_run and (ROOT / "last-success.json").exists():
        if weekly.read(ROOT, "last-success.json")["week"] == weekly.week():
            print("本周已经发布")
            return
    with (ROOT / "weekly.lock").open("a+b") as lock:
        try:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            print("已有本机任务在执行")
            return
        import windows_guests as guests

        for file in (
            guests.emu,
            guests.adbb,
            guests.sdk,
            guests.bld / "aapt.exe",
            guests.jdk / "java.exe",
            guests.qemu,
            ROOT / "ffprobe.exe",
            ROOT / "alpine.tar.gz",
            ROOT / "linux/media/boot/vmlinuz-virt",
        ):
            if not file.is_file():
                raise FileNotFoundError(str(file))
        if opts.check:
            for args in (
                ["git", "--version"],
                ["ffprobe", "-version"],
                [guests.qemu, "--version"],
                [guests.jdk / "javac.exe", "-version"],
            ):
                print(guests.short(args).splitlines()[0])
            print("Agent 环境检查成功", weekly.week())
            return
        with tempfile.TemporaryDirectory(prefix="run-", dir=ROOT) as tmp:
            run(Path(tmp), opts.preview)


if __name__ == "__main__":
    with (ROOT / "weekly.log").open("a", encoding="utf8", buffering=1) as log:
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            print(update.timestamp(), "启动")
            try:
                main()
            except Exception as exc:
                print(update.timestamp(), FAILED, type(exc).__name__)
                if isinstance(exc, (ValueError, RuntimeError, FileNotFoundError)):
                    print(str(exc)[:180])
                sys.exit(1)
            print(update.timestamp(), "完成")

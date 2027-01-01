"""Local Windows guests. No third-party TVBox code runs in the user session."""

import base64
import io
import json
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

import library

if not __debug__:
    raise RuntimeError("安全校验需要启用 Python 断言")

source = Path(__file__).resolve().parent
base = Path(os.environ.get("TVBOX_HOME", source.parent)).resolve()
guest = source / "guest"
android = base / "android"
qdir = base / "linux"
qemu = qdir / "qemu/qemu-system-x86_64.exe"


def run_hidden(args, **kw):
    return subprocess.run([str(x) for x in args], creationflags=subprocess.CREATE_NO_WINDOW, **kw)


def short(cmd, timeout=35, cwd=None):
    return (
        run_hidden(cmd, capture_output=True, cwd=cwd, timeout=timeout, check=True)
        .stdout.decode("utf8", "replace")
        .strip()
    )


avdhome = android / "avd32"
avd = avdhome / "localtrial.avd"
home = android / "home"
for d in [home, home / ".android", avdhome, avd]:
    d.mkdir(exist_ok=True, parents=True)
if (android / "adb").is_dir() and not (android / "platform-tools").exists():
    shutil.copytree(android / "adb", android / "platform-tools")
adbb = android / "platform-tools/adb.exe"
emu = android / "emulator/emulator.exe"
port = "5596"
env = {
    k: v
    for k, v in os.environ.items()
    if k.upper()
    in [
        "PROGRAMDATA",
        "SYSTEMDRIVE",
        "SYSTEMROOT",
        "WINDIR",
        "TMP",
        "TEMP",
        "SYSTEM32",
        "PROGRAMFILES",
        "COMSPEC",
        "PATHEXT",
        "LOCALAPPDATA",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "PATH",
    ]
}
env.update(
    ANDROID_SDK_HOME=str(home),
    ANDROID_USER_HOME=str(home / ".android"),
    ANDROID_EMULATOR_HOME=str(home / ".android"),
    ANDROID_AVD_HOME=str(avdhome),
    ANDROID_HOME=str(android),
    ANDROID_SDK_ROOT=str(android),
    HOME=str(home),
    USERPROFILE=str(home),
    ANDROID_ADB_SERVER_PORT="5127",
    ADB_SERVER_SOCKET="tcp:localhost:5127",
    ANDROID_EMULATOR_USE_SYSTEM_LIBS="1",
)
env["PATH"] = str(adbb.parent) + os.pathsep + str(emu.parent) + os.pathsep + env["PATH"]


def adbcall(*args, timeout=30, limit=1400, verify=True, input=None, raw=False, device=True):
    cmd = [adbb, "-P", "5127"]
    if device:
        cmd += ["-s", "emulator-" + port]
    r = run_hidden(
        cmd + list(args), cwd=android, env=env, capture_output=True, timeout=timeout, input=input
    )
    if verify and r.returncode:
        raise RuntimeError(
            "adb failed "
            + str(r.returncode)
            + " "
            + (r.stderr + r.stdout).decode("utf8", "replace")[:190]
        )
    return r.stdout if raw else (r.stdout + r.stderr).decode("utf8", "replace").strip()[:limit]


def sh(*args, **kw):
    return adbcall("shell", *args, **kw)


env["ANDROID_I_WANT_MY_TCG"] = "yes"

import socket

for env_key in ["APPDATA", "LOCALAPPDATA", "TMP", "TEMP"]:
    folder = home / env_key
    folder.mkdir(exist_ok=True)
    env[env_key] = str(folder)
plat = android / "platforms/android-34"
plat.mkdir(parents=True, exist_ok=True)
if not (plat / "android.jar").exists():
    shutil.copyfile(android / "platform/android.jar", plat / "android.jar")


def configure():
    (avdhome / "localtrial.ini").write_text(
        "avd.ini.encoding=UTF-8\npath=" + str(avd) + "\ntarget=android-33\n", encoding="utf8"
    )
    params = {
        "AvdId": "localtrial",
        "avd.ini.displayname": "Local TVBox Verification",
        "avd.ini.encoding": "UTF-8",
        "abi.type": "x86_64",
        "hw.cpu.arch": "x86_64",
        "hw.cpu.ncore": "2",
        "image.sysdir.1": "system\\",
        "hw.audioInput": "no",
        "hw.audioOutput": "no",
        "hw.camera.back": "none",
        "hw.camera.front": "none",
        "hw.gps": "no",
        "hw.battery": "no",
        "hw.keyboard": "no",
        "hw.lcd.density": "160",
        "hw.lcd.width": "480",
        "hw.lcd.height": "800",
        "hw.ramSize": "2900",
        "disk.dataPartition.size": "4G",
        "hw.gpu.enabled": "yes",
        "hw.gpu.mode": "swiftshader_indirect",
        "tag.id": "default",
        "tag.display": "Default",
        "PlayStore.enabled": "false",
        "hw.sdCard": "no",
        "vm.heapSize": "256",
    }
    (avd / "config.ini").write_text(
        "".join(k + "=" + v + "\n" for k, v in params.items()), encoding="utf8"
    )
    for n in [5127, int(port), int(port) + 1]:
        with socket.socket() as sock:
            assert sock.connect_ex(("127.0.0.1", n)) != 0
    print("adb", adbcall("start-server", device=False, timeout=30), flush=True)
    print("avd", short([adbb, "version"]).splitlines()[0], flush=True)


from zipfile import ZIP_DEFLATED, ZipFile

bld = android / "build35"
jdk = android / "jdk21/bin"
sdk = android / "platform/android.jar"
deps = android / "deps"
assets = android / "assets"
cls = android / "cls"
dex = android / "apk"


def invoke(args, timeout=140):
    p = run_hidden(args, cwd=android, timeout=timeout, capture_output=True)
    if p.returncode != 0:
        print(
            str(args[0]).split("\\")[-1],
            p.returncode,
            p.stdout.decode("utf8", "replace")[-550:],
            p.stderr.decode("gb18030", "replace")[:920],
            flush=True,
        )
        raise ValueError("build error")


def compile_trial():
    for d in (cls, dex):
        if d.is_dir():
            shutil.rmtree(d)
    (android / "test.p12").unlink(missing_ok=True)
    assert all((android / (k + ".checked")).is_file() for k in ("platform", "build35", "jdk21", "adb"))
    for d in (assets, cls, dex):
        d.mkdir(exist_ok=True)
    if not (android / "sdk-original.jar").exists():
        shutil.copyfile(deps / "sdk.jar", android / "sdk-original.jar")
    with (
        ZipFile(android / "sdk-original.jar") as z,
        ZipFile(deps / "sdk.jar", "w", ZIP_DEFLATED) as out,
    ):
        for name in z.namelist():
            if name != "com/github/catvod/utils/Decoder.class":
                out.writestr(name, z.read(name))
    with ZipFile(android / "logger.aar") as z:
        (deps / "logger.jar").write_bytes(z.read("classes.jar"))
    print("compiler", short([jdk / "javac.exe", "-version"]), flush=True)
    invoke(
        [
            jdk / "javac.exe",
            "-proc:none",
            "--release",
            "17",
            "-encoding",
            "UTF-8",
            "-d",
            cls,
            "-cp",
            str(sdk) + ";" + ";".join(str(x) for x in deps.glob("*.jar")),
            *guest.glob("*.java"),
        ]
    )
    invoke([jdk / "jar.exe", "cf", "probe.jar", "-C", cls, "."])
    invoke(
        [
            jdk / "java.exe",
            "-Xmx1400m",
            "-cp",
            bld / "lib/d8.jar",
            "com.android.tools.r8.D8",
            "--min-api",
            "28",
            "--lib",
            sdk,
            "--output",
            dex,
            "probe.jar",
            *deps.glob("*.jar"),
        ]
    )
    if not (android / "test.p12").exists():
        invoke(
            [
                jdk / "keytool.exe",
                "-genkeypair",
                "-keystore",
                "test.p12",
                "-storepass",
                "changeit",
                "-keyalg",
                "RSA",
                "-keysize",
                "2048",
                "-alias",
                "test",
                "-dname",
                "CN=Ephemeral Test",
                "-validity",
                "3650",
            ]
        )


def make_apk(jars, lib, config):
    sites = []
    jar = lib.read(config["spider"].split(";")[0], 12 * 1024**2)
    for old in assets.glob("*.jar"):
        old.unlink()
    (assets / "spider.jar").write_bytes(jar)
    for row, site in jars:
        assert row.get("engine") == "JAR" and not row.get("reason")
        entry = dict(site)
        entry.pop("_probeJar", None)
        if entry.get("jar"):
            blob = lib.read(entry["jar"].partition(";")[0], 12 * 1024**2)
            name = library.digest(blob) + ".jar"
            (assets / name).write_bytes(blob)
            entry["_probeJar"] = name
        sites.append(entry)
    (assets / "sites.json").write_text(json.dumps(sites, ensure_ascii=False), encoding="utf8")
    (assets / "player-flags.json").write_text(json.dumps(config.get("flags", [])), encoding="utf8")
    invoke(
        [
            bld / "aapt.exe",
            "package",
            "-f",
            "-M",
            guest / "AndroidManifest.xml",
            "-I",
            sdk,
            "-A",
            assets,
            "-F",
            "unsigned.apk",
        ]
    )
    with ZipFile(android / "unsigned.apk", "a", ZIP_DEFLATED) as z:
        for file in dex.glob("classes*.dex"):
            z.write(file, file.name)
    invoke([bld / "zipalign.exe", "-f", "4", "unsigned.apk", "aligned.apk"])
    invoke(
        [
            jdk / "java.exe",
            "-jar",
            bld / "lib/apksigner.jar",
            "sign",
            "--ks",
            "test.p12",
            "--ks-pass",
            "pass:changeit",
            "--out",
            "probe.apk",
            "aligned.apk",
        ]
    )
    invoke([jdk / "java.exe", "-jar", bld / "lib/apksigner.jar", "verify", "probe.apk"])
    print("apk verified", len(sites), "sites", (android / "probe.apk").stat().st_size, flush=True)


def key_priority(item):
    name = item[0]["name"]
    return 0 if "4K" in name else 1 if re.search("动漫|短剧|影视", name) else 2


def ready():
    for i in range(290):
        if sh("getprop sys.boot_completed", verify=False, timeout=12) == "1":
            break
        if i % 12 == 0:
            print("android boot", i, datetime.now(), flush=True)
        time.sleep(4)
    else:
        raise RuntimeError("AVD boot pending")
    assert sh("getprop ro.kernel.qemu") == "1" and sh("getprop ro.build.version.sdk") == "33"
    print("guest", adbcall("emu", "avd", "name"), flush=True)
    assert adbcall("emu", "avd", "name").splitlines()[0] == "localtrial"


def admin():
    ready()
    if "uid=0(" not in sh("id"):
        print(adbcall("root"), flush=True)
        time.sleep(3)
        adbcall("wait-for-device", timeout=50)
    assert "uid=0(" in sh("id")


blocks = [
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "168.63.129.16/32",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "224.0.0.0/3",
]


def guard(uid, chain, alpine=False):
    assert re.fullmatch(r"[A-Z]{3,16}", chain) and 10000 <= int(uid) < 99000
    lines = [
        "set -e",
        "iptables -N " + chain,
        "iptables -I OUTPUT 1 -m owner --uid-owner " + str(uid) + " -j " + chain,
        "ip6tables -I OUTPUT 1 -m owner --uid-owner " + str(uid) + " -j REJECT",
    ]
    if alpine:
        lines.append("iptables -A " + chain + " -p udp -d 10.0.2.3 --dport 53 -j ACCEPT")
    lines += (
        ["iptables -A " + chain + " -d " + ip + " -j REJECT" for ip in blocks]
        + ["iptables -A " + chain + " -p tcp --dport " + str(port) + " -j ACCEPT" for port in (443, 80)]
        + ["iptables -A " + chain + " -j REJECT"]
    )
    sh("\n".join(lines))
    assert "-j REJECT" in sh("iptables -S " + chain)
    print("guard ready", chain, flush=True)


def apkstart(apk="probe.apk"):
    print("install", adbcall("install", "-r", "-t", android / apk, timeout=180), flush=True)
    pkg = sh("cmd package list packages -U tvbox.check")
    u = re.search(r"package:tvbox.check uid:(\d+)", pkg)
    uid = int(u[1])
    guard(uid, "VODTEST")
    assert "VODTEST" in sh("iptables -S OUTPUT", limit=4096) and "-j REJECT" in sh(
        "iptables -S VODTEST"
    )
    print(sh("am start -n tvbox.check/.Probe --ez localWeekly true"), flush=True)


def android_tests(jars, lib, config, reuse=False):
    if not jars:
        return {}
    compile_trial()
    make_apk(sorted(jars, key=key_priority), lib, config)
    process = None
    if not reuse:
        configure()
    args = [
        emu,
        "-avd",
        "localtrial",
        "-port",
        port,
        "-wipe-data",
        "-no-window",
        "-no-snapshot",
        "-no-boot-anim",
        "-no-audio",
        "-gpu",
        "swiftshader_indirect",
        "-feature",
        "-Vulkan",
        "-feature",
        "-QuickbootFileBacked",
        "-accel",
        "off",
        "-cores",
        "2",
        "-memory",
        "2900",
        "-verbose",
    ]

    with (android / "startup.log").open("wb") as log:
        try:
            if not reuse:
                process = subprocess.Popen(
                    args,
                    env=env,
                    cwd=android,
                    stdout=log,
                    stderr=log,
                    stdin=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            admin()
            sh("cmd wifi connect-network AndroidWifi open;svc data enable", verify=False, timeout=45)
            adbcall("emu", "gsm", "data", "home", verify=False)
            for attempt in range(24):
                if attempt in (6, 14):
                    sh(
                        "svc wifi disable; sleep 2; svc wifi enable;cmd wifi connect-network AndroidWifi open;svc data enable",
                        verify=False,
                        timeout=45,
                    )
                    adbcall("emu", "gsm", "data", "home", verify=False)
                try:
                    check = sh(
                        "for h in api.github.com raw.githubusercontent.com www.qq.com; do (toybox nc -w 6 $h 443 </dev/null && echo ONLINE) & done; wait",
                        verify=False,
                        timeout=25,
                    )
                except subprocess.TimeoutExpired:
                    continue
                if "ONLINE" in check:
                    break
                time.sleep(4)
            else:
                raise RuntimeError("安卓环境未联网")
            apkstart()
            deadline = time.monotonic() + 2100
            while time.monotonic() < deadline:
                time.sleep(6)
                if sh("run-as tvbox.check cat files/done", verify=False).strip() == "yes":
                    raw = adbcall("exec-out", "run-as", "tvbox.check", "cat", "files/results", raw=True)
                    if len(raw) > 8000000:
                        raise ValueError("结果过大")
                    results = json.loads(raw)
                    if set(results) != {r["key"] for r, s in jars}:
                        raise ValueError("安卓插件未全部检测")
                    return results
                if not sh("pidof tvbox.check", verify=False):
                    break
            raise RuntimeError("安卓试播未完成")
        finally:
            if process is not None:
                if process.poll() is None:
                    adbcall("emu", "kill", verify=False)
                    try:
                        process.wait(timeout=45)
                    except subprocess.TimeoutExpired:
                        process.terminate()
                adbcall("kill-server", device=False, verify=False)


import posixpath
import stat
import tarfile


def script_archive(scripts, lib, config):
    code = {
        "python_trial.py": (guest / "python_trial.py").read_bytes(),
        "js_trial.mjs": (guest / "js_trial.mjs").read_bytes(),
        "walk.py": (guest / "walk.py").read_bytes(),
        "base/spider.py": (guest / "spider.py").read_bytes(),
        "node_modules/catvod/index.mjs": (guest / "catvod.mjs").read_bytes(),
        "node_modules/catvod/package.json": b'{"type":"module","main":"index.mjs"}',
        "package.json": b'{"type":"module"}',
    }
    order = sorted(scripts, key=lambda s: 0 if re.search("动漫|短剧|影视", s[0]["name"]) else 1)
    jobs = []
    for i, (r, site) in enumerate(order):
        path = unquote(site["api"].removeprefix(lib.base))
        assert path in lib.tree and re.fullmatch(
            r"packs/[a-f0-9]{64}/(?:js|py)/[\w .-]+\.(?:js|py)", path
        )
        jobs.append([r["key"], "scripts/" + path])
        rootx = "/".join(path.split("/")[:2]) + "/"
        code["scripts/" + rootx + "player-flags.json"] = json.dumps(config.get("flags", [])).encode()
        for x in lib.tree:
            if (
                x == path or x.startswith(rootx + "lib/") or x == rootx + "js/_shanglei.js"
            ) and x.endswith((".js", ".mjs", ".py", ".json")):
                code["scripts/" + x] = lib.read(lib.base + x)
    code["jobs"] = ("\n".join(str(i) + " " + path for i, (_, path) in enumerate(jobs)) + "\n").encode()
    return code, jobs


def package(script, code, name="guest"):
    buf = io.BytesIO()
    seen = set()

    def add(n, mode, data=b"", uid=0, gid=0, dev=(0, 0)):
        n = n.removeprefix("./").strip("/")
        if not n or n in seen:
            return
        assert ".." not in n.split("/") and not n.startswith("/")
        if "/" in n:
            add(n.rsplit("/", 1)[0], stat.S_IFDIR | 0o755)
        seen.add(n)
        b = n.encode() + b"\0"
        fields = [len(seen) + 17, mode, uid, gid, 1, int(time.time()), len(data), 0, 0, *dev, len(b), 0]
        buf.write(b"070701" + b"".join(("%08x" % x).encode() for x in fields) + b)
        buf.write(b"\0" * (-buf.tell() % 4))
        buf.write(data)
        buf.write(b"\0" * (-buf.tell() % 4))

    with tarfile.open(base / "alpine.tar.gz") as t:
        for p in t:
            if p.name.lstrip("./") in ("etc/apk/repositories", "etc/resolv.conf"):
                continue
            if p.isdir():
                add(p.name, stat.S_IFDIR | p.mode)
            elif p.issym():
                add(p.name, stat.S_IFLNK | 0o777, p.linkname.encode())
            elif p.isfile():
                add(p.name, stat.S_IFREG | p.mode, t.extractfile(p).read())
    add("dev/console", stat.S_IFCHR | 0o600, dev=(5, 1))
    add("etc/apk/repositories", 0o100644, b"/packages/main\n/packages/community\n")
    add("etc/resolv.conf", 0o100644, b"nameserver 10.0.2.3\noptions attempts:2 timeout:3\n")
    add("init", 0o100755, script.encode())
    mdir = qdir / "ml/modules/6.12.115-0-virt"
    dep = {}
    for l in (mdir / "modules.dep").read_text().splitlines():
        f, _, need = l.partition(":")
        dep[f] = need.strip().split()
    paths = []

    def module(rel):
        if rel in paths:
            return
        for d in dep.get(rel, []):
            module(d)
        paths.append(rel)
        add("modules/" + posixpath.basename(rel), 0o100644, (mdir / rel).read_bytes())

    for key in [
        "virtio_pci",
        "virtio_net",
        "ip_tables",
        "iptable_filter",
        "xt_tcpudp",
        "x_tables",
        "xt_owner",
    ]:
        for f in dep:
            if f.endswith("/" + key + ".ko"):
                module(f)
    add(
        "loadmodules",
        0o100755,
        (
            "\n".join("insmod /modules/" + posixpath.basename(path) + " || true" for path in paths)
            + "\n"
        ).encode(),
    )
    for f in qdir.glob("*/x86_64/*"):
        if f.is_file():
            add("packages/" + f.relative_to(qdir).as_posix(), 0o100644, f.read_bytes())
    for path, data in code.items():
        add("check/" + path, 0o100644, data)
    add("TRAILER!!!", 0)
    (qdir / (name + ".cpio")).write_bytes(buf.getvalue())
    print("ramdisk", len(seen), buf.tell(), flush=True)


def vmrun(label, timeout=950):
    args = [
        qemu,
        "-L",
        qdir / "qemu/share",
        "-no-user-config",
        "-nodefaults",
        "-display",
        "none",
        "-no-reboot",
        "-machine",
        "pc",
        "-cpu",
        "qemu64,+ssse3,+sse4.1,+sse4.2,+popcnt",
        "-accel",
        "tcg,thread=multi",
        "-smp",
        "4",
        "-m",
        "2048",
        "-monitor",
        "none",
        "-serial",
        "stdio",
        "-kernel",
        qdir / "media/boot/vmlinuz-virt",
        "-initrd",
        qdir / (label + ".cpio"),
        "-append",
        "noapic console=ttyS0 rdinit=/init panic=2 quiet ipv6.disable=1 random.trust_cpu=on",
        "-netdev",
        "user,id=lan,ipv6=off",
        "-device",
        "virtio-net-pci,netdev=lan,romfile=",
    ]
    print("vm start", datetime.now(), flush=True)
    with (qdir / (label + ".log")).open("wb") as out:
        p = run_hidden(
            args,
            timeout=timeout,
            cwd=qdir,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    print("exit", p.returncode, datetime.now(), flush=True)


def linux_tests(scripts, lib, config):
    if not scripts:
        return {}
    code, jobs = script_archive(scripts, lib, config)
    logfile = qdir / "guest.log"
    try:
        package((guest / "windows-init.sh").read_text(encoding="utf8"), code)
        vmrun("guest", max(1200, len(scripts) * 31))
        if logfile.stat().st_size > 10000000:
            raise RuntimeError("脚本日志超限")
        content = logfile.read_text("ascii", errors="replace").replace("\r", "")
        if (
            "GUARD_READY" not in content
            or "\nFINISHED" not in content
            or content.count("JOB_DONE_") != len(jobs)
        ):
            raise RuntimeError("脚本试播不完整")
        results = {}
        for number, data in re.findall(r"^TVBOX_JOB_(\d+)=([A-Za-z0-9+/=]*)", content, re.M):
            key = jobs[int(number)][0]
            if len(data) > 202000:
                raise ValueError("脚本结果超限")
            results[key] = (
                json.loads(base64.b64decode(data).split(b"TVBOX_TRIAL=")[-1])
                if data
                else {"reason": "timeout"}
            )
        if set(results) != {r["key"] for r, s in scripts}:
            raise ValueError("脚本试播有遗漏")
        return results
    finally:
        logfile.unlink(missing_ok=True)
        (qdir / "guest.cpio").unlink(missing_ok=True)


def collect(items, lib, config):
    eligible = [(r, s) for r, s in items if s["type"] == 3 and "reason" not in r]
    jars = [it for it in eligible if it[0]["engine"] == "JAR"]
    scripts = [it for it in eligible if it[0]["engine"] in ("JS", "Python")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(android_tests, jars, lib, config)
        b = pool.submit(linux_tests, scripts, lib, config)
        result = {**a.result(), **b.result()}
    if len(result) != len(eligible):
        raise RuntimeError("未完成全部扩展检测")
    return result

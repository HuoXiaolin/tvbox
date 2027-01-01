"""Synthetic snapshots exercise deletion, shrinking lists and removal of plugins."""
import hashlib
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import backup
import library
import streamcheck
import update
import vod


class Fixture:
    def __init__(self, n=1):
        self.rev = str(n)*40
        jar = b"PK-mock-" + str(n).encode()
        sites = [
            dict(name="CMS", key="cms", type=1, api=f"https://api.example/{n}"),
            dict(name="Stable", key="s", type=1, api="https://api.example/constant"),
            dict(name="Bad", key="protected", type=3, api="csp_Foo", ext={"token": "secret-data"}),
        ]
        if n == 1:
            sites += [dict(name="旧站", key="old", type=3, api="csp_First"),
                      dict(name="JS", key="script", type=3, api="./js/测试.js")]
        config = {"sites": sites, "spider": "./jar/spider.jar;md5;" +
                  hashlib.md5(jar, usedforsecurity=False).hexdigest()}
        self.files = {"jsm.json": json.dumps(config).encode(), "jar/spider.jar": jar,
                      "js/测试.js": b"import helper from '../lib/helper.js'",
                      "lib/helper.js": b"export default 42",
                      "list.txt": f"Example,https://media.example/{n}".encode()}

    def read(self, name):
        return self.files[name]


class ArchiveTests(unittest.TestCase):
    target = "tester/tvbox"
    opts = dict(upstream="old/tvbox", branch="master", excludeSites=[], excludeGroups=[],
                extraSites=[], liveCheck={}, maxLinesPerChannel=5, minChannels=1, minCms=1,
                vodCheck=dict(minDecoded=2, timeoutSeconds=10, titles=3),
                playlists=[dict(name="Source", url="./list.txt")])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "archive"
        self.root.mkdir()
        # The real subscription can change independently of the synthetic archive.
        self.config = Path(tmp.name) / "auto"
        self.config.mkdir()
        (self.config / "extra.txt").write_text("", encoding="utf8")
        for module in (backup, update):
            location = patch.object(module, "HERE", self.config)
            location.start()
            self.addCleanup(location.stop)
        self.refresh(Fixture())

    def test_custom_line_is_archived_and_ordered_with_local_playback(self):
        new = "https://media.example/live"
        old = "https://media.example/1"
        (self.config / "extra.txt").write_text("Example," + new, encoding="utf8")
        snapshot = dict(checkedAt="today", passed=[streamcheck.line_id(old)],
                        intermittent=[], failed=[streamcheck.line_id(new)], smoothHd=[])
        (self.config / "live-local.json").write_text(json.dumps(snapshot), encoding="utf8")
        self.refresh(Fixture())
        lib = self.load()
        self.assertEqual(sum(row[2] == new for row in lib.index["live"]), 1)
        def probe(urls, _):
            return {u: streamcheck.Result(1280, 720, 20 if u == new else 5, 250, 3, "HLS")
                    for u in urls}
        with patch("streamcheck.inspect_all", side_effect=probe):
            counts, files = update.build_live(self.opts, None, None, lib)
        self.assertEqual(counts["liveCheck"]["checked"], 3)
        self.assertIn("Example," + old + "#" + new, files["live.txt"])
        self.assertLess(files["live.m3u"].index(old), files["live.m3u"].index(new))

    def refresh(self, snap):
        with patch.object(backup, "Source", return_value=snap), \
                patch.object(backup, "seed", return_value=([], [("G", "Old", "https://saved.example/a")])):
            return backup.refresh(self.root, None, self.opts, self.target, None)

    def load(self):
        return library.Library(self.root, self.opts, self.target, "a"*40, "fallback")

    def test_deleted_repo_still_builds_both_from_backup(self):
        with patch("backup.Source", side_effect=OSError("deleted")):
            self.assertEqual(backup.refresh(self.root, None, self.opts, self.target, None), "fallback")
        lib = self.load()
        with patch("update.snapshot", side_effect=AssertionError), patch("update.download", side_effect=AssertionError), \
                patch("streamcheck.inspect_all", side_effect=lambda urls, _: {
                    u: streamcheck.Result(1280, 720, 5, 200, 3, "HLS") for u in urls}), \
                patch("guests.collect", return_value={}), patch("vod.shutil.which", return_value="ffprobe"), \
                patch("vod.cms_examples", return_value=[[{"url": "https://media.example/film"}]]), \
                patch("vod.check_url", return_value=streamcheck.Result(1280, 720, 6, 500, 2, "HLS")):
            parts = {k: update.build_part(k, self.opts, self.target, None, library=lib) for k in ("live", "vod")}
            data = update.combine(self.opts, self.target, None, parts)
        self.assertIn("https://saved.example/a", data["live.txt"])
        self.assertNotIn("old/tvbox", data["config.json"])
        self.assertEqual(json.loads(data["status.json"])["sites"], 2)
        self.assertIn("tester/tvbox/tvbox-feed/live.txt", data["config.json"])

    def test_shrink_and_changed_endpoint_keep_old_assets(self):
        self.refresh(Fixture(2))
        lib = self.load()
        self.assertEqual(len(lib.index["live"]), 3)
        config, count = lib.catalog(self.opts, update.resolve)
        self.assertEqual(count, 3)
        sites = {row["key"]: row for row in config["sites"]}
        self.assertEqual(len(sites), 6)
        self.assertEqual(lib.read(sites["old"]["jar"].split(";")[0]), b"PK-mock-1")
        self.assertEqual(lib.read(config["spider"].split(";")[0]), b"PK-mock-2")
        self.assertIn(b"helper", lib.read(sites["script"]["api"]))
        self.assertTrue(any(k.endswith("lib/helper.js") for k in lib.tree))
        self.assertIn("https://api.example/1", {s["api"] for s in sites.values()})
        self.assertNotIn("old/tvbox", str(config))
        self.assertTrue(all("tester/tvbox/" in link for link in
                            (sites["old"]["jar"], sites["script"]["api"], config["spider"])))

    def test_missing_script_or_broken_jar_uses_good_copy(self):
        for name in ("lib/helper.js", "jar/spider.jar"):
            bad = Fixture()
            del bad.files[name]
            self.assertEqual(self.refresh(bad), "fallback")
        broken = Fixture(2)
        broken.files["jar/spider.jar"] = b"PK-corrupted"
        self.assertEqual(self.refresh(broken), "fallback")
        self.assertEqual(self.load().index["packs"][0]["revision"], "1"*40)
        self.assertEqual(len(self.load().index["live"]), 3)

    def test_do_not_backup_secrets_or_unsafe_paths(self):
        f = Fixture()
        record, data = backup.collect_pack(f, self.opts["upstream"])
        self.assertNotIn(b"secret-data", data["jsm.json"])
        self.assertTrue(json.loads(data["jsm.json"])["sites"][2]["backupBlocked"])
        for path in ("../a.py", ".github/workflows/test.yml", "lib/token.json", "js/../../oops.js"):
            self.assertFalse(library.asset_path(path))
        self.assertFalse(backup.merge_lines([[("G","N","https://m.example/x?token=abc")]], []))

    def test_tamper_detected(self):
        lib = self.load()
        (self.root / next(x for x in lib.tree if x.endswith("helper.js"))).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.load()

    def test_offline_does_not_contact_upstream(self):
        with patch("backup.Source", side_effect=AssertionError), patch("backup.get_lines", side_effect=AssertionError):
            self.assertEqual(backup.refresh(self.root, None, self.opts, self.target, None, offline=True), "backup-only")

    def test_zero_cms_repeats_playback_from_same_archive(self):
        lib = self.load()
        sample = [[{"url": "https://media.example/film"}]]
        good = streamcheck.Result(1280, 720, 6, 500, 2, "HLS")
        with patch("update.time.sleep") as sleep, patch("update.snapshot", side_effect=AssertionError), \
                patch("guests.collect", return_value={}) as collect, \
                patch("vod.shutil.which", return_value="ffprobe"), \
                patch("vod.cms_examples", return_value=sample), \
                patch("vod.check_url", side_effect=["noFrames", "noFrames", good, good]):
            counts, files = update.build_part("vod", self.opts, self.target, None, library=lib)
        sleep.assert_called_once_with(60)
        self.assertEqual(collect.call_count, 2)
        self.assertEqual(counts["vodCheck"]["backupRevision"], lib.sha)
        self.assertEqual(counts["vodCheck"]["countRetries"][0]["actual"], 0)
        self.assertEqual(len(json.loads(files["lite.json"])["sites"]), 2)

    def test_login_group_is_preserved_and_new_entries_are_discovered(self):
        snap = Fixture()
        cfg = json.loads(snap.files["jsm.json"])
        cfg["sites"] += [dict(type=3, key=n, name=n, api=api) for api, n in vod.ACCOUNT.items()]
        cfg["sites"] += [
            dict(type=3, key="new", name="新网盘", api="csp_PanNew"),
            dict(type=3, key="member", name="会员", api="csp_Member", needLogin=True),
            dict(type=3, key="search", name="搜索", api="csp_PanWebShare"),
            dict(type=3, key="unsafe", name="需登录", api="csp_User", header={"Cookie": "secret"}),
        ]
        snap.files["jsm.json"] = json.dumps(cfg).encode()
        self.refresh(snap)
        self.refresh(Fixture(2))
        lib = self.load()
        merged, _ = lib.catalog(self.opts, update.resolve)
        rows = vod.classify(merged["sites"], self.opts, update.contains_credentials)
        entries = vod.account_entries(rows, lib.base)
        self.assertEqual([s["key"] for s in entries[:8]], list(vod.ACCOUNT.values()))
        self.assertEqual({s["key"] for s in entries[8:]}, {"new", "member"})
        self.assertTrue(all(vod.requires_login(s) and "需登录" in s["name"] for s in entries))
        self.assertTrue(all("jar" in s for s in entries))
        self.assertNotIn("secret", str(entries))

        # A full check and a later manual recheck must both keep the same separate
        # group, without inflating the number of stations verified anonymously.
        with patch("guests.collect", return_value={}), patch("vod.shutil.which", return_value="ffprobe"), \
                patch("vod.cms_examples", return_value=[[{"url": "https://media.example/film"}]]), \
                patch("vod.check_url", return_value=streamcheck.Result(1280, 720, 6, 500, 2, "HLS")):
            counts, files = update.build_part("vod", self.opts, self.target, None, library=lib)
            full = json.loads(files["config.json"])
            lite = json.loads(files["lite.json"])
            self.assertEqual(counts["vodCheck"]["loginEntries"], len(entries))
            self.assertEqual(counts["sites"] + len(entries), len(full["sites"]))
            self.assertEqual(full["sites"][-len(entries):], entries)
            self.assertEqual(json.loads(files["cloud.json"])["sites"], entries)
            self.assertFalse(any(vod.requires_login(s) for s in lite["sites"]))
            prev = dict(counts, upstream=self.opts["upstream"])
            retry = (json.loads(files["vod-quality.json"]), full["sites"])
            _, updated = update.build_part("vod", self.opts, self.target, prev, retry=retry, library=lib)
            self.assertEqual(updated["cloud.json"], files["cloud.json"])
            self.assertEqual(json.loads(updated["config.json"])["sites"][-len(entries):], entries)

    def test_client_tools_survive_removal_full_check_and_recheck(self):
        snap = Fixture()
        cfg = json.loads(snap.files["jsm.json"])
        cfg["sites"] += [
            dict(type=3, key="push_agent", name="推送", api="csp_Push"),
            dict(type=3, key="本地", name="视频", api="csp_LocalFile"),
            dict(type=3, key="配置中心", name="配置", api="csp_Config"),
            dict(type=3, key="push2", name="另一个推送", api="csp_Push"),
            dict(type=3, key="阿里云盘", name="阿里", api="csp_PanAli"),
        ]
        snap.files["jsm.json"] = json.dumps(cfg).encode()
        self.refresh(snap)
        self.refresh(Fixture(2))
        lib = self.load()
        with patch("guests.collect", return_value={}) as collect, \
                patch("vod.shutil.which", return_value="ffprobe"), \
                patch("vod.cms_examples", return_value=[[{"url": "https://media.example/film"}]]), \
                patch("vod.check_url", return_value=streamcheck.Result(1280, 720, 6, 500, 2, "HLS")):
            counts, files = update.build_part("vod", self.opts, self.target, None, library=lib)
            full = json.loads(files["config.json"])
            tools = json.loads(files["tools.json"])
            logins = json.loads(files["cloud.json"])["sites"]
            self.assertEqual(len(logins), 1)
            self.assertEqual([e["api"] for e in tools["sites"]], list(vod.TOOLS))
            self.assertEqual([e["key"] for e in tools["sites"]], ["配置中心", "本地", "push_agent"])
            self.assertEqual(tools["spider"], full["spider"])
            self.assertEqual(counts["vodCheck"]["toolEntries"], 3)
            self.assertEqual(counts["sites"], counts["vodCheck"]["passed"])
            self.assertEqual(full["sites"][counts["sites"]:], logins + tools["sites"])
            self.assertFalse(any(e["api"] in vod.TOOLS for e in json.loads(files["lite.json"])["sites"]))
            for entry in tools["sites"]:
                self.assertTrue(entry["name"].startswith("【客户端工具】"))
                self.assertEqual(lib.read(entry["jar"].split(";")[0]), b"PK-mock-1")
            for row, site in collect.call_args.args[0]:
                if site["api"] in vod.TOOLS:
                    self.assertEqual(row["reason"], "clientTool")
                    self.assertEqual(row["tested"], 0)
            prev = dict(counts, upstream=self.opts["upstream"])
            retry = (json.loads(files["vod-quality.json"]), full["sites"])
            _, updated = update.build_part("vod", self.opts, self.target, prev, retry=retry, library=lib)
            self.assertEqual(updated["tools.json"], files["tools.json"])
            self.assertEqual(json.loads(updated["config.json"])["sites"][-3:], tools["sites"])

    def test_tools_never_copy_untrusted_fields(self):
        sites = [dict(key="push", name="push", type=3, api="csp_Push", ext="unused",
                      jar="https://foreign.example/other.jar"),
                 dict(key="private", name="config", type=3, api="csp_Config", header={"cookie": "private"}),
                 dict(key="wrong", name="local", type=1, api="csp_LocalFile")]
        items = vod.classify(sites, self.opts, update.contains_credentials)
        tools = vod.tool_entries(items, "https://example.org/")
        self.assertEqual([s["key"] for s in tools], ["push_agent"])
        self.assertFalse({"ext", "jar", "header"} & tools[0].keys())

    def test_no_duplicate_or_older_active_pack(self):
        for i in (1, 2, 2, 1):
            self.refresh(Fixture(i))
        lib = self.load()
        self.assertEqual(len(lib.index["packs"]), 2)
        self.assertEqual(lib.index["packs"][0]["revision"], "1"*40)
        with self.assertRaises(ValueError):
            lib.read("https://raw.githubusercontent.com/old/tvbox/master/py/other.py")

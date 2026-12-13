"""Offline regression tests for both TVBox profiles."""
import hashlib
import json
import unittest
from unittest.mock import patch

from channels import parse_playlist, playlists, usable_url
import update
import vod
import streamcheck


class Playlists(unittest.TestCase):
    def test_txt_m3u_mirrors(self):
        txt = "\ufeff国内,#genre#\r\nCCTV-1,https://a.example/1#https://b.example/2"
        m3u = ('#EXTM3U\n#EXTINF:-1 group-title="General", CCTV-1 HD (1080p)\n'
               'https://a.example/1\n#EXTINF:-1,CCTV5+\nhttps://c.example/5')
        a, b = [list(parse_playlist(t)) for t in (txt, m3u)]
        out, m, n, k = playlists([a, b], 5)
        self.assertEqual((n, k), (2, 3))
        self.assertIn("央视,#genre#\nCCTV1,https://a.example/1#https://b.example/2", out)
        self.assertEqual(list(parse_playlist(out)), list(parse_playlist(m)))

    def test_order_and_limit(self):
        rows = [("央视", n, "https://" + x) for n, x in [
            ("CCTV10", "ten.example/v"), ("CCTV2", "a.example/1"),
            ("CCTV2", "a.example/2"), ("CCTV2", "b.example/1")]]
        txt, _, n, k = playlists([rows], 2)
        self.assertEqual((n, k), (2, 3))
        self.assertLess(txt.index("CCTV2"), txt.index("CCTV10"))
        self.assertIn("a.example/2", txt)
        self.assertNotIn("b.example/1", txt)

    def test_drop_invalid_or_sensitive(self):
        for url in ("http://127.0.0.1/x", "http://[::1]/x", "http://10.1.2.3/",
                    "https://host.example/x?userToken=dummy", "http://user:pass@live.example/",
                    "https://media.example/?stbId=aaa", "http://192.168.1.5/a", "file:///local",
                    "http://host.example:99999/z", "https://localhost/x", "http://bad host/t"):
            self.assertFalse(usable_url(url), url)
        self.assertTrue(usable_url("https://cdn.example/a.m3u8?id=2"))
        self.assertEqual([], list(parse_playlist("录播,https://example.org/a.mp4")))

    def test_do_not_mix_player_options_or_comments(self):
        text = ("#EXTM3U\n#EXTINF:-1,WithHeaders\n#EXTVLCOPT:http-referrer=abc\n"
                "https://video.example/1\n#EXTINF:-1,Channel\nhttps://video.example/2")
        self.assertEqual(list(parse_playlist(text)), [("其他", "Channel", "https://video.example/2")])

class Feeds(unittest.TestCase):
    def test_relative_references(self):
        root = "https://raw.githubusercontent.com/u/repo/sha/"
        files = {"js/测试.js", "jar/spider.jar"}
        x = {"spider": "./jar/spider.jar;md5;xxx", "ext": [{"json": "./js/测试.js"}]}
        y = update.resolve(x, root, files)
        self.assertEqual(y["spider"], root + "jar/spider.jar;md5;xxx")
        self.assertEqual(y["ext"][0]["json"], root + "js/%E6%B5%8B%E8%AF%95.js")
        for bad in ("../secret", "./missing.js", "./js/../../secret"):
            with self.assertRaises(ValueError):
                update.resolve(bad, root, files)

    def test_empty_or_sudden_drop(self):
        settings = {"minCms": 3, "minChannels": 80}
        state = {"cms": 10, "sites": 130, "channels": 500, "lines": 1000,
                 "liveCheck": {"mode": "full"}, "vodCheck": {"mode": "playback"}}
        update.check_counts(state, settings, state)
        for field in ("cms", "sites", "channels", "lines"):
            with self.assertRaises(ValueError):
                update.check_counts({**state, field: state[field] // 2}, settings, state)
        with self.assertRaises(ValueError):
            update.check_counts({**state, "channels": 0}, settings)
        legacy = dict(state, liveCheck={}, hlsSampled=17)
        update.check_counts(dict(state, channels=100, lines=100), settings, legacy)
        with self.assertRaises(ValueError):
            update.check_counts(dict(state, channels=0, lines=0), settings, legacy)

    def test_jar_mismatch(self):
        url = "https://example.org/"
        with patch.object(update, "download", return_value=b"PKunrelated"):
            with self.assertRaises(ValueError):
                update.verify_jar({"spider": url + "jar/spider.jar;md5;" + "0"*32}, url)

    def test_build_fixture(self):
        jar = b"PK-test"
        md5 = hashlib.md5(jar, usedforsecurity=False).hexdigest()
        site = {"type": 1, "name": "示例", "key": "cms", "api": "https://api.example/vod",
                "header": {"user-agent": "example", "Other": "ignored"}}
        plugin = {"key": "js", "name": "扩展", "type": 3, "api": "./js/test.js"}
        conf = {"sites": [site, site, plugin, {**plugin, "key": "private", "ext": {"token": "test"}}],
                "spider": "./jar/spider.jar;md5;" + md5, "lives": []}
        fixtures = {"jsm.json": json.dumps(conf).encode(), "spider.jar": jar,
                    "vod": b'{"class":[1],"list":[{"vod_id":11,"vod_name":"Demo"}]}',
                    "list.txt": b'TV,#genre#\nExample,https://video.example/channel'}
        settings = dict(upstream="source/tvbox", branch="master",
                        vodCheck=dict(minDecoded=2, timeoutSeconds=12, titles=3), minCms=1, minChannels=1, maxLinesPerChannel=3,
                        playlists=[dict(name="test", url="./list.txt")], liveCheck={},
                        excludeGroups=[], excludeSites=[], extraSites=[])
        def data(url, *_):
            return fixtures[url.rsplit("/", 1)[1]]
        tree = {"js/test.js", "jar/spider.jar", "list.txt"}
        def checked(urls, options):
            return {url: streamcheck.Result(1280, 720, 6, 500, 2, "HLS") for url in urls}
        inputs = [[{"url": "https://media.example/test"}]]
        with patch("guests.collect", return_value={"js": {"examples": inputs}}), \
                patch("vod.shutil.which", return_value="ffprobe"), \
                patch("vod.cms_examples", return_value=inputs), \
                patch("vod.check_url", return_value=streamcheck.Result(1280, 720, 6, 500, 2, "HLS")), \
                patch.object(update, "snapshot", return_value=("abc", tree)), \
                patch.object(streamcheck, "inspect_all", side_effect=checked), \
                patch.object(update, "download", side_effect=data):
            result = update.build(settings, "person/tvbox", None)
        full = json.loads(result["config.json"])
        lite = json.loads(result["lite.json"])
        self.assertEqual([s["key"] for s in full["sites"]], ["cms", "js"])
        self.assertEqual(len(lite["sites"]), 1)
        self.assertEqual(lite["sites"][0]["header"], {"User-Agent": "example"})
        self.assertNotIn("spider", lite)
        self.assertEqual(lite["lives"], full["lives"])
        self.assertTrue(lite["lives"][0]["url"].endswith("/person/tvbox/tvbox-feed/live.txt"))
        self.assertIn("source/tvbox/abc/js/test.js", full["sites"][1]["api"])
        self.assertEqual(json.loads(result["status.json"])["cms"], 1)
        self.assertTrue(json.loads(result["quality.json"])[0]["smooth"])


if __name__ == "__main__":
    unittest.main()

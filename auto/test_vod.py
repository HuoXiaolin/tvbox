"""VOD checks use fixture data only. No network or upstream code runs in unit tests."""
import json
import subprocess
import unittest
from unittest.mock import patch
from dash import dash_segments
import guests
from media_http import Rejected, Sample
import streamcheck as sc
import update
import vod

OPTIONS = {"titles": 3, "minDecoded": 2, "timeoutSeconds": 15}


class VOD(unittest.TestCase):
    def test_one_script_and_cleanup_timing_out(self):
        job = (6, {}, "/test/scripts", "network", "py/mock.py")
        with patch("guests.subprocess.run", side_effect=subprocess.TimeoutExpired("docker", 75)) as run:
            self.assertEqual(guests.run_script(job), {"reason": "timeout"})
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args.args[0][-1], "vod-test-6")

    def test_mac_json_xml(self):
        j = b'{"class":[1],"list":[{"vod_id":"5","vod_name":"title","vod_play_url":"1$https://media.example/a.m3u8"}]}'
        x = b'<rss><list><video><id>5</id><name>title</name><dl><dd><![CDATA[1$https://media.example/a.m3u8]]></dd></dl></video></list><class><ty id="1"/></class></rss>'
        self.assertEqual(vod.catalog(j, 1), vod.catalog(x, 0))
        with self.assertRaises(Rejected):
            vod.catalog(b'<!DOCTYPE rss><rss/>', 0)

    def test_playlist_groups(self):
        episodes = ("A$https://host.example/share/id#B$https://host.example/share/id2"
                    "$$$1$https://host.example/v.m3u8?a=3#2$https://host.example/2.m3u8"
                    "$$$1$https://host.example/mirror.mp4")
        self.assertEqual(vod.links(episodes), ["https://host.example/v.m3u8?a=3",
                                              "https://host.example/mirror.mp4"])
        self.assertEqual(vod.links("movie$cloud_id"), [])
        self.assertIn("at=xml", vod.address("https://video.example?a=1&at=xml", ac="detail"))

    def test_details_and_duplicate_ids(self):
        site = {"type": 1, "api": "https://catalog.example/api?at=json"}
        titles = [dict(vod_id=i, vod_name="movie"+str(i)) for i in (1, 2, 2, 3)]
        home = json.dumps(dict(list=titles, **{"class": [1]})).encode()
        detail = json.dumps(dict(list=[dict(**t, vod_play_url=f'1$https://cdn.example/{t["vod_id"]}.m3u8')
                                       for t in titles])).encode()
        replies = [Sample("", b, 1, 1, len(b)) for b in [home, detail]]
        with patch("vod.fetch", side_effect=replies) as get:
            examples = vod.cms_examples(site, 3)
        self.assertEqual(len(examples), 3)
        self.assertIn("ids=1%2C2%2C3", get.call_args.args[0])
        self.assertTrue(get.call_args.kwargs["catalog"])

    def test_catalog_alone_cannot_pass(self):
        raw = b'{"class":[1],"list":[{"vod_name":"title","vod_id":1}]}'
        with patch("vod.fetch", return_value=Sample("", raw, 1, 1, len(raw))):
            with self.assertRaisesRegex(Rejected, "noDirectMedia"):
                vod.cms_examples(dict(type=1, api="https://api.example"), 3)

    def test_hls_accept_endlist_only_vod(self):
        raw = b"#EXTM3U\n#EXT-X-PLAYLIST-TYPE:VOD\n#EXTINF:4,\n1.ts\n#EXTINF:5,\n2.ts\n#EXTINF:6,\n3.ts\n#EXTINF:4,\n4.ts\n#EXT-X-ENDLIST"
        m = Sample("https://media.example/p/index.m3u8", raw, 0.1, 0.2, len(raw))
        with self.assertRaisesRegex(Rejected, "recorded"):
            sc.parse_hls(m)
        chunks = [Sample("", (b"\x47" + bytes([n])*187)*512, 0.2, 0.3, 600000) for n in (1, 2)]
        with patch("streamcheck.fetch", side_effect=chunks) as get, \
                patch("streamcheck.decode", return_value=(1920, 1080, 1)):
            metric = sc.measure(m, 0, 50, vod=True)
        self.assertEqual([c.args[0] for c in get.call_args_list],
                         ["https://media.example/p/1.ts", "https://media.example/p/3.ts"])
        self.assertTrue(metric.smooth and metric.hd)

    def test_distinct_decodes_and_ranking(self):
        def play(samples):
            row = {}
            groups = [[{"url": f"https://media.example/{i}"}] for i in range(3)]
            with patch("vod.check_url", side_effect=samples) as check:
                vod.trial(row, groups, OPTIONS)
                self.assertTrue(all(call.kwargs["vod"] for call in check.call_args_list))
            self.assertNotIn("media.example", json.dumps(row))
            return row
        hd = sc.Result(1920, 1080, 8, 500, 2, "HLS")
        fast = sc.Result(1920, 1080, 12, 500, 2, "HLS")
        stall = sc.Result(3840, 2160, 14, 300, 0.6, "HLS")
        a = play([hd, fast, hd])
        self.assertEqual(a["mbps"], 8)
        self.assertGreater(vod.score(play([fast, hd, fast])), vod.score(a))
        self.assertGreater(vod.score(a), vod.score(play([stall]*3)))
        self.assertEqual(play([hd, "noFrames", "decode"])["state"], "rejected")
        self.assertEqual(play(["http4xx"]*3)["state"], "rejected")
        self.assertEqual(play([hd, fast, "http4xx"])["state"], "passed")

    def test_retry_transient_only_once_per_film(self):
        hd = sc.Result(1920, 1080, 8, 500, 2, "HLS")
        groups = [[{"url": f"https://media.example/{i}"}] for i in range(3)]
        row = {}
        with patch("vod.time.sleep"), patch("vod.check_url", side_effect=[
                "timeout", "http4xx", "network", hd, hd]) as get:
            vod.trial(row, groups, OPTIONS)
        self.assertEqual([c.args[0][-1] for c in get.call_args_list], list("01202"))
        self.assertEqual((row["state"],row["tested"],row["decoded"],row["retried"]), ("passed",3,2,2))
        self.assertEqual(row["failures"], {"http4xx": 1})
        with patch("vod.time.sleep"), patch("vod.check_url", return_value="timeout") as get:
            vod.trial(row, groups, OPTIONS)
        self.assertEqual(get.call_count, 6)
        self.assertEqual(row["state"], "rejected")

    def test_static_dash_start_and_middle(self):
        def parts(source):
            body = (b'<MPD mediaPresentationDuration="PT2M"><Period>'
                    b'<AdaptationSet mimeType="video/mp4"><Representation id="A">' + source +
                    b'</Representation></AdaptationSet></Period></MPD>')
            sample = Sample("https://video.example/video.mpd", body, 1, 1, len(body))
            with self.assertRaisesRegex(Rejected, "recorded"):
                dash_segments(sample)
            return [s[0].split("/")[-1] for s in dash_segments(sample, vod=True)[0]]
        template = b'<SegmentTemplate initialization="init" media="$Number$.m4s" '
        self.assertEqual(parts(template + b'duration="6"/>'), ["1.m4s", "11.m4s"])
        timeline = (b'><SegmentTimeline><S t="0" d="4" r="2"/><S d="6" r="17"/>'
                    b'</SegmentTimeline></SegmentTemplate>')
        self.assertEqual(parts(template + timeline), ["1.m4s", "12.m4s"])
        entries = b''.join(b'<SegmentURL media="%d"/>' % i for i in range(20))
        self.assertEqual(parts(b'<SegmentList><Initialization sourceURL="init"/>' +
                               entries + b'</SegmentList>'), ["0", "10"])

    def test_plugin_is_not_implicitly_good(self):
        sites = [{"name": key, "key": key, "api": api, "type": 3}
                 for key, api in [("a", "csp_A"), ("b", "csp_B"), ("c", "csp_LocalFile"),
                                  ("d", "csp_PanAli"), ("e", "https://media.example/test.js")]]
        settings = {"vodCheck": OPTIONS, "extraSites": [], "excludeSites": []}
        inputs = vod.classify(sites, settings, update.contains_credentials)
        replies = {"a": {"examples": [[{"url": "https://video.example/1.mp4"}]]},
                   "b": {"reason": "noCatalog"}, "e": {"reason": "clientRequired"}}
        with patch("vod.shutil.which", return_value="ffprobe"), \
                patch("vod.check_url", return_value=sc.Result(1280, 720, 6, 500, 2, "HLS")):
            retained, counts, report = vod.assess(inputs, settings, replies)
        self.assertEqual([x["key"] for x in retained], ["a"])
        self.assertEqual(counts["evaluated"], 5)
        self.assertEqual(counts["unverified"], 4)
        self.assertEqual(report[0]["rank"], 1)
        self.assertNotIn("https:", json.dumps(report))

    def test_legacy_counts_only_ignored_once(self):
        cfg = dict(minChannels=10, minCms=1)
        old = dict(sites=145, cms=12, liveCheck={"mode":"full"}, channels=317, lines=329)
        new = dict(old, sites=5, cms=3, vodCheck={"mode":"playback"})
        update.check_counts(new, cfg, old)
        with self.assertRaises(ValueError):
            update.check_counts(dict(new, sites=1, cms=1), cfg, new)
        with self.assertRaises(ValueError):
            update.check_counts(dict(new, cms=0), cfg, old)
        update.check_counts(dict(new, cms=1), cfg, new)
        with self.assertRaises(ValueError):
            update.check_counts(dict(new, cms=1), cfg, dict(new, cms=4))

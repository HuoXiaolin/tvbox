"""Network-free checks for anonymous discovery and partial feed updates."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import copy
import json
import shutil
import subprocess
import sys
import time
import unittest

from guest.walk import choices, explore
from media_http import Sample
import streamcheck as sc
import update
import vod


class Discovery(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "需要 FFmpeg")
    def test_audio_requires_decoded_samples_and_explicit_opt_in(self):
        data = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
            "-c:a", "libmp3lame", "-f", "mp3", "pipe:1"], timeout=10)
        sample = Sample("https://example.org/sample", data, time.monotonic(), 0.3, len(data))
        with patch("streamcheck.fetch", return_value=sample):
            url = sample.url
            metric = sc.check_url(url, 10, vod=True, audio=True)
            self.assertIsInstance(metric, sc.Result)
            self.assertFalse(metric.hd)
            self.assertIsInstance(sc.check_url(url, 10, vod=True), str)
            self.assertIsInstance(sc.check_url(url, 10, audio=True), str)
        with self.assertRaises(sc.Rejected):
            sc.measure_audio(Sample("fake", b"ID3"+b"0"*96, 1, 1, 99), 0, time.monotonic()+3)

    def test_books_sort_after_video_and_require_two_tracks(self):
        row = {"key":"books"}
        opts = dict(audioSites=["books"], titles=3, minDecoded=2, timeoutSeconds=10)
        clip = sc.Result(0,0,10,100,5,"audio")
        tracks = [[{"url":f"https://media.example/{i}"}] for i in range(2)]
        with patch("vod.check_url",return_value=clip) as play:
            vod.trial(row,tracks[:1],opts)
            self.assertEqual(row["state"],"rejected")
            row = {"key":"books"}
            vod.trial(row,tracks,opts)
            self.assertTrue(play.call_args.kwargs["audio"])
            self.assertEqual(row["media"],"audio")
            self.assertGreater(vod.score(dict(row, media="video", smooth=False)), vod.score(row))

    def test_quality_arrays_and_headers(self):
        value = {"url": json.dumps(["高清", "https://video.example/1.mp4", "标清",
                                    {"url": "https://video.example/2.mp4"}]),
                 "header": '{"referer":"https://video.example/", "Cookie":"unused"}'}
        found = choices(value, "id", set())
        self.assertEqual([v["url"].split("/")[-1] for v in found], ["1.mp4", "2.mp4"])
        self.assertTrue(all(x["headers"] == {"Referer": "https://video.example/"} for x in found))

    def test_unusable_outputs(self):
        for obj, reason in [({"parse": 1}, "needsParser"), ({"jx": "1"}, "needsParser"),
                            ({"url": "http://127.0.0.1:9978/x"}, "localPlayer"),
                            ({"url": "proxy://demo"}, "localPlayer"),
                            ({"drm": "required"}, "protected")]:
            issues = set()
            media = {"url": "https://video.example/movie.mp4", **obj}
            self.assertEqual(choices(media, "https://video.example/public.mp4", issues), [])
            self.assertIn(reason, issues)

    def test_second_category_folder_and_third_source(self):
        def call(method, *args):
            if method == "homeContent":
                return {"class": [{"type_id": i} for i in (1, 2)]}
            if method == "categoryContent":
                if args[0] == "2":
                    return {"list": [{"vod_id": "folder", "vod_tag": "folder"}]}
                if args[0] == "folder":
                    return json.dumps({"list": [{"vod_id": "a"}, {"vod_id": "a"}, {"vod_id": "b"}]})
            if method == "detailContent":
                return {"list": [{"vod_play_url": "ep$1$$$ep$2$$$ep$"+args[0][0],
                                  "vod_play_from": "A$$$B$$$C"}]}
            if method == "playerContent" and args[0] == "C" and args[2] == ["example"]:
                return {"url": "https://media.example/" + args[1]}
            return {}
        response = explore(call, flags=["example"])
        self.assertEqual([x[0]["url"][-1] for x in response["examples"]], ["a", "b"])

    @unittest.skipUnless(shutil.which("node"), "需要 node")
    def test_real_script_drivers_use_only_local_fixtures(self):
        root = Path(__file__).resolve().parent / "guest"
        with TemporaryDirectory() as tmp:
            files = Path(tmp)
            (files/"player-flags.json").write_text('["flag"]', encoding="utf8")
            (files/"package.json").write_text('{"type":"module"}', encoding="utf8")
            (files/"js").mkdir()
            js = files/"js"/"demo.js"
            js.write_text("""export default class {
              async homeContent() { return {list:[{vod_id:'a',vod_play_url:'ep$id'}]}; }
              async playerContent(f,id,flags) { return {url: 'https://media.example/'+flags[0]}; }
            }""", encoding="utf8")
            py = js.with_suffix(".py")
            py.write_text("""class Spider:
    def homeContent(self, f):
        return {'list': [{'vod_id':'a','vod_play_url':'ep$id'}]}
    def playerContent(self,f,id,flags):
        return {'url': 'https://media.example/'+flags[0]}
""", encoding="utf8")
            for file in (js, py):
                data = subprocess.check_output([sys.executable, "-B", "python_trial.py", str(file)],
                                               cwd=root, text=True, timeout=8)
                result = json.loads(data.split("TVBOX_TRIAL=")[-1])
                self.assertEqual(result["examples"][0][0]["url"], "https://media.example/flag")

    def test_default_catalog_first(self):
        site = {"api": "https://catalog.example/api", "type": 1}
        content = json.dumps({"class":[1], "list":[{"vod_id":1, "vod_name":"demo",
                              "vod_play_url":"ep$https://media.example/a.mp4"}]}).encode()
        with patch("vod.fetch", return_value=type("Fixture", (), {"body":content})) as get:
            self.assertEqual(len(vod.cms_examples(site, 1)), 1)
            self.assertEqual(get.call_args.args[0],site["api"])

    def test_incomplete_batch_fills_unique_titles(self):
        site = {"api": "https://catalog.example/api", "type": 1}
        titles = [{"vod_id":i,"vod_name":"title"} for i in (1,2,3)]
        def entry(i):
            return {"vod_id": str(i), "vod_play_url": f"1$https://media.example/{i}.mp4"}
        def reply(items):
            data = json.dumps({"class":[1],"list":items}).encode()
            return Sample("",data,0,1,len(data))
        with patch("vod.fetch", side_effect=[reply(titles), reply([entry(1)]*3),
                   reply([entry(1)]), reply([entry(2)]), reply([entry(3)])]) as get:
            groups = vod.cms_examples(site, 3)
            self.assertEqual([x[0]["url"][-5:] for x in groups], ["1.mp4","2.mp4","3.mp4"])
            self.assertTrue(get.call_args_list[3].args[0].endswith("ids=2"))
            self.assertEqual(get.call_count,5)


class Recovery(unittest.TestCase):
    def setUp(self):
        self.cfg = {"excludeSites": [], "extraSites": [],
                    "vodCheck": {"titles": 3, "minDecoded": 2, "timeoutSeconds": 12}}
        self.sites = [{"key": name, "name": name, "api": "csp_"+name, "type": 3}
                      for name in ("A","B","C","PanAli")]
        self.items = vod.classify(self.sites, self.cfg, update.contains_credentials)
        self.old = [dict(row) for row, _ in self.items]
        self.old[0].update(state="passed", decoded=2, tested=2, rank=1, hd=True,
                           smooth=True, smoothHd=True, mbps=5, startupMs=600, height=720, samples=[{},{}])
        self.old[1].update(state="unverified", reason="noDirectMedia")
        self.old[2].update(state="rejected", reason="noPlayback", tested=2)
        self.stats = {"evaluated":4, "passed":1, "unverified":2}

    def test_merge_reranks_and_preserves_non_targets(self):
        pending = vod.prepare_retry(self.items, self.old, self.sites[:1], self.stats)
        self.assertEqual([r["key"] for r,_ in pending], ["B", "PanAli"])
        outputs = {"B":{"examples":[[{"url": "https://v.example/1"}], [{"url": "https://v.example/2"}]]}}
        with patch("vod.shutil.which", return_value="ffprobe"), \
             patch("vod.check_url", return_value=sc.Result(1280,720,10,300,3,"HLS")) as play:
            keep, counts, rows = vod.assess(self.items, self.cfg, outputs, pending=pending)
        self.assertEqual(play.call_count,2)
        self.assertEqual([s["key"] for s in keep], ["B","A"])
        self.assertEqual([s["rank"] for s in rows[:2]],[1,2])
        self.assertEqual(rows[0]["previousReason"], "noDirectMedia")
        self.assertEqual(counts["recheck"], dict(entries=2, tested=1, recovered=1, rejected=0, unverified=1))
        self.assertEqual(rows[2]["reason"], "noPlayback")

    def test_reject_changed_configuration_or_incomplete_report(self):
        published = copy.deepcopy(self.sites[:1])
        published[0]["api"] = "csp_Other"
        with self.assertRaises(ValueError):
            vod.prepare_retry(self.items, self.old, published, self.stats)
        with self.assertRaises(ValueError):
            vod.prepare_retry(self.items, self.old[:-1], self.sites[:1], self.stats)
        with self.assertRaises(ValueError):
            vod.prepare_retry(self.items, self.old, self.sites[:1], dict(self.stats, unverified=0))

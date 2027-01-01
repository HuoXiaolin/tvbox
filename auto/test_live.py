"""Network-free coverage for ranking, transport controls and actual video decoding."""
from collections import Counter
import shutil
import socket
import subprocess
import time
import unittest
from unittest.mock import patch

from dash import dash_segments
from media_http import Rejected, Sample, connect, public_address
from local_live import profile
import streamcheck as sc


def part(name, body=b"", seconds=0.25, size=0):
    return Sample("https://tv.example/" + name, body, 0.5, seconds, size)


def fake_video(n):
    return (b"\x47" + bytes([n])*187) * 500


class LiveTests(unittest.TestCase):
    def test_local_order_after_full_probe_before_limit(self):
        rows = [("央视", "CCTV1", f"https://live.example/{i}") for i in range(7)]
        urls = [r[2] for r in rows]
        fast = sc.Result(1920, 1080, 40, 100, 4, "HLS")
        slow = sc.Result(1280, 720, 5, 900, 1.3, "HLS")
        local = profile({urls[0]: ["timeout"], urls[2]: [fast, "timeout"],
                         urls[3]: [slow], urls[4]: [fast], urls[5]: [fast],
                         urls[6]: [fast]}, "2027-01-01T21:00:00+08:00")
        checked = dict(zip(urls, [fast, fast, fast, slow, fast, "timeout", "nonPublic"]))
        options = dict(liveCheck={}, maxLinesPerChannel=4)
        with patch.object(sc, "inspect_all", return_value=checked) as probe:
            out, stats, report = sc.rank_sources([rows], options, local)
        self.assertEqual(set(probe.call_args.args[0]), set(urls))
        self.assertEqual([r[2] for r in out], [urls[i] for i in (4, 3, 2, 1)])
        self.assertEqual([r["localPlayback"] for r in report],
                         ["passed", "passed", "intermittent", "untested"])
        self.assertEqual((stats["checked"], stats["rejected"], stats["overLimit"]), (7, 2, 1))
        self.assertEqual(stats["localCheckedAt"], local["checkedAt"])
        self.assertNotIn("live.example", str(local))

    def test_failed_local_check_preserves_profile(self):
        with self.assertRaises(ValueError):
            profile({"https://example.org/a": ["network", "timeout"]}, "now")
        with self.assertRaises(ValueError):
            profile({"https://example.org/a": []}, "now")

    def test_local_hd_precedes_faster_cloud_only_hd(self):
        urls = ["https://example.org/a", "https://example.org/b"]
        fast = sc.Result(1920, 1080, 40, 60, 5, "HLS")
        slow = sc.Result(1920, 1080, 2, 3000, 0.4, "HLS")
        local = profile({urls[0]: [slow, fast], urls[1]: [fast, fast]}, "today")
        rows = {u: ("央视", "CCTV1") for u in urls}
        _, _, report = sc.rank_checked(rows, dict(zip(urls, [fast, slow])),
                                       {"maxLinesPerChannel": 1}, local)
        self.assertEqual(report[0]["id"], sc.line_id(urls[1]))
        self.assertTrue(report[0]["localSmoothHd"])
        local["failed"].append(sc.line_id(urls[1]))
        with self.assertRaises(ValueError):
            sc.rank_checked(rows, dict(zip(urls, [fast, slow])), {"maxLinesPerChannel": 1}, local)

    def test_all_before_limit(self):
        options = dict(workers=3, perHost=2, timeoutSeconds=8)
        rows = [("央视", "CCTV1", f"http://tv.example/{i}") for i in range(27)]
        rows += [("另一组", "其他", "https://other.example/1")]
        rows.append(rows[0])
        def measured(url, _):
            i = int(url.rpartition("/")[2])
            if i == 0:
                return "timeout"
            return sc.Result(1280, 720, i, 300, 2, "HLS")
        with patch.object(sc.shutil, "which", return_value="ffprobe"), \
             patch.object(sc, "check_url", side_effect=measured) as mock:
            out, stats, report = sc.rank_sources([rows], dict(liveCheck=options, maxLinesPerChannel=2))
        self.assertEqual(mock.call_count, 28)
        self.assertEqual(Counter(a.args[0] for a in mock.call_args_list),
                         Counter(set(row[2] for row in rows)))
        self.assertEqual(len(out), 3)
        self.assertEqual([r["mbps"] for r in report if r["name"] == "CCTV1"], [26, 25])
        self.assertEqual((stats["checked"], stats["rejected"], stats["overLimit"]), (28, 1, 24))
        self.assertEqual(stats["reasons"], {"timeout": 1})

    def test_smooth_hd_and_speed(self):
        stable = sc.Result(1920, 1080, 12, 700, 1.8, "HLS")
        for alternative in [sc.Result(3840, 2160, 16, 700, 0.8, "HLS"),
                            sc.Result(1920, 1080, 8, 700, 1.8, "HLS"),
                            sc.Result(1920, 1080, 12, 900, 1.8, "HLS"),
                            sc.Result(640, 360, 23, 70, 12, "HLS")]:
            self.assertGreater(stable.priority(), alternative.priority())

    def test_incomplete_never_publishes(self):
        with patch.object(sc, "inspect_all", return_value={}):
            with self.assertRaises(RuntimeError):
                sc.rank_sources([[("test", "A", "https://video.example/1")]], {"liveCheck": {}})

    def test_variant_and_slowest_segment(self):
        master = part("master.m3u8", b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=640x360\ns\n"
                      b"#EXT-X-STREAM-INF:BANDWIDTH=9000000,RESOLUTION=3840x2160\nhd/high.m3u8\n")
        media = part("hd/high.m3u8", b"#EXTM3U\n#EXTINF:2,\na.ts\n#EXTINF:2,\nb.ts\n")
        a, b = part("a.ts", fake_video(1), 0.1, 500000), part("b.ts", fake_video(2), 0.25, 500000)
        with patch.object(sc, "fetch", side_effect=[media, a, b]) as get, \
             patch.object(sc, "decode", return_value=(1280, 720, 1)):
            measured = sc.measure(master, 0, 1000)
        self.assertEqual([c.args[0] for c in get.call_args_list],
                         ["https://tv.example/hd/"+s for s in ("high.m3u8", "a.ts", "b.ts")])
        self.assertEqual((measured.height, measured.startup_ms), (720, 500))
        self.assertAlmostEqual(measured.mbps, b.bps/1e6, places=3)
        self.assertEqual(measured.margin, 1.504)

    def test_two_required_and_bad_segments(self):
        one = part("x", b"#EXTM3U\n#EXTINF:2,\na\n")
        two = part("x", one.body+b"#EXTINF:2,\nb\n")
        with self.assertRaisesRegex(Rejected, "tooFewSegments"):
            sc.measure(one, 0, 1000)
        ok = part("a", fake_video(1), size=500000)
        with patch.object(sc, "decode", return_value=(1280, 720, 1)):
            for bad, reason in [(ok, "repeatedSegment"), (part("b", b"<html>"), "notVideo")]:
                with patch.object(sc, "fetch", side_effect=[ok, bad]):
                    with self.assertRaisesRegex(Rejected, reason):
                        sc.measure(two, 0, 1000)

    def test_map_range_and_protected_stream(self):
        media = part("a/list", b'#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n#EXTINF:4,\n'
                     b'#EXT-X-BYTERANGE:42@200\nv\n#EXTINF:4,\n#EXT-X-BYTERANGE:42\nv\n')
        _, segments = sc.parse_hls(media)
        self.assertEqual(segments[1][2], (242, 42))
        self.assertEqual(segments[1][3][0], "https://tv.example/a/init.mp4")
        with self.assertRaisesRegex(Rejected, "encrypted"):
            sc.parse_hls(part("x", b"#EXTM3U\n#EXT-X-KEY:METHOD=AES-128\n#EXTINF:3,\na"))
        with self.assertRaisesRegex(Rejected, "recorded"):
            sc.parse_hls(part("x", b"#EXTM3U\n#EXTINF:3,\na\n#EXT-X-ENDLIST"))

    def test_dash(self):
        mpd = part("feed/index.mpd", b'<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="dynamic">'
                   b'<Period><AdaptationSet mimeType="video/mp4"><Representation id="hd" height="720">'
                   b'<SegmentTemplate initialization="$RepresentationID$/init" media="$Number%05d$.m4s" '
                   b'startNumber="310" timescale="1000"><SegmentTimeline><S t="0" r="3" d="6000"/>'
                   b'</SegmentTimeline></SegmentTemplate></Representation></AdaptationSet></Period></MPD>')
        segments, _ = dash_segments(mpd)
        self.assertEqual(segments[0], ("https://tv.example/feed/00311.m4s", 6, None,
                                      ("https://tv.example/feed/hd/init", None)))

    def test_address_checks(self):
        for ip in ["::1", "127.0.0.1", "0.0.0.0", "10.0.0.1", "169.254.169.254",
                   "::ffff:192.168.0.1", "fe80::1", "224.1.1.1"]:
            self.assertFalse(public_address(ip))
        private = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.2", 443))]
        with patch.object(socket, "getaddrinfo", return_value=private), \
             patch.object(socket, "socket") as sock:
            for url in ["http://example.org/x", "file:///etc/config", "https://guest@example.org/"]:
                with self.assertRaises(Rejected):
                    connect(url, time.monotonic()+2)
            sock.assert_not_called()

    @unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "需要 FFmpeg")
    def test_actual_frame_decode(self):
        video = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=1280x720:r=25",
            "-frames:v", "12", "-c:v", "mpeg2video", "-threads", "1", "-f", "mpegts", "pipe:1"
        ], timeout=10)
        width, height, duration = sc.decode(video, sc.media_format(video), time.monotonic()+5)
        self.assertEqual((width, height), (1280, 720))
        self.assertGreater(duration, 0)

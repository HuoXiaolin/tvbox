import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import channels
import streamcheck
import update
import weekly


class WeeklyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_week_cutover_in_beijing(self):
        before = datetime.fromisoformat("2027-01-03T18:22:59+00:00")
        start = datetime.fromisoformat("2027-01-03T18:23:00+00:00")
        status = {"localWeek": "2026-12-28"}
        self.assertFalse(weekly.due(status, before))
        self.assertTrue(weekly.due(status, start))
        self.assertEqual(weekly.week(start), "2027-01-04")
        self.assertFalse(weekly.due({"localWeek": "2027-01-04"}, start))

    def test_late_local_wins(self):
        self.assertEqual(
            weekly.assemble(
                self.dir, {"vod": None}, {"localWeek": weekly.week()}, {}, "test/repo", True
            ),
            {},
        )

    def test_full_channel_cannot_lose_existing_lines(self):
        def prepare(seq):
            rows = [("央视", "CCTV1", "https://test.example/" + str(i)) for i in seq]
            scores = [
                dict(group=g, name=n, id=streamcheck.line_id(u), rank=i)
                for i, (g, n, u) in enumerate(rows, 1)
            ]
            return update.render_live({"maxLinesPerChannel": 20}, rows, scores)[2]

        for name, body in prepare([1, 2, 3, 4, 5]).items():
            (self.dir / name).write_text(body, encoding="utf8")
        counts, files = weekly.append_live(
            self.dir, ({"liveCheck": {}}, prepare([6, 2, 1])), {"maxLinesPerChannel": 5}
        )
        for name in ("live.txt", "live.m3u"):
            self.assertEqual(
                [u[-1] for _, _, u in channels.parse_playlist(files[name])], list("123456")
            )
        self.assertEqual(counts["lines"], 6)
        self.assertEqual(counts["liveCheck"]["added"], 1)

    def test_old_sites_keep_config_and_rank_new_plugin_uses_new_jar(self):
        def doc(keys, jar):
            return {"spider": jar, "sites": [dict(key=k, name=k, api="csp_" + k, type=3) for k in keys]}

        def files(keys, jar):
            return {
                "config.json": json.dumps(doc(keys + ["tool"], jar)),
                "lite.json": json.dumps(doc([], jar)),
                "cloud.json": json.dumps(doc([], jar)),
                "tools.json": json.dumps(doc(["tool"], jar)),
                "vod-quality.json": json.dumps(
                    [dict(key=k, state="passed", rank=i) for i, k in enumerate(keys, 1)]
                ),
            }

        for name, body in files(["first", "old"], "previous").items():
            (self.dir / name).write_text(body, encoding="utf8")
        counts, results = weekly.append_vod(
            self.dir, ({"vodCheck": {"passed": 2, "evaluated": 2}}, files(["new", "first"], "fresh"))
        )
        main = json.loads(results["config.json"])
        self.assertEqual([s["key"] for s in main["sites"]], ["first", "old", "new", "tool"])
        self.assertEqual(main["sites"][2]["jar"], "fresh")
        self.assertEqual(main["spider"], "previous")
        self.assertEqual(counts["sites"], 3)
        self.assertEqual(counts["vodCheck"]["added"], 1)

    def test_local_uses_fresh_testing_not_old_preference(self):
        settings = {"localPrimary": True, "maxLinesPerChannel": 1, "playlists": []}

        def ranked(lists, options, preference):
            self.assertIsNone(preference)
            return [], {}, []

        with patch("update.rank_sources", side_effect=ranked):
            update.build_live(settings, "https://test.example/", set())

    def test_no_agent_no_run(self):
        import windows_weekly

        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(RuntimeError):
                windows_weekly.require_agent()

    def test_large_cloud_expansion_does_not_block_local(self):
        previous = {
            "sites": 100,
            "cms": 90,
            "channels": 900,
            "lines": 999,
            "beforeCloud": {"sites": 40, "cms": 10, "channels": 300, "lines": 340},
            "vodCheck": {"mode": "playback"},
            "liveCheck": {"mode": "full"},
        }
        settings = {"localPrimary": True, "minChannels": 10, "minCms": 1}
        update.check_counts(previous["beforeCloud"], settings, previous)
        with self.assertRaises(update.CountGuardError):
            update.check_counts(dict(previous["beforeCloud"], sites=9), settings, previous)

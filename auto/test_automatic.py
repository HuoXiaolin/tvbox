"""Offline integration tests of the scheduled check and publish stages."""
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch
from urllib.error import HTTPError

from guest import deps
import update


class Publish(unittest.TestCase):
    target = "demo/tvbox"

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name)
        self.out = self.folder / "feed"
        self.out.mkdir()
        self.old = dict(repository=self.target, upstream="qist/tvbox",
                        revision="old", jarSha256="jar", sites=28, cms=4,
                        vodCheck=dict(mode="playback", checkedAt="yesterday"),
                        liveRevision="old", channels=310, lines=330, customLines=0,
                        playlists={}, liveCheck=dict(mode="full", checkedAt="yesterday"))
        (self.out/"status.json").write_text(json.dumps(self.old))
        for names in update.FILES.values():
            for name in names:
                (self.out/name).write_bytes(b"old")

    def cli(self, *args):
        with patch("sys.argv", ["update.py", "--repository", self.target, *map(str, args)]):
            update.main()

    def measurement(self, part, data="fresh\n", **changes):
        counts = {field: self.old[field] for field in update.FIELDS[part]}
        counts[part+"Check"] = dict(counts[part+"Check"], checkedAt="today")
        counts.update(changes)
        return counts, {name: data for name in update.FILES[part]}

    def check(self, part, *, flat=False):
        dest = self.folder if flat else self.folder / ("checked-" + part)
        with patch("update.build_part", return_value=self.measurement(part)):
            self.cli("--part", part, "--previous", self.out, "--output", dest)
        return dest

    def run_rounds(self, part, *measurements):
        dest = self.folder / ("checked-" + part)
        with patch("update.Library") as library, \
                patch("update.measure_part", side_effect=measurements) as measure:
            library.return_value.status.return_value = {"backupRevision": "a"*40}
            self.cli("--part", part, "--library", self.folder / "backup",
                     "--previous", self.out, "--output", dest)
            self.assertEqual(measure.call_count, len(measurements))
            for attempt in measure.call_args_list:
                self.assertEqual(attempt.args[0], part)
                self.assertEqual(attempt.args[3], self.old)
                self.assertIs(attempt.args[-1], library.return_value)

    def assemble(self):
        self.cli("--assemble", self.folder, "--output", self.out)
        return json.loads((self.out/"status.json").read_text(encoding="utf8"))

    def verify(self, fresh, *, flat=False):
        for part in fresh:
            self.check(part, flat=flat)
        state = self.assemble()
        self.assertEqual(state["update"]["checked"], sorted(fresh))
        self.assertEqual(state["update"]["kept"], sorted(update.FILES.keys()-set(fresh)))
        for part, names in update.FILES.items():
            self.assertEqual(state[part+"Check"]["checkedAt"],
                             "today" if part in fresh else "yesterday")
            for name in names:
                self.assertEqual((self.out/name).read_bytes(), b"fresh\n" if part in fresh else b"old")
        self.assertFalse((self.out/"result.json").exists())

    def test_both_checked(self):
        self.verify(["vod", "live"])

    def test_no_vod_artifact(self):
        self.verify(["live"])

    def test_live_only_handles_legacy_feed_without_tools(self):
        (self.out/"tools.json").unlink()
        self.check("live")
        state = self.assemble()
        self.assertEqual(state["update"]["kept"], ["vod"])
        self.assertEqual((self.out/"cloud.json").read_bytes(), b"old")
        self.assertFalse((self.out/"tools.json").exists())
        state["vodCheck"]["toolEntries"] = 3
        (self.out/"status.json").write_text(json.dumps(state))
        with self.assertRaisesRegex(ValueError, "缺少上次"):
            self.assemble()

    def test_no_live_artifact(self):
        self.verify(["vod"])

    def test_single_artifact_download_live(self):
        self.verify(["live"], flat=True)

    def test_single_artifact_download_vod(self):
        self.verify(["vod"], flat=True)

    def test_reject_mixed_layout(self):
        self.check("live", flat=True)
        self.check("vod")
        with self.assertRaisesRegex(ValueError, "目录结构"):
            self.assemble()

    def test_both_failed(self):
        with self.assertRaises(ValueError):
            self.assemble()

    def test_reject_changed_files(self):
        (self.check("live")/"live.txt").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "摘要"):
            self.assemble()
        self.assertEqual((self.out/"live.txt").read_bytes(), b"old")

    def test_reject_changed_base_or_run(self):
        with patch.dict(os.environ, GITHUB_RUN_ID="123"):
            self.check("vod")
            with patch("update.baseline", return_value="newer"), self.assertRaises(ValueError):
                self.assemble()
        with patch.dict(os.environ, GITHUB_RUN_ID="456"), self.assertRaises(ValueError):
            self.assemble()

    def test_volume_guard_for_separate_jobs(self):
        for part, field in (("live", "lines"), ("vod", "sites")):
            with self.assertRaises(ValueError):
                update.check_counts(dict(self.old, **{field: 5}), {"minCms": 1, "minChannels": 2},
                                    self.old, part=part)

    @patch("update.time.sleep")
    def test_cms_recovers_and_publishes_both_parts(self, sleep):
        self.run_rounds("live", self.measurement("live"))
        self.run_rounds("vod", self.measurement("vod", "discard", cms=1, sites=21),
                        self.measurement("vod", cms=3, sites=22))
        sleep.assert_called_once_with(60)
        state = self.assemble()
        self.assertEqual(state["update"]["checked"], ["live", "vod"])
        self.assertEqual((state["cms"], state["sites"]), (3, 22))
        self.assertEqual(state["liveCheck"]["countRetries"], [])
        self.assertEqual(state["vodCheck"]["countRetries"], [
            {"field": "cms", "actual": 1, "previous": 4, "delaySeconds": 60}])
        for name in update.FILES["vod"]:
            self.assertEqual((self.out/name).read_bytes(), b"fresh\n")

    @patch("update.time.sleep")
    def test_live_recovers_after_two_different_count_failures(self, sleep):
        self.run_rounds("live", self.measurement("live", "discard", channels=0, lines=0),
                        self.measurement("live", "discard", channels=190, lines=191),
                        self.measurement("live", channels=300, lines=315))
        self.assertEqual(sleep.call_args_list, [call(60), call(180)])
        state = self.assemble()
        self.assertEqual(state["update"]["kept"], ["vod"])
        self.assertEqual([r["field"] for r in state["liveCheck"]["countRetries"]], ["channels", "lines"])
        self.assertEqual((self.out/"live.txt").read_bytes(), b"fresh\n")
        self.assertEqual((self.out/"config.json").read_bytes(), b"old")

    @patch("update.time.sleep")
    def test_persistent_drop_never_replaces_previous_or_blocks_live(self, sleep):
        self.check("live")
        with self.assertRaises(update.CountGuardError):
            self.run_rounds("vod", *(self.measurement("vod", sites=10) for _ in range(3)))
        self.assertEqual(sleep.call_args_list, [call(60), call(180)])
        self.assertFalse((self.folder/"checked-vod").exists())
        state = self.assemble()
        self.assertEqual(state["update"]["kept"], ["vod"])
        self.assertEqual(state["vodCheck"], self.old["vodCheck"])
        for name in update.FILES["vod"]:
            self.assertEqual((self.out/name).read_bytes(), b"old")

    @patch("update.time.sleep")
    def test_invalid_file_is_not_a_count_retry(self, sleep):
        with self.assertRaisesRegex(ValueError, "生成文件无效"):
            self.run_rounds("vod", self.measurement("vod", ""))
        sleep.assert_not_called()
        self.assertFalse((self.folder/"checked-vod").exists())


class Dependencies(unittest.TestCase):
    def test_429_fallback_and_verified_cache(self):
        digest = hashlib.sha256(b"valid").hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / digest).write_bytes(b"broken")
            dest = cache / "test.jar"
            ok = io.BytesIO(b"valid")
            ok.status = 200
            failure = HTTPError(deps.MAVEN[0], 429, "rate limited", {}, None)
            with patch.object(deps, "urlopen", side_effect=[failure, ok]) as fetch:
                deps.acquire(cache, dest, digest, deps.MAVEN)
                self.assertEqual(dest.read_bytes(), b"valid")
                dest.write_bytes(b"")
                deps.acquire(cache, dest, digest, deps.MAVEN)
                self.assertEqual(dest.read_bytes(), b"valid")
                self.assertEqual([c.args[0] for c in fetch.call_args_list], list(deps.MAVEN))

    def test_bad_download_never_cached(self):
        def broken(*args, **kwargs):
            response = io.BytesIO(b"invalid")
            response.status = 200
            return response
        with tempfile.TemporaryDirectory() as tmp, patch.object(deps, "urlopen", broken):
            with patch.object(deps.time, "sleep"), self.assertRaises(RuntimeError):
                deps.acquire(Path(tmp), Path(tmp)/"test.jar", "0"*64, deps.MAVEN)
            self.assertEqual(list(Path(tmp).iterdir()), [])

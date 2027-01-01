"""Exercise source-only migration without network access or a Windows guest."""

import hashlib
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import windows_package
import windows_setup as setup


class SourceMigrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.data = b"sample bytes"
        self.digest = hashlib.sha256(self.data).hexdigest()
        self.lock = {"sample.zip": ["https://example.invalid/file", self.digest]}
        self.enterContext(patch.multiple(setup, CACHE=self.home, LOCK=self.lock))
        self.enterContext(patch.object(setup.time, "sleep"))
        self.download = self.enterContext(patch.object(setup.urllib.request, "urlopen"))

    def response(self, data, status=200, headers=None):
        response = io.BytesIO(data)
        response.status = status
        response.headers = headers or {}
        response.url = self.lock["sample.zip"][0]
        return response

    def test_resume_and_reuse(self):
        (self.home / "sample.zip.part").write_bytes(self.data[:3])
        self.download.return_value = self.response(
            self.data[3:], 206, {"Content-Range": "bytes 3-11/12"}
        )
        self.assertEqual(setup.fetch("sample.zip").read_bytes(), self.data)
        self.assertEqual(self.download.call_args.args[0].get_header("Range"), "bytes=3-")
        self.assertEqual(setup.fetch("sample.zip").read_bytes(), self.data)
        self.download.assert_called_once()

    def test_full_response_replaces_partial(self):
        (self.home / "sample.zip.part").write_bytes(b"old")
        self.download.return_value = self.response(self.data)
        self.assertEqual(setup.fetch("sample.zip").read_bytes(), self.data)

    def test_invalid_digest_stops_installation(self):
        self.download.side_effect = lambda *a, **kw: self.response(b"incomplete")
        with self.assertRaisesRegex(RuntimeError, "sample.zip"):
            setup.fetch("sample.zip")
        self.assertFalse((self.home / "sample.zip").exists())

    def test_bad_archive_path(self):
        archive = self.home / "test.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("data/../escape", b"irrelevant")
        with self.assertRaises(ValueError):
            setup.unpack(archive, self.home / "stage")
        self.assertFalse((self.home / "escape").exists())

    def test_changed_tool(self):
        exe = self.home / "program.exe"
        exe.write_bytes(self.data)
        old = setup.tree(self.home)
        exe.write_bytes(b"other")
        self.assertNotEqual(old, setup.tree(self.home))

    def test_source_kit(self):
        output = self.home / "kit.zip"
        windows_package.build(self.home, output, False)
        with zipfile.ZipFile(output) as z:
            self.assertIsNone(z.testzip())
            self.assertTrue(
                {
                    "AGENTS.md",
                    "HANDOFF.txt",
                    "auto/agent.ps1",
                    "auto/windows_setup.py",
                    "auto/windows_deps.json",
                    "auto/windows_trees.json",
                    "auto/guest/android-deps.sha256",
                }
                <= set(z.namelist())
            )
            for name in z.namelist():
                self.assertNotIn(
                    Path(name).suffix.lower(),
                    {".exe", ".apk", ".jar", ".zip", ".gz", ".dll", ".log", ".key", ".env"},
                )


if __name__ == "__main__":
    unittest.main()

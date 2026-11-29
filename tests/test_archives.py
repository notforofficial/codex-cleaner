import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "codex-cleaner" / "scripts"))
import archives


def metadata(thread):
    return json.dumps({"type": "session_meta", "payload": {"id": thread, "cwd": "/example"}}).encode() + b"\n"


def message(text):
    return json.dumps({"type": "response_item", "payload": {"type": "message", "content": text}}).encode() + b"\n"


def extract_user_text(item):
    return item["payload"]["content"]


def stored_zstd(data):
    # Standard Zstandard single-segment frame with one uncompressed, final data block.
    assert len(data) < 256
    return bytes.fromhex("28 b5 2f fd 20") + bytes([len(data)]) + ((len(data) << 3) | 1).to_bytes(3, "little") + data


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def scan(self):
        return archives.scan_archive_metadata(self.root, extract_user_text)

    def test_codex_home_override(self):
        with patch.dict(os.environ, {"CODEX_HOME": str(self.root)}):
            self.assertEqual(archives.default_codex_home(), self.root.resolve())

    def test_nested_archives_and_stable_timestamp_ties(self):
        nest = self.root / "2026"
        nest.mkdir()
        for parent, name, timestamp in [(self.root, "b", 2), (nest, "c", 2), (self.root, "a", 3)]:
            path = parent / (name + ".jsonl")
            path.write_bytes(metadata(name))
            os.utime(path, (timestamp, timestamp))
        rows, warnings = self.scan()
        self.assertEqual(warnings, [])
        self.assertEqual([r["meta"]["id"] for r in rows], ["a", "c", "b"])

    def test_recovers_valid_metadata_from_damaged_log(self):
        (self.root / "recover.jsonl").write_bytes(b"[]\n" + metadata("x") + b"{bad json\n" + message("title"))
        rows, warnings = self.scan()
        self.assertEqual(rows[0]["text"], "title")
        self.assertEqual(rows[0]["meta"]["id"], "x")
        self.assertIn("2 malformed", warnings[0])
        self.assertFalse(archives.archive_inventory_incomplete(warnings))

    def test_truncated_title_does_not_hide_known_cwd(self):
        (self.root / "partial.jsonl").write_bytes(metadata("partial") + b'{"payload":')
        rows, warnings = self.scan()
        self.assertEqual((rows[0]["meta"]["cwd"], rows[0]["text"]), ("/example", ""))
        self.assertTrue(warnings)
        self.assertFalse(archives.archive_inventory_incomplete(warnings))

    def test_unreadable_metadata_marks_inventory_incomplete(self):
        (self.root / "invalid.jsonl").write_bytes(b"bad\n")
        (self.root / "no-cwd.jsonl").write_text('{"type":"session_meta","payload":{"id":"y"}}')
        rows, warnings = self.scan()
        self.assertEqual([r["meta"]["id"] for r in rows], ["y"])
        self.assertTrue(archives.archive_inventory_incomplete(warnings))
        self.assertEqual(len(warnings), 2)

    def test_missing_root_is_distinguished_from_empty(self):
        self.assertEqual(self.scan(), ([], []))
        rows, warnings = archives.scan_archive_metadata(self.root / "missing", extract_user_text)
        self.assertEqual(rows, [])
        self.assertTrue(archives.archive_inventory_incomplete(warnings))

    def test_independent_zstd_frame(self):
        (self.root / "archive.jsonl.zst").write_bytes(stored_zstd(metadata("compressed") + message("title")))
        rows, warnings = self.scan()
        if any("no Zstandard decoder" in item or "Node.js version lacks" in item for item in warnings):
            self.skipTest("runtime has no supported Zstandard reader")
        self.assertEqual(warnings, [])
        self.assertEqual((rows[0]["meta"]["id"], rows[0]["text"]), ("compressed", "title"))

    def test_absent_decoder_and_valid_plain_archive(self):
        (self.root / "archive.jsonl.zst").write_bytes(stored_zstd(metadata("compressed")))
        (self.root / "plain.jsonl").write_bytes(metadata("plain"))
        with patch.object(archives.importlib, "import_module", side_effect=ImportError), patch.object(archives.shutil, "which", return_value=None):
            rows, warnings = self.scan()
        self.assertEqual([row["meta"]["id"] for row in rows], ["plain"])
        self.assertIn("no Zstandard decoder", warnings[0])
        self.assertTrue(archives.archive_inventory_incomplete(warnings))


if __name__ == "__main__":
    unittest.main()

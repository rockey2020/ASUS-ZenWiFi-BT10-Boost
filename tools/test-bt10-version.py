#!/usr/bin/env python3
"""Offline checks for BT10 release numbering and the version passed to make."""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("version", Path(__file__).with_name("bt10-version.py"))
version = importlib.util.module_from_spec(spec)
spec.loader.exec_module(version)


def release(tag, **kwargs):
    return {"tag_name": tag, "draft": False, "prerelease": False,
            "published_at": "2026-12-24T00:00:00Z", **kwargs}


class VersionTests(unittest.TestCase):
    def test_only_official_releases_count(self):
        items = [release("r2026.1"), release("asus-2025.9"), release("asus-2026.1-rc1"),
                 release("asus-2026.2", draft=True), release("asus-2026.3", prerelease=True),
                 release("asus-2026.4", published_at=None)]
        self.assertEqual(version.next_tag(2026, items), "asus-2026.1")
        items.append(release("asus-2026.1"))
        self.assertEqual(version.next_tag(2026, items), "asus-2026.2")
        self.assertEqual(version.next_tag(2027, items), "asus-2027.1")

    def test_largest_number_wins(self):
        items = [release("asus-2026.10"), release("asus-2026.9")]
        self.assertEqual(version.next_tag(2026, items), "asus-2026.11")

    def test_invalid_tag(self):
        for tag in ("r2026.1", "ASUS-2026.1", "asus-2026.0", "asus-2026.01", "asus-2026.1_Boost"):
            with self.assertRaises(ValueError):
                version.number(tag)

    def test_repeated_prepare_and_failed_lookup(self):
        year = version.datetime.datetime.now(version.datetime.timezone.utc).year
        with tempfile.TemporaryDirectory() as tmp:
            pin = Path(tmp) / "VERSION"
            pin.write_text(f"asus-{year}.1\n")
            with patch.object(version, "VERSION", pin), patch.object(version, "github_releases") as api, \
                    patch("sys.argv", ["bt10-version.py", "prepare"]), patch("builtins.print"):
                api.return_value = [release(f"asus-{year}.1")]
                version.main()
                version.main()
                self.assertEqual(pin.read_text(), f"asus-{year}.2\n")
                api.return_value = []
                with self.assertRaises(SystemExit):
                    version.main()
                self.assertEqual(pin.read_text(), f"asus-{year}.2\n")

    def test_build_is_offline_and_pinned(self):
        with tempfile.TemporaryDirectory() as tmp:
            pin = Path(tmp) / "VERSION"
            pin.write_text("asus-2026.1\n")
            with patch.object(version, "VERSION", pin), patch.object(version, "github_releases") as api, \
                    patch("sys.argv", ["bt10-version.py", "extendno"]), patch("builtins.print") as output:
                version.main()
                api.assert_not_called()
                output.assert_called_once_with("39437-sb11413-asus-2026.1")

    def test_current_version_extendno(self):
        tag = version.VERSION.read_text().strip()
        self.assertEqual(tag, "asus-2027.1")
        with patch("sys.argv", ["bt10-version.py", "extendno"]), patch("builtins.print") as output:
            version.main()
            output.assert_called_once_with("39437-sb11413-asus-2027.1")


if __name__ == "__main__":
    unittest.main()

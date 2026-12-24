#!/usr/bin/env python3
"""Offline checks for the two-tree rule sync and firmware version pins."""
from contextlib import ExitStack
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("sync", Path(__file__).with_name("sync-bt10-builtins.py"))
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


class Builtins(unittest.TestCase):
    def test_firmware_version_pins(self):
        header = (sync.SB / "geo/store.h").read_text()
        geo = json.loads((sync.SB / "geo/snapshot.json").read_bytes())
        feeds = json.loads((sync.SB / "feeds/feeds.json").read_bytes())
        for macro, value in [("GEO_BUILTIN", int(geo["month"].replace("-", ""))),
                             ("FEEDS_BUILTIN", feeds["revision"])]:
            self.assertEqual(sync.update_header(header, macro, value), header)
            with self.assertRaises(ValueError):
                sync.update_header(header, macro, value - 1)
            self.assertIn(f"#define {macro} {value+1}\n", sync.update_header(header, macro, value+1))
        for name, item in feeds["files"].items():
            data = (sync.SB / "feeds" / name).read_bytes()
            self.assertEqual(item, {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()})

    def test_failed_rename_restores_both_trees(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("main", "dist", "new"):
                (root/name).mkdir()
                (root/name/"test").write_text(name)
            with self.assertRaises(FileNotFoundError):
                sync.install([(root/"new", root/"dist"), (root/"missing", root/"main")])
            for name in ("main", "dist"):
                self.assertEqual((root/name/"test").read_text(), name)

    def test_catch_up_and_recheck_without_network(self):
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            dist, sb = tmp/"dist", tmp/"main"
            (dist/"feeds/source").mkdir(parents=True)
            (sb/"geo").mkdir(parents=True)
            shutil.copytree(sync.SB/"feeds", sb/"feeds")
            (sb/"geo/store.h").write_text("#define FEEDS_BUILTIN 1\n")
            manifest = (sb/"feeds/feeds.json").read_bytes()
            (dist/"feeds.json").write_bytes(manifest)
            for name, item in json.loads(manifest)["files"].items():
                digest = item["sha256"]
                shutil.copyfile(sb/"feeds"/name, dist/"feeds"/(digest+".srs"))
                if name.startswith("dw-"):
                    shutil.copyfile(sb/"feeds/source"/(name[:-4]+".json.gz"),
                                    dist/"feeds/source"/(digest+".json.gz"))
            stack.enter_context(patch.object(sync, "SB", sb))
            stack.enter_context(patch.object(sync, "compiler", side_effect=AssertionError("unexpected download")))
            # Replace only the network publisher. Run the real offline importer.
            tools = tmp/"tools"
            tools.mkdir()
            (tools/"publish-bt10-rules.py").write_text("")
            stack.enter_context(patch.object(sync, "TOOLS", tools))
            sync.sync(dist, "feeds")
            rev = json.loads(manifest)["revision"]
            self.assertEqual((sb/"geo/store.h").read_text(), f"#define FEEDS_BUILTIN {rev}\n")

            def files():
                return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tmp.rglob("*") if p.is_file()}

            before = files()
            sync.sync(dist, "feeds")
            self.assertEqual(files(), before)
            (tools/"publish-bt10-rules.py").write_text(
                "import sys, pathlib\npathlib.Path(sys.argv[1], 'feeds.json').write_bytes(b'{}')\n")
            before = files()
            with self.assertRaises(KeyError):
                sync.sync(dist, "feeds")
            self.assertEqual(files(), before)


if __name__ == "__main__":
    unittest.main()

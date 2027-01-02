#!/usr/bin/env python3
"""Offline checks for the two-tree rule sync and firmware version pins."""
from contextlib import ExitStack
import ast
import fnmatch
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess as sp
import sys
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

    def test_asus_2027_1_pins_fingerprint_and_extendno(self):
        repo = Path(__file__).resolve().parents[1]
        self.assertEqual((repo / "VERSION").read_text(encoding="utf-8").strip(), "asus-2027.1")
        ext = sp.check_output(
            [sys.executable, str(repo / "tools/bt10-version.py"), "extendno"], text=True
        ).strip()
        self.assertEqual(ext, "39437-sb11413-asus-2027.1")

        header = (sync.SB / "geo/store.h").read_text(encoding="utf-8")
        geo = json.loads((sync.SB / "geo/snapshot.json").read_bytes())
        feeds = json.loads((sync.SB / "feeds/feeds.json").read_bytes())
        geo_macro = int(re.search(r"^#define GEO_BUILTIN (\d+)$", header, re.M).group(1))
        feeds_macro = int(re.search(r"^#define FEEDS_BUILTIN (\d+)$", header, re.M).group(1))
        self.assertEqual(geo_macro, 202701)
        self.assertEqual(geo["month"], "2027-01")
        self.assertEqual(len(list((sync.SB / "geo/rules").glob("*.srs"))), 250)
        self.assertEqual(feeds_macro, 11)
        self.assertEqual(feeds["revision"], 11)

        # Match store.h geo_digest(SB_FEEDS_DIR, NULL) exact byte framing -> UI fingerprint
        h = hashlib.sha256()
        for name in ("dw-proxy", "dw-cn", "dw-cnip", "ls-cn"):
            raw = (sync.SB / "feeds" / f"{name}.srs").read_bytes()
            h.update(name.encode("ascii"))
            h.update(struct.pack("<I", len(raw)))
            h.update(raw)
        self.assertEqual(h.hexdigest()[:12], "5c976569118b")

    def test_c_geo_and_feeds_active_supersede_legacy_jffs(self):
        if not shutil.which("cc"):
            self.skipTest("C compiler unavailable")
        with tempfile.TemporaryDirectory(prefix="bt10_store_c_") as td:
            root = Path(td)
            jffs = root / "jffs/bt10-singbox"
            geo_a = jffs / "geo-a"
            feeds_a = jffs / "feeds-a"
            geo_a.mkdir(parents=True, mode=0o700)
            feeds_a.mkdir(parents=True, mode=0o700)
            jffs.chmod(0o700)
            geo_a.chmod(0o700)
            feeds_a.chmod(0o700)

            for p in (sync.SB / "geo/rules").glob("*.srs"):
                shutil.copyfile(p, geo_a / p.name)
            for name in ("dw-proxy.srs", "dw-cn.srs", "dw-cnip.srs", "ls-cn.srs"):
                raw = (sync.SB / "feeds" / name).read_bytes()
                if name == "dw-cn.srs":
                    # Distinct valid-size bytes so slot digest differs from builtin 5c976569118b
                    raw = raw[:-1] + bytes([raw[-1] ^ 0x5A])
                (feeds_a / name).write_bytes(raw)

            harness = root / "harness.c"
            harness.write_text(
                """
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "geo/store.h"

static void write_geo_marker(int version, int slot) {
    struct geo_marker m = { .version = version, .slot = slot };
    assert(geo_digest(geo_slot(slot), &m, m.digest) == 1);
    assert(geo_publish(GEO_MARKER, &m, sizeof(m)) == 1);
    assert(chmod(GEO_MARKER, 0600) == 0);
}

static void write_feeds_marker(int version, int slot) {
    struct geo_marker m = { .version = version, .slot = slot };
    assert(geo_digest(feeds_slot(slot), NULL, m.digest) == 1);
    assert(geo_publish(FEEDS_MARKER, &m, sizeof(m)) == 1);
    assert(chmod(FEEDS_MARKER, 0600) == 0);
}

int main(void) {
    struct geo_marker m;
    char fv[13];

    assert(GEO_BUILTIN == 202701);
    assert(FEEDS_BUILTIN == 11);

    /* Legacy JFFS 202612 and equal 202701 must automatically switch to builtin 202701 */
    write_geo_marker(202612, 0);
    m = geo_active(1);
    assert(m.version == 202701 && m.slot == -1);

    write_geo_marker(202701, 0);
    m = geo_active(1);
    assert(m.version == 202701 && m.slot == -1);

    /* Valid newer JFFS 202702 remains active */
    write_geo_marker(202702, 0);
    m = geo_active(1);
    assert(m.version == 202702 && m.slot == 0);

    /* Legacy JFFS rev 9, rev 10, and equal rev 11 must switch to builtin rev 11 (5c976569118b) */
    int legacy_revs[3] = { 9, 10, 11 };
    for (int i = 0; i < 3; i++) {
        write_feeds_marker(legacy_revs[i], 0);
        m = feeds_active(1);
        feeds_version(fv, m);
        assert(m.version == 11 && m.slot == -1);
        assert(strcmp(fv, "5c976569118b") == 0);
    }

    /* Valid newer JFFS rev 12 remains active with distinct slot fingerprint */
    write_feeds_marker(12, 0);
    m = feeds_active(1);
    feeds_version(fv, m);
    assert(m.version == 12 && m.slot == 0);
    assert(strcmp(fv, "5c976569118b") != 0);

    puts("PASS C geo_active/feeds_active 202701 & rev 11 supersede legacy JFFS markers");
    return 0;
}
""",
                encoding="utf-8",
            )
            exe = root / "harness"
            sp.run(
                [
                    "cc", "-std=gnu99", "-Wall", "-Wextra", "-Werror", "-O2",
                    f'-DSB_ROOT="{root}"',
                    f'-DSB_GEO_DIR="{sync.SB / "geo/rules"}"',
                    f'-DSB_FEEDS_DIR="{sync.SB / "feeds"}"',
                    "-I", str(sync.SB),
                    str(harness), "-lcrypto", "-o", str(exe),
                ],
                check=True,
            )
            out = sp.check_output([str(exe)], text=True).strip()
            self.assertIn("PASS C geo_active/feeds_active", out)

    def test_fast_build_geo_coverage_invalidation_and_gate(self):
        repo = Path(__file__).resolve().parents[1]
        fb_txt = (repo / "tools/bt10-fast-build.sh").read_text(encoding="utf-8")

        def extract_literal(name):
            m = re.search(rf"^{name} = (\{{.*?^\}}|\(.*?^\))", fb_txt, re.M | re.S)
            self.assertIsNotNone(m, f"Missing {name} in tools/bt10-fast-build.sh")
            return ast.literal_eval(m.group(1))

        covered_exact = extract_literal("COVERED_EXACT")
        covered_globs = extract_literal("COVERED_GLOBS")
        non_runtime_exact = extract_literal("NON_RUNTIME_EXACT")

        for req in ("singbox/geo/install.sh", "singbox/geo/stage.py", "singbox/geo/NOTICE.txt",
                    "singbox/geo/SHA256SUMS", "singbox/geo/snapshot.json", "singbox/geo/CC-BY-4.0.txt"):
            self.assertIn(req, covered_exact)
        self.assertIn("singbox/geo/rules/*.srs", covered_globs)
        for req in ("singbox/geo/rebuild.py", "singbox/geo/sync.py", "singbox/geo/verify.py",
                    "singbox/geo/SOURCES.md", "singbox/geo/.gitattributes"):
            self.assertIn(req, non_runtime_exact)

        # Every file currently under singbox/geo/ must be covered
        geo_root = sync.SB / "geo"
        for p in sorted(geo_root.rglob("*")):
            if not p.is_file():
                continue
            rel = "singbox/geo/" + p.relative_to(geo_root).as_posix()
            ok = (
                rel in non_runtime_exact
                or rel in covered_exact
                or any(rel.count("/") == g.count("/") and fnmatch.fnmatch(rel, g) for g in covered_globs)
            )
            self.assertTrue(ok, f"Uncovered singbox/geo file in bt10-fast-build.sh: {rel}")

        # Verify SB_HDRS_SHA and invalidation targets cover all 11 geo files & 5 binary groups
        hdr_block = fb_txt[fb_txt.index("SB_HDRS_SHA=$("):fb_txt.index("ccache -z >/dev/null")]
        for f in ("store.h", "job.h", "regions.h", "cdn.h", "feeds.h", "fetch.h",
                  "convert.h", "update.c", "feeds.c", "fetch.c", "convert.c"):
            self.assertIn(f"singbox/geo/{f}", hdr_block)
        for target in (
            "$SDK_ROUTER/httpd/bt10_singbox_config.o",
            "$SDK_ROUTER/httpd/web.o",
            "$SDK_ROUTER/httpd/httpd.o",
            "$SDK_ROUTER/httpd/httpd",
            "$SDK_ROUTER/rc/bt10_singbox_config.o",
            "$SDK_ROUTER/rc/bt10_singbox.o",
            "$SDK_ROUTER/rc/bt10-core",
            "$SDK_ROUTER/rc/bt10-geo-update",
            "$SDK_ROUTER/rc/rc",
        ):
            self.assertIn(target, hdr_block)

        # Verify Phase 3 geo install & Phase 5 GEO_BUILTIN unpack gate
        self.assertIn('rm -rf "$STAGE_ROOTFS/usr/share/sing-box/geo"', fb_txt)
        self.assertIn('sh "$SRC_SNAP/asuswrt/release/src/router/singbox/geo/install.sh" "$STAGE_ROOTFS" >/dev/null', fb_txt)
        self.assertIn('GEO_BUILTIN=$(sed -n', fb_txt)
        self.assertIn('stage_mod.stage(staged, codes)', fb_txt)


if __name__ == "__main__":
    unittest.main()

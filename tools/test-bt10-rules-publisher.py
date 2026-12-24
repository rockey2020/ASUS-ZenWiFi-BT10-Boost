#!/usr/bin/env python3
"""Offline tests for the BT10 rules branch publisher and CDN verifier."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import datetime as dt
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch
from urllib.error import HTTPError
import zlib


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rules = load_script("publish-bt10-rules")
cdn = load_script("verify-bt10-rules-cdn")
CSV = b"0.0.0.0,255.255.255.255,US\n::,ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff,CN\n"


def srs(kind, data):
    return b"SRS\x02" + zlib.compress(bytes([1, 0, kind]) + data)


def metadata(name, data):
    return dict(state="uploaded", name=name, size=len(data),
                browser_download_url=rules.DW_RELEASE + name,
                digest="sha256:" + hashlib.sha256(data).hexdigest())


def response(url=rules.DW_API):
    data = io.BytesIO(b"ok")
    data.url, data.status = url, 200
    return data


def failure(code, headers=None, body=b""):
    return HTTPError(rules.DW_API, code, "error", headers or {}, io.BytesIO(body))


class Downloads(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(rules.os.environ, GH_TOKEN="test-secret"))
        self.opener = stack.enter_context(patch.object(rules, "build_opener"))
        self.open = self.opener.return_value.open
        self.sleep = stack.enter_context(patch.object(rules.time, "sleep"))
        self.log = stack.enter_context(redirect_stderr(io.StringIO()))

    def test_only_fixed_api_requests_receive_token(self):
        for url in (rules.DW_API, rules.LS_API, rules.DW_RAW + "cn.srs", rules.LS_RAW,
                    rules.DB_INDEX, rules.DB_ARCHIVE.format("2026-12"),
                    "https://api.github.com.invalid/", "https://api.github.com/other"):
            self.open.return_value = response(url)
            self.assertEqual(rules.download(url, 2), b"ok")
            req = self.open.call_args.args[0]
            expected = "Bearer test-secret" if url in (rules.DW_API, rules.LS_API) else None
            self.assertEqual(req.get_header("Authorization"), expected)
            self.assertNotIn("Authorization", req.headers)  # Never forward on redirect.
        self.opener.assert_called_with(rules.NoRedirect)
        del rules.os.environ["GH_TOKEN"]
        self.open.return_value = response()
        rules.download(rules.DW_API, 2)
        self.assertFalse(self.open.call_args.args[0].has_header("Authorization"))

    def test_rate_limit_reset_and_retry_after(self):
        self.open.side_effect = [
            failure(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1010"}),
            failure(429, {"Retry-After": "7"}), response()]
        with patch.object(rules.time, "time", return_value=1000):
            self.assertEqual(rules.download(rules.DW_API, 2), b"ok")
        self.assertEqual(self.sleep.call_args_list, [call(11), call(7)])
        self.assertNotIn("test-secret", self.log.getvalue())

    def test_secondary_limit_and_retry_ceiling(self):
        self.open.side_effect = [failure(403, body=b'{"message":"Secondary rate limit"}'),
                                 failure(429, {"Retry-After": "2"}), failure(429, {"Retry-After": "1"})]
        with self.assertRaises(HTTPError):
            rules.download(rules.DW_API, 2)
        self.assertEqual(self.sleep.call_args_list, [call(60), call(2)])
        self.assertEqual(self.open.call_count, 3)

    def test_no_early_retry_when_delay_exceeds_budget(self):
        self.open.side_effect = [failure(429, {"Retry-After": "70"}),
                                 failure(429, {"Retry-After": "51"})]
        with self.assertRaises(HTTPError):
            rules.download(rules.DW_API, 2)
        self.sleep.assert_called_once_with(70)

    def test_do_not_retry_other_errors(self):
        for url, error in [(rules.DW_API, failure(403, body=b"Access denied")),
                           (rules.DW_API, failure(302, {"Location": rules.LS_RAW})),
                           (rules.DW_API, failure(401)), (rules.LS_RAW, failure(429)),
                           (rules.DW_API, failure(403, {"X-RateLimit-Remaining": "0"}))]:
            self.open.side_effect = error
            with self.assertRaises(HTTPError):
                rules.download(url, 2)
        self.sleep.assert_not_called()


class Publisher(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sources = {}
        self.month = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")
        self.database(self.month)
        self.release = dict(tag_name=rules.DW_TAG, draft=False, prerelease=False, assets=[])
        for name in rules.DW_FILES:
            blob = srs(rules.SELECTORS["dw-" + name], name.encode())
            self.sources[rules.DW_RAW + name] = blob
            self.release["assets"].append(metadata(name, blob))
        for name in ("cn.json", "cnip.json", "proxy.json"):
            field = "ip_cidr" if name == "cnip.json" else "domain"
            blob = json.dumps({"version": 5, "rules": [{field: [name]}]}).encode()
            self.sources[rules.DW_RAW + name] = blob
            self.release["assets"].append(metadata(name, blob))
        ls = self.sources[rules.LS_RAW] = srs(6, b"Loyalsoldier")
        sha = hashlib.sha1(b"blob %d\0" % len(ls) + ls).hexdigest()
        self.ls = dict(type="file", path="srs/cn.srs", download_url=rules.LS_RAW,
                       size=len(ls), sha=sha)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(rules, "MIN_ROWS", 1))
        stack.enter_context(patch.object(rules, "firmware_regions", return_value={b"US", b"CN"}))
        stack.enter_context(redirect_stdout(io.StringIO()))

    def database(self, month, data=CSV, mtime=1):
        url = rules.DB_ARCHIVE.format(month)
        self.sources[url] = gzip.compress(data, mtime=mtime)
        checksum = hashlib.sha1(data).hexdigest()
        self.sources[rules.DB_INDEX] = (
            f'<dl><dd>CSV</dd><dt>SHA1SUM</dt><dd class="small">{checksum}</dd></dl>'
            f'<a href="{url}">Download</a><dl><dd>MMDB</dd></dl>').encode()
        return url

    def fetch(self, url, maximum):
        # An unexpected (e.g. attacker-supplied) URL fails the test.
        self.sources[rules.DW_API] = json.dumps(self.release).encode()
        self.sources[rules.LS_API] = json.dumps(self.ls).encode()
        self.assertIn(url, self.sources)
        data = self.sources[url]
        self.assertLessEqual(len(data), maximum)
        return data

    def snapshot(self):
        return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.root.rglob("*")
                if p.is_file()}

    def check_cdn(self, stale_reads=0, damaged=None, expected_status=0):
        self.assertEqual(rules.main([str(self.root)], self.fetch), 0)
        files = {cdn.CDN + path.relative_to(self.root).as_posix(): path.read_bytes()
                 for path in self.root.rglob("*") if path.is_file() and path.parent.name != "source"}
        requests = []

        def fetch(url, limit):
            requests.append(url)
            if url == cdn.PURGE + "feeds.json":
                return b'{"status":"finished"}'
            data = files[url]
            if url == cdn.CDN + "feeds.json" and requests.count(url) <= stale_reads:
                return b'{"revision":1}'
            if damaged and url.endswith(damaged):
                return bytes(len(data))  # Same size, wrong digest.
            return data

        with patch.object(cdn, "fetch", fetch), patch.object(cdn.time, "sleep"), \
                redirect_stderr(io.StringIO()) as errors:
            status = cdn.main([str(self.root), "dbip", "feeds"])
        self.assertEqual(status, expected_status, errors.getvalue())
        return files, requests, errors.getvalue()

    def test_current_cdn_needs_no_purge(self):
        files, requests, _ = self.check_cdn()
        self.assertCountEqual(requests, files.keys())

    def test_cdn_retries_a_missing_new_object_once(self):
        rules.update_dbip(self.root, self.fetch, self.month)
        blob = self.sources[rules.DB_ARCHIVE.format(self.month)]
        manifest = (self.root / "dbip.json").read_bytes()
        with patch.object(cdn, "fetch", side_effect=[failure(404), blob, manifest]) as fetch, \
                patch.object(cdn.time, "sleep") as sleep:
            cdn.verify(self.root, "dbip")
        sleep.assert_called_once()
        self.assertEqual(fetch.call_args_list[0], fetch.call_args_list[1])
        self.assertEqual(fetch.call_args_list[-1].args[0], cdn.CDN + "dbip.json")

    def test_invalid_cdn_manifest_rejected_before_download(self):
        rules.update_feeds(self.root, self.fetch)
        path = self.root / "feeds.json"
        info = rules.read_manifest(path)
        first = next(iter(info["files"].values()))
        with patch.object(cdn, "fetch") as fetch:
            for size in (True, 2 * rules.MIB + 1):
                with patch.dict(first, size=size):
                    path.write_text(json.dumps(info))
                with self.assertRaisesRegex(ValueError, "metadata"):
                    cdn.verify(self.root, "feeds")
            del info["files"]["ls-cn.srs"]
            path.write_text(json.dumps(info))
            with self.assertRaisesRegex(ValueError, "rule files"):
                cdn.verify(self.root, "feeds")
            fetch.assert_not_called()

    def test_stale_cdn_refreshes_only_manifest_and_rechecks_original_url(self):
        files, requests, _ = self.check_cdn(stale_reads=1)
        url = cdn.CDN + "feeds.json"
        self.assertCountEqual(requests, [*files, cdn.PURGE + "feeds.json", url])
        self.assertEqual(requests[-3:], [url, cdn.PURGE + "feeds.json", url])

    def test_purge_acknowledgement_does_not_prove_freshness(self):
        _, requests, errors = self.check_cdn(stale_reads=100, expected_status=1)
        self.assertIn("still differs", errors)
        self.assertEqual(requests.count(cdn.PURGE + "feeds.json"), 1)

    def test_corrupt_cdn_object_blocks_purge(self):
        for suffix in (".srs", ".csv.gz"):
            with self.subTest(suffix=suffix):
                _, requests, errors = self.check_cdn(damaged=suffix, expected_status=1)
                self.assertIn("SHA-256 mismatch", errors)
                group = "feeds" if suffix == ".srs" else "dbip"
                self.assertNotIn(cdn.CDN + group + ".json", requests)
                self.assertFalse(any(url.startswith(cdn.PURGE) for url in requests))

    def test_initial_and_unchanged(self):
        self.assertEqual(rules.main([str(self.root)], self.fetch), 0)
        db = rules.read_manifest(self.root / "dbip.json")
        self.assertEqual(set(db), {"month", "size", "sha256", "csv_sha1"})
        self.assertEqual(db["csv_sha1"], hashlib.sha1(CSV).hexdigest())
        feeds = rules.read_manifest(self.root / "feeds.json")
        self.assertEqual(set(feeds), {"revision", "files"})
        self.assertEqual(feeds["revision"], 2)
        self.assertEqual(set(feeds["files"]), set(rules.SELECTORS))
        for name, item in feeds["files"].items():
            if name.startswith("dw-"):
                path = self.root / "feeds/source" / (item["sha256"] + ".json.gz")
                url = rules.DW_RAW + name[3:-4] + ".json"
                self.assertEqual(gzip.decompress(path.read_bytes()), self.sources[url])
            blob = (self.root / "feeds" / (item["sha256"] + ".srs")).read_bytes()
            self.assertEqual(item, dict(sha256=rules.sha256(blob), size=len(blob)))
        old = self.snapshot()
        with patch.object(rules, "replace", side_effect=AssertionError("unexpected write")):
            self.assertFalse(rules.update_dbip(self.root, self.fail))
            self.assertFalse(rules.update_feeds(self.root, self.fetch))
        self.assertEqual(self.snapshot(), old)

    def test_dbip_rejects_wrong_source_month_and_checksum(self):
        url = self.database("2026-02")
        page = self.sources[rules.DB_INDEX]
        for bad in (page.replace(b"download.db-ip.com", b"bad.invalid"),
                    page.replace(b"2026-02", b"2026-01"), page + page,
                    page.replace(hashlib.sha1(CSV).hexdigest().encode(), b"0" * 40)):
            self.sources[rules.DB_INDEX] = bad
            with self.assertRaises(ValueError):
                rules.update_dbip(self.root, self.fetch, "2026-02")
        self.sources[rules.DB_INDEX] = page
        self.sources[url] += gzip.compress(CSV)
        with self.assertRaises(ValueError):
            rules.update_dbip(self.root, self.fetch, "2026-02")
        self.assertEqual(self.snapshot(), {})

    def test_dbip_rejects_gap_unknown_country_and_incomplete_coverage(self):
        for bad in (CSV.replace(b"0.0.0.0", b"0.0.0.1"), CSV.replace(b"US", b"XX"),
                    CSV.replace(b"CN", b"US"), CSV.splitlines()[0]):
            self.database("2026-02", bad)
            with self.assertRaises(ValueError):
                rules.update_dbip(self.root, self.fetch, "2026-02")
        self.assertEqual(self.snapshot(), {})

    def test_dbip_history_and_no_rollback(self):
        for i in range(1, 4):
            month = f"2026-0{i}"
            self.database(month, mtime=i)
            self.assertTrue(rules.update_dbip(self.root, self.fetch, month))
        with self.assertRaises(ValueError):
            rules.update_dbip(self.root, self.fetch, "2026-02")
        previous = rules.read_manifest(self.root / "dbip/history.json")["previous"]
        self.assertEqual([x["month"] for x in previous], ["2026-02"])
        self.assertEqual(len(list(self.root.glob("dbip/*.csv.gz"))), 2)
        self.assertTrue((self.root / "dbip" / (previous[0]["sha256"] + ".csv.gz")).exists())

    def test_feeds_rejects_bad_release_metadata_or_blob(self):
        assets = self.release["assets"]
        for changes in [dict(draft=True), dict(prerelease=True), dict(tag_name="bad"),
                        dict(assets=assets[:-1]), dict(assets=assets + assets[:1])]:
            with patch.dict(self.release, changes), self.assertRaises(ValueError):
                rules.update_feeds(self.root, self.fetch)
        for obj, changes in [(assets[0], dict(browser_download_url="https://bad.invalid")),
                             (assets[1], dict(digest="sha256:" + "0" * 64)),
                             (assets[2], dict(size=500)),
                             (assets[3], dict(digest="sha256:" + "0" * 64)),
                             (self.ls, dict(sha="0" * 40)),
                             (self.ls, dict(download_url="https://bad.invalid"))]:
            with patch.dict(obj, changes), self.assertRaises(ValueError):
                rules.update_feeds(self.root, self.fetch)
        self.assertEqual(self.snapshot(), {})

    def change_cn(self, blob):
        self.release["assets"][0] = metadata("cn.srs", blob)
        self.sources[rules.DW_RAW + "cn.srs"] = blob

    def test_corrupt_source_blocks_publish(self):
        rules.update_feeds(self.root, self.fetch)
        source = next(self.root.glob("feeds/source/*.json.gz"))
        source.write_bytes(gzip.compress(b"bad source"))
        old = self.snapshot()
        with self.assertRaises(ValueError):
            rules.update_feeds(self.root, self.fetch)
        self.assertEqual(self.snapshot(), old)

    def test_bad_srs_or_last_asset_keeps_whole_old_set(self):
        rules.update_feeds(self.root, self.fetch)
        old = self.snapshot()
        for bad in [srs(6, b"wrong type"), srs(2, b"junk") + b"extra", srs(2, b"short")[:-1],
                    srs(2, bytes(4 * rules.MIB))]:
            self.change_cn(bad)
            with self.assertRaises(ValueError):
                rules.update_feeds(self.root, self.fetch)
        self.change_cn(srs(2, b"updated"))
        self.ls["sha"] = "1" * 40
        with self.assertRaises(ValueError):
            rules.update_feeds(self.root, self.fetch)
        self.assertEqual(self.snapshot(), old)

    def test_only_one_asset_changes_and_cached_manifests_still_work(self):
        rules.update_feeds(self.root, self.fetch)
        original = rules.read_manifest(self.root / "feeds.json")
        for revision in range(3, 13):
            self.change_cn(srs(2, f"change {revision}".encode()))
            self.assertTrue(rules.update_feeds(self.root, self.fetch))
            current = rules.read_manifest(self.root / "feeds.json")
            self.assertEqual(current["revision"], revision)
            changed = [k for k, v in current["files"].items() if v != original["files"][k]]
            self.assertEqual(changed, ["dw-cn.srs"])
        previous = rules.read_manifest(self.root / "feeds/history.json")["previous"]
        self.assertEqual([x["revision"] for x in previous], list(range(11, 3, -1)))
        self.assertEqual(len(list(self.root.glob("feeds/*.srs"))), 12)
        self.assertEqual(len(list(self.root.glob("feeds/source/*.json.gz"))), 11)
        for snapshot in previous:
            for name, item in snapshot["files"].items():
                if name.startswith("dw-"):
                    source = self.root / "feeds/source" / (item["sha256"] + ".json.gz")
                    self.assertTrue(source.exists())
                path = self.root / "feeds" / (item["sha256"] + ".srs")
                self.assertEqual(rules.sha256(path.read_bytes()), item["sha256"])

    def test_collections_are_independent(self):
        with redirect_stderr(io.StringIO()):
            with patch.dict(self.sources, {rules.DB_INDEX: b"upstream failed"}):
                self.assertEqual(rules.main([str(self.root)], self.fetch), 1)
            self.assertTrue((self.root / "feeds.json").exists())
            self.assertFalse((self.root / "dbip.json").exists())
            with patch.dict(self.release, dict(draft=True)):
                self.assertEqual(rules.main([str(self.root)], self.fetch), 1)
            self.assertTrue((self.root / "dbip.json").exists())


if __name__ == "__main__":
    unittest.main()

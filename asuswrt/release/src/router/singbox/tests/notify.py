#!/usr/bin/env python3
"""Run notify.py /path/to/sing-box [staged-www] to inject rc failures after HTTP saves."""
import json
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import expect

from ui import HERE, UUID, run


def adapter():
    # Keep both sides of the CGI response contract in the browser test.
    web = (HERE.parents[1] / "httpd/web.c").read_text()
    start = web.index("static char *sb_reply;")
    end = web.index("\n}", web.index("static void sb_output(", start)) + 2
    return r'''
#include "config.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static int is_routing_enabled(void) { return 1; }
static int nvram_match(char *k, char *v) { return 0; }
static char *nvram_safe_get(char *k) { return "192.168.50.1"; }
static int nvram_get_int(char *k) { return !strcmp(k,"http_lanport") ? 8080 : 8443; }
static int f_read(char *k, void *p, size_t n) { return 0; }
static const char *event = "0";
static int notify_rc(const char *cmd) {
    event = cmd;
    return !access(SB_ROOT "/fail", F_OK);
}
''' + web[start:end] + r'''
int main(int argc, char **argv) {
    if (argc != 2) return 1;
    int len = strcmp(argv[1],"get") ? strlen(argv[1]) : 0;
    FILE *stream = fmemopen(argv[1], len+1, "r");
    if (!stream) return 1;
    sb_input("singbox.cgi",stream,len,NULL);
    fclose(stream);
    puts(event);
    sb_output("singbox.cgi",stdout);
    return 0;
}
'''


def episode(page, profile, post, load, share, edit, calls):
    root = profile.parents[2]
    servers = profile.with_name("servers.json")
    fail = root / "fail"
    sb = lambda name: page.locator("#sb-" + name)

    def submit(button, key, revision, confirm=False):
        with page.expect_response(lambda r: r.request.method == "POST") as response:
            sb(button).click()
            if confirm:
                sb("decision-accept").click()
        result = response.value.json()
        assert result[key] == revision and result["ok"] == (not fail.exists())
        if fail.exists():
            assert result["saved"] and result["error"] == "Saved, service notification failed"
            expect(sb("srv-message" if key == "srv_revision" else "message")).to_contain_text("配置已保存，但服务通知失败")
        expect(sb("srv-new" if key == "srv_revision" else "save")).to_be_enabled()
        return result

    def direct(body, expected="0"):
        event, reply = subprocess.check_output([root / "cli", json.dumps(body)], text=True).split("\n", 1)
        assert event == expected, (event, body)
        return json.loads(reply)

    def retry(file, action, key, event):
        before = file.stat().st_ino, file.read_bytes()
        payload = dict(action=action, **{key:1})
        assert direct(payload, event)["saved"]
        for invalid in (dict(action=action), dict(payload, id=1), dict(payload, enabled=True),
                        dict(payload, **{key:2}), dict(payload, **{key:True})):
            result = direct(invalid)
            assert not result["ok"] and "saved" not in result
        button = action.replace("_", "-")
        submit(button, key, 1)
        assert calls[-1] == payload
        fail.unlink()
        submit(button, key, 1)
        expect(sb(button)).not_to_be_attached()
        assert calls[-1] == payload and before == (file.stat().st_ino, file.read_bytes())

    load(f"vless://{UUID}@node.example.org:443?security=tls#test")
    sb("enable").check()
    sb("srv-tab").click()
    sb("srv-new").click()
    sb("srv-name").fill("家庭入口")
    sb("srv-enable").check()
    fail.touch()
    assert submit("srv-save", "srv_revision", 1)["id"] == 1
    expect(sb("srv-form")).to_be_hidden()
    expect(sb("srv-list").locator(".sb-node")).to_have_count(1)
    retry(servers, "srv_notify", "srv_revision", "restart_sbserver")
    assert not profile.exists()
    print("PASS saved server warning and revision-only retries without credential rotation or client save")

    sb("srv-list").locator('[data-action="edit"]').click()
    sb("srv-name").fill("未提交")
    sb("client-tab").click()
    expect(sb("secret")).to_have_value(UUID)
    fail.touch()
    assert submit("save", "revision", 1)["id"] == 1
    expect(sb("form")).to_be_hidden()
    expect(sb("nodes").locator(".sb-node")).to_have_count(1)
    expect(sb("secret")).to_have_value("")
    retry(profile, "notify", "revision", "restart_singbox")
    sb("srv-tab").click()
    expect(sb("srv-name")).to_have_value("未提交")
    sb("srv-cancel").click()
    print("PASS saved node warning, single node, cleared secret and independent server draft")

    fail.touch()
    submit("srv-stop", "srv_revision", 2, confirm=True)
    assert direct(dict(action="srv_notify", srv_revision=2), "stop_sbserver")["saved"]
    fail.unlink()
    submit("srv-notify", "srv_revision", 2)
    assert calls[-1] == dict(action="srv_notify", srv_revision=2)
    sb("client-tab").click()
    edit(1)
    sb("tag").fill("未保存的节点")
    fail.touch()
    submit("toggle", "revision", 2)
    assert direct(dict(action="notify", revision=2), "stop_singbox")["saved"]
    fail.unlink()
    submit("notify", "revision", 2)
    assert calls[-1] == dict(action="notify", revision=2)
    expect(sb("tag")).to_have_value("未保存的节点")
    assert post("check", revision=2)["outbound"]["tag"] == "未保存的节点"
    assert json.loads(profile.read_bytes())["revision"] == json.loads(servers.read_bytes())["revision"] == 2
    print("PASS stop retries preserve node draft, independent versions and disabled service state")


def poll_failure(page, profile, post, load, share, edit, calls):
    """A successful status refresh must not discard an outstanding service retry."""
    sb = lambda name: page.locator("#sb-" + name)
    fail = profile.parents[2] / "fail"
    load(f"vless://{UUID}@node.example.org:443?security=tls#test")
    sb("enable").check()
    fail.touch()
    lost = []

    def fail_once(route):
        if route.request.method == "GET" and not lost and profile.exists():
            lost.append(True)
            route.fulfill(status=503, json={"ok": False, "error": "read unavailable"})
        else:
            route.fallback()

    page.route("**/singbox.cgi", fail_once)
    sb("save").click()
    expect(sb("message")).to_contain_text("配置已保存，但服务通知失败")
    assert lost == [True]
    expect(sb("notify")).to_be_visible()
    expect(sb("retry")).to_be_visible()
    before = profile.read_bytes()
    expect(sb("nodes").locator(".sb-node")).to_have_count(1, timeout=9000)
    expect(sb("retry")).to_be_hidden()
    expect(sb("notify")).to_be_visible()
    assert len(calls) == 1 and before == profile.read_bytes()
    fail.unlink()
    sb("notify").click()
    expect(sb("notify")).not_to_be_attached()
    assert calls[-1] == dict(action="notify", revision=1)
    print("PASS saved revision survives notification and status read failures")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "dispatch.c"
        source.write_text(adapter())
        run(episode, source)
        run(poll_failure, source)

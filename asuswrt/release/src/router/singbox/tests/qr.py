#!/usr/bin/env python3
"""Test local browser QR I/O. Optional argument is a staged sbqr.js."""
from pathlib import Path
import base64
import io
import random
import shutil
import sys
from urllib.parse import quote, urlencode

from playwright.sync_api import sync_playwright

QR = Path(__file__).resolve().parents[1] / "qr"
SCRIPT = Path(sys.argv[1]).resolve(strict=True) if len(sys.argv) > 1 else QR / "sbqr.js"
SAMPLE = "trojan://p%40ss%3A%26@proxy.example.org:443?security=tls&sni=origin.example.org#东京 🌙"


def cross_test(page):
    """Optional independent encoder and scanner with UTF-8 ECI."""
    try:
        import segno
        import zxingcpp
        from PIL import Image
    except ImportError:
        print("SKIP independent readers (requires segno, zxing-cpp and Pillow)")
        return
    def read_image(qr, scale):
        holder = io.BytesIO()
        qr.save(holder, kind="png", scale=scale)
        return page.evaluate("""data => SBQR.file(new Blob([
            Uint8Array.from(atob(data), c => c.charCodeAt(0))
        ], {type:'image/png'}))""", base64.b64encode(holder.getvalue()).decode())

    assert read_image(segno.make_qr(SAMPLE, mode="byte", encoding="utf-8", eci=True), 6) == SAMPLE
    # This synthetic Shadowrocket link produces a valid QR the finder misses
    # at its original orientation. Import must preserve all 3rd-party fields.
    server = b":4c75bd54-b40d-4e8c-a2bf-629a09202109@node.example.org:443"
    shadowrocket = ("vless://" + base64.b64encode(server).decode().rstrip("=") +
                    "?path=/http-upgrade&remarks=%E6%96%B0%E5%8A%A0%E5%9D%A1&obfs=httpupgrade"
                    "&tls=1&tfo=1&h2=1&udp=1&mux=1&fingerprint=Chrome140")
    assert read_image(segno.make_qr(shadowrocket, error="M"), 8) == shadowrocket
    print("PASS independently encoded Shadowrocket VLESS QR with orientation retry")
    png = page.evaluate("""text => {
        const c = document.createElement("canvas");
        SBQR.draw(c, text);
        return c.toDataURL().split(",")[1];
    }""", SAMPLE)
    data = Image.open(io.BytesIO(base64.b64decode(png)))
    assert zxingcpp.read_barcode(data).bytes == SAMPLE.encode()
    print("PASS independent Segno ECI 26 input and ZXing-C++ output")


def pinned_samples():
    # Reproducible synthetic credentials whose original best-mask symbols
    # confused our QR finder. No real server details are present.
    for seed in (4, 48, 56, 129, 133, 147):
        rng = random.Random(seed)
        token = base64.urlsafe_b64encode(rng.randbytes(32)).decode().rstrip("=")
        params = dict(security="tls", insecure="0", sni="home.example.net",
                      pinSHA256=rng.randbytes(32).hex(":").upper(),
                      bt10spki=base64.b64encode(rng.randbytes(32)).decode(), alpn="h3")
        yield "hysteria2://" + token + "@home.example.net:12443/?" + urlencode(params) + "#" + quote("随身手机")


def test(page):
    requests = []
    page.on("request", lambda req: requests.append(req.url))
    page.set_content('<canvas id="qr"></canvas>')
    page.add_script_tag(path=SCRIPT)
    page.evaluate("""async sample => {
        const check = (fail, message) => {if (!fail) throw new Error(message);};
        const c = document.querySelector("canvas");
        const image = (canvas, mime = "image/png") => new Promise(resolve =>
            canvas.toBlob(blob => resolve(new File([blob], "sample", {type:mime})), mime, .91));
        const reject = async f => {
            try { await SBQR.file(f); }
            catch (err) {
                check(err instanceof Error && !err.message.includes("proxy.example.org"), "Bad error");
                return;
            }
            throw new Error("Accepted invalid file");
        };
        for (const mime of ["image/png", "image/jpeg", "image/webp"]) {
            SBQR.draw(c, sample);
            const text = await SBQR.file(await image(c, mime));
            check(text === sample, mime + " failed round trip");
        }
        for (const length of [300, 650, 997, 1700, 2331, 2332, 2953]) {
            const payload = "vmess://" + "A".repeat(length - 8);
            SBQR.draw(c, payload);
            check(await SBQR.file(await image(c)) === payload, "Wrong long payload " + length);
        }
        let oversized = false;
        try { SBQR.draw(c, "月".repeat(985)); } catch (err) {oversized = true;}
        check(oversized && c.width === 1, "Oversized UTF-8 or stale canvas");
        await reject(await image(c));
        await reject(new Blob(["<svg xmlns='http://www.w3.org/2000/svg'></svg>"], {type:"image/png"}));
        await reject(new Blob([new Uint8Array(8 * 1024 * 1024 + 1)]));
        SBQR.draw(c, sample);
        const file = await image(c);
        await reject(new File([file], "other", {type:"image/webp"}));
        const buf = await file.arrayBuffer();
        new DataView(buf).setUint32(16, 24000);
        await reject(new Blob([buf], {type:"image/png"}));

        const shot = document.createElement("canvas");
        shot.width = 1080;
        shot.height = 1920;
        const ctx = shot.getContext("2d");
        ctx.fillStyle = "#182631";
        ctx.fillRect(0, 0, shot.width, shot.height);
        ctx.drawImage(c, 280, 520, 520, 520);
        check(await SBQR.file(await image(shot)) === sample, "QR inside screenshot");

        check(!("frame" in SBQR), "Unexpected video decoder");
    }""", SAMPLE)
    print("PASS UTF-8, long payloads, PNG/JPEG/WebP, screenshots, invalid inputs")
    for sample in pinned_samples():
        assert page.evaluate("""async text => {
            const c = document.querySelector("canvas");
            SBQR.draw(c, text);
            return SBQR.file(await new Promise(resolve => c.toBlob(resolve)));
        }""", sample) == sample
    print("PASS six pinned credential QR patterns that require alternate masks")
    cross_test(page)
    assert all(url.startswith("blob:") for url in requests), "Unexpected QR network access"
    print("PASS no external requests")


if __name__ == "__main__":
    with sync_playwright() as runner:
        browser = runner.chromium.launch(executable_path=shutil.which("chromium"))
        test(browser.new_page())
        browser.close()

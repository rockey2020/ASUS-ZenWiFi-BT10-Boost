#!/usr/bin/env python3
"""Test local browser QR I/O. Optional argument is a staged sbqr.js."""
from pathlib import Path
import base64
import io
import shutil
import sys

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
    holder = io.BytesIO()
    segno.make_qr(SAMPLE, mode="byte", encoding="utf-8", eci=True).save(holder, kind="png", scale=6)
    decoded = page.evaluate("""data => SBQR.file(new Blob([
        Uint8Array.from(atob(data), c => c.charCodeAt(0))
    ], {type:'image/png'}))""", base64.b64encode(holder.getvalue()).decode())
    assert decoded == SAMPLE
    png = page.evaluate("""text => {
        const c = document.createElement("canvas");
        SBQR.draw(c, text);
        return c.toDataURL().split(",")[1];
    }""", SAMPLE)
    data = Image.open(io.BytesIO(base64.b64decode(png)))
    assert zxingcpp.read_barcode(data).bytes == SAMPLE.encode()
    print("PASS independent Segno ECI 26 input and ZXing-C++ output")


def test(page):
    requests = []
    page.on("request", lambda req: requests.append(req.url))
    page.set_content('<canvas id="qr"></canvas><video muted playsinline></video>')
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

        const video = document.querySelector("video");
        check(SBQR.frame(video) === null, "Uninitialized video");
        const stream = c.captureStream(5);
        try {
            video.srcObject = stream;
            const playing = video.play();
            SBQR.draw(c, sample);
            await Promise.race([playing, new Promise((_, reject) =>
                setTimeout(() => reject(new Error("No camera frames")), 5000))]);
            check(SBQR.frame(video) === sample, "Video decode failed");
        } finally {
            for (const track of stream.getTracks()) track.stop();
            video.srcObject = null;
        }
    }""", SAMPLE)
    print("PASS UTF-8, long payloads, PNG/JPEG/WebP, screenshots, video, invalid inputs")
    cross_test(page)
    assert all(url.startswith("blob:") for url in requests), "Unexpected QR network access"
    print("PASS no external requests")


if __name__ == "__main__":
    with sync_playwright() as runner:
        browser = runner.chromium.launch(executable_path=shutil.which("chromium"))
        test(browser.new_page())
        browser.close()

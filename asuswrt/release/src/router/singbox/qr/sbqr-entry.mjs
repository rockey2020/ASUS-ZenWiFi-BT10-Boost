// These two modules come from the pinned upstream tarball in rebuild.sh.
import encode from "./vendor/index.js";
import decode from "./vendor/decode.js";

const unsupported = "请选择 PNG、JPEG 或 WebP 图片。";
const damaged = "无法读取图片，请换一张清晰的二维码图片。";
const maxBytes = 8 * 1024 * 1024;

function draw(canvas, text) {
    // Clear any previous node even if encoding fails.
    canvas.width = canvas.height = 1;
    if (typeof text !== "string" || !text) throw new Error("请先填写节点信息。");
    const bytes = new TextEncoder().encode(text).length;
    if (bytes > 2953) throw new Error("链接过长，无法生成二维码，请直接复制链接。");
    // Some valid matrices have data patterns that confuse finder detection.
    // Prefer the encoder's best mask, then retry the eight standard masks.
    // Only offer a QR that our scanner reads back as the entire original URI.
    const ecc = bytes > 2331 ? "low" : "medium";
    for (const mask of [undefined, 0, 1, 2, 3, 4, 5, 6, 7]) {
        try {
            render(canvas, encode(text, "raw", {border: 4, encoding: "byte", ecc, mask}));
            if (read(canvas, canvas.width, canvas.height, 1600) === text) return;
        } catch {
            break;
        }
    }
    canvas.width = canvas.height = 1;
    throw new Error("无法生成可完整识别的二维码，请直接复制链接。");
}

function render(canvas, rows) {
    const unit = Math.max(5, Math.ceil(512 / rows.length));
    const size = unit * rows.length;
    canvas.width = canvas.height = size;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, size, size);
    ctx.fillStyle = "#000";
    rows.forEach((row, y) => row.forEach((dark, x) => {
        if (dark) ctx.fillRect(x * unit, y * unit, unit, unit);
    }));
}

// Read dimensions before allocating a decoded image. MIME supplied by the file
// picker alone can't rule out SVG, or a compressed image with huge dimensions.
function dimensions(buf) {
    const v = new DataView(buf);
    const u8 = i => v.getUint8(i);
    const u16 = i => v.getUint16(i);
    const u24le = i => v.getUint16(i, true) + u8(i + 2) * 65536;
    if (buf.byteLength < 24) throw new Error(unsupported);
    if (v.getUint32(0) === 0x89504e47 && v.getUint32(4) === 0x0d0a1a0a &&
        v.getUint32(8) === 13 && v.getUint32(12) === 0x49484452) {
        return ["image/png", v.getUint32(16), v.getUint32(20)];
    }
    if (u16(0) === 0xffd8) {
        let pos = 2;
        while (pos + 8 < buf.byteLength && u8(pos) === 0xff) {
            while (pos < buf.byteLength && u8(pos) === 0xff) pos++;
            if (pos + 7 >= buf.byteLength) break;
            const marker = u8(pos++);
            if (marker === 0xda || marker === 0xd9) break;
            const len = u16(pos);
            if (len < 2 || pos + len > buf.byteLength) break;
            if (len >= 8 && [0xc0, 0xc1, 0xc2].includes(marker))
                return ["image/jpeg", u16(pos + 5), u16(pos + 3)];
            pos += len;
        }
        throw new Error(damaged);
    }
    if (v.getUint32(0) === 0x52494646 && v.getUint32(8) === 0x57454250 && buf.byteLength >= 30) {
        const format = v.getUint32(12);
        if (format === 0x56503858) // VP8X
            return ["image/webp", u24le(24) + 1, u24le(27) + 1];
        if (format === 0x5650384c && u8(20) === 0x2f) { // VP8L
            const bits = v.getUint32(21, true);
            return ["image/webp", (bits & 0x3fff) + 1, ((bits >>> 14) & 0x3fff) + 1];
        }
        if (format === 0x56503820 && u24le(23) === 0x2a019d) // VP8
            return ["image/webp", v.getUint16(26, true) & 0x3fff, v.getUint16(28, true) & 0x3fff];
    }
    throw new Error(unsupported);
}

function read(source, width, height, limit, turns = 0) {
    if (!width || !height) return null;
    const ratio = Math.min(limit / Math.max(width, height), 1);
    const scratch = document.createElement("canvas");
    const w = Math.round(width * ratio), h = Math.round(height * ratio);
    scratch.width = turns % 2 ? h : w;
    scratch.height = turns % 2 ? w : h;
    try {
        const ctx = scratch.getContext("2d", {willReadFrequently:true});
        ctx.fillStyle = "#fff";
        ctx.fillRect(0, 0, scratch.width, scratch.height);
        if (turns) {
            ctx.translate(scratch.width / 2, scratch.height / 2);
            ctx.rotate(turns * Math.PI / 2);
            ctx.translate(-w / 2, -h / 2);
        }
        ctx.drawImage(source, 0, 0, w, h);
        const result = decode(ctx.getImageData(0, 0, scratch.width, scratch.height));
        return result && !/[\u0000\ufffd]/.test(result) ? result : null;
    } catch {
        // Parser exceptions can include partial decoded credentials.
        return null;
    } finally {
        scratch.width = scratch.height = 1;
    }
}

async function file(input) {
    if (!(input instanceof Blob)) throw new Error(unsupported);
    if (input.size > maxBytes) throw new Error("图片超过 8 MiB，请裁剪二维码后重试。");
    const data = await input.arrayBuffer();
    const [type, w, h] = dimensions(data);
    if (input.type && input.type !== type) throw new Error(unsupported);
    if (!w || !h || Math.max(w, h) > 8192 || w * h > 16000000)
        throw new Error("图片尺寸过大或无效，请裁剪二维码后重试。");
    const image = new Image();
    const url = URL.createObjectURL(new Blob([data], {type}));
    try {
        image.src = url;
        try {
            await image.decode();
        } catch {
            throw new Error(damaged);
        }
        // A finder-like pattern can confuse the reader in one orientation.
        // Retry the same pixels at right angles only for imported images.
        for (let turns = 0; turns < 4; turns++) {
            const text = read(image, image.naturalWidth, image.naturalHeight, 1600, turns);
            if (text) return text;
        }
        throw new Error("未识别到二维码，请保留四周白边后重试。");
    } finally {
        image.removeAttribute("src");
        URL.revokeObjectURL(url);
    }
}

window.SBQR = Object.freeze({draw, file});

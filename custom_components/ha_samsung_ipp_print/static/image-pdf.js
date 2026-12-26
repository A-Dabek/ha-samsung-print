// Image preparation stays in the browser.
const IMAGE_PIXEL_LIMIT = 16_000_000;
const IMAGE_SIDE_LIMIT = 8192;

function imageDimensions(width, height) {
  if (!width || !height || width > IMAGE_SIDE_LIMIT || height > IMAGE_SIDE_LIMIT ||
      width * height > IMAGE_PIXEL_LIMIT) {
    throw new Error("Unsupported image dimensions");
  }
  return { width, height };
}

export function sniffPrintImage(bytes, maximum) {
  const fail = () => { throw new Error("Invalid or unsupported image"); };
  if (!(bytes instanceof Uint8Array) || bytes.length > maximum) fail();
  const u32 = (i) => (bytes[i] * 0x1000000 + (bytes[i + 1] << 16) +
    (bytes[i + 2] << 8) + bytes[i + 3]);
  const signature = [137, 80, 78, 71, 13, 10, 26, 10];
  if (signature.every((v, i) => bytes[i] === v)) {
    let offset = 8, dimensions, data = false, ended = false;
    while (offset + 12 <= bytes.length) {
      const length = u32(offset);
      if (length > bytes.length - offset - 12) fail();
      let crc = 0xffffffff;
      for (let i = offset + 4; i < offset + 8 + length; i++) {
        crc ^= bytes[i];
        for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ (0xedb88320 & -(crc & 1));
      }
      if (((crc ^ 0xffffffff) >>> 0) !== u32(offset + 8 + length)) fail();
      const type = String.fromCharCode(...bytes.subarray(offset + 4, offset + 8));
      if (!dimensions) {
        if (type !== "IHDR" || length !== 13) fail();
        dimensions = imageDimensions(u32(offset + 8), u32(offset + 12));
        const depth = bytes[offset + 16], color = bytes[offset + 17];
        const depths = { 0: [1, 2, 4, 8, 16], 2: [8, 16], 3: [1, 2, 4, 8], 4: [8, 16], 6: [8, 16] };
        if (!depths[color]?.includes(depth) || bytes[offset + 18] !== 0 ||
            bytes[offset + 19] !== 0 || bytes[offset + 20] > 1) fail();
      } else if (type === "IHDR") fail();
      if (type === "acTL" || type === "fcTL" || type === "fdAT") fail();
      if (type === "IDAT") data = true;
      offset += length + 12;
      if (type === "IEND") {
        if (length || !data || offset !== bytes.length) fail();
        ended = true;
        break;
      }
    }
    if (!ended) fail();
    return { type: "image/png", ...dimensions };
  }
  if (bytes[0] !== 0xff || bytes[1] !== 0xd8) fail();
  let offset = 2, dimensions, frame, scanned = false, restartInterval = 0;
  const tables = new Map(), quantization = new Set();
  while (offset < bytes.length) {
    if (bytes[offset++] !== 0xff) fail();
    while (bytes[offset] === 0xff) offset++;
    const marker = bytes[offset++];
    if (marker === 0xd9) {
      if (!dimensions || !scanned || offset !== bytes.length) fail();
      return { type: "image/jpeg", ...dimensions };
    }
    if (marker === 0xda) {
      if (!frame || scanned || offset + 2 > bytes.length) fail();
      const length = (bytes[offset] << 8) | bytes[offset + 1];
      const count = bytes[offset + 2];
      if (count !== frame.length || length !== 6 + 2 * count || offset + length > bytes.length ||
          bytes[offset + length - 3] !== 0 || bytes[offset + length - 2] !== 63 ||
          bytes[offset + length - 1] !== 0) fail();
      const scan = [];
      for (let i = 0; i < count; i++) {
        const id = bytes[offset + 3 + i * 2], selectors = bytes[offset + 4 + i * 2];
        const component = frame.find((item) => item.id === id);
        const dc = tables.get(selectors >> 4), ac = tables.get(16 + (selectors & 15));
        if (!component || scan.some((item) => item.component === component) ||
            !dc || !ac || !quantization.has(component.quantization)) fail();
        scan.push({ component, dc, ac });
      }
      offset += length;
      let bits = 0, current = 0;
      const bit = () => {
        if (!bits) {
          if (offset >= bytes.length) fail();
          current = bytes[offset++];
          if (current === 255) {
            if (bytes[offset++] !== 0) fail();
          }
          bits = 8;
        }
        return (current >> --bits) & 1;
      };
      const symbol = (table) => {
        let code = 0;
        for (let size = 1; size <= 16; size++) {
          code = (code << 1) | bit();
          const value = table.get(size * 65536 + code);
          if (value !== undefined) return value;
        }
        fail();
      };
      const skip = (count) => { for (let i = 0; i < count; i++) bit(); };
      // Walk every coefficient symbol to detect early EOI without allocating decoded pixels.
      const block = ({ dc, ac }) => {
        const dcBits = symbol(dc);
        if (dcBits > 11) fail();
        skip(dcBits);
        let position = 1;
        while (position < 64) {
          const value = symbol(ac), run = value >> 4, size = value & 15;
          if (!size) {
            if (!run) break;
            if (run !== 15) fail();
            position += 16;
          } else {
            if (size > 10) fail();
            position += run + 1;
            if (position > 64) fail();
            skip(size);
          }
          if (position > 64) fail();
        }
      };
      const align = () => {
        if (bits && (current & ((1 << bits) - 1)) !== (1 << bits) - 1) fail();
        bits = 0;
      };
      const maxH = Math.max(...frame.map((item) => item.h));
      const maxV = Math.max(...frame.map((item) => item.v));
      const columns = Math.ceil(dimensions.width / (count === 1 ? 8 : 8 * maxH));
      const rows = Math.ceil(dimensions.height / (count === 1 ? 8 : 8 * maxV));
      const units = columns * rows;
      for (let unit = 0; unit < units; unit++) {
        if (restartInterval && unit && unit % restartInterval === 0) {
          align();
          if (bytes[offset++] !== 255) fail();
          while (bytes[offset] === 255) offset++;
          if (bytes[offset++] !== 0xd0 + ((unit / restartInterval - 1) % 8)) fail();
        }
        for (const item of scan) {
          const blocks = count === 1 ? 1 : item.component.h * item.component.v;
          for (let i = 0; i < blocks; i++) block(item);
        }
      }
      align();
      scanned = true;
      continue;
    }
    if (![0xc0, 0xc4, 0xdb, 0xdd, 0xfe].includes(marker) &&
        !(marker >= 0xe0 && marker <= 0xef)) fail();
    if (offset + 2 > bytes.length) fail();
    const length = (bytes[offset] << 8) | bytes[offset + 1];
    if (length < 2 || offset + length > bytes.length) fail();
    if (marker === 0xc0) {
      if (dimensions || length < 11 || bytes[offset + 2] !== 8) fail();
      const components = bytes[offset + 7];
      if (![1, 3, 4].includes(components) || length !== 8 + 3 * components) fail();
      dimensions = imageDimensions((bytes[offset + 5] << 8) | bytes[offset + 6],
        (bytes[offset + 3] << 8) | bytes[offset + 4]);
      frame = [];
      for (let i = 0; i < components; i++) {
        const id = bytes[offset + 8 + i * 3], sampling = bytes[offset + 9 + i * 3];
        const h = sampling >> 4, v = sampling & 15, quant = bytes[offset + 10 + i * 3];
        if (!h || h > 4 || !v || v > 4 || quant > 3 || frame.some((item) => item.id === id)) fail();
        frame.push({ id, h, v, quantization: quant });
      }
      if (frame.reduce((sum, item) => sum + item.h * item.v, 0) > 10) fail();
    } else if (marker === 0xdb) {
      if (length === 2) fail();
      let pos = offset + 2;
      while (pos < offset + length) {
        const spec = bytes[pos++], precision = spec >> 4, id = spec & 15;
        if (precision !== 0 || id > 3 || pos + 64 > offset + length) fail();
        for (let i = 0; i < 64; i++) if (!bytes[pos + i]) fail();
        quantization.add(id);
        pos += 64;
      }
    } else if (marker === 0xc4) {
      if (length === 2) fail();
      let pos = offset + 2;
      while (pos < offset + length) {
        const spec = bytes[pos++], kind = spec >> 4, id = spec & 15;
        if (kind > 1 || id > 3 || pos + 16 > offset + length) fail();
        const counts = bytes.subarray(pos, pos + 16);
        pos += 16;
        const total = counts.reduce((sum, n) => sum + n, 0);
        if (!total || total > 256 || pos + total > offset + length) fail();
        const table = new Map();
        let code = 0;
        for (let size = 1; size <= 16; size++) {
          for (let i = 0; i < counts[size - 1]; i++) {
            if (code >= (1 << size) - 1) fail();
            table.set(size * 65536 + code++, bytes[pos++]);
          }
          code <<= 1;
        }
        tables.set(kind * 16 + id, table);
      }
    } else if (marker === 0xdd) {
      if (length !== 4) fail();
      restartInterval = (bytes[offset + 2] << 8) | bytes[offset + 3];
    }
    offset += length;
  }
  fail();
}

export function imageJpegPdf(jpeg, width, height, maximum, paper = { width: 210, height: 297 }, placement = { width, height }) {
  if (!(jpeg instanceof Uint8Array) || !jpeg.length || !Number.isInteger(width) ||
      !Number.isInteger(height) || width < 1 || height < 1 ||
      !Number.isFinite(paper.width) || !Number.isFinite(paper.height) ||
      paper.width <= 20 || paper.height <= 20 ||
      !Number.isFinite(placement.width) || !Number.isFinite(placement.height) ||
      placement.width <= 0 || placement.height <= 0) throw new Error("Invalid PDF image");
  const pt = 72 / 25.4;
  const pageWidth = paper.width * pt, pageHeight = paper.height * pt;
  const scale = Math.min((paper.width - 20) * pt / placement.width, (paper.height - 20) * pt / placement.height);
  const w = placement.width * scale, h = placement.height * scale;
  const num = (n) => n.toFixed(4);
  const content = `q\n${num(w)} 0 0 ${num(h)} ${num((pageWidth - w) / 2)} ${num((pageHeight - h) / 2)} cm\n/Im0 Do\nQ\n`;
  const enc = new TextEncoder();
  const parts = [], offsets = [0];
  let size = 0;
  const add = (part) => {
    const bytes = typeof part === "string" ? enc.encode(part) : part;
    parts.push(bytes);
    size += bytes.length;
  };
  const object = (number, body) => {
    offsets[number] = size;
    add(`${number} 0 obj\n${body}\nendobj\n`);
  };
  add("%PDF-1.4\n%\xC2\xB5\xC2\xB6\n");
  object(1, "<< /Type /Catalog /Pages 2 0 R >>");
  object(2, "<< /Type /Pages /Kids [3 0 R] /Count 1 >>");
  object(3, `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${num(pageWidth)} ${num(pageHeight)}] /Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>`);
  offsets[4] = size;
  add(`4 0 obj\n<< /Type /XObject /Subtype /Image /Width ${width} /Height ${height} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${jpeg.length} >>\nstream\n`);
  add(jpeg);
  add("\nendstream\nendobj\n");
  object(5, `<< /Length ${enc.encode(content).length} >>\nstream\n${content}endstream`);
  const xref = size;
  add("xref\n0 6\n0000000000 65535 f \n");
  for (let i = 1; i <= 5; i++) add(`${String(offsets[i]).padStart(10, "0")} 00000 n \n`);
  add(`trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`);
  if (size > maximum) throw new Error("Prepared PDF exceeds size limit");
  return new Blob(parts, { type: "application/pdf" });
}

let nativeBusy = false, nativeWaiter;

function acquireNative(owner) {
  if (!nativeBusy) {
    nativeBusy = true;
    return Promise.resolve();
  }
  if (nativeWaiter) nativeWaiter.reject(new Error("Image preparation superseded"));
  return new Promise((resolve, reject) => { nativeWaiter = { owner, resolve, reject }; });
}

function cancelNativeWaiter(owner) {
  if (nativeWaiter?.owner !== owner) return;
  const waiter = nativeWaiter;
  nativeWaiter = undefined;
  waiter.reject(new Error("Image preparation interrupted"));
}

function releaseNative() {
  if (nativeWaiter) {
    const waiter = nativeWaiter;
    nativeWaiter = undefined;
    waiter.resolve();
  } else nativeBusy = false;
}

export async function preparePrintImage(file, { maximum, signal, paper }) {
  signal.throwIfAborted();
  if (!(file instanceof File) || file.size === 0 || file.size > maximum) {
    throw new Error("Invalid image file size");
  }
  let bitmap, canvas, timer, timedOut = false, abort;
  const owner = {};
  const check = () => {
    signal.throwIfAborted();
    if (timedOut) throw new Error("Image preparation timed out");
  };
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => { timedOut = true; reject(new Error("Image preparation timed out")); }, 30000);
  });
  const interrupted = new Promise((_, reject) => {
    abort = () => reject(new Error("Image preparation interrupted"));
    signal.addEventListener("abort", abort, { once: true });
    if (signal.aborted) abort();
  });
  const work = (async () => {
    await acquireNative(owner);
    try {
      check();
      const bytes = new Uint8Array(await file.arrayBuffer());
      check();
      const info = sniffPrintImage(bytes, maximum);
      bitmap = await createImageBitmap(new Blob([bytes], { type: info.type }), { imageOrientation: "from-image" });
      if (timedOut || signal.aborted) { bitmap.close(); bitmap = undefined; }
      check();
      imageDimensions(bitmap.width, bitmap.height);
      const placement = { width: bitmap.width, height: bitmap.height };
      const scale = Math.min(1, 2400 / Math.max(bitmap.width, bitmap.height));
      canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(bitmap.width * scale));
      canvas.height = Math.max(1, Math.round(bitmap.height * scale));
      const context = canvas.getContext("2d", { alpha: false });
      if (!context) throw new Error("Image canvas unavailable");
      context.fillStyle = "#fff";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      bitmap.close();
      bitmap = undefined;
      const jpeg = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.9));
      check();
      if (!jpeg || jpeg.type !== "image/jpeg" || jpeg.size > maximum) throw new Error("Image encoding failed");
      const encoded = new Uint8Array(await jpeg.arrayBuffer());
      check();
      return imageJpegPdf(encoded, canvas.width, canvas.height, maximum, paper, placement);
    } finally {
      if (bitmap) { bitmap.close(); bitmap = undefined; }
      if (canvas) { canvas.width = 0; canvas.height = 0; }
      releaseNative();
    }
  })();
  try {
    return await Promise.race([work, timeout, interrupted]);
  } finally {
    cancelNativeWaiter(owner);
    clearTimeout(timer);
    signal.removeEventListener("abort", abort);
    if (bitmap) bitmap.close();
    if (canvas) { canvas.width = 0; canvas.height = 0; }
  }
}

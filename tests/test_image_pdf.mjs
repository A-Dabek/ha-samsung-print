import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import vm from "node:vm";

import * as helper from "../custom_components/ha_samsung_ipp_print/static/image-pdf.js";

const source = (await readFile(new URL("../custom_components/ha_samsung_ipp_print/static/image-pdf.js", import.meta.url), "utf8"))
  .replace(/^export /gm, "");
const maximum = 7 * 1024 * 1024;
const sniffPrintImage = (bytes) => helper.sniffPrintImage(bytes, maximum);
const imageJpegPdf = (jpeg, width, height) => helper.imageJpegPdf(jpeg, width, height, maximum);

function chunk(type, data = []) {
  const length = data.length;
  const contents = [...Buffer.from(type), ...data];
  let crc = 0xffffffff;
  for (const byte of contents) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ (0xedb88320 & -(crc & 1));
  }
  crc = (crc ^ 0xffffffff) >>> 0;
  return [length >>> 24, (length >>> 16) & 255, (length >>> 8) & 255, length & 255,
    ...contents, crc >>> 24, (crc >>> 16) & 255, (crc >>> 8) & 255, crc & 255];
}

function png(width = 1, height = 1, extra = []) {
  const integer = (n) => [n >>> 24, (n >>> 16) & 255, (n >>> 8) & 255, n & 255];
  return new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10,
    ...chunk("IHDR", [...integer(width), ...integer(height), 8, 6, 0, 0, 0]),
    ...extra, ...chunk("IDAT", [0]), ...chunk("IEND")]);
}

function jpeg() {
  return new Uint8Array([255, 216,
    255, 219, 0, 67, 0, ...Array(64).fill(1),
    255, 196, 0, 38, 0, 1, ...Array(15).fill(0), 0,
    16, 1, ...Array(15).fill(0), 0,
    255, 192, 0, 11, 8, 0, 2, 0, 3, 1, 1, 17, 0,
    255, 218, 0, 8, 1, 1, 0, 0, 63, 0, 63, 255, 217]);
}

test("sniffs JPEG and PNG dimensions", () => {
  assert.equal(sniffPrintImage(png(12, 24)).width, 12);
  assert.equal(sniffPrintImage(jpeg()).height, 2);
});

test("validates every restart interval and its entropy-coded blocks", () => {
  const image = jpeg();
  const frame = image.findIndex((byte, i) => byte === 255 && image[i + 1] === 192);
  image[frame + 8] = 16;
  const sos = image.findIndex((byte, i) => byte === 255 && image[i + 1] === 218);
  const start = sos + 10;
  const restarted = Uint8Array.from([...image.subarray(0, sos), 255, 221, 0, 4, 0, 1,
    ...image.subarray(sos, start), 63, 255, 255, 208, 63, 255, 217]);
  assert.equal(sniffPrintImage(restarted).width, 16);
  const wrongMarker = restarted.slice();
  wrongMarker[wrongMarker.length - 4] = 209;
  assert.throws(() => sniffPrintImage(wrongMarker));
  assert.throws(() => sniffPrintImage(restarted.subarray(0, restarted.length - 3)));
});

test("rejects animation, excessive dimensions and malformed segments", () => {
  for (const input of [png(8193, 1), png(4001, 4000), png(1, 1, chunk("acTL", [0, 0, 0, 1])),
    png().subarray(0, 30), jpeg().subarray(0, 20), new Uint8Array([1, 2, 3])]) {
    assert.throws(() => sniffPrintImage(input));
  }
  const bad = jpeg();
  bad[5] = 255;
  assert.throws(() => sniffPrintImage(bad));
  const corrupted = png();
  corrupted[20] ^= 1;
  assert.throws(() => sniffPrintImage(corrupted));
});

test("rejects empty table segments and unsupported markers", () => {
  const image = jpeg();
  for (const marker of [0xdb, 0xc4, 0x02, 0xcc, 0xf0]) {
    assert.throws(() => sniffPrintImage(Uint8Array.from([
      ...image.subarray(0, 2), 255, marker, 0, 2, ...image.subarray(2),
    ])));
  }
  for (const marker of [0xe0, 0xef, 0xfe]) {
    assert.equal(sniffPrintImage(Uint8Array.from([
      ...image.subarray(0, 2), 255, marker, 0, 2, ...image.subarray(2),
    ])).type, "image/jpeg");
  }
});

test("PDF offsets, binary image stream and content stream lengths are exact", async () => {
  const image = new Uint8Array([0xff, 0xd8, 0, 0xff, 0xd9]);
  const pdf = imageJpegPdf(image, 3, 2);
  assert.equal(pdf.type, "application/pdf");
  const bytes = Buffer.from(await pdf.arrayBuffer());
  const text = bytes.toString("latin1");
  const xref = Number(/startxref\n(\d+)\n/.exec(text)[1]);
  assert.equal(text.slice(xref, xref + 4), "xref");
  const entries = text.slice(xref).split("\n");
  for (let i = 1; i <= 5; i++) {
    const offset = Number(entries[i + 2].slice(0, 10));
    assert.equal(text.slice(offset, offset + 7), `${i} 0 obj`);
  }
  const imageHeader = /4 0 obj\n<<[^\n]*\/Length (\d+) >>\nstream\n/.exec(text);
  const start = imageHeader.index + imageHeader[0].length;
  assert.deepEqual(bytes.subarray(start, start + Number(imageHeader[1])), Buffer.from(image));
  assert.equal(text.slice(start + image.length, start + image.length + 10), "\nendstream");
  const content = /5 0 obj\n<< \/Length (\d+) >>\nstream\n/.exec(text);
  const contentStart = content.index + content[0].length;
  assert.equal(text.slice(contentStart + Number(content[1]), contentStart + Number(content[1]) + 9), "endstream");
  assert.match(text, /\/MediaBox \[0 0 595\.2756 841\.8898\]/);
});

test("rejects oversized PDF", () => {
  assert.throws(() => imageJpegPdf(new Uint8Array(7 * 1024 * 1024), 1, 1));
});

test("preparation flattens on white, downsamples and releases the bitmap", async () => {
  class TestFile extends Blob {}
  const calls = [];
  const canvas = {
    width: 0,
    height: 0,
    getContext() {
      return {
        set fillStyle(value) { calls.push(["color", value]); },
        fillRect(...args) { calls.push(["fill", ...args]); },
        drawImage(...args) { calls.push(["draw", ...args.slice(1)]); },
      };
    },
    toBlob(callback) { callback(new Blob([jpeg()], { type: "image/jpeg" })); },
  };
  const browser = vm.createContext({
    Uint8Array, Blob, TextEncoder, File: TestFile, setTimeout, clearTimeout,
    document: { createElement: () => canvas },
    createImageBitmap: async () => ({ width: 4800, height: 2000, close() { calls.push(["close"]); } }),
  });
  vm.runInContext(source, browser);
  const result = await browser.preparePrintImage(new TestFile([png()]), { maximum, signal: new AbortController().signal });
  assert.equal(result.type, "application/pdf");
  assert.deepEqual(calls, [["color", "#fff"], ["fill", 0, 0, 2400, 1000],
    ["draw", 0, 0, 2400, 1000], ["close"]]);
  assert.equal(canvas.width, 0);
  assert.equal(canvas.height, 0);
});

test("extreme source proportions determine placement, not rounded canvas dimensions", async () => {
  for (const [width, height] of [[8192, 1], [1, 8192]]) {
    class TestFile extends Blob {}
    const canvas = {
      getContext: () => ({ fillRect() {}, drawImage() {} }),
      toBlob: (callback) => callback(new Blob([jpeg()], { type: "image/jpeg" })),
    };
    const browser = vm.createContext({
      Uint8Array, Blob, TextEncoder, File: TestFile, setTimeout, clearTimeout,
      document: { createElement: () => canvas },
      createImageBitmap: async () => ({ width, height, close() {} }),
    });
    vm.runInContext(source, browser);
    const result = await browser.preparePrintImage(new TestFile([png()]), { maximum, signal: new AbortController().signal });
    const text = await result.text();
    const match = /q\n([\d.]+) 0 0 ([\d.]+)/.exec(text);
    assert.ok(Math.abs(Number(match[1]) / Number(match[2]) - width / height) / (width / height) < 0.001);
    assert.match(text, width > height ? /\/Width 2400 \/Height 1/ : /\/Width 1 \/Height 2400/);
  }
});

test("abort settles a deferred decode and closes its late bitmap", async () => {
  class TestFile extends Blob {}
  let resolveDecode, closed = 0;
  const browser = vm.createContext({
    Uint8Array, Blob, TextEncoder, File: TestFile, setTimeout, clearTimeout,
    createImageBitmap: () => new Promise((resolve) => { resolveDecode = resolve; }),
  });
  vm.runInContext(source, browser);
  const controller = new AbortController();
  const result = browser.preparePrintImage(new TestFile([png()]), { maximum, signal: controller.signal });
  await new Promise(setImmediate);
  controller.abort();
  await assert.rejects(result);
  resolveDecode({ width: 1, height: 1, close() { closed++; } });
  await new Promise(setImmediate);
  assert.equal(closed, 1);
});

test("reselection bounds native decodes and runs the latest after release", async () => {
  class TestFile extends Blob {}
  const decodes = [];
  const canvas = {
    getContext: () => ({ fillRect() {}, drawImage() {} }),
    toBlob: (callback) => callback(new Blob([jpeg()], { type: "image/jpeg" })),
  };
  const browser = vm.createContext({
    Uint8Array, Blob, TextEncoder, File: TestFile, setTimeout, clearTimeout,
    document: { createElement: () => canvas },
    createImageBitmap: () => new Promise((resolve) => decodes.push(resolve)),
  });
  vm.runInContext(source, browser);
  const file = new TestFile([png()]);
  const first = new AbortController(), second = new AbortController(), third = new AbortController();
  const a = browser.preparePrintImage(file, { maximum, signal: first.signal });
  await new Promise(setImmediate);
  first.abort();
  await assert.rejects(a);
  const b = browser.preparePrintImage(file, { maximum, signal: second.signal });
  await new Promise(setImmediate);
  second.abort();
  await assert.rejects(b);
  const c = browser.preparePrintImage(file, { maximum, signal: third.signal });
  await new Promise(setImmediate);
  assert.equal(decodes.length, 1);
  let closed = 0;
  decodes[0]({ width: 1, height: 1, close() { closed++; } });
  await new Promise(setImmediate);
  assert.equal(closed, 1);
  assert.equal(decodes.length, 2);
  decodes[1]({ width: 1, height: 1, close() {} });
  assert.equal((await c).type, "application/pdf");
});

test("aborted and timed-out waiters are removed without releasing the active slot", async () => {
  for (const reason of ["abort", "timeout"]) {
    let reads = 0, resolveDecode;
    class TestFile extends Blob {
      arrayBuffer() { reads++; return super.arrayBuffer(); }
    }
    const timers = new Map();
    let nextTimer = 0;
    const browser = vm.createContext({
      Uint8Array, Blob, TextEncoder, File: TestFile,
      setTimeout: (callback) => { const id = ++nextTimer; timers.set(id, callback); return id; },
      clearTimeout: (id) => timers.delete(id),
      createImageBitmap: () => new Promise((resolve) => { resolveDecode = resolve; }),
    });
    vm.runInContext(source, browser);
    const active = new AbortController(), queued = new AbortController();
    const first = browser.preparePrintImage(new TestFile([png()]), { maximum, signal: active.signal });
    await new Promise(setImmediate);
    active.abort();
    await assert.rejects(first);
    const second = browser.preparePrintImage(new TestFile([png()]), { maximum, signal: queued.signal });
    await new Promise(setImmediate);
    assert.equal(reads, 1);
    assert.equal(vm.runInContext("nativeWaiter !== undefined", browser), true);
    if (reason === "abort") queued.abort();
    else timers.get(nextTimer)();
    await assert.rejects(second);
    assert.equal(vm.runInContext("nativeWaiter === undefined", browser), true);
    assert.equal(vm.runInContext("nativeBusy", browser), true);
    assert.equal(reads, 1);
    resolveDecode({ width: 1, height: 1, close() {} });
    await new Promise(setImmediate);
    assert.equal(vm.runInContext("nativeBusy", browser), false);
  }
});

test("an already aborted preparation does not read the file", async () => {
  class TestFile extends Blob {
    arrayBuffer() { throw new Error("file must not be read"); }
  }
  const browser = vm.createContext({ Uint8Array, Blob, TextEncoder, File: TestFile, setTimeout, clearTimeout });
  vm.runInContext(source, browser);
  const controller = new AbortController();
  controller.abort();
  await assert.rejects(browser.preparePrintImage(new TestFile([png()]), { maximum, signal: controller.signal }),
    { name: "AbortError" });
});

test("abort settles a deferred encode after releasing the bitmap", async () => {
  class TestFile extends Blob {}
  let finishEncode, closed = 0;
  const canvas = {
    getContext: () => ({ fillRect() {}, drawImage() {} }),
    toBlob: (callback) => { finishEncode = callback; },
  };
  const browser = vm.createContext({
    Uint8Array, Blob, TextEncoder, File: TestFile, setTimeout, clearTimeout,
    document: { createElement: () => canvas },
    createImageBitmap: async () => ({ width: 1, height: 1, close() { closed++; } }),
  });
  vm.runInContext(source, browser);
  const controller = new AbortController();
  const result = browser.preparePrintImage(new TestFile([png()]), { maximum, signal: controller.signal });
  await new Promise(setImmediate);
  assert.equal(closed, 1);
  controller.abort();
  await assert.rejects(result);
  assert.equal(canvas.width, 0);
  finishEncode(new Blob([jpeg()], { type: "image/jpeg" }));
  await new Promise(setImmediate);
  assert.equal(closed, 1);
});

const realJpeg = Uint8Array.from(Buffer.from("/9j/4AAQSkZJRgABAQAAAQABAAD/4gHYSUNDX1BST0ZJTEUAAQEAAAHIAAAAAAQwAABtbnRyUkdCIFhZWiAH4AABAAEAAAAAAABhY3NwAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAQAA9tYAAQAAAADTLQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAlkZXNjAAAA8AAAACRyWFlaAAABFAAAABRnWFlaAAABKAAAABRiWFlaAAABPAAAABR3dHB0AAABUAAAABRyVFJDAAABZAAAAChnVFJDAAABZAAAAChiVFJDAAABZAAAAChjcHJ0AAABjAAAADxtbHVjAAAAAAAAAAEAAAAMZW5VUwAAAAgAAAAcAHMAUgBHAEJYWVogAAAAAAAAb6IAADj1AAADkFhZWiAAAAAAAABimQAAt4UAABjaWFlaIAAAAAAAACSgAAAPhAAAts9YWVogAAAAAAAA9tYAAQAAAADTLXBhcmEAAAAAAAQAAAACZmYAAPKnAAANWQAAE9AAAApbAAAAAAAAAABtbHVjAAAAAAAAAAEAAAAMZW5VUwAAACAAAAAcAEcAbwBvAGcAbABlACAASQBuAGMALgAgADIAMAAxADb/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMUFRUVDA8XGBYUGBIUFRT/2wBDAQMEBAUEBQkFBQkUDQsNFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBT/wAARCACgAFADASIAAhEBAxEB/8QAFwABAQEBAAAAAAAAAAAAAAAAAAIHCf/EABgQAQEAAwAAAAAAAAAAAAAAAAACE1KR/8QAGAEBAQEBAQAAAAAAAAAAAAAAAAMJBAb/xAAaEQEAAgMBAAAAAAAAAAAAAAAAAQMTUpEU/9oADAMBAAIRAxEAPwDnuA1TeHAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABWK9K4Yr0rjn9FO8dhXDZrPEisV6VwxXpXD0U7x2DDZrPEisV6VwxXpXD0U7x2DDZrPEisV6VwxXpXD0U7x2DDZrPEisV6VwxXpXD0U7x2DDZrPG9gMSM9289lsBhq1jkABnu3nsmGrWOQAGe7eeyYatY5AAZ7t57Jhq1jkABnu3nsmGrWOQAILAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAP/Z", "base64"));

test("rejects a real JPEG with the SOS entropy removed or malformed", () => {
  assert.equal(sniffPrintImage(realJpeg).type, "image/jpeg");
  const sos = realJpeg.findIndex((byte, i) => byte === 255 && realJpeg[i + 1] === 218);
  const end = sos + 2 + (realJpeg[sos + 2] << 8) + realJpeg[sos + 3];
  for (const retained of [0, 1, 10, 59]) {
    assert.throws(() => sniffPrintImage(Uint8Array.from([...realJpeg.subarray(0, end + retained), 255, 217])));
  }
  const malformed = realJpeg.slice();
  malformed[sos + 3]--;
  assert.throws(() => sniffPrintImage(malformed));
});

test("rejects progressive JPEG coding rather than accepting an unchecked scan", () => {
  const progressive = realJpeg.slice();
  const frame = progressive.findIndex((byte, i) => byte === 255 && progressive[i + 1] === 192);
  progressive[frame + 1] = 194;
  assert.throws(() => sniffPrintImage(progressive));
});

import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash, randomBytes } from "node:crypto";
import { readFile } from "node:fs/promises";
import { createEngine } from "./engine.js";

const engine = await createEngine(await readFile(new URL("../peerweft.wasm", import.meta.url)));
test("Blood wire format and payload limits", () => {
  for (const [kind, max] of [0,8192,65536,4096,262144,1024,65536].entries()) {
    if (!kind) continue;
    const h = engine.header(kind, max);
    assert.deepEqual([...h], [80,87,1,kind,max>>>24,max>>>16,(max>>>8)&255,max&255]);
    assert.equal(engine.size(h), max);
    assert.equal(engine.header(kind, max+1), null);
    h[7]++;
    assert.equal(engine.size(h), 0);
  }
});
test("reject malformed headers and JS truncation", () => {
  for (const k of [0,7,257,-255,1.5,"1"]) assert.equal(engine.header(k,1), null);
  for (const n of [0,-1,NaN,Infinity,1.5,2**64]) assert.equal(engine.header(1,n), null);
  for (const i of [0,1,2,4]) {
    const h = engine.header(1,1);
    h[i]++;
    assert.equal(engine.size(h), 0);
  }
  assert.equal(engine.size(new Uint8Array(7)), 0);
});
test("retained headers survive scratch reuse", () => {
  const before = engine.header(2, 256);
  engine.header(4, 1);
  assert.equal(engine.size(before), 256);
});
test("Blood file rules include zero and 10 MiB", () => {
  for (const n of [0,1,600001,10485760]) {
    const file = engine.file(0,n), data = randomBytes(n);
    while (file.left) file.add(data.subarray(file.pos,file.pos+Math.min(16384,file.left)));
    assert.equal(file.pos,n);
    assert.deepEqual(Buffer.from(file.digest()), createHash("sha256").update(data).digest());
    file.finish();
    assert.throws(() => file.finish());
  }
  assert.throws(() => engine.file(0,9).finish());
  assert.throws(() => engine.file(0,9).add(new Uint8Array(10)));
  assert.throws(() => engine.file(0,300000).add(new Uint8Array(262145)));
  for (const n of [-1,1.5,NaN,2**60]) assert.throws(() => engine.file(0,n));
});
test("both directions keep separate state", () => {
  const data = [randomBytes(40000), randomBytes(50000)];
  const files = data.map((d,i) => engine.file(i,d.length));
  for (let at = 0; at < 50000; at += 10000) {
    data.forEach((d,i) => { if (at < d.length) files[i].add(d.subarray(at,at+10000)); });
    engine.sha256(data[0]);
  }
  files.forEach((f,i) => {
    assert.deepEqual(Buffer.from(f.digest()), createHash("sha256").update(data[i]).digest());
    f.finish();
  });
  assert.equal(files[0].window(1,16384), 1);
  assert.equal(files[0].window(0), 16384);
  assert.equal(files[1].window(2,1), 0);
});
test("SHA-256 matches Node at block and buffer boundaries", () => {
  for (const n of [0,1,55,56,63,64,65,119,120,65535,65536,65537,600001,10485760]) {
    const data = randomBytes(n);
    assert.deepEqual(Buffer.from(engine.sha256(data)), createHash("sha256").update(data).digest());
  }
});

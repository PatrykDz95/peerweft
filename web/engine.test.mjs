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
test("Blood transfer boundaries include zero and 10 MiB", () => {
  for (const n of [0,1,600001,10485760]) {
    const flow = engine.transfer(n);
    let count = 0;
    while (flow.chunk) { count += flow.chunk; flow.advance(); }
    assert.equal(count,n);
    flow.finish();
    assert.throws(() => flow.finish());
  }
  assert.throws(() => engine.transfer(9).finish());
});
test("SHA-256 matches Node at block and buffer boundaries", () => {
  for (const n of [0,1,55,56,63,64,65,119,120,65535,65536,65537,600001,10485760]) {
    const data = randomBytes(n);
    assert.equal(engine.sha256(data), createHash("sha256").update(data).digest("hex"));
  }
});

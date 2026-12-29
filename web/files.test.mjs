import { test } from "node:test";
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { readFile } from "node:fs/promises";
import { createEngine } from "./engine.js";
import { HELD, meter, PART, TO_COMPUTER, TO_PHONE, transfers } from "./files.js";

const wasm = await readFile(new URL("../peerweft.wasm", import.meta.url));
const BLOCK = 262144;
const named = (name, data) => Object.assign(new Blob([data]), { name });

async function pair() {
  const sides = [];
  for (let i = 0; i < 2; i++) {
    const side = { out: [], events: [], seen: [] };
    side.files = transfers(await createEngine(wasm), p => side.out.push(p.slice()), (kind, file, value) => {
      if (kind === "progress") return;
      side.events.push([kind, file.name]);
      side.seen.push({ kind, file, value });
    });
    side.last = kind => side.seen.findLast(e => e.kind === kind);
    sides.push(side);
  }
  const [a, b] = sides;
  return { a, b,
    async settle() {
      while (a.out.length || b.out.length) {
        if (a.out.length) await b.files.receive(a.out.shift());
        if (b.out.length) await a.files.receive(b.out.shift());
      }
    } };
}

test("sizes, order and digests in both directions", async () => {
  const { a, b, settle } = await pair();
  const sizes = [0, 1, PART, PART + 1, BLOCK - 1, BLOCK, BLOCK + 1, 5 * BLOCK + 7];
  const data = sizes.map(n => randomBytes(n));
  for (const side of [a, b]) side.files.add(data.map((d, i) => named(i + ".bin", d)));
  await settle();
  a.files.decide("all");
  b.files.decide("all");
  await settle();
  for (const side of [a, b]) {
    const got = side.seen.filter(e => e.kind === "received");
    assert.deepEqual(got.map(e => e.file.name), sizes.map((_, i) => i + ".bin"));
    for (const [i, e] of got.entries()) {
      assert.deepEqual(Buffer.from(await new Blob(e.value).arrayBuffer()), data[i]);
    }
    assert.equal(side.seen.filter(e => e.kind === "sent").length, sizes.length);
    assert.equal(side.seen.filter(e => e.kind === "asked").length, 1);
  }
});

test("a refusal moves on to the next file", async () => {
  const { a, b, settle } = await pair();
  a.files.add(["1", "2"].map(n => named(n, n)));
  await settle();
  b.files.decide(false);
  await settle();
  assert.deepEqual(b.events, [["asked", "1"], ["refused", "1"], ["asked", "2"]]);
  assert.deepEqual(a.events.at(-2), ["declined", "1"]);
  b.files.decide(true);
  await settle();
  assert.deepEqual(a.events.at(-1), ["sent", "2"]);
});

test("never more than the window is on the way", async () => {
  const { a, b } = await pair();
  a.files.add([named("big", randomBytes(8 * BLOCK))]);
  await b.files.receive(a.out.shift());
  b.files.decide(true);
  await a.files.receive(b.out.shift());
  assert.equal(a.out.reduce((n, p) => n + p.length - 2, 0), 512 * 1024);
});

test("cancel from either side, then send another file", async () => {
  for (const who of ["a", "b"]) {
    const sides = await pair(), { a, b, settle } = sides;
    a.files.add([named("big", randomBytes(8 * BLOCK)), named("next", "next")]);
    await b.files.receive(a.out.shift());
    b.files.decide(true);
    await a.files.receive(b.out.shift());
    for (let i = 0; i < 10; i++) await b.files.receive(a.out.shift());
    sides[who].files.cancel(who === "a" ? a.seen[0].file : b.seen[0].file);
    await settle();
    b.files.decide(true);
    await settle();
    for (const side of [a, b]) assert.ok(side.events.some(e => e.join() === "stopped,big"), who);
    assert.deepEqual(a.events.at(-1), ["sent", "next"]);
    assert.equal(await new Blob(b.last("received").value).text(), "next");
  }
});

test("cancel while the browser reads the file", async () => {
  const { a, b, settle } = await pair();
  a.files.add([named("big", randomBytes(BLOCK)), named("next", "next")]);
  await b.files.receive(a.out.shift());
  b.files.decide(true);
  const reading = a.files.receive(b.out.shift());
  a.files.cancel(a.seen[0].file);
  await reading;
  await settle();
  b.files.decide(true);
  await settle();
  assert.deepEqual(a.events.at(-1), ["sent", "next"]);
});

test("a file that cannot be read or is too large", async () => {
  const { a, b, settle } = await pair();
  const broken = { name: "gone", size: 5, slice: () => ({ arrayBuffer: () => Promise.reject(Error()) }) };
  a.files.add([{ name: "huge", size: TO_COMPUTER + 1 }, broken, named("next", "next")]);
  await settle();
  b.files.decide(true);
  await settle();
  assert.deepEqual(a.events.filter(e => !["queued", "offered"].includes(e[0])),
    [["unsuitable", "huge"], ["failed", "gone"]]);
  assert.deepEqual(b.events.at(-1), ["asked", "next"]);
});

test("protocol violations", async () => {
  const text = s => new TextEncoder().encode(s);
  const offer = (n, fields) => text("O" + String.fromCharCode(n) + JSON.stringify(fields));
  for (const bad of [text("O"), text("Z\x01"), text("O\x01{"), offer(1, ["a"]), offer(1, ["a", -1]),
    offer(1, ["a", TO_PHONE + 1]), offer(1, ["../a", 1]), offer(1, ["", 1]), offer(1, [1, 1]),
    offer(1, ["a", 1.5]), new Uint8Array(5000).fill(79)]) {
    const { a } = await pair();
    await assert.rejects(a.files.receive(bad), undefined, String(bad));
  }
  for (const bad of [offer(2, ["b", 1]), text("D\x01x"), text("E\x01")]) {
    const { a } = await pair();
    await a.files.receive(offer(1, ["a", 5]));
    await assert.rejects(a.files.receive(bad));
  }
  for (const bad of [text("D\x01"), text("D\x01sixsix"), text("E\x01"), text("E\x01" + "x".repeat(32))]) {
    const { a } = await pair();
    await a.files.receive(offer(1, ["a", 5]));
    a.files.decide(true);
    await assert.rejects(a.files.receive(bad));
  }
  const { a } = await pair();
  a.files.add([named("a", "hello")]);
  for (const bad of ["V\x01", "K\x015"]) await assert.rejects(a.files.receive(text(bad)));
  await a.files.receive(text("Y\x01"));
  for (const bad of ["Y\x01", "K\x010", "K\x01-1", "K\x01x", "K\x01999999"]) {
    await assert.rejects(a.files.receive(text(bad)), undefined, bad);
  }
  // Late packets of another file are not violations.
  for (const late of ["Y\x07", "N\x07", "K\x07x", "V\x07", "D\x07x", "E\x07", "C\x07"]) {
    await a.files.receive(text(late));
  }
});

test("held files have a limit that removal releases", async () => {
  const { a, b } = await pair();
  const file = { size: HELD };
  a.files.forget({ size: -HELD });
  await a.files.receive(new TextEncoder().encode('O\x01["a",1]'));
  assert.deepEqual(a.events, [["full", "a"]]);
  a.files.forget(file);
  await a.files.receive(new TextEncoder().encode('O\x02["a",1]'));
  assert.deepEqual(a.events.at(-1), ["asked", "a"]);
  b.files.close();
  await b.files.receive(new Uint8Array());
});

test("the speed comes from moved bytes and disappears in a stall", () => {
  let time = 0;
  const m = meter(() => time);
  assert.equal(m.rate(), 0);
  m.add(0);
  assert.equal(m.rate(), 0, "One reading is no speed");
  for (let pos = 100000; pos <= 2000000; pos += 100000) {
    time += 100;
    m.add(pos);
  }
  assert.equal(m.rate(), 1000000);
  // Slower. The old speed leaves the window after a few seconds.
  for (let i = 1; i <= 60; i++) {
    time += 100;
    m.add(2000000 + i * 1000);
  }
  assert.ok(Math.abs(m.rate() - 10000) < 500, String(m.rate()));
  time += 2400;
  assert.ok(m.rate() > 0);
  time += 200;
  assert.equal(m.rate(), 0, "Stalled");
  m.add(0);
  assert.equal(m.rate(), 0, "Started again");
  // Thousands of packets stay a short list.
  for (let i = 0; i < 100000; i++) {
    time += .01;
    m.add(i * 100);
  }
  assert.ok(Math.abs(m.rate() - 1e7) < 5e5, String(m.rate()));
});

test("resume verifies the local prefix and sends only the suffix", async () => {
  const data = randomBytes(BLOCK + 10);
  const engine = await createEngine(wasm);
  const reply = new Uint8Array(38);
  reply.set([89, 1]);
  new DataView(reply.buffer).setUint32(2, BLOCK);
  const hash = (await import("node:crypto")).createHash;
  reply.set(hash("sha256").update(data.subarray(0, BLOCK)).digest(), 6);
  for (const kind of ["ok", "changed", "bad offset", "guest"]) {
    const out = [];
    const files = transfers(engine, p => out.push(p), () => {});
    files.add([named("a", data)], kind !== "guest");
    const packet = reply.slice();
    if (kind === "changed") packet[6] ^= 1;
    if (kind === "bad offset") packet[5]++;
    if (kind === "guest" || kind === "bad offset") {
      await assert.rejects(files.receive(packet));
      continue;
    }
    await files.receive(packet);
    if (kind === "changed") {
      assert.deepEqual(out.map(p => p[0]), [79, 67]);
      continue;
    }
    assert.deepEqual(out.map(p => p[0]), [79, 68, 69]);
    assert.deepEqual(Buffer.from(out[1].slice(2)), data.subarray(BLOCK));
    assert.deepEqual(Buffer.from(out[2].slice(2)), hash("sha256").update(data).digest());
  }
});

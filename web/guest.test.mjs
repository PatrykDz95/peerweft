import { test } from "node:test";
import assert from "node:assert/strict";
import { answer, comparison, invitation as parse, trusted } from "./guest.js";

import { readFile } from "node:fs/promises";
import { createEngine } from "./engine.js";

const engine = await createEngine(await readFile(new URL("../peerweft.wasm", import.meta.url)));
const invitation = text => parse(text, engine);
const digest = Buffer.from(Array.from({ length: 32 }, (_, i) => i * 8));
const parts = ["2", "c0a80107" + "0a000005", "50000", "Abc123", "P".repeat(24),
  digest.toString("base64url"), "s".repeat(22)];
const text = parts.join(".");
const sha = digest.toString("hex").toUpperCase().match(/../g).join(":");
const offer = `v=0\r\na=mid:0\r\na=fingerprint:sha-256 ${sha}\r\n`;

test("the code gives a complete answer", () => {
  const code = invitation(text);
  assert.deepEqual(code.hosts, ["192.168.1.7", "10.0.0.5"]);
  assert.equal(code.fingerprint, sha);
  const lines = answer(code, offer).split("\r\n");
  for (const line of ["a=ice-lite", "a=mid:0", "a=setup:passive", "a=ice-ufrag:Abc123",
    "a=ice-pwd:" + "P".repeat(24), "a=fingerprint:sha-256 " + sha,
    "a=candidate:1 1 udp 2130706431 192.168.1.7 50000 typ host",
    "a=candidate:2 1 udp 2130706430 10.0.0.5 50000 typ host"]) assert.ok(lines.includes(line), line);
  assert.ok(!lines.join("").includes(code.secret));
});

test("reject every other text", () => {
  const change = (i, value) => parts.map((p, n) => n === i ? value : p).join(".");
  for (const bad of ["", text + ".", text + "\n", "\n" + text, change(0, "1"), change(1, ""),
    change(1, "c0a801"), change(1, "c0a80107".repeat(4)), change(1, "C0A80107"), change(2, "0"),
    change(2, "65536"), change(2, "080"), change(3, "a\r\nb=c"), change(3, "abcde"), change(4, "P".repeat(23)),
    change(5, "+".repeat(43)), change(6, "s".repeat(21)), parts.slice(1).join(".")]) {
    assert.throws(() => invitation(bad), undefined, JSON.stringify(bad));
  }
  for (const bad of ["", "a=mid:\r\n", "a=mid:a b\r\n"]) assert.throws(() => answer(invitation(text), bad));
});

test("the comparison shows this browser's certificate", () => {
  assert.equal(comparison(offer), "0008 1018 2028 3038");
  assert.equal(comparison(offer.toLowerCase()), "0008 1018 2028 3038");
  assert.throws(() => comparison("v=0\r\n"));
});

test("plain HTTP only from the computer in the code", () => {
  const code = invitation(text);
  const at = url => trusted(code, new URL(url));
  assert.ok(at("https://web.example.org/"));
  assert.ok(at("http://192.168.1.7:4000/"));
  assert.ok(!at("http://192.168.1.8/"));
  assert.ok(!at("http://web.example.org/"));
  assert.ok(!at("file:///index.html"));
});

test("Blood checks the shortest and longest codes and rejects non-ASCII input", () => {
  for (const [count, port] of [[1, "1"], [3, "65535"]]) {
    const value = ["2", "7f000001".repeat(count), port, ...parts.slice(3)].join(".");
    assert.equal(invitation(value).hosts.length, count);
    assert.equal(invitation(value).port, Number(port));
  }
  for (const bad of [text.replace("Abc123", "Abc12ą"), text + "\0", "x".repeat(100000)]) {
    assert.equal(engine.validGuestCode(bad), false);
  }
  assert.equal(engine.validGuestCode(text), true);
});

test("full ICE needs a single public address and a usable operator", () => {
  const full = "3.08080808.3478." + text.replace(parts[1], "01010101");
  const code = invitation(full);
  assert.equal(code.stun, "8.8.8.8:3478");
  assert.ok(!answer(code, offer).includes("a=ice-lite"));
  for (const bad of [full.replace("08080808", "7f000001"), full.replace("01010101", "0a000002"),
    full.replace("3478", "0000"), "3.08080808.3478." + text]) assert.throws(() => invitation(bad));
});

test("return code is authenticated and omits local addresses", async () => {
  const { phoneAnswer } = await import("./guest.js");
  const { createHmac } = await import("node:crypto");
  const lines = offer + "a=ice-ufrag:abcd\r\na=ice-pwd:" + "P".repeat(22) + "\r\n" +
    "a=candidate:1 1 UDP 12 192.168.1.1 5287 typ srflx\r\n";
  const secret = "S".repeat(22);
  await assert.rejects(phoneAnswer(lines, secret));
  const result = await phoneAnswer(lines + "a=candidate:2 1 UDP 15 8.8.8.8 3478 typ srflx\r\n", secret);
  const body = "pw3.08080808.3478.abcd." + "P".repeat(22) + "." + digest.toString("hex");
  assert.equal(result, body + "." + createHmac("sha256", secret).update(body).digest("hex"));
});

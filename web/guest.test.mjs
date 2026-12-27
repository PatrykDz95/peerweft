import test from "node:test";
import assert from "node:assert/strict";
import { createHmac, createHash, randomBytes } from "node:crypto";
import { invitation } from "./guest.js";

test("bind the authenticated answer to a single browser offer", async () => {
  const key = randomBytes(32);
  const exp = Math.floor(Date.now()/1000)+120;
  const session = await invitation(exp + "." + key.toString("base64url"));
  const offer = await session.offer("v=0\r\na=candidate:private\r\n");
  const [header,body] = offer.split(".");
  assert.deepEqual(JSON.parse(Buffer.from(body,"base64url")), ["offer",exp,"","v=0\r\n"]);
  const hash = createHash("sha256").update(offer).digest("base64url");
  function reply(binding) {
    const data = JSON.stringify(["answer",exp,binding,"v=0\r\n"]);
    const signed = header + "." + Buffer.from(data).toString("base64url");
    return signed + "." + createHmac("sha256",key).update(signed).digest("base64url");
  }
  await assert.rejects(session.answer(reply("different"), true));
  await assert.rejects(session.answer("x".repeat(32769), true));
  await assert.rejects(session.answer(reply(hash)+"x", true));
  assert.equal(await session.answer(reply(hash),true),"v=0\r\n");
  await assert.rejects(session.answer(reply(hash),true));
});

test("cancel interrupts an attempt", async () => {
  const fragment = Math.floor(Date.now()/1000+120) + "." + randomBytes(32).toString("base64url");
  const session = await invitation(fragment);
  session.close();
  await assert.rejects(session.offer("v=0\r\n"));
});

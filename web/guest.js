// One capability per tab. Never put the secret in signaling or storage.
const utf8 = new TextEncoder();
const encode = bytes => btoa(String.fromCharCode(...new Uint8Array(bytes)))
  .replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
function decode(s) {
  const bytes = Uint8Array.from(atob(s.replaceAll("-", "+").replaceAll("_", "/")), c => c.charCodeAt(0));
  if (encode(bytes) !== s) throw Error("Invalid encoding");
  return bytes;
}
const header = encode(utf8.encode('{"alg":"HS256","typ":"peerweft-guest-v1"}'));

export async function comparison(token) {
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", utf8.encode(token)));
  return Array.from(digest.subarray(0,8), n => n.toString(16).padStart(2,"0"))
    .join("").toUpperCase().match(/.{4}/g).join(" ");
}

export async function invitation(fragment) {
  if (!/^\d{10}\.[\w-]{43}$/.test(fragment)) throw Error("Invalid invitation");
  const [stamp, secret] = fragment.split(".");
  const expires = Number(stamp);
  let key = await crypto.subtle.importKey("raw", decode(secret),
    {name:"HMAC", hash:"SHA-256"}, false, ["sign", "verify"]);
  let state = "new", digest;
  function check(phase) {
    const left = expires - Date.now()/1000;
    if (state !== phase || left <= 0 || left > 150) throw Error("Invalid or expired session");
  }
  function close() { state = "closed"; key = null; }
  return {
    close,
    async offer(sdp) {
      check("new");
      state = "signing";
      const clean = sdp.split("\r\n").filter(l =>
        !/^a=(candidate:|end-of-candidates)/i.test(l)).join("\r\n");
      if (clean.length > 16384) throw Error("Offer too large");
      const payload = JSON.stringify(["offer", expires, "", clean]);
      const signed = header + "." + encode(utf8.encode(payload));
      const token = signed + "." + encode(await crypto.subtle.sign("HMAC", key, utf8.encode(signed)));
      digest = encode(await crypto.subtle.digest("SHA-256", utf8.encode(token)));
      check("signing");
      state = "waiting";
      return token;
    },
    async answer(token, confirmed) {
      check("waiting");
      if (!confirmed) { close(); throw Error("Declined"); }
      if (token.length > 32768 || !/^[\w-]+\.[\w-]+\.[\w-]+$/.test(token)) throw Error("Invalid reply");
      const [h, body, signature] = token.split(".");
      if (h !== header || !await crypto.subtle.verify("HMAC", key, decode(signature),
          utf8.encode(h + "." + body))) throw Error("Invalid signature");
      const text = new TextDecoder("utf-8", {fatal:true}).decode(decode(body));
      const sdp = JSON.parse(text)[3];
      if (typeof sdp !== "string" || sdp.length > 16384 ||
          JSON.stringify(["answer", expires, digest, sdp]) !== text) throw Error("Wrong reply");
      check("waiting");
      close();
      return sdp;
    }
  };
}

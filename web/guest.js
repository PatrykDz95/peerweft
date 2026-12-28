// The QR code holds the computer's half of the connection, so the browser can
// connect at once and nothing has to travel back. See PROTOCOL.md.
export const LABEL = "peerweft-guest-v2";

export function invitation(text, engine) {
  if (typeof text !== "string" || text.length > 150) throw Error("Bad length");
  if (text.startsWith("3.")) {
    const m = /^3\.([a-f0-9]{8})\.([1-9][0-9]{3,4})\.(2\..+)$/.exec(text);
    if (!m || +m[2] > 65535 || +m[2] < 1024) throw Error("Bad STUN");
    const host = m[1].match(/../g).map(x => parseInt(x, 16)).join(".");
    const result = invitation(m[3], engine);
    if (!publicV4(host) || result.hosts.length !== 1 || !publicV4(result.hosts[0]) ||
        result.port < 1024) throw Error("Bad address");
    return { ...result, stun: host + ":" + m[2] };
  }
  if (!engine.validGuestCode(text)) throw Error("Invalid code");
  const fields = text.split(".");
  const digest = atob(fields[5].replaceAll("-", "+").replaceAll("_", "/"));
  return {
    hosts: fields[1].match(/.{8}/g).map(
      h => h.match(/../g).map(b => parseInt(b, 16)).join(".")),
    port: Number(fields[2]), user: fields[3], password: fields[4], secret: fields[6],
    fingerprint: Array.from(digest,
      c => c.charCodeAt(0).toString(16).padStart(2, "0")).join(":").toUpperCase()
  };
}

// Built from checked fields only. The computer never sends a description.
export function answer(code, offer) {
  const mid = /^a=mid:([A-Za-z0-9_-]{1,16})\r?$/m.exec(offer);
  if (!mid) throw Error("Unexpected offer");
  return [
    "v=0", "o=- 0 0 IN IP4 0.0.0.0", "s=-", "t=0 0", ...(code.stun ? [] : ["a=ice-lite"]), "a=group:BUNDLE " + mid[1],
    "m=application 9 UDP/DTLS/SCTP webrtc-datachannel", "c=IN IP4 0.0.0.0", "a=mid:" + mid[1],
    "a=ice-ufrag:" + code.user, "a=ice-pwd:" + code.password,
    "a=fingerprint:sha-256 " + code.fingerprint, "a=setup:passive", "a=sctp-port:5000",
    "a=max-message-size:65536",
    ...code.hosts.map((h, i) =>
      `a=candidate:${i + 1} 1 udp ${2130706431 - i} ${h} ${code.port} typ host`),
    "a=end-of-candidates", ""].join("\r\n");
}

// The start of this browser's own certificate digest. The computer shows the
// digest of the certificate that it really received.
export function comparison(offer) {
  const own = /^a=fingerprint:sha-256 ((?:[0-9a-f]{2}:){31}[0-9a-f]{2})\r?$/im.exec(offer);
  if (!own) throw Error("Unexpected offer");
  return own[1].replaceAll(":", "").slice(0, 16).toUpperCase().match(/.{4}/g).join(" ");
}

// Plain HTTP is acceptable only from the very computer named in the QR code.
export const trusted = (code, { protocol, hostname }) =>
  protocol === "https:" || protocol === "http:" && code.hosts.includes(hostname);


function publicV4(ip) {
  const parts = ip.split(".");
  if (parts.length !== 4 || parts.some(p => !/^(0|[1-9][0-9]{0,2})$/.test(p) || +p > 255)) return false;
  const [a, b, c] = parts.map(Number);
  return a > 0 && a < 224 && a !== 10 && a !== 127 &&
    !(a === 100 && b >= 64 && b < 128) && !(a === 169 && b === 254) &&
    !(a === 172 && b >= 16 && b < 32) &&
    !(a === 192 && (b === 0 || b === 168 || (b === 88 && c === 99))) &&
    !(a === 198 && (b === 18 || b === 19 || (b === 51 && c === 100))) &&
    !(a === 203 && b === 0 && c === 113);
}

// Send only one endpoint, the local ICE credentials and certificate fingerprint.
export async function phoneAnswer(sdp, secret) {
  const u = /^a=ice-ufrag:([a-z0-9+/]{4,256})\r?$/im.exec(sdp);
  const p = /^a=ice-pwd:([a-z0-9+/]{22,256})\r?$/im.exec(sdp);
  const f = /^a=fingerprint:sha-256 ((?:[0-9a-f]{2}:){31}[0-9a-f]{2})\r?$/im.exec(sdp);
  const candidates = sdp.matchAll(/^a=candidate:\S+ 1 udp \d+ ([0-9.]+) (\d{4,5}) typ srflx\b/gim);
  const candidate = Array.from(candidates).find(m => publicV4(m[1]) && +m[2] >= 1024 && +m[2] <= 65535);
  if (!u || !p || !f || !candidate) throw Error("No mapped address");
  const hex = bytes => Array.from(bytes, n => Number(n).toString(16).padStart(2, "0")).join("");
  const body = ["pw3", hex(candidate[1].split(".")), +candidate[2], u[1], p[1],
    f[1].replaceAll(":", "").toLowerCase()].join(".");
  const encoder = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const tag = await crypto.subtle.sign("HMAC", key, encoder.encode(body));
  return body + "." + hex(new Uint8Array(tag));
}

// No invitation, address or message is written to this database.
// The browser serializes its own RTCCertificate through structured clone.
export async function phoneIdentity(action, certificate) {
  if (location.protocol !== "https:" || self !== top ||
      !["read", "add", "delete"].includes(action)) throw Error("Unavailable");
  const db = await new Promise((resolve, reject) => {
    const req = indexedDB.open("peerweft-phone", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("identity");
    req.onsuccess = () => resolve(req.result);
    req.onerror = req.onblocked = () => reject(Error("Storage unavailable"));
  });
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction("identity", action === "read" ? "readonly" : "readwrite");
      const store = tx.objectStore("identity");
      const req = action === "read" ? store.get("local") :
        action === "delete" ? store.delete("local") : store.add(certificate, "local");
      tx.oncomplete = () => resolve(req.result);
      tx.onerror = tx.onabort = () => reject(Error("Storage failure"));
    });
  } finally {
    db.close();
  }
}

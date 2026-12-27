// The QR code holds the computer's half of the connection, so the browser can
// connect at once and nothing has to travel back. See PROTOCOL.md.
export const LABEL = "peerweft-guest-v2";

export function invitation(text, engine) {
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
    "v=0", "o=- 0 0 IN IP4 0.0.0.0", "s=-", "t=0 0", "a=ice-lite", "a=group:BUNDLE " + mid[1],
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

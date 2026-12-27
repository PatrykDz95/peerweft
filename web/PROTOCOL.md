# Quick Connect v1 · experimental design

The guest service is separate from desktop pairing, TLS, stored peers and mesh.
Only the person at the PC can start a two-minute attempt. A trusted HTTPS
client receives a fresh 32-byte random secret in the QR URL fragment. Treat
anyone who sees the QR as holding the invitation. Do not send it over the
signaling channel. Strip the fragment before rendering, never log it, use no
third-party scripts, analytics or persistent storage. Do not deploy on an
origin that hosts untrusted scripts. The page provider is trusted with the
session. A copied URL or compromised client defeats this trust model.

Use compact JWS (RFC 7515) with a fixed HS256 header and the QR secret.
Credentials and network descriptions are authenticated, not encrypted.
Exchange only the signed tokens through a private channel. Never accept a key
or algorithm supplied by the token. Use Web Crypto and Python hmac.
Both implementations use unpadded canonical base64url and a bounded ASCII
JSON array [role, expiration, offerDigest, sdp]. The offer digest is empty in
offers. In answers it is the base64url SHA-256 of the entire signed offer.
The expiration is Unix seconds from the QR. Both sides enforce it and the PC
also enforces a monotonic deadline. Require one application media section
and a SHA-256 DTLS fingerprint. The browser initiates ICE. Send its initial
description without candidates. The PC must not dial guest-provided targets.
The PC gathers host candidates only. Disable public ICE services.

Before enabling data, require both users to approve the exchange and verify
the authenticated DTLS descriptions through WebRTC. Reject stale, substituted,
oversized or reused replies. One capability is valid for one attempt only.
Pause, cancel, expiry before authentication and shutdown invalidate the
attempt and close all streams. Do not reconnect automatically. Guest access
does not confer desktop trust or access to existing device lists, filesystem
paths, clipboard, relay, DNS or BLE. Limit the first probe to synthetic bytes.
No public deployment until the trust boundary and device behavior are reviewed.

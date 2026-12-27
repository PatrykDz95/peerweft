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

## Foreground guest trial

The binary probe is tested separately from the interactive guest channel.
The latter requires explicit approval before applying each description.
Before applying the offer the PC displays the first 16 hexadecimal digits
of the SHA-256 digest of the complete signed offer. Match all four groups
against the phone. Declining consumes the invitation. This catches mix-ups
between sessions. It cannot establish trust in compromised page code.
The browser creates one ordered, reliable `peerweft-guest-v1` data channel.
Each message carries exactly one Blood frame. Kind 3 is UTF-8 chat, initially
the reserved ping/pong exchange. Kind 4 is a guest file event. These meanings
are scoped to this channel. Nothing is passed to the desktop RPC dispatcher.

Only one file may be active at a time. O announces [name, size, SHA-256 hex]
as UTF-8 JSON. N declines. A grants credit for exactly one D fragment of up to
16 KiB, respecting the next Blood chunk boundary. After the final A, E asks
the receiver to verify the complete file. V confirms verified receipt.
On the PC a new destination is created exclusively after verification.
On the browser receipt means the bytes are ready for a separate download.
A simultaneous offer, invalid sequence, digest mismatch or interrupted
channel ends the session. Cancel by ending the session. No partial resume.
Each transfer allows 10 MiB plus working copies. A guest session expires
after 15 minutes online. Both directions share a budget of 20 file offers
and 50 MiB declared data, including declines. Exceeding it ends the session.
The PC also bounds input frames and rate-limits incoming traffic.

## Private setup

1. From a clean checkout run `python web/build.py`. Serve only the resulting
   `build/web/` directory on a dedicated trusted HTTPS origin. Use the
   application/wasm MIME type. Do not serve the repo, desktop profiles or logs.
   Apply web/_headers as response headers using a compatible host or
   equivalent server configuration. Confirm the live headers independently. The static host
   serves the app and is trusted with its code. It does not carry file data.
2. Install the base and optional desktop dependencies from [NETWORK.md](../NETWORK.md).
   Set `PEERWEFT_WEB_URL` to the dedicated HTTPS domain root with a trailing slash,
   then launch the desktop. Without a configured origin the feature stays hidden.
3. Choose “Połącz telefon”. Scan the QR privately on the same Wi-Fi. Press
   “Utwórz ofertę”. Pass the copied offer to the PC, copy it there and compare all four groups before approval.
   Send the copied reply back and press “Zatwierdź i połącz”. Use a separate
   trusted channel for these texts. Expire after two minutes if not connected.
4. Send a message and a disposable photo both ways. Download the file before
   ending the session. Keep the tab visible. If interrupted, start a fresh QR.
   Test denied saves, duplicate names, sleep, foreground return and cancellation.
   Record only device class, browser version, build and pass/fail.

No web origin is deployed or preconfigured. No TURN, external STUN, user
accounts, background transfer, persistent trust or automatic signaling.
This experiment does not authorize public hosting or claim an audited protocol.

# Quick Connect v2 · experimental design

A phone browser joins one computer for one foreground session. The person scans
a QR code, taps once and compares one short code. Nothing travels back by hand.
Version 1 needed a dedicated HTTPS domain and two long texts carried between the
devices. Version 2 reaches the same networks, because the computer never dialed
the guest in version 1 either. It replaces version 1 completely.

The guest service is separate from desktop pairing, TLS, stored peers and mesh.
A guest gets no device list, history, clipboard, relay, DNS, BLE or path. It can
exchange messages and offer files. Only the person at the computer can start it.

## The code

The part after `#` in the QR address, which a browser never sends to a server:

    2.<addresses>.<port>.<user>.<password>.<fingerprint>.<secret>

| Field | Content |
| --- | --- |
| addresses | One to three IPv4 addresses, eight lowercase hex digits each |
| port | One UDP port, the same on every address |
| user, password | ICE credentials, 6 and 24 letters or digits, about 142 random bits in the password |
| fingerprint | SHA-256 of the computer's fresh DTLS certificate, base64url |
| secret | 128 random bits, base64url |

Everything is new for each code. The page removes the fragment from the address
before doing anything else. The computer allows 120 seconds and one phone.
The state machine is `pw_trial` in [trial.blood](../trial.blood).

## Connecting

1. The browser creates an ordinary WebRTC offer and keeps it. It writes the
   computer's answer itself from the code: ICE-lite, DTLS passive, the known
   fingerprint and the listed addresses. See `answer` in [guest.js](guest.js).
2. The browser sends connectivity checks. The computer answers only a check with
   the right user name and message integrity. Everything else gets no reply. The
   computer never sends a check, contacts no other address and uses no STUN server.
3. The first phone that starts DTLS keeps the code. Checks from others are ignored.
   The browser accepts only the certificate from the QR code.
4. The browser opens one ordered, reliable channel `peerweft-guest-v2` and sends
   the secret. The computer compares it in constant time. A wrong one ends the attempt.
5. Both screens show the first 16 hex digits of the phone's certificate digest.
   The phone shows its own. The computer shows the one that DTLS really used. A
   difference means that another device used the code. The person approves within
   30 seconds or declines. Until then every other message ends the attempt.
6. The computer answers `ready` or `declined`.

A photograph of the screen is enough to try step 1, so the comparison matters.
It cannot reveal a changed page, see below.

## Where the page comes from

**From the computer, the default.** [guest_page.py](../guest_page.py) serves nine
fixed files over plain HTTP on the chosen address and a random port, only while a
code waits for a phone. The desktop first explains the risk and asks. Someone who
can change traffic in the same network can replace the page, read the secret and
take over the session, and the comparison would not show it. Use it on a trusted
network only. The page refuses a code that names another computer.

**From a dedicated HTTPS origin, optional.** Set `PEERWEFT_WEB_URL` to its root.
This removes the risk above and trusts the operator of that origin instead. The
[release gates](../WEB_SECURITY.md) apply. No origin is deployed or configured.

In both cases messages and files travel in DTLS between the browser and the
computer. Pages over HTTP have no `crypto.subtle`, so digests come from
[hash.blood](../hash.blood).

## Messages and files

Each channel message is one Blood frame. Kind 3 is UTF-8 text up to 4,096 bytes.
Kind 4 is a file packet: a tag, the sender's file number and a body. The two
directions are independent and carry one file each. More files wait in a queue.

| Tag | From | Body |
| --- | --- | --- |
| `O` | sender | JSON `[name, size]`. The number changes with each offer. |
| `Y`, `N` | receiver | Accept, or decline. `N` during a transfer stops it. |
| `D` | sender | Up to 16 KiB that do not cross a 262,144-byte Blood chunk |
| `K` | receiver | Bytes that it finished with, as decimal text |
| `E` | sender | SHA-256 of the whole file, computed while sending |
| `V` | receiver | The digest matches and the file is stored |
| `C` | sender | Stop this file |

Transfer rules are `pw_step`, the 512 KiB window is `pw_flow` and digests are
`pw_hash`. Both ends use the same Blood code. A packet with an old number is a
late reply to a cancelled file and is dropped. Any other surprise ends the session.

The computer accepts files up to 4 GiB. It writes to a temporary file, checks
free space first and moves a verified file into the usual inbox under a new name
if needed. The browser accepts up to 200 MiB per file and holds 500 MiB until the
person removes saved files, because it keeps them in memory. "Accept all" lasts
until the end of the session. Ordinary guest sessions have no partial resume.

A session ends when either side stops it, when the network is paused, after 15
minutes without messages or files, or after 2 minutes without a sign of the phone.
Without checks for 30 seconds the computer stops sending (RFC 7675). Up to 20
messages per second are accepted. A sender that ignores the SCTP window is cut off.

## Try it

1. Install the base and optional packages from [NETWORK.md](../NETWORK.md) and start
   the desktop. Phone and computer must be in the same trusted Wi-Fi. Guest networks
   often separate devices from each other.
2. Choose "Połącz telefon". Pick the address on that Wi-Fi. For local HTTP,
   acknowledge the risk only on a trusted network, then choose "Pokaż kod QR".
   Changing the address or generating another code requires fresh consent.
   A configured HTTPS origin skips the HTTP prompt.
3. Scan with the camera, tap "Połącz z komputerem", compare the codes and approve.
4. Send photos from the phone and a file to it. Save received files before leaving.
   Keep the tab in front and the screen on.

Physical phones have not been tested yet. Follow the phone section of
[TRIAL.md](../TRIAL.md) and record only device class, browser version, build and result.
No TURN, external STUN, accounts, background transfer or persistent trust.
This experiment does not authorize public hosting or claim an audited protocol.

### Optional HTTPS experiment · 2026-12-28

The default above remains LAN only. With a trusted dedicated HTTPS origin and
a chosen STUN server, check the Internet option on the computer for one
attempt. A bounded Binding transaction on the guest UDP port replaces the
local candidates with one public IPv4 mapping. The desktop still uses ICE-lite.
Restrictive filtering, short mapping lifetimes and blocked UDP can prevent
connection. There is no relay, background registration or automatic retry.

Instead of scanning, open the exact trusted HTTPS root and paste the full
one-use code copied from the desktop via a private channel. Never paste the
code into an unfamiliar page. The code is the same fragment as in the QR,
not a short lookup PIN. The page clears the input, validates it with Blood
and waits for an explicit connection click. Compare all four groups before
approval. Neither party can connect unattended. No origin is deployed here.

## Optional two-way ICE · v3

The trusted HTTPS workflow has an additional checkbox after choosing Internet
mode. Both devices must consent to the same STUN endpoint. The desktop uses
aiortc's controlled ICE transport. It resolves the configured operator once
and includes its public IPv4 address and UDP port in a versioned prefix
before the unchanged Blood-validated v2 invitation. The browser displays the
operator before creating its controlling WebRTC connection. No default
service, trickle signaling, automatic downgrade or relay is configured.

1. Choose full ICE, then scan or paste the invitation on the trusted HTTPS
   page. Check the STUN operator before agreeing. The initial lifetime is
   120 seconds including gathering time.
2. Copy the phone's response through the same private authenticated channel.
   It contains one public server-reflexive IPv4 candidate, ICE credentials,
   the phone certificate fingerprint and a Web Crypto HMAC-SHA256 tag over
   the ASCII body using the one-use invitation secret. Never log either code.
3. Paste once on the PC, select “Sprawdź odpowiedź”, then promptly select
   “Kontynuuj” on the phone. The PC allows 25 seconds for ICE. The browser
   uses the remote description without the ICE-lite attribute.
4. Verify all four groups before approval. No files or messages before
   approval. A new attempt requires fresh codes and fresh consent.

Each attempt uses a single candidate per side. Endpoint-dependent mappings,
NAT64, IPv6-only networks, UDP filters or expired mappings may still prevent
a connection. Keep both windows open. There is no unattended reconnection.

## Recovering after an interruption

A short interruption can recover within the existing WebRTC session.
Network status events do not prove reachability. If the connection ends,
save pending downloads first. Open the dedicated HTTPS root and obtain a
new invitation. The recovery button goes to that root when no downloads
remain. A home screen shortcut also opens the root without an invitation.
An IP change may need new candidates. This build cannot exchange them in
the background.

## Optional remembered browser

Ordinary guests still send the original one-time secret. On a dedicated
HTTPS page only, enrollment creates a fresh browser-managed RTCCertificate
and sends the secret with a .new suffix inside DTLS. The owner compares
codes, enters a local alias and explicitly approves. Only after ready does
the page add the certificate to IndexedDB. A failed save needs a fresh
enrollment and removal of the stale desktop record. One certificate per
browser origin, up to 16 pins per desktop profile. No automatic replacement.

For a return visit select the alias on the computer before generating a
new invitation. A p. prefix requests reuse and the phone sends the secret
with a .pin suffix. The prefix is a UI hint. The desktop independently
checks the requested mode and pins the complete DTLS digest before
comparison and again before approval. Neither mode grants unattended
access. Both v2 and v3 still need fresh signaling. The certificate is
linkable to anyone it is presented to. Use only your own trusted origin,
device and computer. Never forward a restricted code to another person.

### Remembered session permissions

Both endpoints need the matching build. After successful .new or .pin approval
the computer sends ready followed by a colon and one decimal digit from 1 to 7.
Bit 1 allows chat, bit 2 upload to the desktop and bit 4 download to the phone.
The browser enforces the selection and hides unavailable controls. Desktop
enforcement is independent of the UI. File offers still require acceptance.
The default one-shot exchange uses the original ready message.

### Optional phone upload resume

Deploy matching browser and desktop builds. A remembered phone with upload
permission receives an additional `:r` suffix on ready. Older pages reject
the extended reply. A new page accepts older replies without enabling resume.
Only an explicitly opted-in offer adds a third array item, "resume". Always
ask on desktop, even after accept-all. Y normally has an empty body. For
a checkpoint it has a big-endian uint32 byte offset followed by the 32-byte
SHA-256 of exactly that prefix. Require a positive 256 KiB multiple below
the file size. The browser reads and verifies the selected prefix locally
before sending any remaining data. On mismatch send C and require reselection.
The final E verifies the complete file. No credit is spent on skipped bytes.

### Session-only read-only folder inventory

Only the desktop can offer a folder, only for a remembered phone approved
for downloads. File-channel L followed by 16 opaque bytes and a UTF-8 JSON
array of [relative display name, size] rows replaces the inventory. L0
withdraws it. G followed by exactly those 16 bytes and one zero-based byte
index requests an item. Never interpret incoming text as a path. B0 means
busy and B1 means unavailable. A successful request uses normal O/Y file
transfer and normal size, credit, integrity and acceptance rules. No write,
rename, delete, polling or automatic refresh. An ordinary guest cannot
request entries. Deploy both sides from the same commit.

### Browser navigation and media selection

Folder navigation and search reuse the original L inventory. Neither changes
the order of wire indices. L0 clears names, filters and request callbacks.
A media batch (1–100 user-selected files) queues normal uploads, honoring
the existing resume checkbox. Count success only on V, never at 100% sent.
The desktop's optional date grouping and session-local duplicate detection
have no wire representation. No gallery enumeration or background backup.

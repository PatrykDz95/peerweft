# Threat model

Reviewed against [bc0bae8](https://github.com/PatrykDz95/peerweft/commit/bc0bae80fdd77493fa98c3c19ab03a8a2547448e) by reading the source, 2026-12-27. This is a design review, not an audit. The browser guest has its own model in [WEB_SECURITY.md](WEB_SECURITY.md), the direct exchange in [INVITATIONS.md](INVITATIONS.md).

## What is protected

| Asset | Where it lives |
| --- | --- |
| Identity key. Whoever holds it is this computer to every paired device. | `private.pem`, encrypted. Its password is in the system key store. |
| Trust decisions | `peers.json` |
| Messages and history | `activity.db`, encrypted like the key |
| Queue | `activity.db`, unencrypted paths |
| Received files | `Odebrane`, unencrypted. Marked as foreign on Windows and macOS. |
| Secrets of one session: QR code, invitations, ICE credentials | Memory. An exported invitation is a file that the user deletes. |

## Who may attack

| Attacker | Can | Must not be able to |
| --- | --- | --- |
| Stranger in the network | Read, block and change traffic, answer discovery, connect to open ports | Read content, act as a paired device, write files, stop the app for long |
| Paired device that turned hostile | Use every operation offered to peers | Write outside the inbox, skip an approval, act as another device, fill the disk |
| Mesh relay | See fingerprints, time and volume, drop traffic | Read or change the inner TLS stream |
| Someone with a copy of the profile folder | Read received files, device names and queued paths | Act as this computer |
| Supplier of a dependency, action or compiler | Run code in the app or in CI | Replace a pinned package, action or compiler unnoticed |

**Out of scope:** malware running as the same user, an administrator of the computer, a modified operating system. The system key stores do not stop a program that runs in the user's own session. A full-disk encryption of the computer is still recommended.

## Boundaries and controls

| Boundary | Control | Code |
| --- | --- | --- |
| Data port | TLS 1.3 with certificates from `peers.json` only, then a fingerprint match | `wire.context`, `Node.handle` |
| Pairing port | Open for 120 seconds after a click, one exchange at a time, a fresh code from commit and reveal, confirmed on both screens | `Node.exchange`, `pairing.py`, `policy.blood` |
| Frames and messages | Bounded length, allowed kinds per phase, strict schema, one canonical form | `main.blood`, `protocol.blood` |
| Files | Approval, name rules, reserve of free space, digest before the file appears, no replacement | `Node.receive`, `engine.blood` |
| Mesh | Off by default, separate consent to relay, inner TLS between the ends, hop and session limits | `mesh.py` |
| Direct connection | Invitation signed by the paired key, then the same mutual TLS inside | `invitation.py`, `direct.py` |
| Private DNS | Loopback only, private zone only | `private_dns.py` |
| Identity key | Encrypted at rest, fails closed | `keystore.py` |
| Load | Budgets per device, separate places for strangers, whole-message timeouts | `Node.greet`, `Node.enter`, `policy.blood` |

## Open findings

Severity assumes the attacker named above and default settings. The step refers to [SECURITY_ROADMAP.md](SECURITY_ROADMAP.md).

### F7 · Low · Traces of a key that was once unencrypted (S2, documented)

Encrypting an existing profile replaces the file. Old blocks on a drive, snapshots and backups may still contain the earlier copy. A new profile never writes the plain key, see [START.txt](START.txt).

### F8 · Low · Received files are not encrypted (S3)

Received files, the names of paired devices and the paths in the queue are readable for someone with a copy of the profile folder. Use full-disk encryption.

## Fixed findings

### F1 · High · The pairing code could be matched in advance (S5)

Up to bc0bae8 the code was the first 64 bits of a hash over the two certificate fingerprints. Nothing in it was fresh, and discovery announces the fingerprints before pairing starts. Someone who controlled the network could prepare one certificate for each victim so that both screens showed the same code. That is a birthday search of about 2^32 attempts, within reach of one graphics card. A reduced copy of the construction confirmed the scaling: 32, 40 and 44-bit codes matched after 2^16.6, 2^20.3 and 2^22.9 candidates. The comparison by two people did not exclude the attack.

[pairing.py](pairing.py) now uses commit and reveal. Each `Hello` carries a commitment to a fresh 256-bit nonce, bound to the role and the certificate. The nonce follows only after the other commitment has arrived. The code covers both certificates, names, ports and nonces. An attacker gets one guess in 2^64 per invitation. The order of messages is fixed, and there is no fallback to the old exchange: an older version is refused with a request to update.

Pairings made earlier keep working. If one of them was made in a network that someone else could control, remove it on both computers and pair again.

The code for a phone was never affected. It shows the digest of a certificate that the browser has just created, so an attacker would need a second preimage within two minutes.

### F2 · Medium · A paired device could grow the history without limit (S6)

Messages, clipboard text and channel events of one device now share a budget: 60 at once, then one per second. The history keeps the latest 5,000 entries and can be erased in the settings. SQLite overwrites deleted entries.

### F3 · Medium · Automatic acceptance could use the whole disk (S6)

2 GiB stay free when nobody is asked. Below that the person decides, and 64 MiB always stay free. Files on their way count, so parallel transfers cannot pass the check together. A device with automatic acceptance can still use the space above the reserve.

### F4 · Medium · Strangers could occupy every worker (S4)

Connections that have not signed in no longer use the workers of paired devices. Unknown addresses share 16 places, one address has at most 8. Addresses of paired devices do not count there. One paired device has at most 12 of 32 sessions. Someone who can forge addresses in the local network can still disturb it.

### F5 · Medium · Received files looked like local files (S6)

Files from computers and phones carry the internet zone on Windows and the quarantine attribute on macOS. On Linux they are never executable. FAT drives cannot store the mark.

### F8 · Low · Profile folder with wider permissions (S3, first part)

The desktop now takes an existing folder back (mode 0700), refuses a folder of another user and creates private files only. Trust and settings are replaced in one step and written through to the disk. On Windows the folder inherits the permissions of the user's data.

### F12 · High on Windows · A device name could contain HTML (S3)

Local questions used `QMessageBox.question`, which reads HTML. A paired device chooses its own name. A name such as `<img src=//host/x>` could make Windows contact that host and offer the user's login hash. All dialogs with foreign text now show plain text.

### F13 · Medium · File names could hide their ending (S6)

Direction controls make `photo<U+202E>gpj.exe` look like a picture. `main.blood` refuses them, invisible separators and C1 controls. Names from a phone are cleaned.

### F14 · Medium · Slow senders were not limited (S4)

Timeouts applied to each piece of a message. One byte every few seconds held a worker or the only pairing exchange. The timeout now covers the whole message.

### F15 · Low · Endless questions (S6)

A paired device could open many questions at once until the user agreed. Each device now has one open question. After three refusals in a row the next ones are postponed, up to five minutes.

### F8 · Low · Unencrypted history (S3, second part)

When the identity key is encrypted, senders and texts of the history are too: AES-256-GCM with a key derived from the same password. Each entry is bound to its time, so entries cannot be exchanged unnoticed. Older entries are encrypted at the next start. A system without a key store keeps them as they were.

### F10 · Low · Discovery identified the computer (S9)

Everyone in the network could read the chosen name while the app ran, also during a pause. The name is now announced only while an invitation is open. A pause ends the announcement. The settings can turn it off completely. While it is on, the permanent fingerprint stays visible, because paired devices find each other by it.

### F11 · Low · Channel messages had no signed author (S9)

A computer that forwards a message could change it or invent its author. The author now signs topic, text, message ID and time with the identity key, see [authorship.py](authorship.py). A device that is paired with the author drops a changed message without passing it on, and the original still arrives. Other devices show the author as unconfirmed, and so do messages that passed an older version. Every subscriber can read a message and sees the fingerprint of its author.

### F16 · Medium · Clipboard text was accepted unseen (S6)

The question did not show what would be copied. A paired device could place a command there that a terminal runs after pasting. The question now shows the beginning, makes line breaks and hidden characters visible and gives the length.

### F17 · Low · Long answers could fill the window (S9)

Service names and error texts of a paired device are cut and cleaned before they are shown.

### F6 · Medium · Python packages were pinned by version only (S7)

The `requirements*.txt` files now contain every package with its hashes, and pip refuses anything else. `lock.sh` builds them from the `.in` files, and CI checks that they match. A weekly run looks for published vulnerabilities. Pinning does not show that a package is honest.

### F9 · Low · Certificates ended without a successor (S4)

After one year every device had to be paired again. [renewal.py](renewal.py) now extends the trust:

- Thirty days before the end a device creates a new certificate with the same key. Its ID stays, because it comes from the first certificate.
- It offers the certificate to each paired device over a session that the current one has authenticated. The other side checks the key, the signature and the dates. `pw_renewal` in `policy.blood` allows this only in the last 45 days and for at most 400.
- A person on the other side confirms that the device is still theirs. This happens once a year for each device and at most once a day. An automatic extension would have kept a stolen computer trusted for ever, as long as somebody switched it on.
- Until the end of the old certificate both are accepted. Then the new one replaces it. A device that was not confirmed loses its access.
- Pairing refuses certificates that last longer than 400 days. Before, a modified client could present one without an end.

The key does not change, so this does not heal a stolen key. Use a new profile then. Whoever holds the key in the last 45 days can ask too, and the question cannot tell the two apart. Removing a lost computer by hand remains the fast way.

## Identity key at rest

- `private.pem` is an encrypted PKCS#8 file (PBES2, AES-256-CBC, written by `cryptography`). The password is 256 random bits, so the iteration count does not matter.
- The password is kept by DPAPI for the current user on Windows, the login keychain on macOS and the Secret Service (GNOME Keyring, KWallet, KeePassXC) on Linux. `key-store.json` names the store and the entry. On Windows it also holds the DPAPI blob, which only that user's account can open.
- The header of `private.pem` alone decides whether a password is needed. A missing store, entry or record stops the start with a message. There is no way back to an unencrypted key and no setting that turns this off.
- A system without a store keeps the key with owner-only permissions. The app says so at each start and in the settings, and encrypts the key as soon as a store works.
- The upgrade writes the password, reads it back, checks the encrypted key and only then replaces the file. A crash at any point leaves a key that opens.
- The password and the key are in the memory of the running process. Python cannot erase them reliably.

## Private Windows trial

The trial uses a clean managed Windows runtime, locked wheels, an explicit source list and a restricted Python module search path. Reject links, profile files and modified application sources before packaging and verify the extracted copy. A marker selects a separate default Qt profile. An explicit PEERWEFT_HOME still overrides it for disposable tests. This is not a security boundary against a local user who can replace binaries. The archive is unsigned. No upload step or public release is authorized. Verify the SHA-256 from the private delivery before opening. Never bypass Windows warnings.

## Optional remote guest experiment

A configured HTTPS origin is fully trusted with a single-use invitation. The
desktop contacts the displayed STUN operator only after per-attempt opt-in.
The lookup discloses a public address and port. Its unauthenticated result
is routing information only. Match endpoint and transaction, reject special
addresses and low ports. A malicious operator could still redirect checks to
a public address or deny service. It cannot grant file access. Require the
same DTLS fingerprint, invitation secret, comparison and approval as LAN.
There is no automatic fallback, saved guest or public deployment. Copying is
explicit and exposes the invitation to clipboard history and the private
channel used to forward it. The comparison must use an authenticated channel.

## Desktop convenience controls

Either side can end one transfer. The sender removes its queue entry, the
receiver deletes its unfinished file. Both close the connection at once, also
while the other person still decides. A running hash, or on Windows a write to
a peer that has stopped reading, finishes or times out first.
Delivered bytes cannot be retracted. The receiver answers the next automatic
attempt for the same file within ten minutes with a refusal, without a question.
After a lost connection the receiver keeps the private part for a resume.

Another thread ends a TLS connection only through `wire.hang_up`. Python's
`SSLSocket.shutdown` drops the encryption before it closes the socket, so the
transfer thread could have sent or accepted plain bytes in between.

Folder sending first lists the folder and asks with the number of files, the
size and the device. It then packs exactly the listed files into a ZIP in the
profile, readable only by the user, and deletes it with the queue entry or at
the next start. Hidden and system files are skipped and counted, for example
`.env`, `.git` or `desktop.ini`. Links, reparse points, other volumes, special
files, ambiguous names, the profile itself, over 10,000 entries, depth over 32
and more than 4 GB are refused. A file that changes meanwhile ends the packing.
The receiver never unpacks by itself. The ZIP is unencrypted on disk like the
source. Concurrent hostile local filesystem changes are outside this model.

The optional Windows shortcut starts only the packaged launcher after consent.
No service, elevation or background installation. Keep the unpacked application
in a directory writable only by its owner. Disable startup before moving it.
The optional web origin entered in the UI lasts for this application run only.

## Two-way phone ICE

A v3 invitation grants the holder the ability to submit one authenticated
candidate. The desktop user must explicitly paste and submit it. Validate a
bounded ASCII response, session HMAC, strict field grammar, one global IPv4
address and a non-privileged UDP port before passing any remote candidate to
aiortc. Do not parse remote SDP. Drop early and different-source checks. The
source filter uses the pinned aioice adapter and requires a regression test
on dependency upgrades. DTLS verifies the returned fingerprint. Comparison
and approval still apply. The tag proves possession, not device identity.
An invitation holder can nominate a different public destination. Only share
with trusted people. The STUN operator can observe interface mappings and
misdirect checks. Both devices must opt in. Clipboard history may retain
both codes. Browser gathering and desktop ICE consent freshness are managed
by their respective WebRTC libraries. There is no background retry.

The optional web/verify.py --pages operator check allows a single DNS label
below pages.dev. The input cannot supply a URL, port, fragment or path.
It contacts only nine fixed paths over verified HTTPS. Unexpected responses
fail verification. Keep deployment credentials and invitation text out of
this tool. The operator's IP is visible to the hosting service.

## Attended browser recognition

A dedicated HTTPS origin may request enrollment with a fresh WebRTC
certificate. The desktop stores only a validated local alias, origin, full
SHA-256 DTLS fingerprint and creation time in its profile database. A saved
pin expires after 30 days. A rollback before creation invalidates the lookup.
An invitation restricted to one pin rejects ordinary guests, enrollment,
other certificates and missing records. The engine rechecks before approval.
No fallback or automatic approval. A known fingerprint is linkable, and its
short comparison is stable. Never treat a displayed prefix as proof. Trust
depends on possession of the full browser certificate and fresh session
credentials. A hostile origin or compromised browser profile could use the
certificate. Keep an independent comparison and explicit approval. Removing
a pin does not block a person who receives a new unrestricted guest invite.

Remembered mode is optional and available only for a dedicated HTTPS page.
The browser persists its native RTCCertificate after successful enrollment.
The code never exports a private key or saves invitations. Origin operators
and other scripts on that origin could use the certificate. Avoid shared
devices. Clear the browser certificate and remove the desktop entry after
loss. Active removal in the dialog also ends that session. Desktop enrollment
and the browser write are separate transactions. A failed write can leave
an unusable pin and never implicitly switches a restricted invite to guest.

## Remembered device grants

Enrollment has no checked operations by default. Choose chat, upload to the
desktop and download to the browser independently. Previous grants appear
on the next approval screen for this pin. Explicit approval is still required.
Old records migrate with no grants. Reject malformed or zero grant selections.
Check every file packet direction and every local send command in the worker.
A denied incoming operation ends the session before file creation or display.
This does not confer directory access, background synchronization or automatic
file acceptance. Ordinary one-time guest sessions remain separately approved.

The live worker rechecks stored grants approximately once a second.
Missing, expired, changed or unreadable records close the session. This
is a polling interval, not a hard deadline. In-flight data may arrive
before shutdown. The desktop revoke control also signals stop directly.
Diagnostics keep only fixed local labels and minute in a bounded memory
queue, never network-provided error text or identifying fields.

### Desktop pairing retry budget

Five failed inbound pairing attempts within one minute pause new pairing
from that address for one minute after the last failure. Check before TLS
and again before exchange. Established mTLS traffic has a separate path.
Only 256 recent source records stay in process memory. Shared addresses may
share a cooldown. Rotation or restart may evict it. Already admitted work
can finish. This supplements the single-use invitation and comparison.
Keep protocol exceptions and source addresses out of the pairing log.

Settings shows the current profile's computers and phone records across
origins, including inactive records. Validate the displayed phone fields,
treat legacy grants as empty and recheck the selected record after explicit
confirmation. Deletion is scoped to the origin and full pin. No change to
guest access. The security list is a 50-entry memory-only summary of local
events using fixed labels, not a persistent audit log.

Package checking is a point-in-time comparison against a separately
trusted full SHA-256. It does not authenticate a publisher, detect rollback,
inspect ZIP contents, install software or protect against later replacement.
Keep automatic updates disabled until signed metadata and publisher trust
are available. A digest obtained with a compromised package is insufficient.

### Rendezvous prototype (not linked to the UI or exposed over a network)

The model only filters local availability for up to 16 previously verified
pairs per browser context. A host must assign slots from verified bindings,
serialize access, supply monotonic time and derive trust from local state.
Never treat the bit mask or generation as authorization. No message from
a broker may select a local operation, approve access or set trust.
Availability expires after 60 seconds. Manual approval is consumed once
within at most 10 seconds. Loss of trust cancels the lease. Neither a
lease nor approval replaces WebRTC identity verification or file grants.

No network authentication or cross-restart replay protection is implied.
A broker could learn contact timing or correlate identifiers. Before
connecting a transport, review pairwise identifiers, revocation, offline
expiry, authenticated fresh requests and metadata exposure. Keep QR and
manual codes usable without a broker. Never publish raw invitations.

The mailbox tests assume the caller has verified the recipient binding,
session and generation together. Synthetic session numbers and a boolean
are test fixtures, not a way to authenticate network messages. Delivery
may request the local prompt only. A trusted host must independently issue
approval. After restart require a new authenticated session before accepting
any request, even if a generation number repeats.

Opt-in remembered uploads may retain one private incomplete file per
running profile for up to ten minutes after transport loss or browser
disconnect. This is plaintext in the private profile directory. Checkpoint
metadata and hash state stay in memory. A crash can leave a part until
startup cleanup. The timer, profile close, phone removal and upload grant
removal discard retained state. Resume requires the same HTTPS origin,
certificate, exact offered name and size plus fresh approval. Matching
name and size alone do not authenticate content. Verify the prefix and
complete file. Explicit transfer cancellation does not retain active data.

The folder button is a separate, explicit grant per foreground session,
restricted to a remembered phone approved for downloads. Confirmation
discloses relative names, sizes and file contents including nested files.
The desktop surveys a fixed list, excludes the profile, hidden descendants,
hard-linked files and files over 200 MiB, rejects links and bounds the
listing to 100 files and one frame. New files require another share.
Requests use a session inventory nonce and one index under the chat rate
limit. There is no remote path parser. Reject replacement or metadata
changes before serving and recheck the handle during transfer. This is
not isolation from malicious local administrators or a transactional
filesystem snapshot. Withdrawal cancels the shared outgoing offer or
transfer and drops the inventory. Already received data cannot be recalled.

Clear the inbound source cooldown inside the same lock as the successful
peer commit. A finishing worker must never erase newer failures.

Direct desktop message history uses the authenticated peer ID in the same
protected record as message text. No separate unencrypted conversation
index on disk. Names and legacy activity never select a conversation.
Drafts and failed deliveries stay scoped to the original recipient in
memory. File events and channel messages are activity, not direct chat.

The phone dialog never decodes an image on receipt. The explicit preview
reads a single regular, non-symlink inbox file with a 12 MiB limit. Only
JPEG and PNG are accepted, using explicit Qt decoders, a 16 MP pixel budget
and a maximum side of 8192 pixels. Keep Qt patched. This is not a sandbox.

### Automatic desktop copies

The recursive grant is separate from the original flat folder grant. It
authorizes future visible files in the chosen tree for one paired ID. The
root identity is checked on each scan for new grants. Both modes reject the
active profile and its ancestors. Tree copies use the manual ZIP inventory
limits (including skipped entries), reject hard links and never extract
anything on receipt. Staging uses a private directory under the profile.
A crash can leave cleartext ZIPs there until the next Backup startup.
Stopping the rule interrupts the active send but cannot recall received
bytes. The receiver's ordinary file approval and disk limits still apply.
Size and mtime select changes. They cannot detect edits preserving both.
Do not watch trees writable by untrusted local processes or other profiles.

### Phone browser and local media copies

Search and folder navigation operate on the existing session-only manifest.
Search terms never go over the wire. Selection uses the original index, not
a filtered row number. Withdrawal and disconnect clear the DOM and handlers.
The media picker is a convenience filter, not file type validation. The PC
still approves uploads, and no new packet, remote write grant or file probe
is exposed. A verified receipt means the computer accepted those bytes. It
does not guarantee an independent copy on another disk.

Dated filing is off by default and scoped to one desktop session. It applies
to matching filename extensions on all uploads at completion. Only the PC
chooses the date and folder. Refuse redirected subfolders, publish by
no-clobber hard link and keep OS origin marks. Unsupported filesystems can
fail this optional mode. The receiver caches the last 1024 verified digests
in memory and rechecks file identity and metadata before suppressing a repeat.
Both new and duplicate copies require complete uploads and have the same
receipt. Do not rely on this cache across sessions or after local edits.

## Attended sync1

Only a paired desktop inside the established authenticated transport can
request sync1. Node checks peer identity and normal admission. One exchange
per node, an explicit volatile grant per peer on each PC, and an independent
approval on both sides for changed files. Automatic file acceptance,
phone grants and ZIP watches confer no access. Grants disclose the visible
relative names, sizes and SHA-256 digests to the peer before plan approval.
A dishonest peer can lie about its own inventory or receipt. Never rely
on an acknowledgement as evidence of a durable off-site backup.

Phase 2 data frames carry GRANT, a bounded binary manifest (16-byte grant
ID then repeated 4-byte big-endian size, 32-byte digest and NUL-terminated
UTF-8 relative name), P plus direction codes, OK, ordered file chunks,
READY and DONE. No absolute host paths are sent. The client sends first.
Both sides calculate the plan locally, compare mirrored actions, snapshot
outgoing bytes before transmission and verify all received bytes before
publication. The grant pair scopes the in-memory baseline. Pause invalidates
the generation. Forgetting or revoking a grant interrupts the active socket.
The exchange has a four-minute budget checked between operations.

Reject case and canonical Unicode collisions, traversal, redirects and
multi-link files. Recheck roots and existing data. Stage under a private
temporary folder on the destination volume. Keep the system origin mark
where supported. Publishing uses a no-clobber link and preserves displaced
versions. This is not a distributed transaction. A crash or I/O error can
leave a partial batch, a hidden .peerweft-stage-* directory or an original
under .peerweft-versions. Inspect both roots before retrying. Historical
versions are cleartext, take disk space and are not pruned automatically.
Concurrent hostile local path changes are outside the threat model.

### Pairing completion order

Both users still compare the code and decide independently. A positive
server reply now follows the client decision, successful local trust file
replacement and publication to the authenticated listener. A failed
server write grants no new access. Re-pairing resets the local sync grant.
As with other distributed decisions, disconnection after the server
commit or failure of the client's disk may leave one-sided trust. Remove
the peer on both devices before retrying an ambiguous pairing.

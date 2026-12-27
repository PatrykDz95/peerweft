# Threat model

Reviewed against [bc0bae8](https://github.com/PatrykDz95/peerweft/commit/bc0bae80fdd77493fa98c3c19ab03a8a2547448e) by reading the source, 2026-12-27. This is a design review, not an audit. The browser guest has its own model in [WEB_SECURITY.md](WEB_SECURITY.md), the direct exchange in [INVITATIONS.md](INVITATIONS.md).

## What is protected

| Asset | Where it lives |
| --- | --- |
| Identity key. Whoever holds it is this computer to every paired device. | `private.pem`, encrypted. Its password is in the system key store. |
| Trust decisions | `peers.json` |
| Messages, history, queue | `activity.db`, unencrypted |
| Received files | `Odebrane`, unencrypted |
| Secrets of one session: QR code, invitations, ICE credentials | Memory. An exported invitation is a file that the user deletes. |

## Who may attack

| Attacker | Can | Must not be able to |
| --- | --- | --- |
| Stranger in the network | Read, block and change traffic, answer discovery, connect to open ports | Read content, act as a paired device, write files, stop the app for long |
| Paired device that turned hostile | Use every operation offered to peers | Write outside the inbox, skip an approval, act as another device, fill the disk |
| Mesh relay | See fingerprints, time and volume, drop traffic | Read or change the inner TLS stream |
| Someone with a copy of the profile folder | Read everything except the identity key | Act as this computer |
| Supplier of a dependency, action or compiler | Run code in the app or in CI | Do so unnoticed. See F6. |

**Out of scope:** malware running as the same user, an administrator of the computer, a modified operating system. The system key stores do not stop a program that runs in the user's own session. A full-disk encryption of the computer is still recommended.

## Boundaries and controls

| Boundary | Control | Code |
| --- | --- | --- |
| Data port | TLS 1.3 with certificates from `peers.json` only, then a fingerprint match | `wire.context`, `Node.handle` |
| Pairing port | Open for 120 seconds after a click, one exchange at a time, confirmed on both screens | `Node.exchange`, `policy.blood` |
| Frames and messages | Bounded length, allowed kinds per phase, strict schema, one canonical form | `main.blood`, `protocol.blood` |
| Files | Approval, name rules, free space, digest before the file appears, no replacement | `Node.receive`, `engine.blood` |
| Mesh | Off by default, separate consent to relay, inner TLS between the ends, hop and session limits | `mesh.py` |
| Direct connection | Invitation signed by the paired key, then the same mutual TLS inside | `invitation.py`, `direct.py` |
| Private DNS | Loopback only, private zone only | `private_dns.py` |
| Identity key | Encrypted at rest, fails closed | `keystore.py` |

## Open findings

Severity assumes the attacker named above and default settings. The step refers to [SECURITY_ROADMAP.md](SECURITY_ROADMAP.md).

### F1 · High · The pairing code can be matched in advance (S5)

The code on both screens is the first 64 bits of a hash over the two certificate fingerprints. Nothing in it is fresh, and neither side commits to a value before it sees the other one. Discovery announces the fingerprints before pairing starts.

Someone who controls the network during pairing can therefore prepare two certificates, one for each victim, so that both screens show the same code. That is a birthday search, about 2^32 attempts instead of 2^64. A reduced copy of the construction confirmed the scaling: 32, 40 and 44-bit codes matched after 2^16.6, 2^20.3 and 2^22.9 candidates. The full size is within reach of one ordinary graphics card. Such an attacker ends up paired with both computers and can read and change everything between them.

Existing pairings made in a network without an active attacker are not affected. Until the fix, pair only in a network that nobody else controls. A correct comparison does not exclude this attack.

Direction: each side sends a commitment to a random nonce, reveals it after receiving the other commitment, and both derive the code from both fingerprints and both nonces. An attacker then has one guess per attempt. This changes the pairing schema in `protocol.blood`. Do not only lengthen the code and do not fall back to the old exchange silently.

The code for a phone is different. It shows the digest of a certificate that the browser has just created, so an attacker would need a second preimage within two minutes.

### F2 · Medium · A paired device can grow the history without limit (S6)

`text` and `event` store up to 4,096 characters each. There is no rate limit and nothing prunes `activity.db`. Direction: a budget per peer and a maximum size of the history.

### F3 · Medium · Automatic acceptance can use the whole disk (S6)

`pw_admit` accepts a file that takes all of the free space. With automatic acceptance on, a paired device can fill the disk without a question. Direction: keep a reserve free and give automatic acceptance its own quota.

### F4 · Medium · Strangers can occupy every worker (S4)

One address may hold 8 of 16 workers before it proves an identity. Two addresses can hold all of them, up to 8 seconds each, and repeat. Paired devices then cannot connect. Direction: keep workers for connections that already passed the handshake.

### F5 · Medium · Received files look like local files (S6)

Windows and macOS do not learn that a file came from another computer, so opening a received program shows no warning. Direction: `Zone.Identifier` on Windows and the quarantine attribute on macOS.

### F6 · Medium · Python packages are pinned by version only (S7)

`requirements*.txt` contain no hashes and leave transitive packages open. GitHub actions and the Blood compiler are already pinned by digest. Direction: complete hashed lock files and `pip install --require-hashes` in CI and in `stage_desktop.py`.

### F7 · Low · Traces of a key that was once unencrypted (S2, documented)

Encrypting an existing profile replaces the file. Old blocks on a drive, snapshots and backups may still contain the earlier copy. A new profile never writes the plain key, see [START.txt](START.txt).

### F8 · Low · Other profile data (S3)

History, trust and received files are not encrypted by the app. The app creates the profile folder for its user only, but does not correct an existing folder with wider permissions.

### F9 · Low · Certificates do not rotate (S4)

They last one year and revocation is local. A lost computer must be removed on every other one by hand.

### F10 · Low · Discovery identifies the computer (S9)

The chosen name and the permanent fingerprint are visible to everyone in the network while the app runs.

### F11 · Low · Channel messages have no signed author (S9)

Every subscriber that forwards a message can change it. This is documented in [README.md](README.md).

## Identity key at rest

- `private.pem` is an encrypted PKCS#8 file (PBES2, AES-256-CBC, written by `cryptography`). The password is 256 random bits, so the iteration count does not matter.
- The password is kept by DPAPI for the current user on Windows, the login keychain on macOS and the Secret Service (GNOME Keyring, KWallet, KeePassXC) on Linux. `key-store.json` names the store and the entry. On Windows it also holds the DPAPI blob, which only that user's account can open.
- The header of `private.pem` alone decides whether a password is needed. A missing store, entry or record stops the start with a message. There is no way back to an unencrypted key and no setting that turns this off.
- A system without a store keeps the key with owner-only permissions. The app says so at each start and in the settings, and encrypts the key as soon as a store works.
- The upgrade writes the password, reads it back, checks the encrypted key and only then replaces the file. A crash at any point leaves a key that opens.
- The password and the key are in the memory of the running process. Python cannot erase them reliably.

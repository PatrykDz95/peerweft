# Offer and answer files

Version 1 of the manual exchange for the [direct trial](NAT_TRAVERSAL.md). The format and checks are implemented in [invitation.py](invitation.py) and [trial.blood](trial.blood). The desktop creates and imports them under **Dostęp i kopie → Połączenie bezpośrednie**, as files or as text through the clipboard. No network request reaches this code.

## Format

One line of ASCII, at most 32 KiB: a JWS compact serialization ([RFC 7515](https://www.rfc-editor.org/rfc/rfc7515.html)) signed with ES256. The signing key is the P-256 key behind the certificate that the other computer pinned while pairing. Signing and verification use `cryptography`. There is no other key, algorithm or certificate chain.

The header is the constant `{"alg":"ES256","typ":"peerweft-invitation-v1"}`. The reader compares it byte for byte and never selects an algorithm from the file. Any incompatible change needs a new `typ`.

| Claim | Meaning |
| --- | --- |
| `role` | `offer` or `answer` |
| `sid` | Random 128-bit ID of this attempt. The answer repeats it. |
| `sender`, `recipient` | Full fingerprints of the two paired certificates |
| `offer` | Empty in an offer. In an answer, SHA-256 of the signed part of the exact offer. |
| `issued`, `expires` | UTC seconds, at most 600 apart. An answer never expires after its offer. |
| `sdp` | Complete description after gathering, at most 16 KiB |

Claims are accepted only in the exact encoding that Blood produces. Unknown, missing, repeated and reordered fields fail.

## Order of checks

1. Size, structure and header.
2. Signature against the pinned certificate of the peer selected by the user. The certificate must match the stored fingerprint and be within its validity period.
3. Canonical claims and the description policy below.
4. Sender, recipient, role and time. Two minutes of clock skew are tolerated for `issued`, none for `expires`.
5. For an offer: the `sid` was not used before. For an answer: `sid` and `offer` match the live attempt, which is still waiting.

The transport receives a description only after all five. The step that consumes the answer is atomic, so a second import cannot apply it again. A refused answer leaves the offer waiting, because choosing the wrong file is an ordinary mistake.

## Description policy

Exactly one data channel section, finished gathering, one set of ICE credentials, one SHA-256 certificate fingerprint and the expected `setup` role. Printable ASCII with CRLF only, so that the host's parser cannot see other lines than the validator.

Between 1 and 32 candidates, all UDP with literal addresses, of type `host` or `srflx`. The related address of a mapped candidate is never contacted. Names (including `.local`), relayed, peer-reflexive and TCP candidates fail. So do multicast, unspecified and link-local IPv6 addresses, and IPv6 forms that embed IPv4. Loopback is accepted only with `PW_LOOP`. `Direct` drops its own addresses that break these rules before export, so that one unusual network adapter does not spoil the invitation.

## Lifecycle

`idle → gathering → waiting → checking → authenticated → closed`. Only the offering side waits. The answering side goes from gathering to checking.

- Each attempt has a new ticket. A result from a cancelled attempt cannot advance or close its successor.
- An attempt ends 600 seconds after it began, on the monotonic clock. After importing an answer the offering side has 30 seconds to connect. `Node.watch` closes overdue transports.
- Pause, forgetting the peer, pairing it again and shutdown close the attempt. A restart loses it, by design.
- If both sides made an offer, the one from the lower fingerprint stays. The other computer answers it. Both sides reach the same result without talking to each other.

## Trust boundary

- **Signed, not encrypted.** Anyone who reads a file sees both fingerprints, local addresses, the public address if STUN is on, and the ICE credentials. They cannot alter it or use it to pass Peerweft's TLS. Use a private channel.
- A valid file proves possession of the paired key. It does not prove that the sender is honest: a paired peer can name addresses of its choice within the policy above. Application traffic still needs the mutual TLS handshake inside the channel.
- Used offer IDs live in memory (the last 1,024). After a restart, an unexpired offer could be answered again. That produces an answer nobody is waiting for.
- The identity key also signs TLS 1.3 handshakes. The inputs cannot collide: a TLS 1.3 signature covers 64 spaces first, and a file starts with a fixed Base64 header.
- Descriptions, credentials and file contents are never logged, stored in the profile or placed in error messages.
- `export` creates a new file readable only by the current user and never overwrites one. The user deletes it on both computers after the exchange. The desktop says so when it shows an invitation. Do not commit `*.pwinvite` files.

## Tests

`PW_LOOP=1 python -m unittest -v test_invitation` uses two paired profiles and a fake transport that records every call. `test_ice.py` and `test_direct.py` repeat the exchange with real WebRTC descriptions on loopback. `natlab.py` carries it across two routers.

# Direct connections without a VPS

**Start here for the next implementation session.** This is a plan. The TCP and relay features in [NETWORK.md](NETWORK.md) are already available. Direct ICE connections are still unimplemented.

## Handoff as of 2026-12-26

- Product goal: two previously paired computers on different networks exchange a message and a file without a VPS, port forwarding or a third Peerweft node. The desktop user should need no terminal.
- Code baseline: [3938bbd](https://github.com/PatrykDz95/peerweft/commit/3938bbdff9eb879c37778f02b31d85630db4cb84). Start from current main, preserve newer work and check open PRs before editing.
- Verified at handoff: 48 Python tests against the bundled WebAssembly engine and the offscreen Qt test passed on Linux with loopback. No two-NAT field result exists. No new runtime dependency was added for this plan.
- **Next task: N1.** Start in `test_nat.py` with a regression test that fails if the direct-only trial calls `Mesh._route`, opens a standby connection for the trial, or silently succeeds over existing TCP. Then implement the smallest opt-in seam in `mesh.py`. Do not wait for physical computers.
- Suggested branch: `feat/direct-ice`. Keep repository prose, tests, identifiers and commit messages in English. Match existing Polish desktop labels. Keep the experiment off by default.

## What “without a VPS” means

The first trial uses two computers and a manual offer/answer exchange. A user sends the small offer file to the other computer over an existing trusted private channel and returns the answer the same way. Both instances stay open. No Peerweft account, hosted signaling service, TURN relay or third paired node is needed for this experiment.

**Zero external services** is a separate test mode. Use only host candidates and the manual exchange. This can work on a LAN or with directly reachable addresses. It cannot promise connectivity across two home routers. **Internet mode** may use an explicitly configured STUN service to learn a mapped address. Show the operator and privacy implications before contact. STUN sees the public network address. Do not select a public provider silently. STUN does not exchange offers or relay files.

A direct connection can fail with restrictive NATs or blocked UDP. Report this honestly. Keep the existing opt-in relay mode available as a separate user choice. Defer DHT, hosted signaling, automatic router changes, VPN interfaces, internet pairing and account systems. The first release requires both users to exchange the files again after sessions expire.

## Read the code in this order

| Location | Current behavior and integration point |
| --- | --- |
| [mesh.py](mesh.py) | `Mesh.direct` opens TCP. `Mesh.connect` prefers direct TCP and can enter `_route`. `_standby` requires a reachable neighbor. A successful reverse slot is not proof of direct ICE. |
| [node.py](node.py) | `Node.connect`, `handle`, `call`, `ping` and `push` implement per-request streams. Observe the admission semaphore, generation checks, pause, close and forget paths. |
| [wire.py](wire.py) | Reuse TLS contexts, pinned fingerprints, bounded reads, framing and typed replies. Each request expects an ordered byte stream. An address learned over UDP is not a TCP endpoint. |
| [policy.blood](policy.blood), [protocol.blood](protocol.blood) | Put portable state transitions, limits and trial selection rules in Blood. Keep OS I/O, Qt and third-party transports in the host. Do not duplicate the wire protocol. |
| [desktop.py](desktop.py) | Extend `Window.peer_network`, `status` and `detail`. Use Qt signals for worker results. Keep the separate GTK experiment out of this change. |
| [private_dns.py](private_dns.py) | Only authenticated direct IP addresses suitable for existing services belong in A/AAAA. Never publish an ICE candidate, relay IP or local socket adapter as the destination. |
| [test_mesh.py](test_mesh.py), [gui_test.py](gui_test.py) | Reuse temporary profiles, paired loopback peers and offscreen Qt. Check interoperability with the baseline using [compatibility.py](compatibility.py). |

## Proposed transport and first decision

Evaluate a maintained WebRTC implementation such as `aiortc` on Python 3.12 with one ordered, reliable data channel per request over a live peer connection. Run a small experiment before pinning dependencies. Check wheel availability, license metadata, bundle size, headless CI and whether a data-only application can avoid unnecessary media dependencies. Record the decision and alternatives in this document. Do not hand-roll ICE, DTLS or reliable UDP.

Use one private asyncio loop for transport operations and marshal calls from the existing threaded host. Adapt each data channel to a local socket pair. Pass the application end through the existing TLS machinery on both sides. Use bounded chunks, backpressure and explicit close propagation. A 256 KiB Peerweft frame may span many data-channel messages. Test fragmentation in both directions. Keep one peer connection alive long enough for background probes, chat and file transfers. The transport must own the live ICE sockets from gathering through use.

Preserve paired identity checks inside the transport. Before applying remote descriptions, bind the exchange to the selected paired identity using a reviewed authenticated signaling mechanism. Verify origin, recipient, role, offer ID, freshness and integrity including the complete description. Use established libraries. Never invent cryptography or transmit private keys. Treat candidate and session information as sensitive and short-lived. If authentication is unresolved, keep the prototype local and do not enable WAN mode.

## Seven development days

Dates are suggested working slots. Move unfinished checks forward and record actual results. No scheduled jobs or unattended deployments are implied.

### N1 — 27 Dec · Isolate the experiment

- [ ] Add failing tests for direct-only mode with the existing TCP route available and with all ordinary paths unavailable. Inject a fake transport and count every path attempted. Keep ordinary LAN and legacy mesh behavior unchanged.
- [ ] Define a per-peer transport interface for opening a request stream, accepting one, observing state and closing the session. Distinguish TCP, ICE direct, relay and disconnected in route metadata. Migrate consumers of `Mesh.routes` together.
- [ ] Verify explicit trial failure never falls through to a relay and never retries a request after its first bytes. Run the existing suite plus the new tests.

### N2 — 28 Dec · Prove two-way communication locally

- [ ] Build an isolated two-peer spike with no external ICE servers and no media tracks. Generate one complete offer and one complete answer after gathering finishes. Disable implicit default STUN servers and check for unexpected outbound requests.
- [ ] Exchange bytes in both directions on two channels. Exercise cancellation, connection timeout, repeated open/close and resource cleanup. Record the selected transport library and platform constraints.
- [ ] Exit when the spike passes without the internet, a VPS or the existing relay. Treat this as a host-candidate test only.

### N3 — 29 Dec · Exchange invitations safely

- [ ] Define a separate, versioned offer and answer envelope with a size cap, expiry, random session ID, paired identities, role and complete transport description. Bind the answer to the specific offer. Reject malformed, oversized, replayed, expired, wrong-peer or modified files before dialing.
- [ ] Implement portable lifecycle rules in Blood. Suggested states: idle → gathering → waiting → checking → authenticated → closed. Cancel on pause, unpair, identity change or shutdown. Give each attempt a fresh generation.
- [ ] Keep live credentials in memory apart from explicit temporary export files. Explain deletion to the user. Test invalid transitions, simultaneous offers, clock skew and late replies. Do not log descriptions, credentials or candidate addresses.

### N4 — 30 Dec · Carry real Peerweft traffic

- [ ] Connect the reliable transport to `Node.handle` and `Node.connect`. Preserve mutual TLS, the selected fingerprint and existing authorization checks. Enforce admission limits before allocating workers. Do not accept arbitrary network targets.
- [ ] Send a ping, chat message, approved clipboard text, empty file and 8 MiB test file in both directions. Compare file contents. Test a slow receiver, partial frames, concurrent probes and a disconnect halfway through a transfer.
- [ ] Reconnect with a fresh exchange. Verify resume, no duplicate message, no partial final file and no queued delivery to a forgotten device. Demonstrate rejection of a mismatched endpoint certificate.

### N5 — 31 Dec · Make the trial usable from the desktop

- [ ] Add “Połączenie bezpośrednie” to the selected peer. A chooses “Utwórz ofertę”. B chooses “Wczytaj ofertę” and “Zapisz odpowiedź”. A chooses “Wczytaj odpowiedź”. Both can cancel. Keep the UI responsive while gathering.
- [ ] Show the active path and precise failures: waiting for answer, expired, incompatible version, no direct route, identity rejected, disconnected. Only label a route connected after the application handshake and authenticated ping.
- [ ] Check the actual selected ICE candidate pair using a supported API or equivalent transport evidence. If unavailable, record the limitation. Never infer the path from latency. Exercise success, cancellation and timeout in offscreen Qt.

### N6 — 1 Jan · Add optional STUN and regression coverage

- [ ] Expose an optional operator-selected STUN endpoint with clear consent. Keep TURN and existing relays disabled in the direct trial. Test unavailable STUN and blocked UDP with controlled fixtures. Verify the app stops trying within a bounded time.
- [ ] Keep regular CI offline. Add an isolated two-NAT test where the runner permits it, otherwise document the skipped topology. Check Windows, Linux and macOS results individually. Do not count a queued job as a pass.
- [ ] Run the clean build, both test suites, GUI and earlier-client checks below. Update [NETWORK.md](NETWORK.md) and [START.txt](START.txt) only for behavior that actually exists.

### N7 — 2 Jan · Field trial when hardware is available

- [ ] First pair A and B on a trusted LAN and compare both codes. Put A on home broadband and B on a different network such as a cellular hotspot. Disable any existing VPN, relay and standby paths for this trial. Do not change router settings.
- [ ] Try host-only first. Repeat with an approved STUN service and fresh exchange files. Keep both windows open. Verify the path, send messages both ways and compare the received test file. Repeat after reconnecting and with one peer paused.
- [ ] Record a failure as a useful result. A successful test requires two separate networks, direct-only evidence, authenticated application traffic and matching file bytes. A LAN run, a mapped address or successful signaling alone does not count.

## Verification commands

From a clean checkout on Linux with Python 3.12, follow [README.md](README.md) and [CI](.github/workflows/portable.yml). For native builds use Blood 0.0.23 and LLVM 19. The bundled WASM permits baseline tests without a compiler.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
PW_LOOP=1 PW_WASM=1 python -m unittest -v
PW_LOOP=1 PW_WASM=1 python gui_test.py
# After adding test_nat.py
PW_LOOP=1 PW_WASM=1 python -m unittest -v test_nat test_mesh
# With the Blood toolchain installed
blood check
blood test
sh build.sh
test -s libpeerweft.so
PW_LOOP=1 python -m unittest -v
PW_LOOP=1 python gui_test.py
PW_LOOP=1 PW_WASM=1 python -m unittest -v
PW_LOOP=1 PW_WASM=1 python gui_test.py
git diff --check
```

If Blood sources change, include regenerated `out.h` and `peerweft.wasm` together and verify a clean rebuild. Use a trusted archived baseline for `PW_LOOP=1 python compatibility.py /path/to/previous-source`. Keep external network tests separate from these commands. Record missing tools and exact skips.

## How to leave the next handoff

Before stopping, update the checkboxes, the next task at the top and the log below in the same branch as the changes. Link the PR or implementation commit. Include failed tests, skipped platforms, important decisions and one exact next action. Never commit real profiles, captures, exchange files or secrets.

| Date | Step and evidence | Open item | Next action |
| --- | --- | --- | --- |
| 2026-12-26 | Planning baseline 3938bbd. Linux WASM 48/48, GUI OK. | No direct ICE transport or real WAN test yet. | N1: add direct-only regression cases in test_nat.py. |

For a field report use the commit, OS versions, anonymous network types, host-only or STUN mode, selected pair type, elapsed seconds, transfer size, digest match, reconnect outcome and failure category. Omit IPs, real names, IDs, codes and raw logs.

## References

[ICE, RFC 8445](https://www.rfc-editor.org/rfc/rfc8445.html) · [STUN, RFC 8489](https://www.rfc-editor.org/rfc/rfc8489.html) · [WebRTC data channels, RFC 8831](https://www.rfc-editor.org/rfc/rfc8831.html)

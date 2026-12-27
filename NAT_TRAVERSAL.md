# Direct connections without a VPS

**Start here for the next implementation session.** N1 to N6 are on main since [PR #1](https://github.com/PatrykDz95/peerweft/pull/1). Two paired computers can exchange messages and files over WebRTC from the desktop, without a VPS or a third node. The feature needs optional packages of about 1 MB and stays idle until a user starts an attempt. **It has not been tried between two real home networks yet.**

## Handoff as of 2026-12-27

- Product goal: two previously paired computers on different networks exchange a message and a file without a VPS, port forwarding or a third Peerweft node. The desktop user should need no terminal.
- **Next coding task:** none that is needed before N7. The sleep and wake case is part of [natlab.py](natlab.py) since the one-scan guest branch. Reproduce any CI failure first. Keep automatic retries and relay disabled during an explicit direct trial.
- **Next hardware task: N7.** Use [TRIAL.md](TRIAL.md#direct-connection-between-two-networks) as soon as two computers and separate networks are available. Run it independently of packaging if using source builds. Leave N7 open until actual observations are recorded.
- The new dual-stack lab uses routed IPv6 with IPv4 UDP blocked. Keep its result separate from the real two-network trial.
- Keep repository prose, tests, identifiers and commit messages in English. Match existing Polish desktop labels.

## Next five working days

These are proposed work units, not scheduled runs. Keep direct connections optional, no default STUN, and no new hosted infrastructure. Use Blood for portable state decisions. Keep filesystem transactions, WebRTC integration and Qt in the host. Preserve the existing invitation and wire formats.

### Day 1 · P1 · Make STUN settings survive failed saves consistently

- [x] Reproduce the observed mismatch in `Links.use_stun` in [direct.py](direct.py). Save a test operator, force the temporary write to fail, then attempt to clear it. The isolated method currently reports an error but clears the in-memory choice while the old operator returns on restart. The reverse transition can activate a new operator after a failed save.
- [x] Parse into a local variable, persist using a temporary file next to the destination and atomically replace it before publishing the new setting. Clean up the temporary file on failure. Preserve the prior setting and show the user which setting remains active. Existing attempts use their original selection.
- [x] Cover failed write and failed replace for enable, change and disable. Check in-memory state, a newly constructed `Links`, and the operator passed to the next mocked attempt. Include successful retry and invalid input. No external traffic. Run `PW_LOOP=1 PW_WASM=1 python -m unittest -v test_direct` with the optional dependencies installed.

### Day 2 · P2 · Make network test evidence reliable

- [x] In [natlab.py](natlab.py), distinguish an optional local skip from a required CI run. Only optional local runs may skip missing prerequisites. Add a required mode and use it in [portable.yml](.github/workflows/portable.yml). A simulated missing tool must fail the required invocation. Keep the unprivileged developer path usable.
- [x] Keep the existing five scenarios. Automate the previously measured one-sided STUN cases in both directions. Require a bounded failure in this topology and no authenticated route or fallback. Keep the 40-second delay in normal CI and provide a separate slow run for 300 seconds. Use only the lab STUN endpoint.
- [x] In [desktop.py](desktop.py), distinguish “no usable mapped address” from “server did not reply”. `Direct._local` observes a retained srflx candidate. Its absence alone cannot establish the cause. Test the Polish warning in [gui_test.py](gui_test.py) with STUN on and off.

### Days 3–4 · P3 · Make desktop test builds usable without a terminal

- [x] Start with Windows x64, then macOS arm64. Inspect the launchers and [RELEASE.md](RELEASE.md). Add a repeatable, clean staging step for the runtime, application modules, WASM and the seven pinned optional wheels. Building a launcher alone does not stage these files. Keep the base-only configuration working.
- [x] Install the base dependencies first. Verify them before installing [requirements-ice-small.txt](requirements-ice-small.txt) with `--no-deps --only-binary=:all:`. Preserve distribution metadata for `direct.unavailable()`. Check the dependency inventory and allow only the documented missing PyAV dependency in the small build. No global suppression of dependency failures.
- [ ] Test from an extracted artifact outside the checkout with no developer environment. Launch via the desktop entrypoint, pair disposable profiles, exchange invitations in Qt, check authenticated ICE, transfer a file, compare bytes and quit cleanly. Also exercise a missing add-on and wrong version. Save commit, target architecture, inventory and checksums. Keep artifacts internal until the distribution and signing checks are complete.

### Day 5 · P4 · Collect a usable N7 report and decide what follows

- [x] Offer an optional, locally previewed test summary in the direct dialog. Include build ID, OS, STUN enabled flag, selected candidate kinds if known, elapsed time, verified ping, transfer size and outcome. Use an allowlist. Exclude addresses, peer identifiers, filenames, descriptions, credentials and chat contents. Test the output with synthetic sensitive values. No automatic uploads.
- [ ] Run the physical checklist with two independent broadband networks if possible, then a hotspot as a separate case. A phone hotspot alone is a poor control. Check ordinary paths before the exchange, then require authenticated ICE on both sides. Test the 5-minute answer, 10-minute idle, loss during a transfer and resume. Record each result independently, including failure or inconclusive evidence.
- [x] If no hardware is available, add an isolated dual-stack lab case with routed IPv6 and stateful filtering. Check host-only delivery and blocked UDP. Report it separately from N7. Do not mark the field trial complete.
- [ ] If the baseline succeeds, prioritize recovery after sleep or network changes using a fresh exchange and verify resumed files. If it fails, reproduce the observed stage in the lab before changing transport policy. Keep relay opt-in and defer any VPS decision until field evidence is available.

**Handoff rule:** after each unit record the implementation SHA, tests actually run, skipped platforms, first remaining failure and next file to edit. Run the verification commands below for code changes. Keep PR review, physical validation and release approval separate.

## Latest automated evidence

[Linux router lab on f3c22f2](https://github.com/PatrykDz95/peerweft/actions/runs/52107889277/job/161123918451) passed on 2026-12-27. Both one-sided STUN cases failed to establish a route as expected. With both sides configured the first connection completed 0.2 s after loading the delayed answer and the next completed in 0.6 s. The separate routed IPv6 case transferred identical bytes in both directions without STUN and rejected blocked UDP. These are isolated namespace results. They do not establish physical N7 success.

## What was measured

[natlab.py](natlab.py) runs two real nodes behind two Linux routers in network namespaces. The routers translate addresses, drop unsolicited packets and forget idle UDP mappings after 15 seconds. The two hosts share no network except through the routers. Results from 2026-12-26:

| Case | Result |
| --- | --- |
| Host addresses only | No route, reported 30 s after importing the answer |
| STUN, answer imported after 40 s | Connected 0.2 s later. Messages and 2 MiB files both ways, matching digests. Survived 20 idle seconds. Second exchange worked. |
| STUN, answer imported after 300 s | Same |
| STUN on one side only, either one | No route. Both computers need it. |
| Symmetric translation on both routers | No route, reported 30 s after importing the answer |
| The other computer loses power | Reported as broken after about 35 s. No fallback. |
| The other computer sleeps during a 32 MiB file | Reported as broken after about 31 s. After waking up the other side needs up to 30 s to notice. A fresh exchange resumes the file and the digest matches. |
| UDP blocked at one router | Offer ready in under 8 s and marked as having no public address. No route. |

This is Linux address translation, not a consumer router or a mobile operator. Expect more failures in the field, above all on cellular networks with symmetric translation.

One-way throughput on loopback was about 8 MB/s with both ends in one Python process, because aiortc implements SCTP in Python. Ordinary TCP remains much faster on a LAN.

## Library and platform problems worth knowing

1. **Late answers.** aiortc starts checks when it creates the answer. aioice then waits up to 32 seconds between packets and gives up after 63, long before a person has carried the file back. `Direct._persist` restarts a check every 4 seconds until the attempt ends. Without it the 40-second case above fails.
2. **Reused channel numbers.** aiortc gives a new channel the lowest free number. If the peer is still closing the previous channel, it silently ignores the new one and the request hangs. This failed about one run in 25 under load. `Direct._open` counts upwards instead.
3. **Forgotten mappings.** While the offer waits, nothing else uses its socket, and a router may give the port away. `Direct._keep_mapping` asks the STUN server again every 10 seconds until connected.

4. **Lost farewell on Windows.** asyncio drops queued packets when a UDP socket closes with one in flight, and never reports the close. The other side then waited 30 seconds for a timeout. `Direct._persist` lets the queue empty first.
5. **Blocked writers on Windows.** A thread that waits for buffer space is not woken when the other end closes. `Stream.drain` makes space after a loss, and `wire.still_open` lets the sender check between chunks.

The first two and the fourth use private members of aioice 0.15.1 and aiortc 1.18.0. `direct.unavailable` refuses any other version. Repeat `test_direct` and `natlab.py` before changing the pins.

## What “without a VPS” means

The first trial uses two computers and a manual offer/answer exchange. A user sends the small offer file to the other computer over an existing trusted private channel and returns the answer the same way. Both instances stay open. No Peerweft account, hosted signaling service, TURN relay or third paired node is needed for this experiment.

**Zero external services** is a separate test mode. Use only host candidates and the manual exchange. This can work on a LAN or with directly reachable addresses. It cannot promise connectivity across two home routers. **Internet mode** may use an explicitly configured STUN service to learn a mapped address. Show the operator and privacy implications before contact. STUN sees the public network address. Do not select a public provider silently. STUN does not exchange offers or relay files.

A direct connection can fail with restrictive NATs or blocked UDP. Report this honestly. Keep the existing opt-in relay mode available as a separate user choice. Defer DHT, hosted signaling, automatic router changes, VPN interfaces, internet pairing and account systems. The first release requires both users to exchange the files again after sessions expire.

## Read the code in this order

| Location | Current behavior and integration point |
| --- | --- |
| [mesh.py](mesh.py) | `Mesh.direct` opens TCP. `Mesh.connect` uses only the registered trial for that peer. Otherwise it prefers direct TCP and can enter `_route`. `_standby` requires a reachable neighbor. A successful reverse slot is not proof of direct ICE. |
| [node.py](node.py) | `Node.connect`, `handle`, `call`, `ping` and `push` implement per-request streams. Observe the admission semaphore, generation checks, pause, close and forget paths. |
| [wire.py](wire.py) | Reuse TLS contexts, pinned fingerprints, bounded reads, framing and typed replies. Each request expects an ordered byte stream. An address learned over UDP is not a TCP endpoint. |
| [policy.blood](policy.blood), [protocol.blood](protocol.blood) | Put portable state transitions, limits and trial selection rules in Blood. Keep OS I/O, Qt and third-party transports in the host. Do not duplicate the wire protocol. |
| [invitation.py](invitation.py), [trial.blood](trial.blood) | `Invitations.offer`, `answer` and `accept` verify files and own one attempt per peer. They call the transport only after every check. `Refused.reason` is a stable code for the interface. |
| [direct.py](direct.py) | `Direct` owns one attempt: a thread, an event loop and one peer connection. `Stream` copies between a data channel and a socket pair. `Links` connects attempts to invitations, `Mesh.begin_trial` and the first authenticated ping. |
| [desktop.py](desktop.py) | `DirectDialog` shows one attempt. `Window.stun_settings` asks for the operator and consent. Keep the separate GTK experiment out of this change. |
| [private_dns.py](private_dns.py) | Only authenticated direct IP addresses suitable for existing services belong in A/AAAA. Never publish an ICE candidate, relay IP or local socket adapter as the destination. |
| [test_mesh.py](test_mesh.py), [gui_test.py](gui_test.py) | Reuse temporary profiles, paired loopback peers and offscreen Qt. Check interoperability with the baseline using [compatibility.py](compatibility.py). |

## Run it locally

```sh
python -m pip install --only-binary=:all: -r requirements.txt
python -m pip install --no-deps --only-binary=:all: -r requirements-ice-small.txt
PW_LOOP=1 python -m unittest -v test_nat test_invitation test_ice test_direct
PW_LOOP=1 python gui_test.py
sudo .venv/bin/python natlab.py --required       # Linux only, allow several minutes
sudo .venv/bin/python natlab.py --required 300   # with a five-minute answer
sudo .venv/bin/python natlab.py --required --ipv6  # routed host-only and blocked UDP
```

- Without the optional packages `test_ice` and `test_direct` skip, and `gui_test.py` checks only that the dialog explains what is missing.
- `test_nat.py` covers route isolation with a fake transport. `test_invitation.py` covers files and the lifecycle. `test_ice.py` keeps the original library experiment. `test_direct.py` sends every Peerweft request type over real WebRTC on loopback and makes any use of an ordinary path fail the test.
- aiortc requires PyAV (107 MiB on Linux) for audio and video. `NoMedia` in `direct.py` replaces it with empty modules when it is not installed. All tests pass both ways. `requirements-ice.txt` installs the complete set for comparison.

## Transport design

Use one ordered, reliable data channel per request over a live peer connection. Do not hand-roll ICE, DTLS or reliable UDP.

Each attempt has a private asyncio loop on its own thread. Blocking callers marshal work into it. The application end of a socket pair passes through the existing TLS machinery on both sides.

WebRTC gives the receiver no way to slow a sender down, and aiortc buffers without limit. `pw_flow` in Blood therefore grants each stream a window of 512 KiB. Data travels as binary messages of at most 16 KiB. Text messages carry credit as a decimal number, and `end` for the end of a direction. Anything else closes the channel. At most 16 streams exist per connection. A channel must have the label `peerweft`, the protocol `peerweft-stream-1` and reliable, ordered delivery.

Ordinary paths stay in use while the users exchange files. `Links` registers the trial once the connection exists and marks it authenticated after a ping through it. If the connection then breaks, ordinary paths stay off until the user restores them.

Preserve paired identity checks inside the transport. Before applying remote descriptions, bind the exchange to the selected paired identity using a reviewed authenticated signaling mechanism. Verify origin, recipient, role, offer ID, freshness and integrity including the complete description. Use established libraries. Never invent cryptography or transmit private keys. Treat candidate and session information as sensitive and short-lived. The format is documented in [INVITATIONS.md](INVITATIONS.md).

## Seven development days

Dates are suggested working slots. Move unfinished checks forward and record actual results. No scheduled jobs or unattended deployments are implied.

### N1 — 27 Dec · Isolate the experiment

- [x] Add failing tests for direct-only mode with the existing TCP route available and with all ordinary paths unavailable. Inject a fake transport and count every path attempted. Keep ordinary LAN and legacy mesh behavior unchanged.
- [x] Define a per-peer transport interface for opening a request stream, accepting one, observing state and closing the session. Distinguish TCP, ICE direct, relay and disconnected in route metadata. Migrate consumers of `Mesh.routes` together.
- [x] Verify explicit trial failure never falls through to a relay and never retries a request after its first bytes. Run the existing suite plus the new tests.

### N2 — 28 Dec · Prove two-way communication locally

- [x] Build an isolated two-peer spike with no external ICE servers and no media tracks. Generate one complete offer and one complete answer after gathering finishes. Disable implicit default STUN servers and check for unexpected outbound requests.
- [x] Exchange bytes in both directions on two channels. Exercise cancellation, connection timeout, repeated open/close and resource cleanup. Record the selected transport library and platform constraints.
- [x] Exit when the spike passes without the internet, a VPS or the existing relay. Treat this as a host-candidate test only.

### N3 — 29 Dec · Exchange invitations safely

- [x] Define a separate, versioned offer and answer envelope with a size cap, expiry, random session ID, paired identities, role and complete transport description. Bind the answer to the specific offer. Reject malformed, oversized, replayed, expired, wrong-peer or modified files before dialing.
- [x] Implement portable lifecycle rules in Blood. Suggested states: idle → gathering → waiting → checking → authenticated → closed. Cancel on pause, unpair, identity change or shutdown. Give each attempt a fresh generation.
- [x] Keep live credentials in memory apart from explicit temporary export files. Test invalid transitions, simultaneous offers, clock skew and late replies. Do not log descriptions, credentials or candidate addresses.

### N4 — 30 Dec · Carry real Peerweft traffic

- [x] Connect the reliable transport to `Node.handle` and `Node.connect`. Preserve mutual TLS, the selected fingerprint and existing authorization checks. Enforce admission limits before allocating workers. Do not accept arbitrary network targets.
- [x] Send a ping, chat message, approved clipboard text, empty file and 8 MiB test file in both directions. Compare file contents. Test a slow receiver, partial frames, concurrent probes and a disconnect halfway through a transfer.
- [x] Reconnect with a fresh exchange. Verify resume, no duplicate message, no partial final file and no queued delivery to a forgotten device. Demonstrate rejection of a mismatched endpoint certificate.

### N5 — 31 Dec · Make the trial usable from the desktop

- [x] Add “Połączenie bezpośrednie” to the selected peer. A chooses “Utwórz ofertę”. B chooses “Wczytaj ofertę” and “Zapisz odpowiedź”. A chooses “Wczytaj odpowiedź”. Both can cancel. Keep the UI responsive while gathering. When saving a file, tell the user to delete it on both computers after the exchange.
- [x] Show the active path and precise failures: waiting for answer, expired, incompatible version, no direct route, identity rejected, disconnected. Only label a route connected after the application handshake and authenticated ping.
- [x] Check the actual selected ICE candidate pair using a supported API or equivalent transport evidence. If unavailable, record the limitation. Never infer the path from latency. Exercise success, cancellation and timeout in offscreen Qt.

### N6 — 1 Jan · Add optional STUN and regression coverage

- [x] Expose an optional operator-selected STUN endpoint with clear consent. Keep TURN and existing relays disabled in the direct trial. Test unavailable STUN and blocked UDP with controlled fixtures. Verify the app stops trying within a bounded time.
- [x] Keep regular CI offline. Add an isolated two-NAT test where the runner permits it, otherwise document the skipped topology. Check Windows, Linux and macOS results individually. Do not count a queued job as a pass.
- [x] Run the clean build, both test suites, GUI and earlier-client checks below. Hosted CI covers Windows and macOS. Update [NETWORK.md](NETWORK.md) and [START.txt](START.txt) only for behavior that actually exists.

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
| 2026-12-26 | N1–N2, 17e4f7b. Four initial regression tests failed before implementation. Linux 58/58 on each engine, both offscreen GUIs and compatibility with the planning baseline passed. Blood 0.0.23 check and VM tests 18/18 passed. | Native Blood test compilation lacked Clang locally. Used the existing native library and bundled WASM. No WAN test. | N3: write rejection tests before parsing any remote description. |
| 2026-12-26 | N3, 078538e. Linux 90/90 on each engine, both offscreen GUIs and compatibility with 3938bbd passed. Blood 0.0.23 with LLVM 19: 25/25 tests, and a clean copy rebuilt identical `out.h` and `peerweft.wasm`. Disabling each of 26 host checks in turn made `test_invitation.py` fail. 60,000 mutated inputs gave equal results on both engines. | A late answer cannot connect through a NAT with stock aioice. Windows, macOS and hosted CI not run for this commit. No WAN test. | N4: add the failing late-answer test, then the bridge. |
| 2026-12-26 | N4–N6. See the results above. Linux only, on both engines. Late answers up to 540 s connected within 0.2 s on loopback. 112 rounds of 24 parallel requests with a file transfer passed after fixing channel numbers. 5,000 requests over one connection did not grow memory. Also fixed bugs in the queue, discovery, folder copies and the listener, each with a regression test. | No physical trial. Windows and macOS not run. Optional packages (1.1 MB) are not bundled. IPv6 not tested. | N7: field trial with two networks and a STUN operator chosen by the user. |
| 2026-12-27 | First hosted runs of N4–N6. Two Windows bugs found and fixed: a lost farewell and a sender that hung after a loss (problems 4 and 5 above). fa56e03 passed on Windows, Linux, the Blood job and the two-router lab. macOS passed on 9264c5d; its jobs for fa56e03 got no hosted runner. | No physical trial. | N7: field trial with two networks and a STUN operator chosen by the user. |
| 2026-12-27 | Reviewed ce5bdac. [All eight hosted jobs](https://github.com/PatrykDz95/peerweft/actions/runs/52090350882) passed, including both desktop matrices, Blood and the Linux ICE lab. Reproduced a failed STUN save in isolation. | No physical result or verified packaged build. | P1 in test_direct.py, then P2–P4. N7 can run in parallel. |
| 2026-12-27 | [P1–P2](https://github.com/PatrykDz95/peerweft/commit/6aacb7e902c452e2a37fa07bfba6a60c60024f60) and P3–P4 in [PR #1](https://github.com/PatrykDz95/peerweft/pull/1). Six failing STUN cases passed after the fix. Linux base and direct archives passed extracted launcher and GUI checks. Report privacy and disconnect tests passed on WASM. The [desktop and IPv6 changes](https://github.com/PatrykDz95/peerweft/commit/552d9cd3bfb8157c2c7efe99486f531e76d50f62) passed 136 local WASM tests and offscreen Qt. The first Windows staging run selected WSL, so the build now resolves Git Bash explicitly. | Physical N7 and signing remain open. | Check both preview jobs and the mandatory lab before release review. |

The [Windows preview job](https://github.com/PatrykDz95/peerweft/actions/runs/52107889277/job/161123918349) passed its direct build. The base GUI test then failed printing Polish diagnostics to CP1252. Its skip message is now ASCII and passed with forced CP1252 on an extracted Linux base build. Check the latest Windows and macOS jobs before marking P3 complete.

For a field report use the commit, OS versions, anonymous network types, host-only or STUN mode, selected pair type, elapsed seconds, transfer size, digest match, reconnect outcome and failure category. Omit IPs, real names, IDs, codes and raw logs.

## References

[ICE, RFC 8445](https://www.rfc-editor.org/rfc/rfc8445.html) · [STUN, RFC 8489](https://www.rfc-editor.org/rfc/rfc8489.html) · [WebRTC data channels, RFC 8831](https://www.rfc-editor.org/rfc/rfc8831.html)

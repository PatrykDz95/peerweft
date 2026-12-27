# Native desktop migration

Baseline [91b9211](https://github.com/PatrykDz95/peerweft/commit/91b9211). Keep the existing desktop and phone path available until interoperability and upgrade tests pass. Aim for Blood application code with OS and library bindings. Build scripts are tooling. Do not publish unsigned builds or open a public service.

1. Windows x64. Build an isolated executable from Blood 0.0.23 using experiments/windows and a pinned toolchain in CI. Check the exit status and enforce a timeout.
2. Native UI. Use Win32 controls and policy.blood for invitation, expiry, pause and resume. Exercise the real controls in a smoke run. Keep simulated state clearly labeled.
3. Network. Start with a bounded loopback exchange using the existing wire format. Test malformed and interrupted reads. Keep LAN discovery and real peer traffic disabled until authenticated transport is available.
4. Storage. Use disposable profiles first. Test round trips, restart and malformed input before any profile migration.
5. Security. Bind a maintained TLS library, verify peer identity and revocation against the existing implementation. Never fall back to plaintext.
6. WebRTC. Evaluate native data channels against web/PROTOCOL.md and the browser matrix.
7. Browser. Move portable validation to Blood WASM. Retain the browser API adapter.
8. Cutover. Require real Windows and iPhone trials, feature parity, a rollback path and release review before removing the Python runtime or C launcher.

Run blood check and blood test in each staged package. Record individual results, limitations and the next step below.

## First native builds

[40531f7 on Windows x64](https://github.com/PatrykDz95/peerweft/actions/runs/52149144190) passed Blood check, 18 VM tests, EXE linking and a Win32 smoke run. From a PowerShell 7 x64 developer prompt with Blood 0.0.23 and LLVM on PATH run `./experiments/windows/build.ps1`. The output is `build/PeerweftNative.exe`. The visible session controls are local simulations. No Qt or Python process is required.

The second smoke run adds a real TCP ping and response on ephemeral localhost sockets, bounds and EOF checks, and a disposable device label round trip. Exit codes 1–5 indicate UI failures, 6 transport and 7 storage. No live profile, certificate or LAN listener is involved. The build stages the same wire logic without C export annotations in an isolated directory. The production library and WASM remain unchanged.

### TLS test plan

Use experiments/tls to exercise a Linux x64 Blood client with OpenSSL 3 against the existing wire.py server on loopback. Use ephemeral test identities, TLS 1.3, explicit trust and a pinned leaf digest. Accept a framed status response only. Require failures for revoked client trust, wrong server identity, mismatched response and truncated input. Keep this isolated from live profiles.

[177fc30 on Windows](https://github.com/PatrykDz95/peerweft/actions/runs/52149429729) passed 19 tests and the combined EXE smoke run with TCP and storage. The Linux x64 OpenSSL check runs with `sh experiments/tls/check.sh` after installing the base Python test dependencies, Blood, Clang and libssl-dev. Python is the reference server in tests only. Locally 18 VM tests and 7 mTLS cases passed including malformed status, wrong reply, partial frame, revoked trust, wrong pin and untrusted issuer. Root `blood check` and `blood test` passed (30). TLS is not wired into the Windows preview. The first Linux adapter assumed LP64. The later portable adapter uses a connection BIO and CLong. Sockets remain blocking inside a time-limited test process.

### Browser migration plan

Keep the existing ICE-lite and DTLS adapter while native WebRTC is unresolved. A replacement must expose the authenticated peer fingerprint and support passive ICE with fixed credentials, no unsolicited network checks and no relay. Independently move the v2 invitation grammar into trial.blood, use it from web/engine.js, remove the duplicate JavaScript regex and test malformed fragments and real browser interoperability. Rebuild both engine artifacts.

### Windows mTLS plan

Use the OpenSSL connection BIO to avoid casting SOCKET to int. Match C long through std.ffi.CLong. Run the same seven cases on Windows with the reference installation’s OpenSSL 3 DLLs in a disposable build directory. The test runner supplies Python to the reference peer only. No library redistribution or changes to the production connection path.

### Transfer probe

Before exposing any file picker, send a bounded disposable fixture through the authenticated native client. Check the existing offer, reply, offset, chunk and final receipt contracts from protocol.blood and engine.blood. Compare bytes on a reference wire.py peer for empty, multi-chunk and resumed transfers. Reject refusals, past-end offsets and negative receipts.

Test the full Node listener as well. Pair two temporary reference nodes, close the sender and use its disposable credentials from the native client. Check the actual inbox after resume, repeated delivery and revocation. No real user profile is read.

## Handoff · 2026-12-27

- [6d8adca](https://github.com/PatrykDz95/peerweft/commit/6d8adca) moved the v2 fragment grammar from the browser regex to `pw_guest_code` in trial.blood. The browser still decodes fields, assembles SDP and uses WebRTC. [Chromium, Firefox and WebKit](https://github.com/PatrykDz95/peerweft/actions/runs/52149997792) passed. Local `sh build.sh` and `blood test --engine vm` passed 31 core tests. `node --test web/*.test.mjs` passed 19. `PW_LOOP=1 python -m unittest` and `PW_LOOP=1 PW_WASM=1 python -m unittest` passed 180 each. `PW_LOOP=1 PW_WASM=1 python gui_test.py` printed GUI OK.
- At [dc48fd8](https://github.com/PatrykDz95/peerweft/commit/dc48fd8) local Linux `sh experiments/tls/check.sh` passed 20 VM tests, 13 protocol cases and a real Node inbox run with temporary identities. It resumed a 563456-byte file from byte 12345, checked duplicate delivery, then rejected the revoked sender. The client uses a fixed fixture name and a 1 MiB cap. The test scripts generate identities using the current desktop. The native client never opens a real profile.
- The Win32 preview and the TLS probe are separate executables. The app launched via launch.py still uses Python and Qt. Production profile locking, SQLite, discovery, native pairing and receiving, DNS, BLE, tray and guest WebRTC are outstanding. No installer is published.
- **WebRTC evaluation:** the [libdatachannel C interface](https://github.com/paullouisageneau/libdatachannel/blob/master/include/rtc/rtc.h) exposes local ICE credentials and SDP but the inspected interface did not establish how to read the actual remote certificate after a passive handshake without remote SDP. A fingerprint supplied by the remote description cannot replace the observed DTLS certificate. Keep the existing guest transport while evaluating this. Require a loopback test that observes the peer certificate and shows no outbound probes before authenticated checks.
- **Next implementation:** extract the native TLS exchange from client.blood into a shared module, then connect a cancellable worker to the Win32 preview. First exercise a loopback transfer from the real button with a disposable profile. Test pause during a blocked read, peer revocation and UI close before adding LAN access. Keep the existing launcher until these checks and the physical [phone trial](TRIAL.md#phone-browser) pass.

### Win32 transfer controls

[dc48fd8 Windows CI](https://github.com/PatrykDz95/peerweft/actions/runs/52150713976) passed the same 13 cases and real Node inbox run. Next, build an integrated test executable beside the standalone window build. The button starts only the same binary as a worker with a numeric loopback port and the fixed fixture. Keep keys out of command arguments. The parent polls the process handle and cancels its own worker on pause, exit or timeout. Test with a stalled reference peer.

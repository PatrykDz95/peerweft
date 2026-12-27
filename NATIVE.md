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

Run blood check and blood test in both packages. Record individual results, limitations and the next step below.

## First native builds

[40531f7 on Windows x64](https://github.com/PatrykDz95/peerweft/actions/runs/52149144190) passed Blood check, 18 VM tests, EXE linking and a Win32 smoke run. From a PowerShell 7 x64 developer prompt with Blood 0.0.23 and LLVM on PATH run `./experiments/windows/build.ps1`. The output is `build/PeerweftNative.exe`. The visible session controls are local simulations. No Qt or Python process is required.

The next smoke run adds a real TCP ping and response on ephemeral localhost sockets, bounds and EOF checks, and a disposable device label round trip. Exit codes 1–5 indicate UI failures, 6 transport and 7 storage. No live profile, certificate or LAN listener is involved. The build stages the same wire logic without C export annotations in an isolated directory. The production library and WASM remain unchanged.

### TLS test plan

Use experiments/tls to exercise a Linux x64 Blood client with OpenSSL 3 against the existing wire.py server on loopback. Use ephemeral test identities, TLS 1.3, explicit trust and a pinned leaf digest. Accept a framed status response only. Require failures for revoked client trust, wrong server identity, mismatched response and truncated input. Keep this isolated from live profiles.

[177fc30 on Windows](https://github.com/PatrykDz95/peerweft/actions/runs/52149429729) passed 19 tests and the combined EXE smoke run with TCP and storage. The Linux x64 OpenSSL check runs with `sh experiments/tls/check.sh` after installing the base Python test dependencies, Blood, Clang and libssl-dev. Python is the reference server in tests only. Locally 18 VM tests and 7 mTLS cases passed including malformed status, wrong reply, partial frame, revoked trust, wrong pin and untrusted issuer. Root `blood check` and `blood test` passed (30). TLS is not wired into the Windows preview. The Linux adapter assumes LP64 and blocking sockets inside a time-limited test process. Do not copy its descriptor or long types to Win64.

### Browser migration plan

Keep the existing ICE-lite and DTLS adapter while native WebRTC is unresolved. A replacement must expose the authenticated peer fingerprint and support passive ICE with fixed credentials, no unsolicited network checks and no relay. Independently move the v2 invitation grammar into trial.blood, use it from web/engine.js, remove the duplicate JavaScript regex and test malformed fragments and real browser interoperability. Rebuild both engine artifacts.

### Windows mTLS plan

Use the OpenSSL connection BIO to avoid casting SOCKET to int. Match C long through std.ffi.CLong. Run the same seven cases on Windows with the reference installation’s OpenSSL 3 DLLs in a disposable build directory. The test runner supplies Python to the reference peer only. No library redistribution or changes to the production connection path.

### Transfer probe

Before exposing any file picker, send a bounded disposable fixture through the authenticated native client. Check the existing offer, reply, offset, chunk and final receipt contracts from protocol.blood and engine.blood. Compare bytes on a reference wire.py peer for empty, multi-chunk and resumed transfers. Reject refusals, past-end offsets and negative receipts.

Test the full Node listener as well. Pair two temporary reference nodes, close the sender and use its disposable credentials from the native client. Check the actual inbox after resume, repeated delivery and revocation. No real user profile is read.

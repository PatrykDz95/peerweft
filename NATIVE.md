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

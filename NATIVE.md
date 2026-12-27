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

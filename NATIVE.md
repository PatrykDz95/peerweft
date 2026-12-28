# Native desktop migration

**Parked on 2026-12-28.** The owner keeps the Python and Qt desktop as the product, because Blood is still too young. This branch, `parked/blood-app`, keeps the last working state. Nothing here is merged further.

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

Work on this milestone is paused in favour of the [security roadmap](SECURITY_ROADMAP.md). It continues there as step S8.

Desktop profiles now encrypt `private.pem`, see [keystore.py](keystore.py). The native code cannot open them yet. Before it reads a real profile it must take the password from the system store and pass it to OpenSSL through a callback. Without one OpenSSL asks on the terminal. The fixtures use `wire.identity`, which leaves a test key unencrypted. A renewed profile also has `certificate-*.pem` files. `public.pem` then gives only the ID. The native code must choose the certificate as [renewal.py](renewal.py) does.

## Where to start

See the [current handoff](#handoff) and the [next action](#next-action) before reading the earlier milestones. The two build targets are deliberately isolated.

| Target | Current use | Command |
| --- | --- | --- |
| Win32 preview | Open a session window without the Python runtime | `./experiments/windows/build.ps1` then `./build/PeerweftNative.exe` |
| Integrated Windows test | Exercise TLS sender, receiver and UI in disposable directories | Follow [.github/workflows/native.yml](.github/workflows/native.yml) including Visual Studio environment setup |
| Linux test | Exercise the same network protocol without the Win32 UI | `sh experiments/tls/check.sh` |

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

## Handoff

Updated 2026-12-27.

- [6d8adca](https://github.com/PatrykDz95/peerweft/commit/6d8adca) moved the v2 fragment grammar from the browser regex to `pw_guest_code` in trial.blood. The browser still decodes fields, assembles SDP and uses WebRTC. [Chromium, Firefox and WebKit](https://github.com/PatrykDz95/peerweft/actions/runs/52149997792) passed. Local `sh build.sh` and `blood test --engine vm` passed 31 core tests. `node --test web/*.test.mjs` passed 19. `PW_LOOP=1 python -m unittest` and `PW_LOOP=1 PW_WASM=1 python -m unittest` passed 180 each. `PW_LOOP=1 PW_WASM=1 python gui_test.py` printed GUI OK.
- At [dc48fd8](https://github.com/PatrykDz95/peerweft/commit/dc48fd8) local Linux `sh experiments/tls/check.sh` passed 20 VM tests, 13 protocol cases and a real Node inbox run with temporary identities. It resumed a 563456-byte file from byte 12345, checked duplicate delivery, then rejected the revoked sender. The client uses a fixed fixture name and a 1 MiB cap. The test scripts generate identities using the current desktop. The native client never opens a real profile.
- The standalone Win32 preview is offline. The integration build combines the window and the TLS probe. The app launched via launch.py still uses Python and Qt. Production profile locking, SQLite, discovery, native pairing and receiving, DNS, BLE, tray and guest WebRTC are outstanding. No installer is published.
- **WebRTC evaluation:** the [libdatachannel C interface](https://github.com/paullouisageneau/libdatachannel/blob/master/include/rtc/rtc.h) exposes local ICE credentials and SDP but the inspected interface did not establish how to read the actual remote certificate after a passive handshake without remote SDP. A fingerprint supplied by the remote description cannot replace the observed DTLS certificate. Keep the existing guest transport while evaluating this. Require a loopback test that observes the peer certificate and shows no outbound probes before authenticated checks.
- **Cutover gate:** keep LAN access disabled in the preview until native profile locking, peer permissions, explicit user selection and receiver approval are implemented. Keep the existing launcher until these checks and the physical [phone trial](TRIAL.md#phone-browser) pass.

### Win32 transfer controls

[dc48fd8 Windows CI](https://github.com/PatrykDz95/peerweft/actions/runs/52150713976) passed the same 13 cases and real Node inbox run. The integrated test executable is built separately from the standalone window. The button starts only the same binary as a worker with a numeric loopback port and the fixed fixture. Keep keys out of command arguments. The parent polls the process handle and cancels its own worker on pause, exit or timeout. Test with a stalled reference peer.

The portable TLS command lives in experiments/tls/client.blood. The Linux entry is entry.blood. The Windows test entry is combined.blood.in, staged as entry.blood by check.ps1. Run the exact steps in [native.yml](.github/workflows/native.yml) on an isolated Windows runner. The integration build uses OpenSSL DLLs copied from the reference Python install for the duration of the test. The child process is Blood. Credentials are disposable. No bundle or installer is uploaded.

**Receiver test plan:** stage the receiver in a new disposable directory. First add a Blood-only sink for validated chunks using std.sys.AtomicFile. Verify that interruption, a bad digest, a duplicate filename and cancellation leave existing files intact. Then connect it to an authenticated test listener with a bounded lifetime. Do not write to the real inbox until the existing desktop tests cover the new path. Keep the 1 MiB fixture cap out of production policy.

[de9f957 Win32 controls](https://github.com/PatrykDz95/peerweft/actions/runs/52151186639) passed 19 window tests, 20 TLS tests, all 13 protocol cases, actual button send, pause and close against a blocked peer, and the desktop inbox test. The next fixture receives one explicitly named file from a pinned, authenticated test sender over localhost. Lifetime is bounded by the test harness.

Local Linux receiver: `sh experiments/tls/check.sh` passed the 20 VM tests, previous client and desktop cases, five receiver cases and a transfer between two Blood processes. The fixture binds 127.0.0.1 only, requires the pinned client certificate, checks the expected name and size, streams to an exclusive sibling temporary file and publishes a verified file with a no-replace hard link. Unsupported filesystems must fail closed. These tests are isolated and do not enable a user-facing listener.

[62153e6 on Windows x64](https://github.com/PatrykDz95/peerweft/actions/runs/52151604685) passed both Blood builds, 19 preview tests, 20 TLS tests, all sender and UI cases, the existing desktop inbox, five receiver cases and the native-to-native mTLS transfer. No two-machine or phone result is implied. The separate Portable desktop workflow was pending at handoff.

## Receiver approval · 2026-12-27

[consent.blood](experiments/tls/consent.blood) replaces the fixed-name grant in a separate test mode, `--receive-ask`. After mutual TLS and the pin check the receiver writes one question: the label stored for that peer, the checked file name, the exact size and the digest. Nothing is opened and no offset is sent before the answer. The answer must contain the SHA-256 of that exact question, so an answer prepared for another offer never fits. The session policy from `policy.blood` ends the wait on a pause. Trust is read again before each chunk and before the file gets its name.

`sh experiments/tls/check.sh` on Linux passed the earlier cases and eight new ones: accept, decline, expiry, pause while waiting, lost trust while waiting, an answer to another question, an answer prepared in advance and trust revoked during the last chunk.

`profiles.claim` gives the Qt desktop the same lock as the native code. `profile_cases.py` checks both startup orders. The native code still refuses to open a real profile.

A separate window, since replaced by the main one, showed the question first. It checks the label and the name again, sets them as Unicode text without shortcuts and reads the text back before the buttons work. Only a click on “Przyjmij” accepts. Refusing, closing the window and a missing answer do not. [Windows run 52171280292](https://github.com/PatrykDz95/peerweft/actions/runs/52171280292) passed accept, refuse and close with a file named `zdjęcie & wakacje.jpg`, all eight cases without a window and both orders of the profile lock.

## One window, streaming and cancellation · 2026-12-28

- **Question in the main window.** [host.blood](experiments/windows/host.blood) shows the offer next to invitation and pause. The buttons work only after the window has read its own text back. “Odrzuc”, pause and closing the window answer "no". One invitation admits one caller.
- **Choice of a file.** Drop exactly one file on the window. Its path goes to the worker in a file inside the disposable directory, never on a command line. Dropping does not send. A separate button does.
- **Streaming.** [source.blood](experiments/tls/source.blood) opens the file once, hashes it in pieces of 256 KiB and sends it from the same handle. It refuses links, folders and a file that changes while it is hashed. A later change fails the digest at the receiver.
- **Cancellation.** The TLS connection no longer blocks. The worker checks for a pause or cancellation at every wait and between pieces, removes its unfinished file and exits with 22. The window ends the process only if it has not reacted for 2.5 seconds.
- **Name without hard links.** One rename that never replaces a file publishes the result, `renameat2` on Linux and `MoveFileExW` on Windows. It also works on FAT32.
- **Mark of the web.** On NTFS a received file gets the internet zone, so Windows warns before it runs. FAT cannot store the mark.

[Native run 52254294274](https://github.com/PatrykDz95/peerweft/actions/runs/52254294274) passed on Windows x64 and Linux x64: eight consent cases without a window, eight sender cases, three stops of the receiver, a transfer of 60 MiB and the same inbox cases on a FAT32 volume. A ninth sender case with a symbolic link runs on Linux only. Windows also passed accept, refuse, close and pause in the window and a dropped file. The peak was 8 MiB on each side on Linux. It is not measured on Windows. Dropping was simulated with the message that Windows posts, not by a person.

CI found two faults on Windows that Linux could not show. The standard library did not write the mark, and it took the whole path as the file name when the path used backslashes.

Everything still runs on 127.0.0.1 with disposable identities. The preview from `build.ps1` stays offline.

## First application for a person · 2026-12-28

[native/](native) is a program of its own, no longer a fixture. It has a separate profile in `%LOCALAPPDATA%\PeerweftBlood`, so it can run next to the daily desktop and cannot damage it. What it does:

- **Identity.** A P-256 key made by OpenSSL, encrypted with a random password that DPAPI seals for the Windows user. The format is the one of [keystore.py](keystore.py). There is no path that opens or writes a plain key.
- **Pairing.** The exchange of [pairing.py](pairing.py), with test vectors from it, in both directions and with the desktop or another native application. Trust is stored only after both people have confirmed the code.
- **Files.** Both directions with streaming, progress and cancellation. A taken name never replaces a file.
- **Window.** Standard Win32 controls. Workers are processes of the same executable in a job object, so they end with the window, also when it crashes.

It listens on all IPv4 addresses, unlike everything before it. Windows asks about the firewall.

| Check | Where |
| --- | --- |
| [check.py](native/check.py) runs the workers against the current desktop. Refusals, forged commitments, a wrong answer, a port scan, strangers, malformed frames, forbidden names, a wrong digest, trust that ends in the middle of a file, a damaged list, a false server, silent callers, a renewed desktop | Linux and Windows |
| [window_check.py](native/window_check.py) presses the real buttons from another process. Pairing, receiving, sending from the file dialog and by dropping, pause, closing with an open question, restart, a killed window, removal of a device | Windows |

The tests found and fixed three faults before anyone used the program: OpenSSL read a buffer that Blood had already freed, a caller that left could end the receiver on Linux, and an idle listener ignored pause and closing.

A file of 2 GiB passed in both directions on Linux. Everything ran on one computer with test profiles. Nobody has used the window by hand, and no file has crossed a real network. Missing compared with the desktop: chat, clipboard, channels, phone, discovery, resuming, renewal, history and parallel connections.

`native/build.ps1` builds and tests it. CI publishes no build. A manual run of [native.yml](.github/workflows/native.yml) with a certificate encrypts the unsigned test build for the holder of its key.

## Next action

Pair two physical computers with this build and record the result in [TRIAL.md](TRIAL.md). In code, continue with discovery, so that nobody types an address. The native guest path remains blocked on verified passive ICE and DTLS certificate access. A physical phone trial is still outstanding.

### Profile increment · 2026-12-27

1. Stage the profile selector in the Blood TLS test package. Share label validation with the window preview and open only disposable roots. Refuse an active Qt lock. Use a separate nonblocking native lock. Never switch production profiles in this increment.
2. Resolve the legacy root or a strictly formatted selector. Reject symlinks, missing files, bad UTF-8, oversized labels, and mismatched certificate/key pairs. Compare with profiles.py using fixture identities.
3. Exercise two processes, restart after termination, switching and rollback. Run the existing transfer suite and Windows checks before handoff.

Local result: root `blood check` and `blood test` passed (31). `sh experiments/tls/check.sh` passed 22 package tests, selector and lock checks, all 13 TLS cases, desktop inbox, five receiver cases and Blood-to-Blood transfer on Linux. Tests use synthetic profiles only. The native lock coordinates participating native processes. Qt does not acquire it. Seeing active.lock prevents native startup, but the reverse startup order is not yet coordinated. Keep real profiles isolated.

### Profile switch plan

Extend experiments/tls/profile.blood with a test-only compare-and-swap operation under the native lock. Require a disposable root marker and the expected previous selection. Validate the candidate label, directory and key pair before replacing active-profile atomically. Use profile_cases.py to check round trips with profiles.selected, stale selection, missing or mismatched keys, competing ownership and rollback. Never copy secrets between identities.

[c2bdae5 Windows CI](https://github.com/PatrykDz95/peerweft/actions/runs/52152868033) passed native profile inspection, contention, crash recovery and interoperability. With the new switch operation, Linux `sh experiments/tls/check.sh` again passed 22 Blood tests and all profile and network scenarios. The root suite passed 31 and the three existing `test_profiles` tests passed with WASM. The only write operation requires a disposable test marker. No production settings migration or key encryption has occurred.

**Next profile action:** Validate identity files through stable handles before enabling production writes, since OpenSSL currently reopens checked paths. Keep user-owned keys out of temporary fixtures.

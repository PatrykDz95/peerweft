# Peerweft roadmap

**Current priority: [Security](SECURITY_ROADMAP.md).** Start with its latest handoff. The [native Blood desktop](NATIVE.md) is parked.

**Phone trial: [Guest security](WEB_SECURITY.md) and [checklist](TRIAL.md#phone-browser).** Desktop direct connections are on main. Keep the two-desktop [N7 field trial](NAT_TRAVERSAL.md) open independently. A browser session does not close N7.

## Peerweft Web

### Mobile redesign

**Handoff for Claude · 2026-12-28 · base 545ef7e.** Original plan. See the M1–M4 results below.
Resume at M5 on hardware. Hosting is not required for design work. Read
[guest security](WEB_SECURITY.md) and [the protocol](web/PROTOCOL.md) first.
Use Polish UI and English documentation. Keep the existing dark navy and mint
identity. Use AirDrop for device selection cues, Tailscale for connection
status and Linear for typography and spacing. Keep the artwork original.

- [x] **M1 — Mobile layout.** In `web/index.html` and `web/style.css`, establish
  consistent type, spacing, safe areas and touch targets of at least 44 CSS px.
  Start with the connected screen. Make file transfer the main action, chat
  secondary and disconnect easy to find. Support the keyboard and large text.
- [x] **M2 — Device view.** Show this phone and the connected computer as two
  icons joined by a line. Use text and shape as well as color for connecting,
  verifying, connected, interrupted and ended. Animate only during activity
  and respect reduced motion. Show “Ten komputer” until an approved display
  name is available. Render names as plain text. Never enumerate mesh peers
  or infer identity from an IP address. Any new metadata needs separate
  protocol review, explicit consent and negative tests.
- [x] **M3 — Transfer and connection details.** In `web/app.js` and
  `web/files.js`, show direction, filename, bytes, progress, measured speed,
  cancel and save. Compute speed from byte deltas over elapsed time. Reset
  per file and clear stale values on stalls. Use WebRTC stats when available
  for connection quality, with a neutral fallback for missing samples.
  Never display invented metrics or log candidate addresses.
- [x] **M4 — Pairing and recovery.** Apply the layout to QR, manual entry,
  full ICE reply and comparison. Keep all four groups readable, STUN consent
  explicit and rejection available. Preserve pending downloads on disconnect.
  Do not persist invitations or change trust, approval or transport behavior.
- [ ] **M5 — Verify and hand off.** Extend `web/loopback.py` and browser unit
  tests. Run `node --test web/*.test.mjs`, `python -m unittest test_web_build test_guest_page`
  and `python web/loopback.py` in Chromium, Firefox and WebKit. Check widths
  320, 390 and 430 CSS px, long filenames, offline state and reduced motion.
  Capture before/after screenshots of entry, comparison and live transfer
  with disposable fixtures only. Label simulations and keep real iPhone
  testing separate. Record the tested commit, failures and next unchecked item.

**Result · 2026-12-28.** M1–M4 are done, M5 waits for real phones. The page shows
“Ten telefon” and “Ten komputer” with a line whose shape, sign and text name the
state. Speed comes from moved bytes over the last four seconds and disappears
after 2.5 seconds without data. The round trip comes from WebRTC statistics and
is hidden when a browser has none. New messages show a counter instead of
opening the chat over a transfer. [loopback.py](web/loopback.py) checks 320, 390
and 430 pixels in the compare, live, transfer and ended states: no sideways
scrolling, every control at least 44 pixels, the states and the recovery from an
interruption. A Chromium run with text at 160% was checked by eye with a
simulated connection. Trust, approval, transport and the asset list did not
change. Next: the phone section of [TRIAL.md](TRIAL.md) on a real iPhone and
Android phone.

Planning baseline [f58263d](https://github.com/PatrykDz95/peerweft/commit/f58263db4a5ed93a3cb6c136f6881655f6b27b7a), 2026-12-27. Guest mode is experimental. Physical device compatibility is unverified. Start at the first unchecked item. Update the checklist and test evidence after each increment.

**First usable result:** on the same Wi-Fi, a Windows user opens “Połącz telefon”, approves one foreground browser session and receives a photo from an iPhone. The phone receives a file back. No account, app install, terminal or user-operated VPS. Quick Connect v2 replaces manual phone signaling. Use Polish UI and English repository prose.

### Phone session lifecycle · 2026-12-27

Base [395b027](https://github.com/PatrykDz95/peerweft/commit/395b027) in PR #2.

1. In web/app.js prevent delayed startup and WebRTC callbacks from reopening a closed session.
2. Release screen wake locks on exit and renew on foreground return only during a live session. Keep verified downloads after Stop.
3. Exercise delayed startup, foreground return, stop and page exit in web/loopback.py. Run Node, WASM desktop and Qt checks. Keep hardware results separate.
4. Require a fresh trusted-network acknowledgement for every local HTTP code in guest_dialog.py. Test direct invocation, retries, expiry and the hosted exception in gui_test.py. Update START.txt and TRIAL.md.

**Handoff for PR #2.** Steps 1–4 implemented. See the [browser run for 5f97130](https://github.com/PatrykDz95/peerweft/actions/runs/52144812434). Its visibility and wake lock transitions are simulated. The subsequent consent change affects Qt and documentation only. Local checks on Linux:

- `PW_LOOP=1 PW_WASM=1 python -m unittest` passed 180 tests before the checkbox change. `node --test web/*.test.mjs` passed 18 tests.
- After the checkbox change, `PW_LOOP=1 PW_WASM=1 python gui_test.py` printed GUI OK. The same environment passed 11 tests in `python -m unittest test_web_build test_guest_page`. `git diff --check` passed.
- The local Chromium launcher lacks its executable. Use browser CI for real WebRTC. The Blood CLI is absent locally. The portable workflow runs build.sh including Blood checks. No Blood source or generated output changed in these two follow-ups.

**Merged to main in [a2eaadb](https://github.com/PatrykDz95/peerweft/commit/a2eaadbd8eb2f248b1bbee872f4b67240771aa45).** At c8a7e9d all three [browser engines](https://github.com/PatrykDz95/peerweft/actions/runs/52145033521) passed. [Desktop CI](https://github.com/PatrykDz95/peerweft/actions/runs/52145033447) passed Blood, Windows preview, NAT lab and desktop tests. macOS preview was cancelled. CI does not upload installers.

**Next action:** run [the phone trial](TRIAL.md#phone-browser) with disposable files on Windows and iPhone. Use Python 3.12 and the Windows instructions in README.md. Before launch, install the [optional dependencies](NETWORK.md) using the same virtual environment. Record OS, browser, build and results only. Keep W3, W4 and N7 open.

### One-scan guest · plan of 2026-12-27

Starting revision [0bb9871](https://github.com/PatrykDz95/peerweft/commit/0bb9871). The first guest version needs a dedicated HTTPS domain and two long texts carried by hand between the phone and the computer. A measured prototype removes both: the QR code carries the computer's ICE credentials, certificate fingerprint and address, so the phone can connect at once and nothing has to travel back. The computer only answers checks that prove knowledge of the QR code. It serves the page itself on the local network. This replaces the manual exchange, which reaches exactly the same networks, because the computer never dialed the guest there either.

Order of work, each with tests before the next step:

1. [x] SHA-256 in Blood (`hash.blood`), because browsers hide `crypto.subtle` from pages served over HTTP. Published vectors and comparison with hashlib and Node.
2. [x] `web_guest.py`: a UDP responder without outgoing checks, DTLS with the phone's fingerprint recorded, a secret proved inside the encrypted channel, approval after comparing codes. Lifecycle in Blood (`pw_trial`). Tests: wrong credentials, wrong secret, second phone, replayed code, expiry, decline, pause, lost phone.
3. [x] `guest_page.py`: static files from an allowlist on the chosen local address, only while a code is shown. Tests: other paths and methods, idle clients, shutdown.
4. [x] `web/`: connect from the QR data, one tap, one code, several photos at once.
5. [x] `guest_dialog.py`: consent for the unencrypted page, address choice, approval, files into the usual inbox.
6. [x] Browser matrix in CI against the real page server and guest link. The Qt dialog is driven by a second WebRTC stack on every desktop system. Update WEB_SECURITY.md and web/PROTOCOL.md.

#### Handoff of 2026-12-27

- Shipped on `feat/one-scan-guest`, [PR #2](https://github.com/PatrykDz95/peerweft/pull/2). [web/PROTOCOL.md](web/PROTOCOL.md) describes the result, [WEB_SECURITY.md](WEB_SECURITY.md) what changed in the threat model.
- Evidence for `64ae472`: [Chromium 161, Firefox 162 and WebKit 27.2](https://github.com/PatrykDz95/peerweft/actions/runs/52127304806) opened the page over HTTP from a private address, connected with one scan, compared the code and exchanged files of 0 to 41,943,040 bytes both ways with equal bytes. Loopback speed was 5 to 14 MB/s to the computer and 7 to 18 MB/s to the phone. [Windows, macOS, Linux, private previews and the NAT lab](https://github.com/PatrykDz95/peerweft/actions/runs/52127304836) passed.
- Not checked: any physical phone, Wi-Fi equipment, firewall prompts, a phone that sleeps, IPv6-only networks.
- Decision at merge: keep the local page with fresh consent on trusted networks and the dedicated HTTPS option. Version 2 replaces manual phone pairing.
- **Next action:** run the [phone checklist](TRIAL.md#phone-browser) with an iPhone and a Windows computer and record the results. It closes W3 and W4 or gives the first thing to fix.

### Implementation order

- [x] **W1 · Browser to desktop proof.** Start in `web/engine.js` and `web/engine.test.mjs`. Instantiate the tracked [Blood WASM](peerweft.wasm) following [wasmcore.py](wasmcore.py). Compare valid and rejected frame fixtures with the desktop. Then use an isolated loopback harness to exchange synthetic bytes both ways between a real browser data channel and aiortc. Test Chromium, Firefox and WebKit with no external ICE servers. Record differences in SDP, mDNS candidates and channel open/close. Keep the harness separate from real profiles.
- [x] **W2 · Quick Connect trust boundary.** Document a versioned, browser-only session before exposing files. Review [direct.py](direct.py), [INVITATIONS.md](INVITATIONS.md) and [trial.blood](trial.blood). Keep existing desktop mTLS and pairing intact. Bind both WebRTC fingerprints, roles, expiry and the complete exchange to an authenticated invitation using reviewed libraries. Require user confirmation on both screens. Reject modified, expired, reused and wrong-session replies. Cancel on pause, revocation or shutdown. Give a guest no relay, DNS, BLE, automatic clipboard or filesystem access.
- [ ] **W3 · First phone test.** Add a responsive HTTPS page and a Qt dialog. Start with manual offer and answer exchange through a trusted channel. The first QR can open the web client. A short link alone cannot return an answer. Show waiting, verified, failed and cancelled states. Prove a verified ping and a short message in both directions. Test a real iPhone on Wi-Fi before promising mobile support. The one-scan guest replaced the manual exchange. Only the physical test is open.
- [ ] **W4 · Photos and files.** Use explicit picker and download actions, recipient approval, bounded chunks, backpressure, progress and cancellation. Reuse Blood transfer rules where compatible. Compare digests for empty, small and 10 MiB files both ways. Test rejection, duplicate names, tab suspension and interrupted transfers. Never finalize a partial file. This is the first usable release candidate. Automated checks are complete, tab suspension on a real phone is open.
- [ ] **W5 · Single-scan pairing.** In one network the one-scan guest needs no signaling. For separate networks evaluate optional short-lived signaling on a managed service without a dedicated VPS. Document operator visibility, retention, cost and abuse limits before deployment. Keep secrets out of server logs and query strings. The service must not carry file contents. Test expiry, replay and unavailable signaling. Retain manual exchange. Try separate networks with explicitly chosen STUN and report failures without silent relay fallback.
- [ ] **W6 · Trusted Device and PWA.** Opt-in identity and desktop revocation implemented for HTTPS. Check browser installation and verify that lost storage prevents restricted entry. Test private browsing, removal, fresh pairing, offline shell and upgrade. Cache only static assets. Keep Quick Connect ephemeral.
- [ ] **W7 · Polish and compatibility.** Add the connection map, drag and drop, photo previews, local transfer history and themes. Record actual browser, OS, build, route and pass/fail for Windows, iOS, Android, macOS and Linux. Separate automated browser engines from real-device evidence. Prioritize iPhone plus Windows, then Android. Treat folder selection and background operation as capabilities to measure.

### Engineering handoff

Keep portable validation and state in Blood. Use browser APIs through a thin JavaScript adapter and Qt/Python for desktop I/O. Avoid a second implementation of existing protocol rules. Test invalid frames, allocation limits, stale callbacks and cancellation. Keep the existing desktop suite green and follow [AGENTS.md](AGENTS.md) for Blood rebuilds. Use disposable profiles in CI. Never commit invitation contents or user files.

Run `node --test web/*.test.mjs`, `PW_LOOP=1 PW_WASM=1 python -m unittest` and `PW_LOOP=1 PW_WASM=1 python gui_test.py`. See [browser CI](.github/workflows/browser.yml) for Playwright dependencies and same-machine networking.

### Browser handoff · 2026-12-27

- [W1–W2](https://github.com/PatrykDz95/peerweft/actions/runs/52119239734) passed 108 desktop frame vectors and a binary WebRTC exchange with one-use authentication. The local development container blocked adapter enumeration. On hosted runners the browser initiates checks against same-machine host candidates. No mDNS candidate resolution is needed because the initial browser offer omits candidates.
- [W3 UI and chat](https://github.com/PatrykDz95/peerweft/actions/runs/52119608710) and [W4 file checks](https://github.com/PatrykDz95/peerweft/actions/runs/52119964230) passed in Chromium 161, Firefox 162 and WebKit 27.2 on Linux. All sent and downloaded 0, 600001 and 10485760 bytes with exact matches. The automation connects the actual page to the Python endpoint. The Qt QR and save dialogs are exercised separately. Local checks passed 145 Python tests with WASM, six Node tests and offscreen Qt.
- **Next action:** follow the [private setup and physical trial](web/PROTOCOL.md#try-it). Verify iPhone and Windows on Wi-Fi. Test foreground return, cancellation and repeated saves. Record actual browser and OS versions without secrets. Do not mark W3 or W4 complete based on desktop browser automation alone.
- Historical v1 hosting requirements were superseded by the v2 consent flow above.

## 0.3 baseline

- [x] Discover IPv4 peers with mDNS or enter a pairing address manually.
- [x] Pair with a code on both screens and use mutual TLS for subsequent requests.
- [x] Show direct connections, transfer progress and availability on a Blood-generated SVG map.
- [x] Support resumable files, one-way copies, chat, clipboard text, channel forwarding and BLE battery snapshots.

## Next milestone

1. [x] Publish English setup, architecture and test instructions.
2. [x] Run the portable engine and offscreen desktop tests automatically on changes.
3. [x] Keep queued files safe across restarts, removal during a transfer and offline retries. Show the retry state in the desktop.
4. [x] Make pause apply to pairing and pending approvals. Test that resuming never restores an old pairing window.
5. [ ] Follow the [physical trial checklist](TRIAL.md) to validate discovery, pairing and interrupted transfers on two physical computers. Record OS versions and outcomes without sharing private data.
6. [x] Validate BLE percentage bytes and test the stop-sharing button with synthetic readings.
7. [ ] Check the battery service with a physical BLE device and verify that unsharing removes the reading.

## Work independent of hardware

- [x] Move pause, single-use invitations, retry timing and BLE sample validation into Blood.
- [x] Warn about local certificate expiry 30 days in advance, including expired and not-yet-valid certificates.
- [x] Rebuild with Blood 0.0.23 and LLVM 19 and run the same tests against both engines locally.
- [x] [Verify the clean rebuild and both test runs on a hosted Linux runner](https://github.com/PatrykDz95/peerweft/actions/runs/51990491906).

## Language migration

Blood owns packet parsing, transfer and session state, queue decisions, discovery selection, channel routing and SVG generation. The app still needs Python at runtime. Python runs the Qt event loop, holds OS resources and handles sockets, TLS, SQLite, files, BLE and the engine bindings. The optional Windows executable uses a small C launcher. The generated C header describes the native interface.

- [x] Move remaining request/response matching and channel input rules into Blood. Keep the existing wire format and test both engines.
- [x] Reduce duplicate host declarations by checking the bindings against generated exports.
- [x] Compile and [exercise the Linux GTK preview under Xvfb](https://github.com/PatrykDz95/peerweft/actions/runs/51994520113). The preview uses Blood for the UI loop, session state and the animated device map. Devices in the preview are simulated.
- [ ] Bring tray controls, drag and drop, local discovery and mutual TLS to the prototype on each target platform before replacing the Qt host.

## Longer-term work

- [x] Support explicit identity replacement without importing trust. The old profile stays on disk. Follow [the recovery guide](START.txt) to remove old trust on other computers.
- [x] Record the Linux inventory and add dependency summaries for each desktop CI runner.
- [ ] Complete [release checks](RELEASE.md), including distribution review, signed Windows and notarized macOS packages, clean installs and upgrades.
- [x] Add [opt-in application mesh, reachable internet endpoints and private DNS](NETWORK.md). Verify failover, reverse slots, traffic across two intermediates and rejection of untrusted peers with isolated loopback profiles.
- [ ] After the direct-only trial, separately repeat the relay trial across two real NATs with a reachable third host. Measure reconnection and throughput. Review relay quotas and access policies before public deployment.
- [ ] Evaluate topology sharing with explicit consent. Distinguish the verified first hop from any reported route.

Update this checklist with each implementation. Mark hardware checks complete only after recording the observation.

## Delivery sequence for 0.4

Each step has an observable exit condition. Hardware trials can run independently.

| Step | Scope | Acceptance check |
| --- | --- | --- |
| A · done | Blood protocol policy | Match each RPC and transfer phase to its reply, reject mixed results and invalid battery readings. Apply the same Unicode topic and message limits in the desktop and on the wire. |
| B · done | Engine interface | Read native signatures from the compiler header. Fail tests on missing or incompatible WASM exports. Compare results with native execution and rebuild from a clean checkout. |
| C · prototype tested | Standalone desktop feasibility | Compile an isolated Linux window in Blood. Exercise it with a virtual display and record the boundary between the experiment and the shipping Qt app. |
| D · done | Profile recovery | Provide a documented recovery path that preserves the old profile, never activates old trust under a new identity and requires fresh pairing. Verify with temporary profiles. |
| E | Release readiness | Complete the two-device and BLE checks in TRIAL.md. Record macOS CI separately from physical testing. Check distribution rights and sign only with authorized publisher credentials. |

Run Blood checks, both engine test suites and the offscreen GUI before publishing changes to the protocol. Preserve the 0.3 wire framing. For changes to the client, verify interoperability with an earlier checkout using temporary loopback nodes.

## Remote phone · 2026-12-28 · base f6d37d9

1. Keep the existing QR, Blood lifecycle and manual approval. In web_guest.py and guest_dialog.py add an optional public IPv4 candidate using the selected STUN operator on the actual UDP socket, only with a configured trusted HTTPS origin and fresh consent. Verify source, transaction, address filtering, timeout, cancellation and unchanged LAN behavior offline.
2. Test in isolation before any field test. A mapped address only works with permissive NAT filtering. Full ICE requires authenticated two-way signaling. Do not equate this experiment with unattended access. No public deployment or default service.
3. For repeat access, establish a stable trusted origin and authenticated rendezvous, then design revocable device credentials and replay protection. Block automatic approval until reviewed.
4. Check the existing transfer controls, add missing cancellation, folder sending and opt-in startup independently. Test refusal, cleanup and restart. Keep signing and external review open.

First increment: added optional STUN, HTTPS-only manual invitation entry and explicit desktop copy. The single-use code contains a complete invitation, not a server lookup PIN. Local checks passed: 32 unittest cases (test_web_guest, test_web_build, test_repository), 19 Node tests, gui_test.py and Blood check/test (36 cached with LLVM on PATH). The UDP translation fixture uses loopback only. Local Chromium was missing and Playwright download returned 403. Check browser CI including the mocked HTTPS origin before field trials. Next: use a verified dedicated origin and test a fresh invitation on cellular with the desktop attended. Do not record codes.

### Desktop follow-up on 853fba8

- [Browser CI](https://github.com/PatrykDz95/peerweft/actions/runs/52299593957) passed manual entry and QR cases in Chromium, Firefox and WebKit. HTTPS was intercepted by the test. The [Windows trial](https://github.com/PatrykDz95/peerweft/actions/runs/52299593895) also passed. No public page or cellular link was tested.
- Added per-entry cancellation, folder snapshots, explicit Windows login shortcut and session-only origin choice. Local checks: 34 node tests including cancel after first chunk, 3 archive tests and offscreen gui_test.py passed. Windows shortcut creation/removal is tested in a temporary directory on Windows CI only.
- Field test: on a clean Windows profile enable and disable login launch, verify a nested ZIP and interrupt a multi-chunk upload. Confirm the next file arrives and no incomplete file appears in the inbox. Private resumable parts follow the existing retention policy.
- Remote trial: use Settings > Network > HTTPS phone page, confirm the verified origin, select STUN and opt in on the phone dialog. Open that same origin over cellular and paste the invitation from a private channel. Reject a mismatch and retry with a fresh code. Compare messages and file bytes both ways. Record NAT failures separately. Do not mark persistent pairing, full ICE, independent review or signing complete.

Windows trial 52300091003 failed when switching off a temporary shortcut.
The runner uses a short profile path. Compare filesystem identity after Qt
resolves the shortcut and keep refusing unknown or missing targets. Recheck
the Windows create/remove cycle before distributing the preview.

### Full phone ICE · base 0cfb557

1. Keep v2 unchanged. Add an explicit HTTPS-only two-code option in guest_dialog.py and web/. Use aiortc controlled ICE on the desktop and the browser as controlling peer. Allow one selected STUN service, no TURN.
2. Authenticate the bounded response before accepting a single public numeric IPv4 endpoint and a pinned DTLS fingerprint. Reject stale, altered, oversized and private destinations. Require the existing Blood lifecycle and manual comparison.
3. Exercise a complete offline session and consent failures. Add stage-specific diagnostics. No external traffic in CI. Keep hosting, live network switching and remembered identity gated on a verified origin and hardware tests.

Implementation: full two-way IPv4 ICE is opt-in. The v3 prefix carries the
selected STUN endpoint. The browser sends a single authenticated candidate
via manual copy. Desktop validates and pins it, then requests approval.
Local targeted checks passed (34 unittest cases, 21 Node cases and GUI).
A complete aiortc loopback exchange used substituted local addresses. Browser
CI checks the v3 response with a simulated WebRTC API and genuine Web Crypto.
The first full run had a queue restart failure under concurrent loads. Eight
isolated retries passed. Rerun the whole suite in isolation before handoff.
Next: inspect Windows, browser and security CI. Keep physical cellular and
restricted NAT claims open until verified with a dedicated HTTPS origin.

### Hosting preparation and phone recovery · base d484fae

After full ICE, prepare install metadata and a same-origin icon, update both
asset lists and the offline header verifier, add a fresh-code recovery button
on HTTPS and clarify network interruptions. Assert that the launch URL is the
bare root, the manifest contains no user data, and no service worker, storage
or automatic replay is introduced. Persistent login and ICE restart across
new addresses require an authenticated rendezvous and remain separate.

The isolated suite passed (261 run, one skipped) after the earlier queue
failure. Added same-origin manifest and icon, explicit HTTPS restart without
invitation reuse, offline and online messaging and matching host checks.
18 targeted build, page, Windows inventory and repository checks passed.
Node 21/21 and Blood 36 cached passes. Next: verify current browser and
Windows CI, then verify the dedicated host and test on iOS before enabling
remote access for personal data. Do not silently add an external service.

### Optional hosting preflight · base 91f3a7b

Add an explicit operator-only Pages verification command in web/verify.py.
Check only a production project label, root and exact static assets, without
redirects, shared cookies, credentials or invitations. Test entirely offline
with mocked HTTPS, negative headers and a strict size bound. Keep deployment
and the desktop runtime separate. Verify CI for the packaged source first.

Handoff: see RELEASE.md for the 91f3a7b preview, checksums and test boundaries.
The subsequent operator-only verifier passed 19 targeted tests including
mocked requests, redirect refusal and oversized content. It does not alter
either archive. Check pending portable and security jobs by revision.
The next external dependency is a reviewed dedicated origin with owner
approval for deployment. Until then keep auto-reconnect across IP changes,
unattended identity and durable privileges disabled. Do not retain codes.

## Remembered phones · base 47c0b98

1. Add a profile-local store for explicitly approved HTTPS browser certificates.
   Match the complete SHA-256 digest and origin. Allow a named-phone-only
   invitation and removal. Test expiry, capacity, wrong origin, replay across
   profiles, failed writes and malformed input. No ambient permissions.
2. Add opt-in WebRTC certificate persistence through IndexedDB in web/guest.js
   and web/app.js. Keep one-use sessions the default. Use fresh ICE credentials,
   invitations and manual approval. Reject a mismatched phone before chat or
   file exchange. Add Polish desktop controls and disposable integration tests.
3. Exercise restart and forgetting in browser CI. Record limitations. Durable
   recognition does not locate a computer. No unattended login, public service
   or automatic connection to new endpoints.

Pin store and admission checks implemented in web_guest.py. Four targeted
registry and WebRTC tests passed including rejection of another certificate,
wrong mode and removal. Blood check and all 36 VM tests passed. No UI enables
pins yet. Next implement attended enrollment and browser-side deletion.

Completed the opt-in UI on top of f8e8f2f. The local headless Chromium test
in web/loopback.py enrolled a certificate, reloaded, returned on a new real
WebRTC connection and deleted the browser record. 48 focused Python tests,
22 Node tests, the Qt GUI and 36 Blood VM tests passed. No iOS test or
external deployment. Next exercise permissions and fail-closed revocation.

### Per-phone permissions · base 1392247

Store independent chat, upload and download grants. New phones start unchecked.
Require desktop approval for every change. Enforce both network frames and
local commands in web_guest.py, with matching Qt and browser controls. Keep
guest v2 behavior intact. Test one-way flows, denial and database migration.

Per-phone grants are implemented. 60 focused Python tests, 22 JS tests,
36 Blood VM tests and Qt GUI passed. The first Chromium attempt timed out
on loopback and another found an ambiguous chat selector. Fixed the selector
and verified the complete web/loopback.py chromium run with loopback ICE
enabled, file transfers both ways, enrollment, return, chat-only controls and
deletion. Other browser persistence and real devices remain unverified.
Next: provide bounded local diagnostics without invitation or endpoint data.

Desktop diagnostics: record up to 20 completed attempts in memory per Node.
Only keep minute, requested route, connected flag and a fixed outcome.
Test unknown input, bounds, duplicate cleanup and deletion.

Completed local diagnostics. Offscreen GUI passed, including clearing and
unknown outcome redaction. Previous full Python suite: 277 run, 2 skipped.
Next: terminate live remembered sessions on pin expiry or changed grants.

In web_guest.py poll the approved grant set once per second while live.
Exercise removal and permission changes in test_web_guest.py, then rebuild
the matched Windows and browser trials.

Live checks implemented. blood check, blood test --engine vm (36) and
python -m unittest test_web_guest (35) passed. The first run exposed
a test sharing a deleted pin between scenarios. Restored the fixture
before the second scenario. Next build and verify both trial ZIPs.

## Trial refresh · source 68f133b

Update RELEASE.md with verified checksums, add a physical remembered-phone
matrix to TRIAL.md and reconcile the W6 status. Keep W3/W4/M5 open.

Completed the matched private trial and field checklist. Checks on the
68f133b source tree with PW_LOOP=1, PW_WASM=1 and offscreen Qt:

- python -m unittest: 278 run, 2 skipped, no failures.
- python gui_test.py: GUI OK. node --test web/*.test.mjs: 22 passed.
- blood check and blood test --engine vm: 36 passed.
- python web/loopback.py chromium: Chromium 158 passed including both
  transfer directions on local ICE. The HTTPS origin was intercepted.
- See RELEASE.md for cross-build checks. No workflow runs returned for
  the source SHA. No public STUN, deployment, actual Windows execution,
  iOS, Android or live carrier tests. Signing and external review open.

Next: on a clean Windows x64 test profile run the 68f133b trial with an
iPhone on the same trusted Wi-Fi following TRIAL.md (First scan, Decline,
Photos). Record sanitized results here. For W6 first obtain a dedicated
owner-controlled HTTPS origin and verify headers and assets. Keep
unattended approval disabled. N7 and network switching remain open.

## Owner sequence · 2026-12-29 · base 87d0f15

1. Security first: bound failed desktop pairing per source in node.py,
   test cooldown, isolation and real rejection in test_node.py. Add a
   profile-wide trust manager in dialogs.py with targeted revocation,
   security history, malformed input checks, then update integrity.
   Keep the existing browser one-use and manual confirmation gates.
2. Local rendezvous prototype with explicit consent and expiry. No deployment.
3. Audit existing transfer resume, retry, speed, ETA, hashes and history first.
4. Opt-in shared folders, starting with read-only permissions.
5. Network map with measured state. 6. Reassess Blood migration.
7. PWA installation and offline asset validation. Keep hardware gates open.

Desktop cooldown implemented. python -m unittest test_node -k pair passed
6 tests after correcting an initial test selector. Blood check and 36 VM
tests passed. Next add profile-wide device review and removal.

Review trusted computers and all HTTPS phone origins in Settings. Use
existing removal paths and reject stale selections. Add a bounded local
security event list with fixed labels, explicit clearing and no addresses.
Test cancellation, origin isolation, old schema and malformed records.

Trust manager and bounded event list complete. python gui_test.py passed
including cancellation, stale grants and same pin under different origins.
python -m unittest test_web_guest.PhonePins passed 5 tests. Next add
manual package integrity verification without installation or network.

Integrity slice: exercise truncated and invalid phone responses, then
stream a selected local ZIP in wire.py. Compare only with a full expected
SHA-256 supplied independently. Show the result in Settings via a Qt
signal. Reject changed files and invalid input, never execute an update.

Integrity and parser checks complete. python -m unittest test_hardening.Limits
test_web_guest.ReturnCode passed 5 tests including all response truncations.
python gui_test.py passed match, mismatch and invalid input. Blood check and
36 VM tests passed. No update service or signing key was added.
Next implement the local rendezvous lifecycle in Blood with no deployment.

Rendezvous stage 1: a host-local state machine in rendezvous.blood per
verified phone and profile. Gate a short availability lease, one request,
manual consent and single consumption. Exercise stale tickets, deadline,
clock reversal, denial and loss of trust. Keep outside the production ABI
until a reviewed authenticated transport exists. Rebuild and compare WASM.

## Local rendezvous handoff · 2026-12-29

Security changes dfdb745, 75eddfd and a127d52: python -m unittest with
PW_LOOP=1 and PW_WASM=1 ran 282 tests, 2 skipped, no failures. No Actions
runs returned for these SHAs. Earlier ZIPs do not include these changes.

Stage 1 on a127d52: rendezvous.blood simulates discovery of 16 local
bindings, consent, expiry, cancellation and one-time consumption. Blood
0.0.23 check, VM and native tests passed (39). Initial rebuild lacked
Clang. With LLVM 19 the WASM rebuild compared byte-for-byte identical.
No network service, automatic approval or deployment. No hardware run.

Next: model an untrusted mailbox with two isolated local clients, fake
time and synthetic identifiers only. Verify stale messages across restart,
duplicate delivery, cancellation and pair isolation before transport
selection. See THREAT_MODEL.md. Do not send live codes to a broker.
Then audit transfers (extras.Outbox already resumes and retries desktop
transfers, guest_files.py already checks SHA-256). Keep stage order above.

Stage 2 in rendezvous.blood: simulate a mailbox that delays, duplicates
or misroutes requests between two verified client contexts. The recipient
can only process a request, never approval. Use synthetic sessions only.

Stage 2 from 4d25a52: simulated recipient checks for two clients passed
misrouting, duplicates, cancellation, expiry, trust loss and restart with a
new synthetic session. blood check, blood test --engine vm and blood test
passed (41 each suite), rebuilt WASM identical. No live mailbox, browser
discovery or new network listener. Production integration requires the
deferred dedicated origin and reviewed authenticated session binding.

Transfer audit: desktop resume and retries exist in extras.Outbox and
test_node (test_resume, test_queue_restart_and_retry), direct reconnect
has test_direct.test_break_and_resume. Desktop measured() and web/app.js
speed() already show ETA. History is bounded (test_hardening). Do not
carry over phone authorization after disconnect. Keep per-file approval.
Next offline task: add an opt-in desktop outbound bandwidth cap with
bounded waits, cancellation, aggregate fairness and no change by default.
Test with a fake clock and rerun transfer tests. Keep web resume separate.

## 2026-12-29 · owner reprioritization · dfb762a

Defer bandwidth shaping. Implement optional remembered phone → PC resume
in guest_files.py, web_guest.py and web/files.js with fresh approval,
bounded retention and prefix verification. Test interrupted, changed,
expired, revoked, unauthorized and cancelled transfers. Then add explicit
read-only folder sharing from the desktop to the phone. Keep hosting and
physical checks deferred. No background reconnect.

Resume implemented on dfb762a. The two new Python tests passed (actual
WebRTC reapproval, origin isolation, expiry, cancellation and mutation).
node --test web/*.test.mjs passed 23 tests. Chromium 158 local loopback
passed with real browser storage, interruption, reconnect and exact inbox
comparison. No public traffic or hardware. Rebuild both clients together.
Next: a read-only session file list in guest_dialog.py and web/app.js,
bounded desktop-selected snapshot, permission checks, withdrawal and
stale request tests. No arbitrary path requests or disk writes to shares.
Final focused rerun: 51 Python tests and 41 Blood VM tests passed.

Read-only sharing scope: reuse extras.survey and guest file transport.
Explicit desktop selection and confirmation only for remembered download
sessions. Test stale selections, withdrawal, replaced files, hostile
requests, browser display and permission denial. No remote path inputs.

Read-only inventory implemented. 17 focused Python tests, Qt GUI, 23 JS
and 41 Blood tests passed. Chromium 158 local loopback initially failed
when the test used fetch on a blob URL. Kept CSP unchanged and tested a
real browser download instead. Passed resume, folder download including
exact contents, withdrawal and existing flows. Next run full regression
and package both clients. Physical devices, signed release, external
review and hosting remain unverified. No remote writes or unattended access.

Full regression on c2a3b27: 287 tests, two skipped and one failure in
test_pair_cooldown_only_blocks_new_pairing. The previous successful
handler cleared failures after publishing the peer. Move clearing inside
the locked pairing commit, exercise failures during post-commit logging,
rerun regression and rebuild both trial ZIPs. Discard the interim build.
Both targeted pairing tests and Blood checks passed. Full rerun pending.

Final handoff · 6cb2d46. Full python -m unittest with PW_LOOP=1 PW_WASM=1
passed (288 run, two skipped), offscreen gui_test.py passed again. 41
Blood tests passed (cached). See RELEASE.md for matched ZIPs. GitHub
returned no workflow runs for the three source commits. No iPhone,
Windows execution, external STUN, deployment or release signing tested.

Next offline action: audit measured fields in desktop.py and map.blood
before adding link details to the device map. Keep bandwidth shaping
deferred. Files shared with phones are read-only by design. Do not grant
write access or reuse a previous transfer approval. Hardware steps remain
in TRIAL.md. The rendezvous model still has no live transport.

## Desktop usability · 2026-12-29 · base feea522

1. Show measured throughput and selected route in desktop.py without
   inferring Internet versus LAN from a direct transport. Preserve Blood layout.
2. Separate conversations by peer identity in the existing protected log.
   Keep legacy entries in Activity. Test same names, drafts, failed sends,
   clearing and the encrypted profile.
3. Improve guest_dialog.py session controls, file progress and safe photo
   handling. No automatic decoding of untrusted images.
4. Organize settings by task and unify Qt dialogs. Run GUI, Python and
   Blood regression checks. Capture actual desktop windows on local fixtures.

Map and conversations complete. Blood check and 41 VM tests passed,
gui_test.py passed, including draft isolation and failed delivery routing.
Focused history and same-name tests passed (4), including encrypted restart.
Next implement phone progress, manual previews and settings categories.

Desktop UI follow-up complete. Settings now group general preferences,
devices, network/phone and security. Device, mesh and channel actions use
a shared dialog. The phone panel shows session permissions and file progress.
Only an explicit click opens the latest received JPEG or PNG. Keep the
decoder limits in THREAT_MODEL.md when changing this flow.

Local checks passed (290 Python tests including 2 skips, GUI suite,
blood check and 41 native Blood tests). Captured Qt windows on Linux with
local peers and simulated phone and transfer states. Next verify Windows
at 100%, 125% and 150% scaling, keyboard navigation and a real iPhone
transfer. Check preview after deleting the received file and after reconnect.
Cross-network tests still need a separate network and user-selected setup.

## Desktop continuity and folder copies · base 7bfb24a

1. Recheck resume, reconnect and queue restart with local disposable peers.
2. In extras.py and desktop.py add explicit recursive incremental ZIP copies.
   Preserve flat grants, reject profile paths and links, keep deletions local.
   Verify cancellation, restart, refusal and duplicate names in test_node.py.
3. Next design opt-in two-way sync with conflict handling before any writes
   outside the inbox. Then remote browsing, phone backup, Windows integration,
   Blood migration and physical trials. Keep browser permissions independent.

Recursive copies implemented on 7bfb24a. PW_LOOP=1 PW_WASM=1 python -m
unittest ran 292 tests (290 passed, two skipped), offscreen gui_test.py
passed with cancellation and opt-in. Four focused reconnect tests passed
including direct loopback. blood check, blood test and blood test --engine
vm passed (41 each) after supplying local Clang 19. No physical Windows,
iPhone or external STUN. The previous trial ZIP predates this feature.

Next implement the three-way decision table in Blood for two-way sync.
Treat unknown, absent and edited as different states. Never silently delete
or overwrite. Test simultaneous edits, missing baselines and direction
symmetry before proposing any protocol changes.

## Three-way sync preflight · after a38153b

Desktop backup and regression evidence above applies to a38153b. GitHub
returned no workflow runs. sync.blood implements a proposal for a single
path only. It is intentionally not exported or wired to a transport yet.
Unknown state defers action, concurrent edits require review and a missing
side never issues a deletion. No automatic application of remote changes.
blood check passed. blood test passed 43 (41 cached); blood test --engine
vm passed 43. Rebuilt native header and WASM match tracked bytes.

Next implement a bounded local inventory for an explicitly selected pair
of disposable test directories. Key the last acknowledged digest by paired
ID, grant ID and normalized relative path. Test missing vs unreadable,
case and Unicode collisions, replaced roots and changed files during hashing.
Then add a read-only preview and require independent grants on both peers
before exchanging inventories. Never infer a sync grant from backup or
auto-receive. Require staged writes with a recheck, no silent overwrite
and conflict copies before enabling apply. Keep hardware trials open.

## Phone and desktop convenience · base 8533363

1. web/app.js and index.html: browse and search the existing read-only
   session inventory. Keep original indices after filtering and clear on
   withdrawal. Exercise nested paths and download in web/loopback.py.
2. Add manual media batch selection and receipt counts. Add a desktop-only
   opt-in for dated media copies with exact duplicate checks. Test ordinary
   uploads, duplicates, name collisions, interrupted batches and unsafe paths.
3. Improve Qt tray controls, notifications and keyboard access. Test offline
   with gui_test.py. Keep shell installation and hardware testing separate.

Implemented the three increments above. No changes to network permissions.
Local Chromium 156 web/loopback.py passed (including reconnect, media
receipts, search by nested path, withdrawal and width 320/390/430). The
isolated loopback-only browser launch uses test flags for local ICE.
node --test web/*.test.mjs passed 23 and test_guest_files passed 18.
blood check and 43 native tests passed. Offscreen gui_test.py passed with
a Zeroconf pending-task warning on shutdown. Check again in isolation.
Next verify the complete Python run, cross-build both ZIPs and record
revision, hashes and hardware gaps. No public deployment.

### Verification · 83681b9

PW_LOOP=1 PW_WASM=1 python -m unittest: 294 tests, 292 passed and two
skipped. A second gui_test.py run passed without the earlier Zeroconf
shutdown warning. Keep an eye on pending broadcasts during rapid exit.
No workflow runs returned for this source SHA. windows_trial.py cross-build
and web.build verified, hashes in RELEASE.md. No actual Windows or iPhone
run, browser deployment, Firefox, WebKit or external STUN trial.

Next run the paired phone folder and media scenario in TRIAL.md on real
hardware. Check tray right-click, DPI, shortcut targets and duplicate media
on NTFS. Offline next: implement the bounded sync inventory specified above.
For future Explorer integration design an explicit recipient confirmation
and authenticated single-instance handoff before installing shell actions.
Keep the phone share read-only. PDF/video rendering and remote mutations
need separate approval flows and tests before exposing them.

## Attended two-way desktop sync · base 1aa0b2c

1. Export the Blood decision table and a dedicated sync request. Rebuild
   out.h and WASM, run Blood and ABI tests.
2. Add bounded local inventories, independent session grants and mTLS
   exchange in folder_sync.py and node.py. Compare plans on both sides.
3. Preview both directions and require both users to approve. Stage and
   verify before publication. Keep old versions, never propagate deletions
   or automatically choose between concurrent edits.
4. Wire Qt and packaging. Exercise real loopback peers, refusal, revocation,
   collisions, source changes, recovery, GUI and regressions.

Two-way desktop sync now has session-only grants, a scrollable plan,
explicit mutual approval, staged copies and retained previous versions.
Concurrent edits and missing acknowledged files are skipped. No background
mirroring. The host adapts the Blood proposal to an explicitly reviewed
first import. Rebuilt native and portable engines, 44 Blood tests passed
(native and VM), 23 JS tests passed, gui_test.py passed (one run reported a
pending Zeroconf task at shutdown, repeat clean). test_folder_sync and
test_contract passed together on native and WASM (16 each). Next verify
the final regression and packaged files, then use TRIAL.md on two PCs.

## Immediate post-pair connection race · base 5dc021a

The final regression hit TLSV1_ALERT_UNKNOWN_CA at the first encrypted
ping in test_keystore. Inspect server acceptance order in node.py. Delay
a positive server response until approved identity storage and trust
publication, test ordering and write failure in test_pairing.py, repeat
the failed test and rerun the suite. Never relax certificate validation.

Implemented the ordering fix without weakening TLS or changing the wire
format. Verified client/server ordering and simulated failed server storage.
41 focused tests passed including 15 repeats of the encrypted immediate
ping. Two offscreen Qt windows approved mirrored previews and exchanged
two different files while preserving concurrent edits. Retire the earlier
5dc021a test ZIP. Next verify the rebuilt Windows trial and full regression.

### Verification · 7811cbb

Final PW_LOOP=1 PW_WASM=1 python -m unittest: 308 tests, 306 passed,
two skipped. Offscreen gui_test.py and the separate disposable two-window
sync scenario passed after the pairing fix. No workflow runs returned for
5dc021a or 7811cbb. See RELEASE.md for the verified trial hash. There is
no hosted deployment or hardware result. Both PCs need the new build.

Next hardware action: TRIAL.md, Two-way folder sync, step 1 on two
Windows PCs using disposable NTFS folders. Offline follow-up: add a
review-only conflict view for both versions, file sizes and digests before
designing explicit keep-both decisions. Preserve the current skip default,
session-only grants, no deletion propagation and independent approval.
Investigate the intermittent Zeroconf shutdown warning separately.

# Peerweft roadmap

**Current priority: [Direct connections without a VPS](NAT_TRAVERSAL.md).** The implementation is ready and waits for a field trial between two real networks. The existing LAN and relay trials remain independent. Keep the desktop usable without a terminal. Put portable protocol and state decisions in Blood, with OS integration and Qt in the host.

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

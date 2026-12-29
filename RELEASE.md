# Desktop release checks

The current repository is a source preview. No release signing or publication runs on push.

## Evidence per candidate

1. Choose a commit with a successful Blood rebuild, matching header and WASM, and passing desktop jobs for each supported OS. Inspect the dependency table in each job summary. Retain the commit ID, compiler version, platform, CPU architecture and exact runtime inventory with the release record.
2. Build from a clean checkout. Include all runtime modules, including authorship.py, direct.py, invitation.py, keystore.py, mesh.py, origin.py, pairing.py, private_dns.py, profiles.py, renewal.py, the portable engine and launcher. Include out.h and bindings.py if using a native engine. Exclude user data, profiles, test logs and temporary folders. Verify artifact hashes before signing.
3. Review the actual distribution including native libraries, plugins, Python, the Blood runtime and any installer dependencies. Collect upstream license texts, notices, corresponding sources where applicable and the build instructions. Wheel metadata alone cannot establish redistribution rights.
4. Sign and verify Windows and macOS packages with the publisher's authorized credentials. Notarize and staple the macOS bundle. Keep signing keys outside the repository and all untrusted workflows.
5. On clean machines test first launch, platform prompts, an upgrade from 0.3 with a disposable profile, explicit identity replacement and quit from the tray. Complete [the physical trial](TRIAL.md). Retain redacted observations for each OS.

## Initial Linux inventory

These are declarations from a Python 3.12 test environment. Check the CI summary for platform-specific differences and changes before packaging.

| Runtime packages | Declared licenses |
| --- | --- |
| PySide6 Essentials and shiboken6 6.12.1 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| zeroconf 0.154.1 | LGPL-2.1-or-later |
| cryptography 50.0.0 | Apache-2.0 OR BSD-3-Clause |
| wasmtime 51.0.0 | Apache-2.0 WITH LLVM-exception |
| bleak 3.1.0, dbus-fast 5.2.0, ifaddr 0.2.0 | MIT |
| cffi 2.1.1 | MIT-0 |
| pycparser 3.12 | BSD-3-Clause |
| dnspython 2.9.2 | ISC |

## Private desktop previews

On Windows x64 (Git Bash and LLVM on PATH) or Apple Silicon macOS, use Python 3.12 and uv 0.13.15. Run `python stage_desktop.py` from a clean checkout, then `python stage_desktop.py --base` for the build without direct connections. Linux supports the same staging smoke test. Builds use a separate CPython 3.12.16 runtime and an explicit application file list. The launcher test runs on a disposable extraction, followed by offscreen GUI tests. A desktop window on a physical machine still needs manual verification.

Only successful previews go into `build/` with a SHA-256 sidecar and an internal inventory. Verify the digest before extraction. On Windows extract the whole ZIP and start Peerweft.exe. On macOS unpack the tar.gz preserving the application structure. Do not bypass platform protections. CI tests disposable copies and publishes no bundle. The archives are unsigned and need distribution review, including the bundled CPython runtime and native libraries.

The default preview installs `requirements-ice-small.txt` with `--no-deps` into the bundled runtime. The check allows only aiortc's missing PyAV dependency. Declared licenses: aiortc, aioice and pylibsrtp BSD-3-Clause, pyOpenSSL and google-crc32c Apache-2.0, pyee MIT, typing-extensions PSF-2.0. Leave PyAV out. It adds over 100 MB of FFmpeg libraries with their own licenses, and `direct.py` works without it. Without these packages the desktop explains what is missing and everything else works.

## Permission checks

- The identity key uses DPAPI, the login keychain or the Secret Service. Check on each OS that a restart does not ask for anything unexpected, that a copied profile does not open and that a changed signature of the macOS bundle still reaches its keychain entry.
- Local network access supports discovery and direct file transfers. Check manual IPv4 pairing when multicast is unavailable.
- Bluetooth access should be requested only after choosing the battery feature. Verify the app remains usable when access is denied.
- Keep the GTK experiment and its libraries out of the Qt package. Check that the installer neither enables a system service nor changes router settings.

## Windows x64 phone trial · 2026-12-28

Base 9ba9956. Keep the Qt desktop, Blood WASM and local HTTP consent flow. No public release or CI artifact upload.

1. Assemble a private ZIP with a separate preview profile, the pinned runtime and the hashed direct dependencies. Reuse stage_desktop.py's file list, launcher and smoke test. Never copy an existing profile or local Python installation.
2. Reject unexpected files in the application payload, links, private state and missing Windows or phone components. Verify extracted contents against a manifest. Run the packaged window and phone tests on Windows.
3. Record checks and limitations. Next run the phone section of TRIAL.md on real Windows and iOS before addressing transfer cancellation and folders.

Use Python 3.12, uv from requirements-ci.txt, Git for Windows and LLVM on PATH. Run `python windows_trial.py`. The output is `build/Peerweft-0.4-Windows-x64.zip` and a checksum file. Windows also launches an extracted test copy and runs the GUI suite. Linux can cross-assemble with clang and lld-link but cannot run the EXE. The private Windows workflow builds independently and does not upload the archive. Use the same source revision when comparing results. Default profile is Peerweft Trial. Unset PEERWEFT_HOME before manual testing.

### Handoff for faa74bc44a2cf124dbb1b9d03ea8fc0c870c867f

- Linux cross-build with `python windows_trial.py --revision faa74bc44a2cf124dbb1b9d03ea8fc0c870c867f` passed inventory, extraction and ZIP CRC checks. Private ZIP SHA-256 `bc56f61890f7d7d877ed563daa350218da1a7077e0046fe21676eb158140aac5`. This exact archive has not run on Windows.
- [Windows CI](https://github.com/PatrykDz95/peerweft/actions/runs/52297484378) independently built the same source, passed packaging tests, launched the extracted copy and reported GUI OK. Its ZIP has a different digest. No public binary uploaded.
- Linux with PW_WASM=1 and PW_LOOP=1 passed `python -m unittest` (251 run, one skipped) and `python gui_test.py`. Blood 0.0.23 passed `blood check` and `blood test` (36/36).
- Next action: verify the private digest on Windows x64, extract to a fresh folder and run the first scan and decline cases in [TRIAL.md](TRIAL.md#phone-browser) with an iPhone on a trusted LAN. Check the original profile remains unchanged. Record OS versions, prompt behavior and pass/fail without codes or personal data. Stop on mismatched groups or platform protection warnings.
- Pending physical checks: finish both transfer directions, then test two desktops. Follow with active transfer cancellation (clean partial files and preserve queue), folder transfers, opt-in startup and simpler settings. Keep phone trust ephemeral pending authenticated HTTPS and a revocation design. Signing, license review and independent security review remain release gates. PR #13 is separate from this trial.

## Remote trial handoff · 2026-12-28

Archived trial using desktop a891387 and the matching static web assets (unchanged since
3ded6cb). Discard the earlier desktop preview at 3ded6cb, whose Windows
shortcut removal test failed. The trial profile is shared by trial builds.
Keep an existing profile override unset. No public page has been provisioned.

| Private archive | SHA-256 |
| --- | --- |
| Peerweft-0.4-Windows-x64-a891387.zip | `199eac6d2fd2b0e44ac1f5b09026b984c1c55852609a42525ea3cd01c0dc0c07` |
| Peerweft-Web-3ded6cb.zip | `27b8a6c1af7ec27a245375bdd86fe2f88b5ef988b8c953120a1ebc42574d7850` |

Cross-built with windows_trial.py. ZIP CRC, the inventory and the application
files matched the checkout. The web archive from web.build matches the desktop
assets. It is an input for a dedicated HTTPS host, not an iPhone installation.
[Browser CI](https://github.com/PatrykDz95/peerweft/actions/runs/52300091142)
used an intercepted origin. Neither that test nor the translated UDP fixture
demonstrates reachability over a real mobile network.

### Next steps

1. Confirm a dedicated, owner-controlled HTTPS origin and review the gates
   in WEB_SECURITY.md. Verify the staged assets and all response headers with
   web/verify.py. Never deploy a shared project path or expose the desktop
   HTTP server. No STUN provider is selected by default.
2. On trusted Windows and iOS hardware run TRIAL.md on LAN first. Then switch
   the phone to cellular, keep a person at the PC, configure the verified
   origin and the chosen STUN operator in network settings, and opt into
   the Internet attempt. Use the private code flow in web/PROTOCOL.md.
   Test reject, expiration, replay, messages and disposable files both ways.
   Record only coarse outcomes, OS and browser versions. Do not retain IPs,
   invitations, clipboard captures or file contents.
3. For restrictive NAT, design an authenticated return path for a bounded
   browser answer. Validate destinations before any outgoing checks. Keep
   ICE-lite separate from full ICE. Require a reproducible offline network
   fixture and explicit operator consent. No automatic relay.
4. Before unattended reconnect, settle the trusted origin and rendezvous
   model, enrollment, per-device permission, expiry, user verification and
   immediate revocation. A reusable invitation in browser storage is out of
   scope. Keep independent review and code signing as release blockers.

[Windows trial CI](https://github.com/PatrykDz95/peerweft/actions/runs/52300458947)
passed after comparing shortcut targets by filesystem identity. It ran the
extracted GUI including shortcut creation and removal in a temporary directory.
The Windows runner built independently and did not execute the private Linux
cross-build. Local a891387 results: PW_LOOP=1 PW_WASM=1 python -m unittest
ran 259 cases with one skip and no failures. gui_test.py passed. Blood check
passed and blood test reported 36 cached passes. Full portable CI and Windows
fuzzing were pending at handoff. No physical Windows login was exercised.

## Two-code phone preview · 91f3a7b06c0985ff68fe39a9c85fa66dfde2c928

Use the matched pair below. Earlier guest pages lack the v3 response UI.

| Archive | SHA-256 |
| --- | --- |
| Peerweft-0.4-Windows-x64-91f3a7b.zip | `57d432354dd731211283ce6ae6f4544a90734e51416ec9b629136ec1db24f3e8` |
| Peerweft-Web-91f3a7b.zip | `da4dc51a62b43bde561bcddc25e4e9cfcf126a18b5c2981b6d0939ef39852fb0` |

Local cross-build, extraction, CRC and byte comparison with the checkout
and web ZIP passed. The unsigned ZIP itself has not run on a Windows machine.
[Independent Windows build](https://github.com/PatrykDz95/peerweft/actions/runs/52303462116)
and [Chromium, WebKit and Firefox](https://github.com/PatrykDz95/peerweft/actions/runs/52303462088)
passed. Browser tests substituted the ICE API for the v3 exchange only. The
real two-way ICE loopback fixture used aiortc on both ends with substituted
addresses. No external STUN operator, phone or hosted page was used.
PW_WASM=1 PW_LOOP=1 python -m unittest ran 262 tests with one skip and no
failures. Node passed 21 tests, Blood check passed and 36 Blood tests were cached.

Next action: review the hosting gates in WEB_SECURITY.md and verify an
authorized dedicated origin. Run web/PROTOCOL.md v3 with Windows and iOS
on different networks. Test short interruptions separately from IP changes.
The latter may require a new invitation. No relay or persistent guest access.

## Remembered browser trial

Use this matched pair from [68f133b](https://github.com/PatrykDz95/peerweft/commit/68f133b06366fb8630366f7c660c374d1206e175).
Private test artifacts only. No signing, Windows execution or deployment.
The Windows ZIP includes the local page. The separate web ZIP is for a
dedicated HTTPS host after review. See [field checks](TRIAL.md#remembered-browser--w6).

| Archive | SHA-256 |
| --- | --- |
| Peerweft-0.4-Windows-x64-68f133b.zip | `0087b497432d993034c50965a28536117b5aae8f260295fb26805aa766b6eb05` |
| Peerweft-Web-68f133b.zip | `3364d912f018b80fa312ac1102a0d517cc859f19d8c042e590987240a78ab251` |

windows_trial.py cross-build passed with 6849 files. Checked ZIP CRC, BUILD_ID,
all staged desktop sources, web.build.verify and byte equality of the web
assets including WASM across the two packages.

### Checking a downloaded trial in the desktop app

In a current source build open Settings, expand Advanced and select
“Integralność paczki”. Select the ZIP and paste the complete 64-character
SHA-256 from an independently trusted release record. Stop on mismatch.
A match only confirms those bytes at the time of the check. It does not
verify the publisher. This control is newer than the 68f133b trial.

## Resume and read-only inventory · 2026-12-29

Use the matched private trial from [6cb2d46](https://github.com/PatrykDz95/peerweft/commit/6cb2d4643e2cc42de4f07a00bf55514de406b0f2).
Replace both sides together. The extended ready reply requires an updated
web client for remembered uploads. Do not mix builds. See [field checks](TRIAL.md#resume-uploads-and-browse-a-read-only-folder).

| Archive | SHA-256 |
| --- | --- |
| Peerweft-0.4-Windows-x64-6cb2d46.zip | `4ca9bca4bf5aa949ab4e609b58df6fc325a784a95b2689e0ad4c31f401fc14cf` |
| Peerweft-Web-6cb2d46.zip | `6ff567653f040d57b7a7e6e7ae215bb7d8cc1795274a843f36cbc39a2560576c` |

Windows cross-build only, unsigned, no public deployment. Verified 6849
packaged files by round trip, BUILD_ID, both archive CRCs, staged sources,
web.build.verify and equality of all web assets including WASM.

## Private trials · 83681b99d0e863e101cfadb53f25741f66ef6ebf

- Peerweft-0.4-Windows-x64-83681b9.zip SHA-256 `31e53dea9f3139ccd993e90a08ad690993bc809c72c557d6b33b83b2b28254c0`
- Peerweft-Web-83681b9.zip SHA-256 `430eec452b136ac3e899fd3de1680363613ab4b015b47edd65d290c6284c3544`

Linux cross-build only. Unsigned. No deployment. Windows includes the
local browser assets. The optional HTTPS archive contains ten verified
static assets, including the headers file. Do not upload the Windows ZIP.

## Attended sync trial · 7811cbb5264b568e6036c54d4f1472034499eea7

Peerweft-0.4-Windows-x64-7811cbb.zip SHA-256
`bdefce5e833847805173127abca150a2eb1e991a4ec8987b2a93ca08034b4f37`

Use this private build on both computers. It supersedes the earlier
5dc021a trial and includes the post-pair timing fix. Cross-built on Linux,
unsigned. Verified BUILD_ID, 6850 archive entries, CRC and byte equality of
26 runtime inputs and nine browser assets. No physical Windows execution.

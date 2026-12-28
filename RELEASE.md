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

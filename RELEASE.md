# Desktop release checks

The current repository is a source preview. No release signing or publication runs on push.

## Evidence per candidate

1. Choose a commit with a successful Blood rebuild, matching header and WASM, and passing desktop jobs for each supported OS. Inspect the dependency table in each job summary. Retain the commit ID, compiler version, platform, CPU architecture and exact runtime inventory with the release record.
2. Build from a clean checkout. Include all runtime modules, including direct.py, invitation.py, mesh.py, private_dns.py, profiles.py, the portable engine and launcher. Include out.h and bindings.py if using a native engine. Exclude user data, profiles, test logs and temporary folders. Verify artifact hashes before signing.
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
| dnspython 2.8.0 | ISC |

Direct connections are not in the bundles yet. To include them, install `requirements-ice-small.txt` with `--no-deps` into the bundled runtime: seven wheels, 1.1 MB for Windows x64 and for macOS 14 arm64. Declared licenses: aiortc, aioice and pylibsrtp BSD-3-Clause, pyOpenSSL and google-crc32c Apache-2.0, pyee MIT, typing-extensions PSF-2.0. Leave PyAV out. It adds over 100 MB of FFmpeg libraries with their own licenses, and `direct.py` works without it. Without these packages the desktop explains what is missing and everything else works.

## Permission checks

- Local network access supports discovery and direct file transfers. Check manual IPv4 pairing when multicast is unavailable.
- Bluetooth access should be requested only after choosing the battery feature. Verify the app remains usable when access is denied.
- Keep the GTK experiment and its libraries out of the Qt package. Check that the installer neither enables a system service nor changes router settings.

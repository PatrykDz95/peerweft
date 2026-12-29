# Peerweft

Peerweft is an experimental desktop app for sharing files and messages between paired computers on a LAN or across networks. Pair two computers, select a device on the live map and drop a file on its card. The desktop currently uses Polish labels. The [quick start](START.txt) includes the labels you will see.

**0.4 prototype** · [Roadmap](ROADMAP.md) · [Apache 2.0](LICENSE)

Use non-sensitive test data. The project has not undergone a security audit. Read the [threat model](THREAT_MODEL.md) with its open findings. Report problems as described in the [security policy](SECURITY.md). Start on a trusted LAN. See [Internet links, private DNS and mesh routing](NETWORK.md) before enabling any optional networking features.

**Experimental:** [direct connections without a VPS](NAT_TRAVERSAL.md) between two paired computers behind NAT routers. They work in a simulated network and wait for a trial between real ones. Without them the app needs a reachable endpoint or relay across isolated networks.

**Experimental:** [connect a phone](web/PROTOCOL.md) by scanning one QR code. The default uses a browser on the same trusted Wi-Fi. A separate [two-way ICE experiment](web/PROTOCOL.md#optional-two-way-ice--v3) requires an independently verified HTTPS site, a user-selected STUN operator and a private way to exchange codes. No site is deployed by this repository. There is no unattended access. Browser automation does not replace a real cellular trial.

## Automatic desktop copies

Select a paired computer, open **Dostęp i kopie** and select **Kopiuj folder
co 15 s…**. Choose a directory outside the profile. Select top-level files
or **Z podfolderami · kopie ZIP**. Only this second choice includes subfolders.
Stop with **Zatrzymaj kopie**. To switch modes, stop and choose again.

While online, each scan sends new or changed visible files after a three-second
settling period. Recursive mode preserves paths inside each incremental ZIP.
Keep the first archive and all later batches. Each batch contains only changes.
There is no automatic extraction, deletion propagation or two-way merge.
The full visible tree must fit 4 GiB, 10,000 entries and 32 levels. Links are
unsupported. A declined batch is suppressed for those file versions until
restart or reconfiguration. See Activity for errors.

## Run from source

Use Python 3.12. The repository includes the compiled Blood engine in `peerweft.wasm`. The app uses Wasmtime when no native library is present. Linux needs a graphical desktop and the system libraries for Qt.

On Linux or macOS run

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python launch.py
```

On Windows use PowerShell

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe launch.py
```

The app stores its profile in the Qt application data directory. Set `PEERWEFT_HOME` to use a separate directory for testing. Never share a profile across processes or devices. Startup failures go to `Peerweft-startup.log` in your home directory.

A desktop written entirely in Blood is [parked](NATIVE.md). The desktop uses Python and Qt.

See the [standalone Blood GTK experiment](experiments/gtk/README.md) for a Linux-only preview of session controls without Python or Qt. It does not open real network connections.

## How it works

| Component | Responsibility |
| --- | --- |
| [main.blood](main.blood) | Frame headers, phase transitions, filename checks, transfer limits, availability and routing rules |
| [protocol.blood](protocol.blood) | Typed JSON, RPC reply matching, channel limits and battery response validation |
| [engine.blood](engine.blood) | Transfer state, duplicate suppression, address selection, probes, queue and copy policies |
| [policy.blood](policy.blood) | Pause and approval tickets, single-use invitations, retry deadlines, BLE sample validation and certificate warnings |
| [map.blood](map.blood) | SVG device cards, connections, progress and animation |
| [wire.py](wire.py) and [wasmcore.py](wasmcore.py) | Native and portable bindings, framing and TLS contexts. [bindings.py](bindings.py) reads signatures from the generated out.h |
| [mesh.py](mesh.py) and [private_dns.py](private_dns.py) | Authenticated relay sessions, reverse connections and the optional local DNS responder |
| [direct.py](direct.py) | Optional WebRTC transport and the state of each direct attempt. Works without the video codecs that aiortc normally requires |
| [invitation.py](invitation.py) and [trial.blood](trial.blood) | Signed [offer and answer files](INVITATIONS.md), attempt lifecycle, address policy and flow control |
| [web_guest.py](web_guest.py), [guest_files.py](guest_files.py) and [guest_page.py](guest_page.py) | One foreground phone session, its files and the page that the computer serves. The browser side is in [web](web/PROTOCOL.md) and uses the same Blood module |
| [hash.blood](hash.blood) | SHA-256 for browsers without a secure context |
| [keystore.py](keystore.py) | Encrypted identity key with its password in the system key store |
| [authorship.py](authorship.py) | Signature of channel messages |
| [origin.py](origin.py) | Marks received files as foreign for Windows and macOS |
| [renewal.py](renewal.py) | Yearly certificates and their confirmed renewal |
| [pairing.py](pairing.py) | Commitment and code that two people compare while pairing |
| [node.py](node.py) | IPv4 sockets, discovery, pairing, messaging and file I/O |
| [desktop.py](desktop.py), [dialogs.py](dialogs.py), [guest_dialog.py](guest_dialog.py) and [extras.py](extras.py) | Qt desktop, the phone window, persistent queue, folder copies and BLE battery readings |

Each request opens a TLS connection. An eight-byte header carries the PW marker, version, kind and big-endian payload length. Control frames contain UTF-8 JSON. Binary chunks are at most 256 KiB. Blood operates on session buffers owned by the host.

## Trust and limits

- Discovery advertises an ID and ports via `_peerweft._tcp.local.`, and the name only while an invitation is open. It stops during a pause and can be turned off. Names are self-reported. Compare the entire pairing code on both physical displays during the first TLS exchange. Both computers need the same pairing version. Older builds are refused. Subsequent requests use mutual TLS and certificate fingerprints.
- Each device generates a self-signed certificate valid for one year. Revocation is local. During the final 30 days the device asks its paired devices to accept a new certificate, and a person confirms it there. A warning shows how many have confirmed. The ID and the key stay. Use the [profile change procedure](START.txt) if somebody else may have the key. Each new identity requires independent verification on both computers.
- The identity key is encrypted and its password is kept by Windows DPAPI, the macOS keychain or the Linux Secret Service. Without such a store the key has file permissions only, and the app says so. The history is encrypted with the same protection. Received files stay on disk without additional encryption by the app. Never publish your profile or attach it to issues.
- Channels forward messages through paired subscribers for up to five hops. Intermediaries can read them. The author signs each message, so paired devices notice a change. Without a direct pairing the author is shown as unconfirmed. Paired peers can see subscription names. Each node remembers the latest 2,048 event IDs in memory. Delivery is best effort.
- The map shows paired peers and labels routed sessions. Mesh links can use an operator-provided reachable peer for reverse connections. Private DNS is loopback-only. No system VPN or public rendezvous service is installed.

## Build and test

For the optional native build use Blood 0.0.23, clang 19 and wasm-ld 19. Run `sh build.sh` to check and test Blood, generate the C header and build both the native library and portable module. The separate `build-launcher.sh` uses clang and lld-link for the Windows launcher.

The Linux Blood job in [CI](.github/workflows/portable.yml) pins the compiler archive by SHA-256, builds in Debian 13 with LLVM 19 and checks the generated header and WebAssembly module against the committed bytes. When editing Blood sources, regenerate both files with the same toolchain. Remove stale local native builds or force the portable engine when switching branches.

With the virtual environment active, run

```sh
python -m unittest -v
PW_WASM=1 python -m unittest -v
PW_WASM=1 python gui_test.py
```

The first command uses the native library if present. In PowerShell set `$env:PW_WASM = "1"` before portable tests. The GUI test starts a real offscreen Qt window and three loopback peers with temporary profiles and automated approvals. It checks discovery, pairing, messaging, file delivery and pause. Use `compatibility.py` only with your own trusted, unpacked 0.2 or 0.3 source tree as its argument. It executes that code to check transfers in both directions between computers that are already paired.

## Contributing

Write documentation, issues, commit messages and pull requests in English. Describe the affected platform, test steps and results. Use fictional device names and synthetic data in reports. Keep localized desktop strings consistent with the existing UI.

Peerweft uses the [Apache License 2.0](LICENSE). Dependencies retain their own licenses. The experimental desktop bundles use dynamically loaded Qt and PySide libraries. See the [Qt archives](https://download.qt.io/official_releases/qt/) and [PySide sources](https://code.qt.io/cgit/pyside/pyside-setup.git/). Review dependency licenses, signatures and platform requirements before redistributing bundles.

## Phone files and desktop shortcuts

For a remembered phone approved to download, share a folder from the PC
for the current session. Open the phone's folder panel to browse or search
the entire shared list. Pick a result, accept the download, then save it.
Only visible files in the manifest are accessible (up to 100 files, each
at most 200 MiB). The phone cannot rename, delete or write into that folder.

For a photo batch, optionally enable dated filing on the PC before selecting
up to 100 photos or videos in the browser. Keep the tab open. Check the
receipt count and inspect the copies before clearing anything on the phone.
Ordinary uploads go to the inbox. With filing enabled, supported media go to
Odebrane/Telefon/YYYY/MM by receipt date. The PC skips identical copies
within the session after verifying the transfer. Disable filing on volumes
that do not support hard links. Reusing the picker is manual on iOS.

In the desktop window, Ctrl+O sends files, Ctrl+Shift+O sends a folder,
Ctrl+J opens transfers, Ctrl+Shift+I opens the inbox and Ctrl+, opens
settings. Right-click the tray icon for controls. Closing the window keeps
the app running when a tray is available. Use the tray's quit command to exit.

## Two-way desktop sync (attended preview)

Use two updated desktops and dedicated test folders outside all profiles.
Both computers must be paired. On **each** computer select the other device
and open **Dostęp i kopie → Synchronizacja dwukierunkowa…**. Select the local
folder and approve sharing its inventory for this session. On one computer
open **Synchronizacja · aktywna → Porównaj i synchronizuj**. Review the
plan on both screens. Cancel on either computer to stop before transfer.
Use **Cofnij dostęp** to revoke. The grant ends when the program exits,
not when its window is hidden in the tray.

- A new file can be copied in either direction. A change to a previously
  identical file updates the other copy after review. Previous files are
  retained under .peerweft-versions in dated subdirectories. Use
  **Poprzednie wersje** to open them. Keep separate backups.
- Two different files without a known common version, concurrent edits
  and a missing previously agreed file are skipped. To resolve a conflict,
  save the wanted content under a new unique name and compare again.
  Deletions are never propagated. After restarting or choosing a new
  folder, review new imports closely because the baseline is session-only.
- This is manual sync, separate from automatic ZIP copies. Visible regular
  files only, no empty folders, up to 128 files, 128 MiB per side and after
  merge, 16 components per relative path. Avoid links and ambiguous names.
  Hard links must be supported by the destination disk. Do not select
  startup, application or other auto-executed directories.

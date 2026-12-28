# Two-device trial

Use two physical computers on the same trusted IPv4 LAN, with different test profiles. Use a disposable file and avoid personal data. Start with [the first transfer guide](START.txt). A hosted CI runner cannot verify router isolation, hardware permissions or physical BLE support.

| Check | Action | Expected result |
| --- | --- | --- |
| Discovery | Allow pairing on B. Open the device picker on A. | B appears. If it does not, try the address shown on B and record the two results separately. |
| Consent | Compare all four code groups and decline on B. | Neither computer trusts the other. Open a new invitation and approve both only if the codes match. |
| Connectivity | Click B on the map in A, then send a message in each direction. | Both devices show activity and a direct connection. |
| Pause | Open a fresh pairing invitation and click pause, then resume. | Pairing stays closed. A new invitation requires an explicit click. |
| Recovery | Send a disposable file large enough to interrupt. Pause the sender during progress. Resume and approve again if prompted. | The queued file finishes, progress resumes from saved chunks and the inbox contains one complete file. |
| Restart | Quit B from the tray. Queue a new file on A, quit A and restart both. | The pending entry survives and the file arrives after approval. |
| Revocation | Remove trust in B on A. Try to send a message from B. | A no longer accepts messages from B. Clear the stale pairing on B before pairing again. |
| Optional BLE | With both peers paired, choose Bluetooth on A and select a device offering Battery Service. On B read the shared level under “Dostęp i kopie”. Click the BLE percentage button on A and repeat the read. | The first reading is between 0 and 100 percent. The second request reports the service unavailable. |

## Direct connection between two networks

This is step N7 of [NAT_TRAVERSAL.md](NAT_TRAVERSAL.md). It needs two computers, two networks and the [optional packages](NETWORK.md) on both. Pair them on one LAN first. Then put A on home broadband and B on another network, for example a phone hotspot. Turn off any VPN, mesh and reverse connection on both, and do not change router settings. Agree on a private way to pass two short texts, such as a messenger you trust.

| Check | Action | Expected result |
| --- | --- | --- |
| Separation | Send a message from A to B before the exchange. | It fails and returns to the input field. If it arrives, the networks are not separate. |
| Without STUN | Exchange an offer and an answer. | Usually “Nie znaleziono bezpośredniej drogi” about 30 seconds after A loads the answer. A connection is possible if both networks have IPv6. Record which. |
| With STUN | Enter the same server on both computers under “Ustawienia” → “Sieć i prywatny DNS”. Exchange new texts. | “Połączono bezpośrednio”. The dialog names the kind of address on each side. The list shows ICE. |
| Slow user | Wait 5 minutes before returning the answer. | The same result. |
| Traffic | Send a message each way, then a disposable file of at least 10 MB each way. | One copy of each message. Files open and have the same size and checksum. |
| Idle | Leave both apps open for 10 minutes, then send a message. | It arrives without a new exchange. |
| Loss | Turn off the network on B during a file transfer. | A reports the loss within a minute and does not switch to another path. |
| Resume | Restore the network, exchange new texts and approve the file again if asked. | The transfer continues from the saved part and the inbox has one complete file. |

A failure with a mobile operator is a valid result. Record the time to connect, both address kinds, the transfer size and speed shown in the footer, and whether STUN was on. A LAN run does not count.

Before stopping the attempt, open “Podgląd raportu” in the direct dialog. The preview stays local. Use “Kopiuj raport” only if you want to replace the clipboard. The timer includes manual exchange time and stops on the first authenticated ping or failure. File sizes describe the last completed transfer in each direction. Verify checksums separately. A source build shows “source”, so record its commit manually. Starting a new attempt or restoring ordinary paths clears the previous report.

## Phone browser

This is steps W3 and W4 of [ROADMAP.md](ROADMAP.md). Start with an iPhone and a Windows computer, then Android. Both need the same trusted Wi-Fi. The computer needs the [optional packages](NETWORK.md). Read the [limits](web/PROTOCOL.md) first and use disposable photos.

| Check | Action | Expected result |
| --- | --- | --- |
| First scan | Click “Połącz telefon”. For a local page, verify that “Pokaż kod QR” stays disabled until you check the trust box. Click it to show the code. Scan with the camera app and tap “Połącz z komputerem”. | The page opens without installing anything. Both screens show the same four groups. Record any firewall or local network prompt. |
| Decline | Click “Kody są różne”. | The phone says that the computer refused. The old code no longer works. |
| Photos | Approve a new session. Choose three photos at once on the phone and “Odbieraj wszystkie” on the computer. | All three open from “Odebrane”. Note whether an iPhone sends HEIC or JPEG. |
| Large file | Send a video of at least 500 MB from the phone. | It arrives complete. Record the time. |
| To the phone | Drop a photo and a PDF on the window. | The phone shows a preview of the photo. Saving works for both. Record where they end up. |
| Lock screen | Lock the phone for 20 seconds, then unlock it. | The computer says that the phone does not answer, then the session continues. |
| Long lock | Lock it for 3 minutes. | The session ends on both devices. A new code works. |
| Cancel | Stop a large file on each device in turn, then send another. | No partial file in “Odebrane”. The next file arrives. |
| Pause | Click “Wstrzymaj” during a session. | The phone is disconnected and the old page cannot return. |
| Other network | Scan while the phone uses mobile data. | A clear message about Wi-Fi within 20 seconds, or the page does not open. |

## Result template

Record only OS versions, Peerweft commit, test names, pass/fail/skipped, and a short description of the first unexpected result. Omit IP addresses, device names, pairing codes, keys, profiles, chat logs and screenshots of personal files. Leave hardware results unchecked until actually observed.

## Native test application

Use the unsigned test build of [native/](native) on a Windows computer that you own and the desktop on a second one. Read `CZYTAJ.txt` in its folder first. Compare the SHA-256 of the archive before you extract it.

| Check | Action | Expected result |
| --- | --- | --- |
| First start | Start the program and allow it in the firewall for private networks only. | The window shows the address of this computer. |
| Pairing | Click “Zaproś urządzenie” and type one of the shown addresses into the desktop. Decline once, then repeat and accept. | The same code on both screens. After the refusal neither side trusts the other. |
| Other direction | Remove the device on both sides. Open an invitation on the desktop and type its address here. | The same result. |
| Files | Send a photo and a file of at least 1 GB in both directions. | Every file asks first. Name, size and checksum match. |
| Cancel | Click “Przerwij transfer” during the large file. | No partial file remains in “Odebrane pliki”. |
| Restart | Close and start both programs. | Pairing and transfers still work. |

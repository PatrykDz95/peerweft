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

### Remembered browser · W6

Use the matched [trial builds](RELEASE.md#remembered-browser-trial)
and a reviewed dedicated HTTPS origin. Start on Wi-Fi. Use disposable
data and a test profile. Keep codes, screenshots of invitations, addresses,
aliases and certificate fingerprints out of the report.

1. With the local HTTP page verify that remembering is unavailable.
   On HTTPS select “Zapamiętany telefon” and “Zapamiętaj tę przeglądarkę”.
   Compare both screens, assign a name and allow only chat. Test both
   directions of chat and confirm that file sharing is unavailable.
2. End the session. Restart both apps. On the PC select “Tylko: …”.
   Use a fresh code on the same browser. Expect another comparison and
   approval. Test each file direction separately with a small text file.
3. With fresh restricted codes try a different browser and a private tab.
   Neither should connect as the saved browser. After clearing browser
   storage, repeat. A guest invitation is a separate manual decision.
4. Enroll again with a fresh alias. Click “Zapomnij telefon i rozłącz”
   during a transfer. Verify disconnection, no incomplete final file and
   no matching PC entry. Delete the browser certificate separately.
5. Check “Historia połączeń”, clear it, reopen and restart. Check that
   private data is absent. Record only OS, browser version, selected mode,
   result and whether the OS asked for local network access.

Repeat with cellular data only after reviewing the HTTPS and STUN gates.
Use a fresh invitation for each attempt. Record failed direct paths too.

### Resume uploads and browse a read-only folder

Use the matching web and desktop builds, a dedicated verified HTTPS
origin and disposable files. Enroll a phone with both file directions.
Enable “Wznawiaj wysyłanie”, select a large file and approve it on the
computer. After several MiB interrupt the connection without cancelling
the file. Within ten minutes reconnect with a new restricted invitation,
approve, enable the option and choose the same file. Confirm again and
verify the complete file. Try a changed prefix and expect cancellation.

On desktop choose “Udostępnij folder” and confirm a small test folder.
On the phone expand “Folder z komputera”, select an item and accept
the transfer. Check the saved file. Add a new desktop file, confirm it
does not appear, then withdraw and verify that the list disappears.
Repeat with chat-only grants and verify that sharing is unavailable.

## Two-way folder sync

Use two new disposable folders on NTFS and the same desktop build. Start
with one small file on each side and a third identical file on both.
1. Grant only one side. Confirm sync fails without a transfer.
2. Grant both sides, compare, reject on one side and check unchanged roots.
3. Approve both plans. Check nested files, Unicode names and zero-byte files.
4. Edit a common file on one side. Compare from the other PC and verify
   the old content is available under Previous versions.
5. Edit both copies differently, delete a separate file on one side and
   compare. Confirm no conflict overwrite and no propagated deletion.
6. Revoke during review and confirm no publication. Restart both programs
   and check that the previous grants are gone.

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

## Result template

Record only OS versions, Peerweft commit, test names, pass/fail/skipped, and a short description of the first unexpected result. Omit IP addresses, device names, pairing codes, keys, profiles, chat logs and screenshots of personal files. Leave hardware results unchecked until actually observed.

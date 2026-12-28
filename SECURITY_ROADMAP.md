# Security roadmap

**This is the current priority.** The [native migration](NATIVE.md) continues at S8. A slower migration is better than a complete one that weakens security. Steps here are unrelated to S1–S4 in [WEB_SECURITY.md](WEB_SECURITY.md).

A module is finished only when its security tests pass. Use maintained libraries for TLS, WebRTC and cryptography. Blood owns application logic, the protocol, authorization and sessions, and calls those libraries through its foreign function interface.

| Step | Task | State |
| --- | --- | --- |
| S1 | [Threat model](THREAT_MODEL.md) for the whole architecture | Done |
| S2 | Private keys in the system key store | Done |
| S3 | Profile isolation and local data | Done: F8, F12, one lock for the Qt and native desktops |
| S4 | Audit of mTLS and trust | Done: F4, F9, F14 |
| S5 | Pairing | Done: commit and reveal, F1 |
| S6 | File transfers | Done: F2, F3, F5, F13, F15 |
| S7 | Fuzzing and automatic security tests | Done: F6 and the list below |
| S8 | Continue networking and the native interface | In progress: a native Windows application pairs and exchanges files with the desktop, see [NATIVE.md](NATIVE.md). Open: F18 |
| S9 | WebRTC, DNS and mesh | Done: F10, F11. Open: review of the WebRTC libraries with every new version |
| S10 | Review before the first public release | Open |

S7 covers fuzzing of the wire protocol, damaged packets, invalid certificates, exhausted memory and workers, races, dependency advisories, leaked secrets in the repository and regressions of earlier fixes.

## S2 plan

1. `keystore.py`: encrypt `private.pem`, keep its password in DPAPI, Keychain or the Secret Service. Fail closed.
2. `wire.py` and `invitation.py`: the only two users of the key read it through that module.
3. `profiles.py` and `desktop.py`: encrypt new and existing profiles at start, show the state, offer a new profile when the password is lost.
4. `test_keystore.py`: no plain key on disk, unchanged identity after the upgrade, interruption at each step, copied folder, wrong password, damaged record. The real store of each system in CI.

`identity()` and `prepare_fresh()` leave a key unencrypted unless the caller passes a store. Tests and the native fixtures need that. The desktop always passes one.

## Handoff · 2026-12-27

Base bc0bae8. Shipped S1 and S2 as described above. Python packages could not be installed in the development container, so local evidence is limited. Results on Linux with Python 3.13:

- `python -m unittest test_keystore` ran 13 tests, 12 passed and the real store test was skipped by default.
- `PW_SYSTEM_KEYS=1 python -m unittest test_keystore.System` passed with the real libsecret client against a minimal Secret Service on a private D-Bus session. That service was a throwaway script, not GNOME Keyring. The same start without a session bus fell back to file permissions and gave the reason.
- `test_profiles test_node test_mesh test_invitation test_engine test_contract test_guest_files test_nat test_web_build` had the same failures before and after the change. All of them come from local replacements for wasmtime, zeroconf and dnspython. The tracked WebAssembly module ran in Node 22.
- `node --test web/*.test.mjs` passed 19.
- **Not run:** `gui_test.py` with real Qt, `test_direct`, `test_ice`, `test_web_guest`, DPAPI, Keychain, GNOME Keyring, the private preview and all Blood checks. No Blood source, `out.h` or `peerweft.wasm` changed. Startup with a locked key was exercised with stand-ins for Qt only.

The failed Portable desktop runs [52153092152](https://github.com/PatrykDz95/peerweft/actions/runs/52153092152) and [52152868007](https://github.com/PatrykDz95/peerweft/actions/runs/52152868007) on the base are not test failures. GitHub did not assign a macOS runner. Every job that started passed.

[PR #3](https://github.com/PatrykDz95/peerweft/pull/3) closed the gaps: [run 52167504190](https://github.com/PatrykDz95/peerweft/actions/runs/52167504190) passed the Qt test on all three systems, DPAPI on Windows, the macOS login keychain and GNOME Keyring.

## S5 plan

The owner moved this step ahead of S3 because of F1.

1. `protocol.blood`: `Hello` needs a `commit`, a new `Reveal` carries the nonce. Both are exactly 64 hexadecimal digits.
2. `pairing.py`: commitment, check and code. SHA-256 from the standard library, lengths before every part.
3. `Node.exchange`: reveal only after a valid `Hello`, one fixed order, no fallback.
4. `test_pairing.py`: changed nonce, reflected commitment, skipped or repeated steps, old version, an attacker with its own identity in the middle.
5. `compatibility.py` checks computers that are already paired. New and old versions cannot pair with each other.

## S3, S4 and S6 plan

1. `profiles.py`, `keystore.py`: private folder, one atomic and durable way to replace settings.
2. `wire.py`: a timeout for whole messages. `node.py`: places for strangers, sessions per device, budgets, one question at a time, reserve of disk space, bounded history.
3. `policy.blood`: the budget. `main.blood`: deceptive names. `origin.py`: marks on received files.
4. `desktop.py`: plain text in every dialog, erase the history, a lock that does not age.
5. `test_hardening.py`: each attack must fail while other devices keep working.

## Handoff · 2026-12-27, evening

Merged to main: #3 (S1, S2), #4 (S5), #5 (S3, S4, S6), #6 (S7). At [a176926](https://github.com/PatrykDz95/peerweft/commit/a176926), whose tree equals main after #6, all jobs passed: [Portable desktop](https://github.com/PatrykDz95/peerweft/actions/runs/52169465497), [Browser interoperability](https://github.com/PatrykDz95/peerweft/actions/runs/52169465491), [Native Blood desktop](https://github.com/PatrykDz95/peerweft/actions/runs/52169465527) and [Security checks](https://github.com/PatrykDz95/peerweft/actions/runs/52169465508) with 20,000 fuzzing rounds per group on Linux and Windows and no published vulnerability in the locked packages.

Afterwards: #7 (F8, F10, F11, F16, F17), #8 and #9 (native approval, one profile lock) and version 0.4. See the checks of the last pull request for their evidence.

The complete Git history was searched once with the patterns of `test_repository.py`. It contains no key, token, profile or invitation.

Not checked: two physical computers, a phone, a signed bundle, an external review. All results come from tests by the author of the changes.

**Decided by the owner on 2026-12-28, F9:** keep one year and add a renewal.

**Next action:** pair two physical computers with 0.4 on both and follow [TRIAL.md](TRIAL.md). Check that the key stores do not ask for anything unexpected after a restart. Then continue at the next action in [NATIVE.md](NATIVE.md).

## F9 plan · 2026-12-28

1. `protocol.blood`: the request `renew`, and `first` in the `Hello` of a renewed device. `policy.blood`: the window and the longest period.
2. `renewal.py`: certificates of this computer, the choice of the one to show, requests, the question and the change at the end.
3. `node.py`, `mesh.py`: an ID is looked up from any accepted certificate. A record in `peers.json` must match its ID through the first certificate and the same key.
4. `test_renewal.py`: renewal, restart, expiry, refusal, a device that never answers, a wrong clock. Attacks: foreign key, forged or long dates, renewal in advance, removal during the question, pairing under a foreign ID.

## Handoff · 2026-12-28

- #10 closes F9 as planned above. While its checks ran, Windows showed that background work could still open the private key for a moment after the application had closed. `Node.close` now waits for such a reader and refuses later ones, see `test_closed_device_does_not_use_its_key`.
- #11 continues S8 with one native window, streaming and cancellation. Results and limits are in [NATIVE.md](NATIVE.md).

- #12 adds the first native application for a person, with its own profile. [NATIVE.md](NATIVE.md) lists the checks and what is missing. F18 records its limits.

The renewal was tested with artificial clocks and certificates that were made to end soon. Nobody has yet renewed a real device after a year. The outstanding checks of 2026-12-27 are still outstanding, and so is their next action.

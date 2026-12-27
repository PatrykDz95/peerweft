# Security roadmap

**This is the current priority.** The [native migration](NATIVE.md) continues at S8. A slower migration is better than a complete one that weakens security. Steps here are unrelated to S1–S4 in [WEB_SECURITY.md](WEB_SECURITY.md).

A module is finished only when its security tests pass. Use maintained libraries for TLS, WebRTC and cryptography. Blood owns application logic, the protocol, authorization and sessions, and calls those libraries through its foreign function interface.

| Step | Task | State |
| --- | --- | --- |
| S1 | [Threat model](THREAT_MODEL.md) for the whole architecture | Done |
| S2 | Private keys in the system key store | Done |
| S3 | Profile isolation and local data | Done for the Qt desktop: F8, F12. The native desktop still needs the same lock, see [NATIVE.md](NATIVE.md). |
| S4 | Audit of mTLS and trust | Done: F4, F14. Open: F9 |
| S5 | Pairing | Done: commit and reveal, F1 |
| S6 | File transfers | Done: F2, F3, F5, F13, F15 |
| S7 | Fuzzing and automatic security tests | Open: F6 and the list below |
| S8 | Continue networking and the native interface | Waiting |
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

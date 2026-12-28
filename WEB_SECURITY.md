# Guest hardening and handoff

Starting revision [c435654](https://github.com/PatrykDz95/peerweft/commit/c43565488c9c259a3a936213cb0abf03c41bf265).
Scope is the foreground browser guest. Keep desktop peer mTLS separate.
No deployment, DNS change or public release in this milestone.

## Change of 2026-12-27 · the page may come from the computer

The first gate below required a dedicated HTTPS domain before the feature could
be used at all. The [one-scan guest](web/PROTOCOL.md) adds a second way: the
computer serves the page itself over HTTP in the local network, after an explicit
consent for each code. The trust checkbox starts unchecked and changing the
selected address resets it. Without consent the desktop cannot start the
local guest listener. This does not authenticate the page. A person able to
modify network traffic can still replace the browser app.

| Threat | Local page over HTTP | Dedicated HTTPS origin |
| --- | --- | --- |
| Someone listens to the Wi-Fi | Sees the public page. Messages and files are in DTLS. The code is never sent. | The same |
| Someone changes traffic in the Wi-Fi | Can replace the page and take over the session. The comparison does not show it. | Prevented by TLS |
| The operator of the page is hostile | There is no operator | Can take over every session |
| Someone photographs the QR code | Connects first and shows another code. The person declines. | The same |
| Someone scans ports | Finds the page server only while a code waits. The UDP port never answers without the password. | The UDP port never answers without the password |

Decision for the owner: keep the local page, or require HTTPS again by hiding the
button without `PEERWEFT_WEB_URL` in desktop.py. Nothing else depends on it. The
gates for hosting below are unchanged.

## Work order

- [x] S1 · Bind the comparison displayed on both screens to the authenticated
  browser offer. In guest_dialog.py require an explicit match before starting
  WebRTC. Reject mismatch, expiry and cancellation. Compare browser and PC
  output in web/loopback.py and test decline in gui_test.py.
- [x] S2 · Bound guest sessions, traffic and file counts. Version 2 streams to
  disk, so its limits differ. See web/PROTOCOL.md. Exercise exact boundaries, expiration and invalid input.
- [x] S3 · Require a dedicated HTTPS origin. Stage response header policy,
  prevent framing and check the staged file list and hashes. Keep CI read-only.
- [x] S4 · Audit dependency pins, record coverage and gate any later rollout
  on hosting verification and a physical trial.

## Release gates and next action

No site has been published. Without a configured origin only the local page is
used. A URL validator can enforce a root URL,
but cannot verify exclusive control of the origin. Do not reuse a shared
project path. Anyone able to change the served app could read its secrets
or files. The on-screen comparison and local checksums do not remove this risk.

1. Check the latest main runs of Browser interoperability and Portable desktop.
   Reproduce a failure first. Run the tests below from the repo root.
2. Before any authorized hosting, choose a dedicated origin supporting
   response headers. Review maintainers, MFA and branch protection. Require
   reviewed revisions, isolated build and deploy jobs, environment approval,
   least-privilege deploy tokens and a rollback drill. Current CI only tests.
3. Next action after selecting a host: from a clean reviewed checkout run
   `python web/verify.py /path/to/capture`. Supply each of the nine public
   assets as decoded bytes plus its final HTTP response headers and status
   in NAME.headers (for example app.js.headers). Do not include redirects,
   credentials or QR links. The check is deliberately strict. Review any
   mismatch manually. It cannot certify the origin or future responses.
   Never commit captures.
4. After authorization and verification, follow web/PROTOCOL.md with disposable
   data on iPhone and Windows. Record pause, decline, sleep and duplicate save
   outcomes. Keep W3/W4 physical checks open until observed.

## Evidence · 2026-12-27

- Pre-change pip-audit 2.10.1 reported CVE-2026-114605 and CVE-2026-128089
  for dnspython 2.8.0. Upgraded to 2.9.2. pip check passed. The local Linux
  Python 3.12 freeze of 23 distributions returned no known vulnerabilities
  with pip-audit --disable-pip --no-deps -r FREEZE -s pypi. Repeat with
  the actual target inventory. Native libraries, other OS wheels, browser
  runtimes, workflow code and future advisories are outside that result.
- Qt decline and pause passed in offscreen mode. JS frame and invitation
  tests passed. Check the hosted browser matrix for real browser comparisons.
- CI is read-only and actions are pinned by commit. Staging copies eight
  allowlisted assets and prints sha256sum format. Verify outside the web root.
  Header files only apply on hosts configured to interpret them.

### Reproduce

```sh
node --test web/*.test.mjs
PW_LOOP=1 PW_WASM=1 python -m unittest
PW_LOOP=1 PW_WASM=1 python gui_test.py
python web/build.py > checksums.txt
(cd build/web && sha256sum -c ../../checksums.txt)
git diff --check
```

Use a clean checkout for staging. The existing output directory is protected.

## Home screen and recovery

The standalone manifest uses only the origin root as its start URL. Neither
an invitation fragment nor an old session becomes part of that URL. The
manifest and static SVG icon are served by the same origin. Keep worker-src
disabled and no-store enabled. Do not install a service worker or persist a
secret to make reconnection easier. The HTTPS restart action opens a fresh
root page after termination and is hidden when unsaved downloads remain.
A network status change is informational, never consent to a new session.
Check actual home screen icon, launch URL, clipboard behavior and reload on
iOS. The manifest alone does not demonstrate installation on a device.

## Optional Pages preflight

An operator who has authorized a deployment may use a dedicated Cloudflare
Pages project with static assets and no Functions. Review the [upload options](https://developers.cloudflare.com/pages/get-started/direct-upload/)
and [header behavior](https://developers.cloudflare.com/pages/configuration/headers/).
Upload only the contents of the verified web ZIP. Never upload a desktop
bundle, checkout, profile, or invitation. After deploying, run
`python web/verify.py --pages OWNED_PROJECT` from the matched checkout.
Use the production project label alone. This is an explicit network action.
It checks the root and eight named assets over HTTPS. It follows no redirects,
does not execute scripts, sends no cookies, and deletes temporary captures.
Reject any mismatch. An offline capture check remains available for other
origins. Passing does not establish ownership, review other routes or guarantee
that the host will keep serving the same content.

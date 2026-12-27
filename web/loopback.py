"""Offline interop only. No desktop profile, real invitations or external signaling."""
import asyncio
import aioice.ice
import ctypes
import os
import sys
from pathlib import Path
from unittest.mock import patch

from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wasmcore import Portable
from web_guest import Guest


def vectors():
    api = Portable()
    rows = []
    for kind in (0, 1, 2, 3, 4, 5, 6, 7, 255):
        for size in (0, 1, 1024, 1025, 4096, 4097, 8192, 8193, 65536, 65537, 262144, 262145):
            h = ctypes.create_string_buffer(8)
            valid = api.pw_frame(kind, size, h, 8)
            rows.append([kind, size, list(h.raw) if valid else None])
    return rows


async def serve(route):
    files = {"/": ("text/html", b"<title>Peerweft loopback</title>"),
             "/guest.js": ("text/javascript", (ROOT / "web/guest.js").read_bytes()),
             "/engine.js": ("text/javascript", (ROOT / "web/engine.js").read_bytes()),
             "/peerweft.wasm": ("application/wasm", (ROOT / "peerweft.wasm").read_bytes())}
    path = route.request.url.removeprefix("https://127.0.0.1")
    if path not in files:
        return await route.abort()
    mime, body = files[path]
    await route.fulfill(content_type=mime, body=body)


async def exercise(page):
    await page.route("**/*", serve)
    await page.goto("https://127.0.0.1/")
    guest = Guest()
    token = await page.evaluate("""async ([rows, fragment]) => {
        const { invitation } = await import('/guest.js');
        window.ticket = await invitation(fragment);
        const { createEngine } = await import('/engine.js');
        const api = await createEngine(await (await fetch('/peerweft.wasm')).arrayBuffer());
        for (const [k, n, expected] of rows) {
            const h = api.header(k, n);
            if (JSON.stringify(h && [...h]) !== JSON.stringify(expected) ||
                (h && api.size(h) !== n)) throw Error('Blood parity failure');
        }
        const pc = window.peer = new RTCPeerConnection({iceServers: []});
        const ch = window.channel = pc.createDataChannel('probe');
        ch.binaryType = 'arraybuffer';
        ch.onopen = () => ch.send(api.header(2, 257));
        ch.onmessage = event => {
            if (api.size(new Uint8Array(event.data)) === 65536) window.received = true;
        };
        const offer = await pc.createOffer();
        await pc.setLocalDescription(offer);
        return ticket.offer(offer.sdp);
    }""", [vectors(), guest.fragment()])
    offer = guest.approve(token, confirmed=True)
    print("108 frame vectors match desktop", flush=True)
    hosts = ["127.0.0.1"]
    if os.getenv("PW_SAME_HOST") == "1":
        hosts.extend(aioice.ice.get_host_addresses(True, False))
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    incoming = asyncio.Queue()

    @pc.on("datachannel")
    def attach(channel):
        channel.on("message", lambda data: incoming.put_nowait((channel, data)))

    try:
        await pc.setRemoteDescription(RTCSessionDescription(offer, "offer"))
        with patch("aioice.ice.get_host_addresses", return_value=hosts):
            await pc.setLocalDescription(await pc.createAnswer())
        answer = pc.localDescription.sdp
        candidates = [s.split() for s in answer.splitlines() if s.startswith("a=candidate:")]
        assert candidates and all(c[4] in hosts and c[7] == "host" for c in candidates)
        await page.evaluate("""async reply => {
            const sdp = await ticket.answer(reply, true);
            await peer.setRemoteDescription({type:'answer', sdp});
        }""", guest.answer(answer))
        channel, data = await asyncio.wait_for(incoming.get(), 12)
        assert data == bytes([80, 87, 1, 2, 0, 0, 1, 1])
        channel.send(bytes([80, 87, 1, 2, 0, 1, 0, 0]))
        await page.wait_for_function("window.received === true", timeout=5000)
        await page.evaluate("channel.close()")
        await page.wait_for_function("channel.readyState === 'closed'", timeout=5000)
    finally:
        await pc.close()
        await page.evaluate("peer.close()")


async def main():
    async with async_playwright() as pw:
        for name in sys.argv[1:] or ["chromium", "firefox", "webkit"]:
            options = {}
            if name == "chromium" and os.getenv("CHROMIUM"):
                options["executable_path"] = os.environ["CHROMIUM"]
            if name == "firefox":
                options["firefox_user_prefs"] = {"media.peerconnection.ice.loopback": True}
            browser = await getattr(pw, name).launch(**options)
            try:
                async with asyncio.timeout(30):
                    await exercise(await browser.new_page())
                print(name, browser.version, "108 vectors, binary round trip and close OK", flush=True)
            finally:
                await browser.close()


if __name__ == "__main__":
    asyncio.run(main())

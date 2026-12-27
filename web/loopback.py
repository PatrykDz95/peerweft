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
from web_guest import BrowserLink, Guest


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
    for name, mime in (("files.js", "text/javascript"), ("app.js", "text/javascript"), ("style.css", "text/css"), ("index.html", "text/html")):
        files["/" + name] = (mime, (ROOT / "web" / name).read_bytes())
    path = route.request.url.removeprefix("https://127.0.0.1")
    if path not in files:
        return await route.abort()
    mime, body = files[path]
    headers = dict(line.strip().split(": ", 1) for line in
                   (ROOT / "web/_headers").read_text().splitlines()[1:])
    await route.fulfill(content_type=mime, body=body, headers=headers)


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
    offer = guest.approve(token, confirmed=lambda code: True)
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


async def client(page):
    import aiortc
    import threading
    guest = Guest()
    events = asyncio.Queue()
    done = threading.Event()
    link = BrowserLink(guest, Portable(), lambda *args: events.put_nowait(args))
    await page.route("**/*", serve)
    await page.goto("https://127.0.0.1/index.html#" + guest.fragment())
    assert "#" not in page.url
    await page.click("#create", timeout=5000)
    await page.wait_for_selector("#offer", timeout=5000)
    shown = await page.text_content("#code")
    assert len(shown.split()) == 4
    offer = guest.approve(await page.input_value("#offer"), confirmed=lambda code: code == shown)
    task = asyncio.create_task(link.run(aiortc, offer, lambda: not done.is_set()))
    try:
        kind, token = await asyncio.wait_for(events.get(), 10)
        assert kind == "answer"
        await page.fill("#answer", token)
        await page.click("#connect")
        assert await asyncio.wait_for(events.get(), 12) == ("connected", "")
        await page.fill("#message", "Zażółć 📱")
        await page.press("#message", "Enter")
        assert await asyncio.wait_for(events.get(), 5) == ("chat", "Zażółć 📱")
        link.outbox.put_nowait("<b>plain text</b>")
        await page.get_by_text("<b>plain text</b>", exact=True).wait_for(timeout=5000)
        assert await page.locator("#history b").count() == 0
        async def event(name):
            while True:
                kind, value = await asyncio.wait_for(events.get(), 15)
                if kind != "progress":
                    assert kind == name, (kind, name)
                    return value

        for size in (0, 600001, 10 * 1024 * 1024):
            payload = os.urandom(size)
            await page.set_input_files("#pick", {"name":"demo.bin", "mimeType":"application/octet-stream",
                                                 "buffer":payload})
            assert await event("file") == ("demo.bin", size)
            link.outbox.put_nowait(("accept", True))
            assert await event("download") == payload
            link.outbox.put_nowait(("saved",))
            await event("saved")
            await page.wait_for_function("!document.querySelector('#pick').disabled")
            link.outbox.put_nowait(("offer", "reply.bin", payload))
            await page.click("#accept")
            await event("sent")
            async with page.expect_download() as save:
                await page.click("#download")
            download = await save.value
            assert (await download.path()).read_bytes() == payload
            print("Both directions verified", size, flush=True)
        await page.click("#stop")
        await asyncio.wait_for(asyncio.shield(task), 6)
        print("Guest UI, ping, bidirectional chat and stop OK", flush=True)
    finally:
        done.set()
        await task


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
                async with asyncio.timeout(150):
                    await client(await browser.new_page(viewport={"width":390, "height":844}))
                print(name, browser.version, "108 vectors, binary round trip and close OK", flush=True)
            finally:
                await browser.close()


if __name__ == "__main__":
    asyncio.run(main())

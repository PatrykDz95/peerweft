"""Real browsers against the real page server and the real guest link.

Offline only. No desktop profile, real invitations or external services.
"""
import asyncio
import ctypes
import os
import sys
import tempfile
import time
from pathlib import Path

import aiortc
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from guest_files import FolderShare, Store
from guest_page import Page
from node import Node
from wasmcore import Portable
from web_guest import GuestLink, Phones, local_addresses, phone_answer

LARGE = 40 * 1024 * 1024


def vectors():
    api = Portable()
    rows = []
    for kind in (0, 1, 2, 3, 4, 5, 6, 7, 255):
        for size in (0, 1, 1024, 1025, 4096, 4097, 8192, 8193, 65536, 65537, 262144, 262145):
            h = ctypes.create_string_buffer(8)
            valid = api.pw_frame(kind, size, h, 8)
            rows.append([kind, size, list(h.raw) if valid else None])
    return rows


class Computer:
    """The part of the desktop that a phone meets, without its window."""

    def __init__(self, folder, host):
        self.node = Node(folder, "Loopback", host="127.0.0.1", discover=False)
        self.host = host

    async def __aenter__(self):
        self.page = Page(self.host)
        self.events, self.on = asyncio.Queue(), True
        self.link = GuestLink(Portable(), lambda *e: self.events.put_nowait(e), lambda: self.on,
                              Store(self.node), [self.host])
        self.task = asyncio.create_task(self.link.run(aiortc))
        self.url = self.page.url + "#" + await self.event("code")
        return self

    async def __aexit__(self, *_):
        self.on = False
        await self.task
        await asyncio.to_thread(self.page.close)

    async def event(self, expected, timeout=20):
        while True:
            kind, value = await asyncio.wait_for(self.events.get(), timeout)
            if kind not in ("progress", "quiet"):
                assert kind == expected, (kind, value, expected)
                return value

    def tell(self, *command):
        self.link.outbox.put_nowait(command)

    async def approve(self, page):
        await page.goto(self.url)
        await page.click("#connect", timeout=5000)
        assert "#" not in page.url, "The secret stayed in the address"
        shown = await self.event("compare")
        assert await page.text_content("#code") == shown
        assert await state(page) == "verifying"
        await layout(page, "compare")
        self.tell("approve", True)
        await self.event("connected")
        await page.wait_for_selector("#live", timeout=5000)


async def parity(page, computer):
    await page.goto(computer.page.url)
    assert not await page.evaluate("isSecureContext") or computer.host.startswith("127.")
    await page.evaluate("""async rows => {
        const { createEngine } = await import('/engine.js');
        const api = await createEngine(await (await fetch('/peerweft.wasm')).arrayBuffer());
        for (const [k, n, expected] of rows) {
            const h = api.header(k, n);
            if (JSON.stringify(h && [...h]) !== JSON.stringify(expected) ||
                (h && api.size(h) !== n)) throw Error('Blood parity failure');
        }
    }""", vectors())
    assert await page.text_content("#status") == "Potrzebny kod QR z komputera"


async def interrupted_start(browser, computer):
    """Simulate navigating away while the Blood engine is loading."""
    page = await browser.new_page()
    errors = []
    page.on("pageerror", errors.append)
    await page.add_init_script("""{
        const instantiate = WebAssembly.instantiate;
        window.checked = new Promise(resolve => {
            WebAssembly.instantiate = async (...args) => {
                const result = await instantiate(...args);
                dispatchEvent(new Event("pagehide"));
                setTimeout(() => resolve(true), 0);
                return result;
            };
        });
    }""")
    await page.goto(computer.url)
    assert await page.evaluate("window.checked")
    assert await page.text_content("#status") == "Zeskanuj nowy kod QR."
    assert await page.locator("#connect").is_hidden()
    assert await page.locator("#stop").is_hidden()
    assert not errors, errors
    await page.close()


async def layout(page, name):
    """Every visible control fits a finger and nothing scrolls sideways."""
    size = page.viewport_size
    for width in (320, 390, 430):
        await page.set_viewport_size({"width": width, "height": 844})
        wide, small = await page.evaluate("""() => [
            document.documentElement.scrollWidth - document.documentElement.clientWidth,
            [...document.querySelectorAll("button, .button, a[href], input:not(#pick), summary")]
                .filter(e => e.offsetParent && (e.offsetHeight < 44 || e.offsetWidth < 44))
                .map(e => e.id || e.className || e.tagName)]""")
        assert wide <= 0 and not small, (name, width, wide, small)
    await page.set_viewport_size(size)


async def state(page):
    return await page.get_attribute("#link", "data-state")


async def conversation(page, computer):
    await page.goto("about:blank")
    # Simulate the optional HTTPS wake lock on the HTTP test page.
    await page.add_init_script("""{
        window.locks = 0;
        window.setHidden = hidden => {
            Object.defineProperty(document, "hidden", { configurable: true, value: hidden });
            document.dispatchEvent(new Event("visibilitychange"));
        };
        setHidden(false);
        Object.defineProperty(navigator, "wakeLock", { value: {
            async request() {
                window.locks++;
                const lock = new EventTarget();
                lock.release = async () => {
                    window.locks--;
                    lock.dispatchEvent(new Event("release"));
                };
                return lock;
            }
        }});
    }""")
    await computer.approve(page)
    assert await page.evaluate("locks") == 1
    assert await page.evaluate("setHidden(true), locks") == 0
    assert await page.evaluate("setHidden(false), setHidden(false), locks") == 1
    assert await state(page) == "connected"
    await layout(page, "live")
    computer.tell("chat", "pierwsza")
    await page.wait_for_selector("#unread", timeout=5000)
    assert await page.text_content("#unread") == "1"
    await page.click("#chat summary")
    await page.wait_for_selector("#unread", state="hidden", timeout=5000)
    await page.fill("#message", "Zażółć 📱")
    await page.press("#message", "Enter")
    assert await computer.event("chat") == "Zażółć 📱"
    computer.tell("chat", "<b>plain text</b>")
    await page.get_by_text("<b>plain text</b>", exact=True).wait_for(timeout=5000)
    assert await page.locator("#history b").count() == 0


async def files(page, computer, folder):
    inbox = computer.node.inbox
    # Several at once. One question, then the rest without asking.
    sources = {f"photo {i}.jpg": os.urandom(size) for i, size in enumerate((0, 1, 600001))}
    await page.set_input_files("#pick", [
        {"name": n, "mimeType": "image/jpeg", "buffer": d} for n, d in sources.items()])
    assert await computer.event("file") == ("photo 0.jpg", 0)
    computer.tell("decide", "all")
    for name, data in sources.items():
        assert await computer.event("saved") == name
        assert (inbox / name).read_bytes() == data
    await page.get_by_text("Wysłano i sprawdzono").nth(2).wait_for(timeout=5000)

    await page.click("#photos summary")
    await layout(page, "media")
    await page.set_input_files("#media", [
        {"name": "copy.heic", "mimeType": "image/heic", "buffer": b"first"},
        {"name": "copy.mov", "mimeType": "video/quicktime", "buffer": b"second"}])
    for name in ("copy.heic", "copy.mov"):
        assert await computer.event("saved") == name
    await page.get_by_text("Potwierdzone kopie: 2 z 2").wait_for(timeout=5000)
    await page.click("#photos summary")
    large = folder / "film.mp4"
    large.write_bytes(os.urandom(1 << 20) * (LARGE >> 20))
    started = time.monotonic()
    await page.set_input_files("#pick", large)
    assert await computer.event("saved", 60) == "film.mp4"
    up = LARGE / (time.monotonic() - started) / 1e6
    assert (inbox / "film.mp4").read_bytes() == large.read_bytes()

    # To the phone, while a message goes the other way.
    names = ("empty.txt", "film.mp4", "dziwna nazwa ♥.png")
    (folder / names[0]).touch()
    (folder / names[2]).write_bytes(os.urandom(300000))
    started = time.monotonic()
    for name in names:
        computer.tell("files", [folder / name])
    await page.click(".all:visible", timeout=5000)
    for name in names:
        assert await computer.event("sent", 60) == name
    down = LARGE / (time.monotonic() - started) / 1e6
    for name in names:
        row = page.locator("li.keep", has_text=name)
        async with page.expect_download() as save:
            await row.locator("a").click()
        download = await save.value
        assert download.suggested_filename == name
        assert (await download.path()).read_bytes() == (folder / name).read_bytes()
    print(f"Files OK, {up:.0f} MB/s to the computer, {down:.0f} MB/s to the phone", flush=True)

    # Cancel on the phone in the middle, then the session still works.
    computer.tell("files", [folder / "film.mp4"])
    # The page policy forbids wait_for_function, which evaluates text.
    while not await page.evaluate("document.querySelector('li:not(.done) progress')?.value > 0"):
        await asyncio.sleep(.01)
    await layout(page, "transfer")
    await page.click("li:not(.done) .cancel")
    assert await computer.event("stopped") == "film.mp4"
    computer.tell("files", [folder / names[0]])
    assert await computer.event("sent") == names[0]


async def interruption(page):
    """The page says so in words and with another shape, then recovers."""
    await page.evaluate("dispatchEvent(new Event('offline'))")
    assert await state(page) == "interrupted"
    assert "Brak sieci" in await page.text_content("#status")
    assert await page.locator("#quality").is_hidden()
    shape = "getComputedStyle(document.querySelector('.wire')).strokeDasharray"
    broken = await page.evaluate(shape)
    await page.evaluate("dispatchEvent(new Event('online'))")
    assert await state(page) == "connected" and await page.evaluate(shape) != broken


async def leaving(page, computer):
    await page.click("#stop")
    await asyncio.wait_for(asyncio.shield(computer.task), 6)
    assert await state(page) == "ended"
    await layout(page, "ended")
    assert await page.evaluate("setHidden(false), locks") == 0
    assert await page.text_content("#history") == ""
    assert await page.text_content("#code") == ""
    assert await page.locator("#message").is_hidden()
    assert await page.locator("li.keep a").first.is_visible(), "Received files must remain"


async def refusals(browser, computer):
    page = await browser.new_page()
    await page.goto(computer.url)
    await page.click("#connect")
    await computer.event("compare")
    computer.tell("approve", False)
    await page.get_by_text("Komputer odrzucił połączenie.").wait_for(timeout=5000)
    # The same code again. The computer no longer listens.
    await page.goto("about:blank")
    await asyncio.wait_for(asyncio.shield(computer.task), 6)
    await page.close()


async def other_computer(page, computer):
    """Over HTTP the page connects only to the computer that served it."""
    fields = computer.url.split("#")[1].split(".")
    await page.goto("about:blank")
    await page.goto(computer.page.url + "#" + ".".join(["2", "0a0000fe", *fields[2:]]))
    await page.get_by_text("Zeskanuj nowy kod").wait_for(timeout=5000)


async def assets(route):
    name = route.request.url.split("/")[-1] or "index.html"
    assert name in ("app.js", "engine.js", "guest.js", "files.js", "style.css",
                    "peerweft.wasm", "index.html", "peerweft.svg", "peerweft.webmanifest")
    await route.fulfill(path=(ROOT if name.endswith(".wasm") else ROOT / "web") / name)


async def remembered_phone(browser, computer):
    """Reuse the actual browser certificate across two separate connections."""
    page = await browser.new_page()
    await page.route("https://phone.invalid/**", assets)
    store = Phones(computer.node, "https://phone.invalid/")
    pin = None
    sample = os.urandom(600001)
    for step in range(3):
        enroll = step == 0
        async with computer:
            computer.link.phones = store
            computer.link.expected_pin = pin
            await page.goto("https://phone.invalid/")
            invite = computer.url.split("#")[1]
            await page.fill("#invite", invite if enroll else "p." + invite)
            await page.click("#use")
            await page.wait_for_selector("#connect", timeout=5000)
            if enroll:
                await page.click("#identity summary")
                await page.select_option("#mode", ".new")
            else:
                assert await page.input_value("#mode") == ".pin"
            await page.click("#connect")
            assert await computer.event("compare") == await page.text_content("#code")
            if enroll:
                assert not store.entries()
                computer.tell("approve", ("Test phone", 1))
            else:
                assert computer.link.phone_pin == pin
                computer.tell("approve", ("", 7))
            await computer.event("connected")
            await page.wait_for_selector("#live", timeout=5000)
            assert await page.locator("#choose").is_hidden() == enroll
            assert await page.locator("#photos").is_hidden() == enroll
            assert await page.locator("#chat").is_visible()
            if enroll:
                await page.get_by_text("Zapamiętano tę przeglądarkę.", exact=False).wait_for(timeout=5000)
                pin = store.entries()[0][0]
            else:
                await page.check("#resumeUpload")
                if step == 1:
                    # Stall the second read, then lose the first session.
                    await page.evaluate("""() => {
                      const slice = File.prototype.slice;
                      File.prototype.slice = function(start, end) {
                        if (start) return {arrayBuffer: () => new Promise(() => {})};
                        return slice.call(this, start, end);
                      };
                    }""")
                await page.set_input_files("#pick", {"name": "retry.bin",
                    "mimeType": "application/octet-stream", "buffer": sample})
                assert await computer.event("resumable") == ("retry.bin", len(sample))
                computer.tell("decide", True)
                if step == 1:
                    async with asyncio.timeout(10):
                        while getattr(computer.link.files.incoming, "pos", 0) != 262144:
                            await asyncio.sleep(.02)
                    await page.click("#stop")
                    await asyncio.wait_for(computer.task, 10)
                    assert computer.node.guest_resume[4] == 262144
                    continue
                assert await computer.event("saved") == "retry.bin"
                assert (computer.node.inbox / "retry.bin").read_bytes() == sample
                assert computer.node.guest_resume is None
                folder = computer.node.path.parent / "album"
                folder.mkdir()
                (folder / "test.txt").write_bytes(b"other")
                (folder / "trip").mkdir()
                (folder / "trip" / "test.txt").write_bytes(b"example")
                computer.tell("share", FolderShare(folder, computer.node.path))
                assert await computer.event("sharing") == "album"
                await page.click("#catalog summary", timeout=5000)
                await page.locator("#catalogFiles button").filter(has_text="trip").click(timeout=5000)
                assert await page.locator("#catalogFiles button").count() == 1
                await page.click("#parentFolder", timeout=5000)
                await page.fill("#searchFiles", "TRIP/")
                await layout(page, "catalog")
                await page.click("#catalogFiles button", timeout=5000)
                await page.click(".accept:visible", timeout=5000)
                assert await computer.event("sent") == "test.txt"
                async with page.expect_download(timeout=5000) as pending:
                    await page.locator("li.keep a").click()
                download = await pending.value
                assert download.suggested_filename == "test.txt"
                assert (await download.path()).read_bytes() == b"example"
                computer.tell("share", None)
                assert await computer.event("sharing") == ""
                await page.locator("#catalog").wait_for(state="hidden", timeout=5000)
                assert not await page.input_value("#searchFiles")
                assert not await page.locator("#catalogFiles button").count()
            await page.click("#stop")
    await page.goto("https://phone.invalid/")
    await page.click("#identity summary")
    page.once("dialog", lambda dialog: asyncio.create_task(dialog.accept()))
    await page.click("#forget")
    await page.get_by_text("Usunięto certyfikat", exact=False).wait_for(timeout=5000)
    assert await page.evaluate("async () => !(await (await import('./guest.js')).phoneIdentity('read'))")
    store.forget(pin)
    await page.close()


async def manual_code(browser, computer):
    # Intercept the test origin locally. No public page or real DNS traffic.
    page = await browser.new_page()
    await page.route("https://phone.invalid/**", assets)
    # No external STUN. Only the browser API for this one page is substituted.
    # Exercise Web Crypto and the production parser across language boundaries.
    await page.add_init_script(r"""
      window.calls = 0;
      window.RTCPeerConnection = class {
        constructor(config) {
          window.calls++;
          window.server = config.iceServers[0].urls;
          this.iceGatheringState = "complete";
        }
        createDataChannel() { return { close() {} }; }
        async createOffer() {
          return {sdp: "a=mid:0\r\na=ice-ufrag:abcd\r\na=ice-pwd:" + "P".repeat(22)
            + "\r\na=fingerprint:sha-256 " + "AA:".repeat(31) + "AA\r\n"
            + "a=candidate:1 1 UDP 12 1.1.1.1 5321 typ srflx\r\n"};
        }
        async setLocalDescription(local) { this.localDescription = local; }
        async setRemoteDescription(remote) { window.twoWay = !remote.sdp.includes("a=ice-lite"); }
        close() {}
      };
    """)
    await page.goto("https://phone.invalid/")
    fields = computer.url.split("#")[1].split(".")
    fields[1:3] = ["09090909", "5210"]
    await page.fill("#invite", "3.08080808.3478." + ".".join(fields))
    await page.click("#use")
    await page.wait_for_selector("#connect", timeout=5000)
    assert await page.evaluate("window.calls === 0")
    assert "8.8.8.8:3478" in await page.text_content("#intro")
    await page.click("#connect")
    await page.wait_for_selector("#reply", timeout=5000)
    assert await page.evaluate("window.calls === 1 && window.server === 'stun:8.8.8.8:3478'")
    reply = await page.input_value("#response")
    assert phone_answer(reply, computer.link.secret)[0] == ("1.1.1.1", 5321)
    await page.click("#resume")
    assert await page.evaluate("window.twoWay")
    assert not await page.input_value("#response")
    await page.click("#stop")
    await page.click("#restart")
    await page.wait_for_selector("#invite", timeout=5000)
    assert page.url == "https://phone.invalid/" and not await page.input_value("#invite")
    assert await page.evaluate("window.calls === 0")
    await page.close()
    page = await browser.new_page()
    await page.route("https://phone.invalid/**", assets)
    await page.goto("https://phone.invalid/")
    await page.fill("#invite", "123456")
    await page.click("#use")
    await page.get_by_text("Nieprawidłowy kod.", exact=False).wait_for(timeout=5000)
    await page.fill("#invite", computer.url.split("#")[1])
    await page.click("#use")
    await page.click("#connect", timeout=5000)
    assert await page.input_value("#invite") == "" and page.url == "https://phone.invalid/"
    assert await computer.event("compare") == await page.text_content("#code")
    computer.tell("approve", True)
    await computer.event("connected")
    await page.wait_for_selector("#live", timeout=5000)
    await page.close()


async def main():
    host = os.getenv("PW_HOST") or next(iter(local_addresses()), "127.0.0.1")
    os.environ["PW_LOOP"] = "1"
    print("Computer at", host, flush=True)
    async with async_playwright() as pw:
        for name in sys.argv[1:] or ["chromium", "firefox", "webkit"]:
            options = {}
            if name == "chromium" and os.getenv("CHROMIUM"):
                options["executable_path"] = os.environ["CHROMIUM"]
            if name == "chromium" and host == "127.0.0.1":
                options["args"] = ["--allow-loopback-in-peer-connection", "--disable-features=WebRtcHideLocalIpsWithMdns"]
            if name == "firefox":
                options["firefox_user_prefs"] = {"media.peerconnection.ice.loopback": True}
            browser = await getattr(pw, name).launch(**options)
            with tempfile.TemporaryDirectory() as d:
                folder = Path(d)
                (folder / "profile").mkdir()
                computer = Computer(folder / "profile", host)
                try:
                    async with asyncio.timeout(240):
                        page = await browser.new_page(viewport={"width": 390, "height": 844})
                        errors = []
                        page.on("pageerror", errors.append)
                        async with computer:
                            await parity(page, computer)
                            await interrupted_start(browser, computer)
                            await conversation(page, computer)
                            await files(page, computer, folder)
                            await interruption(page)
                            await leaving(page, computer)
                        async with computer:
                            await refusals(browser, computer)
                        async with computer:
                            await other_computer(page, computer)
                        async with computer:
                            await manual_code(browser, computer)
                        if name == "chromium":
                            await remembered_phone(browser, computer)
                        assert not errors, errors
                        print(name, browser.version, "OK", flush=True)
                finally:
                    computer.node.close()
                    await browser.close()


if __name__ == "__main__":
    asyncio.run(main())

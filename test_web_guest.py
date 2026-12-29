"""One scan, one phone, one approval. A second aiortc plays the browser."""
import asyncio
import base64
import contextlib
import hashlib
import hmac
import os
import re
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import direct
import web_guest
from guest_files import Store
from node import Node
from web_guest import LABEL, GuestLink, Listener, comparison, local_addresses
from wire import core


class Code:
    """What a phone reads from the QR code. web/scan.js does the same."""

    def __init__(self, text):
        fields = re.fullmatch(r"2\.((?:[0-9a-f]{8}){1,3})\.(\d{1,5})\.([A-Za-z0-9]{6})\."
                              r"([A-Za-z0-9]{24})\.([\w-]{43})\.([\w-]{22})", text, re.ASCII)
        hosts, port, self.user, self.password, digest, self.secret = fields.groups()
        self.hosts = [socket.inet_ntoa(bytes.fromhex(hosts[i:i + 8])) for i in range(0, len(hosts), 8)]
        self.port = int(port)
        self.digest = base64.urlsafe_b64decode(digest + "=").hex(":").upper()

    def answer(self):
        lines = ["v=0", "o=- 0 0 IN IP4 0.0.0.0", "s=-", "t=0 0", "a=ice-lite", "a=group:BUNDLE 0",
                 "m=application 9 UDP/DTLS/SCTP webrtc-datachannel", "c=IN IP4 0.0.0.0", "a=mid:0",
                 "a=ice-ufrag:" + self.user, "a=ice-pwd:" + self.password,
                 "a=fingerprint:sha-256 " + self.digest, "a=setup:passive", "a=sctp-port:5000",
                 "a=max-message-size:65536"]
        lines += [f"a=candidate:{i} 1 udp {2130706431 - i} {h} {self.port} typ host"
                  for i, h in enumerate(self.hosts, 1)]
        return "\r\n".join([*lines, "a=end-of-candidates", ""])


class Phone:
    def __init__(self, code, **changes):
        rtc = direct.library()
        self.code = Code(code)
        vars(self.code).update(changes)
        self.rtc, self.got = rtc, asyncio.Queue()
        self.pc = rtc.RTCPeerConnection(rtc.RTCConfiguration(iceServers=[]))
        self.closed = asyncio.Event()

    async def connect(self, label=LABEL, first=None, **options):
        self.channel = self.pc.createDataChannel(label, **options)
        self.channel.on("message", self.got.put_nowait)
        self.channel.on("close", self.closed.set)

        @self.channel.on("open")
        def opened():
            self.channel.send(self.frame(first or self.code.secret.encode()))

        await self.pc.setLocalDescription(await self.pc.createOffer())
        self.own = re.search("a=fingerprint:sha-256 (.*)\r", self.pc.localDescription.sdp).group(1)
        await self.pc.setRemoteDescription(self.rtc.RTCSessionDescription(self.code.answer(), "answer"))

    @staticmethod
    def frame(data, kind=3):
        header = web_guest.C.create_string_buffer(8)
        assert core.pw_frame(kind, len(data), header, 8) or len(data) > 65536
        return header.raw + data

    async def close(self):
        # On Windows asyncio never reports the end of a socket that was closed
        # with queued packets, and this stand-in for a browser waits for it.
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(3):
                await self.pc.close()

    async def text(self):
        data = await asyncio.wait_for(self.got.get(), 5)
        assert data[3] == 3
        return data[8:].decode()


class OneScan(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        if direct.unavailable():
            self.skipTest("install requirements-ice-small.txt")
        self.enterContext(patch.dict(os.environ, PW_LOOP="1"))
        self.enterContext(patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.node = Node(root, "PC", host="127.0.0.1", discover=False)
        self.addCleanup(self.node.close)
        self.events, self.on = asyncio.Queue(), True
        self.link = GuestLink(core, lambda *e: self.events.put_nowait(e), lambda: self.on,
                              Store(self.node), ["127.0.0.1"])
        self.task = asyncio.ensure_future(self.link.run(direct.library()))
        self.phones = []
        self.code = await self.event("code")

    async def asyncTearDown(self):
        self.on = False
        for phone in self.phones:
            await phone.close()
        await asyncio.wait_for(self.task, 8)
        self.assertEqual(self.link.phase(), "closed")
        self.assertFalse(list(self.node.path.glob("guest-*.part")))

    async def event(self, kind, skip=("progress",)):
        while True:
            get = asyncio.ensure_future(self.events.get())
            await asyncio.wait({get, self.task}, timeout=5, return_when=asyncio.FIRST_COMPLETED)
            if not get.done():
                get.cancel()
                self.fail(f"No event {kind}; the link ended with {self.link.failure}")
            name, value = get.result()
            if name not in skip or name == kind:
                self.assertEqual(name, kind)
                return value

    def phone(self, **changes):
        self.phones.append(Phone(self.code, **changes))
        return self.phones[-1]

    async def ended(self, failure=None, seconds=5):
        await asyncio.wait_for(asyncio.shield(self.task), seconds)
        self.assertEqual(self.link.failure, failure)

    async def live(self):
        phone = self.phone()
        await phone.connect()
        shown = await self.event("compare")
        self.assertEqual(shown, comparison(phone.own))
        self.assertRegex(shown, r"^[0-9A-F]{4}( [0-9A-F]{4}){3}$")
        self.link.outbox.put(("approve", True))
        self.assertEqual(await phone.text(), "ready")
        await self.event("connected")
        return phone

    async def test_scan_approve_and_talk(self):
        self.assertEqual(self.link.phase(), "waiting")
        phone = await self.live()
        self.assertEqual(self.link.phase(), "live")
        self.assertNotIn("guest", repr(self.node.peers))
        phone.channel.send(phone.frame("Zażółć 📱".encode()))
        self.assertEqual(await self.event("chat"), "Zażółć 📱")
        self.link.outbox.put(("chat", "z komputera"))
        self.assertEqual(await phone.text(), "z komputera")

    async def test_file_reaches_the_inbox_after_approval(self):
        phone = await self.live()
        data = os.urandom(300000)
        phone.channel.send(phone.frame(b'O\x01["IMG_1.HEIC",300000]', 4))
        self.assertEqual(await self.event("file"), ("IMG_1.HEIC", 300000))
        self.link.outbox.put(("decide", True))
        reply = await asyncio.wait_for(phone.got.get(), 5)
        self.assertEqual(reply[8:], b"Y\x01")
        for at in (*range(0, 262144, 16384), *range(262144, 300000, 16384)):
            end = min(at + 16384, 262144 if at < 262144 else 300000)
            phone.channel.send(phone.frame(b"D\x01" + data[at:end], 4))
        phone.channel.send(phone.frame(b"E\x01" + hashlib.sha256(data).digest(), 4))
        self.assertEqual(await self.event("saved"), "IMG_1.HEIC")
        self.assertEqual((self.node.inbox / "IMG_1.HEIC").read_bytes(), data)

    async def test_resume_after_reapproval_on_same_certificate(self):
        store = web_guest.Phones(self.node, "https://phone.example/")
        data = os.urandom(262151)
        pin = None
        for first in (True, False):
            self.link.phones, self.link.expected_pin = store, pin
            phone = self.phone()
            if first:
                certs = phone.pc._RTCPeerConnection__certificates
            else:
                phone.pc._RTCPeerConnection__certificates = certs
            await phone.connect(first=(phone.code.secret + (".new" if first else ".pin")).encode())
            await self.event("compare")
            self.link.outbox.put(("approve", ("Test", web_guest.UPLOAD)))
            await self.event("connected")
            self.assertEqual(await phone.text(), "ready:2:r")
            pin = self.link.phone_pin
            phone.channel.send(phone.frame(b'Ox["test.bin",262151,"resume"]', 4))
            self.assertEqual(await self.event("resumable"), ("test.bin", len(data)))
            self.assertTrue(phone.got.empty())
            self.link.outbox.put(("decide", True))
            reply = (await asyncio.wait_for(phone.got.get(), 5))[8:]
            if first:
                self.assertEqual(reply, b"Yx")
                for i in range(0, 262144, 16384):
                    phone.channel.send(phone.frame(b"Dx" + data[i:i+16384], 4))
                phone.channel.send(phone.frame(b"Dx123", 4))
                async with asyncio.timeout(5):
                    while self.link.files.incoming.pos != 262147:
                        await asyncio.sleep(.01)
                await phone.close()
                await self.ended()
                self.assertEqual(self.node.guest_resume[4], 262144)
                self.assertFalse((self.node.inbox / "test.bin").exists())
                while not self.events.empty():
                    self.assertEqual(self.events.get_nowait()[0], "progress")
                await self.again()
            else:
                self.assertEqual(reply, b"Yx" + (262144).to_bytes(4, "big") +
                                 hashlib.sha256(data[:262144]).digest())
                phone.channel.send(phone.frame(b"Dx" + data[262144:], 4))
                phone.channel.send(phone.frame(b"Ex" + hashlib.sha256(data).digest(), 4))
                self.assertEqual(await self.event("saved"), "test.bin")
                self.assertEqual((self.node.inbox / "test.bin").read_bytes(), data)

    async def test_nothing_works_before_approval(self):
        for early in (Phone.frame(b"hello"), Phone.frame(b'O\x01["x",1]', 4)):
            with self.subTest(early[3]):
                phone = self.phone()
                await phone.connect()
                await self.event("compare")
                phone.channel.send(early)
                await self.ended("protocol")
                self.assertTrue(self.events.empty())
                await self.again()

    async def again(self):
        """A new code after the previous one was used up."""
        self.link = GuestLink(core, lambda *e: self.events.put_nowait(e), lambda: self.on,
                              Store(self.node), ["127.0.0.1"])
        self.task = asyncio.ensure_future(self.link.run(direct.library()))
        self.code = await self.event("code")

    async def test_phone_pin_requires_explicit_mode_and_full_match(self):
        store = web_guest.Phones(self.node, "https://phone.example/")
        self.link.phones = store
        phone = self.phone()
        await phone.connect(first=(phone.code.secret + ".new").encode())
        await self.event("compare")
        self.assertEqual(self.link.phone_pin, phone.own.replace(":", ""))
        self.assertFalse(store.entries())
        self.link.outbox.put(("approve", False))
        await self.ended("declined")
        self.assertFalse(store.entries())
        pin = self.link.phone_pin
        store.remember(pin, "Test")
        for suffix, expected in (("", pin), (".new", pin), (".pin", None), (".pin", pin)):
            await self.again()
            self.link.phones, self.link.expected_pin = store, expected
            other = self.phone()
            await other.connect(first=(other.code.secret + suffix).encode())
            await self.ended("pin")
            self.assertTrue(self.events.empty())

    async def test_enroll_return_and_revoke_while_deciding(self):
        store = web_guest.Phones(self.node, "https://phone.example/")
        self.link.phones = store
        phone = self.phone()
        certs = phone.pc._RTCPeerConnection__certificates
        await phone.connect(first=(phone.code.secret + ".new").encode())
        await self.event("compare")
        self.assertFalse(store.entries())
        self.link.outbox.put(("approve", ("My phone", 1)))
        await self.event("connected")
        self.assertEqual(await phone.text(), "ready:1")
        pin = phone.own.replace(":", "")
        self.assertEqual(store.entries(), [(pin, "My phone")])
        await phone.close()
        await self.ended()
        for revoke in (False, True):
            await self.again()
            self.link.phones, self.link.expected_pin = store, pin
            returning = self.phone()
            returning.pc._RTCPeerConnection__certificates = certs
            await returning.connect(first=(returning.code.secret + ".pin").encode())
            self.assertEqual(await self.event("compare"), comparison(phone.own))
            if revoke:
                store.forget(pin)
            self.link.outbox.put(("approve", ("", 1)))
            if revoke:
                await self.ended("pin")
                self.assertTrue(self.events.empty())
            else:
                await self.event("connected")
                self.assertEqual(await returning.text(), "ready:1")
                store.forget(pin)
                await self.ended("revoked")
                await returning.close()
                store.remember(pin, "My phone", 1)

    async def test_chat_only_denies_file_frames_and_local_sends(self):
        store = web_guest.Phones(self.node, "https://phone.example/")
        self.link.phones = store
        phone = self.phone()
        await phone.connect(first=(phone.code.secret + ".new").encode())
        await self.event("compare")
        self.link.outbox.put(("approve", ("Chat", web_guest.CHAT)))
        await self.event("connected")
        self.assertEqual(await phone.text(), "ready:1")
        self.assertEqual(store.grants(self.link.phone_pin), web_guest.CHAT)
        self.link.outbox.put(("files", [self.node.path / "missing"]))
        self.link.outbox.put(("chat", "still connected"))
        self.assertEqual(await phone.text(), "still connected")
        phone.channel.send(phone.frame(b'O\x01["secret.txt",10]', 4))
        await self.ended("permission")
        self.assertTrue(self.events.empty())
        self.assertFalse((self.node.inbox / "secret.txt").exists())

    async def test_guest_cannot_request_folder_items(self):
        phone = await self.live()
        phone.channel.send(phone.frame(b"G" + bytes(17), 4))
        await self.ended("permission")

    async def test_changed_grant_disconnects_live_phone(self):
        store = web_guest.Phones(self.node, "https://phone.example/")
        self.link.phones = store
        phone = self.phone()
        await phone.connect(first=(phone.code.secret + ".new").encode())
        await self.event("compare")
        self.link.outbox.put(("approve", ("Phone", web_guest.CHAT)))
        await self.event("connected")
        self.assertEqual(await phone.text(), "ready:1")
        store.change(self.link.phone_pin, web_guest.DOWNLOAD)
        await self.ended("revoked")

    async def test_upload_only_denies_chat(self):
        self.link.phones = web_guest.Phones(self.node, "https://phone.example/")
        phone = self.phone()
        await phone.connect(first=(phone.code.secret + ".new").encode())
        await self.event("compare")
        self.link.outbox.put(("approve", ("Upload", web_guest.UPLOAD)))
        await self.event("connected")
        self.assertEqual(await phone.text(), "ready:2:r")
        phone.channel.send(phone.frame(b'O\x01["example.txt",10]', 4))
        self.assertEqual(await self.event("file"), ("example.txt", 10))
        phone.channel.send(phone.frame(b"denied"))
        await self.ended("permission")
        self.assertTrue(self.events.empty())

    async def test_declined(self):
        phone = self.phone()
        await phone.connect()
        await self.event("compare")
        self.link.outbox.put(("approve", False))
        self.assertEqual(await phone.text(), "declined")
        await self.ended("declined")
        await asyncio.wait_for(phone.closed.wait(), 5)

    async def test_wrong_secret_inside_the_channel(self):
        for first in (b"wrong", Code(self.code).secret[:-1].encode() + b"!"):
            phone = self.phone()
            await phone.connect(first=first)
            await self.ended("protocol")
            self.assertTrue(self.events.empty())
            await self.again()

    async def test_wrong_credentials_get_no_reply(self):
        """Not even an error, so the port reveals nothing and cannot be used against others."""
        for changes in (dict(user="AAAAAA"), dict(password="A" * 24)):
            phone = self.phone(**changes)
            with patch.object(web_guest.Listener, "check", autospec=True,
                              side_effect=web_guest.Listener.check) as check:
                await phone.connect()
                await asyncio.sleep(1)
                self.assertGreater(check.call_count, 1)
            self.assertNotEqual(phone.pc.connectionState, "connected")
            self.assertFalse(self.link.listener.proved)
        self.assertEqual(self.link.phase(), "waiting")
        # The right phone is not affected.
        await self.live()

    async def test_impostor_computer(self):
        """The phone accepts only the certificate from the QR code."""
        phone = self.phone(digest=":".join(["AB"] * 32))
        with patch.object(web_guest, "HANDSHAKE", 1):
            await phone.connect()
            await self.ended("silent")
        self.assertNotEqual(phone.pc.connectionState, "connected")
        self.assertTrue(self.events.empty())

    async def test_only_the_first_phone(self):
        first = await self.live()
        second = self.phone()
        await second.connect()
        await asyncio.sleep(1)
        self.assertNotEqual(second.pc.connectionState, "connected")
        first.channel.send(first.frame(b"still here"))
        self.assertEqual(await self.event("chat"), "still here")

    async def test_unknown_senders_and_garbage(self):
        port = Code(self.code).port
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind(("127.0.0.1", 0))
            s.setblocking(False)
            for data in (b"\x00", b"\x00\x01" + bytes(18), b"\x16\xfe\xfd" + bytes(60), b"\x80" * 50,
                         b"x" * 3000, os.urandom(500)):
                s.sendto(data, ("127.0.0.1", port))
            await asyncio.sleep(.3)
            with self.assertRaises(BlockingIOError):
                s.recv(100)
        await self.live()

    async def test_expiry_before_and_after_the_scan(self):
        clock = time.monotonic_ns
        with patch.object(web_guest.time, "monotonic_ns", lambda: clock() + 121 * 10**9):
            await self.ended("expired")
        await self.again()
        phone = self.phone()
        await phone.connect()
        await self.event("compare")
        with patch.object(web_guest.time, "monotonic_ns", lambda: clock() + 31 * 10**9):
            self.link.outbox.put(("approve", True))
            await self.ended("expired")
        self.assertTrue(self.events.empty())

    async def test_pause_ends_everything(self):
        phone = await self.live()
        self.on = False
        await self.ended()
        await asyncio.wait_for(phone.closed.wait(), 5)

    async def test_phone_that_disappears_or_does_nothing(self):
        await self.live()
        with patch.object(web_guest, "SILENCE", .1):
            await self.ended("silent")
        await self.again()
        await self.live()
        with patch.object(web_guest, "IDLE", .1):
            await self.ended("idle")

    async def test_phone_that_returns(self):
        phone = await self.live()
        with patch.object(web_guest, "QUIET", -1), patch.object(web_guest, "CONSENT", 0):
            self.assertTrue(await self.event("quiet"))
            self.link.outbox.put(("chat", "later"))
            await asyncio.sleep(.3)
            self.assertTrue(phone.got.empty())
        self.assertFalse(await self.event("quiet"))
        # SCTP repeats what the silent phone missed.
        self.assertEqual(await phone.text(), "later")

    async def test_phone_leaves(self):
        phone = await self.live()
        await phone.close()
        await self.ended()

    async def test_unexpected_channels(self):
        for label, options in (("other", {}), (LABEL, dict(ordered=False)), (LABEL, dict(maxRetransmits=1))):
            with self.subTest(label, **options):
                phone = self.phone()
                await phone.connect(label, **options)
                await self.ended()
                self.assertTrue(self.events.empty())
                await self.again()

    async def test_flood_and_bad_frames(self):
        for frames in ([Phone.frame(b"x")] * 40, [b"PW\x01\x03" + bytes(4)], [Phone.frame(b"\xff\xfe")],
                       [Phone.frame(b"{}", 1)], ["text"], [Phone.frame(b"Z\x01", 4)]):
            with self.subTest(frames[0]):
                phone = await self.live()
                for f in frames:
                    phone.channel.send(f)
                await self.ended("protocol")
                while not self.events.empty():
                    self.assertEqual(self.events.get_nowait()[0], "chat")
                await self.again()

    async def test_endless_message(self):
        """Even before approval. Only finished messages reach the size check."""
        phone = self.phone()
        unlimited = phone.code.answer().replace("message-size:65536", "message-size:0")
        phone.code.answer = lambda: unlimited
        with patch.object(self.link, "received") as received:
            await phone.connect(first=b"x" * (8 << 20))
            await self.ended("protocol")
        received.assert_not_called()
        self.assertTrue(self.events.empty())

    async def test_code_is_small_and_changes(self):
        first = Code(self.code)
        self.assertLess(len(self.code), 150)
        self.on = False
        await self.ended()
        self.on = True
        await self.again()
        second = Code(self.code)
        for name in ("user", "password", "secret", "digest"):
            self.assertNotEqual(getattr(first, name), getattr(second, name))

    async def test_full_ice_with_return_code(self):
        self.on = False
        await self.task
        self.on = True

        async def local(full, active):
            full.prefix = "3.08080808.3478."
            gatherer = full.rtc.RTCIceGatherer(iceServers=[], local_username=full.user,
                                               local_password=full.password)
            with self.assertRaises(OSError):
                await full.open(gatherer)
            candidate = gatherer.getLocalCandidates()[0]
            return candidate.ip, candidate.port

        self.link = GuestLink(core, lambda *e: self.events.put_nowait(e), lambda: self.on,
                              Store(self.node), ["127.0.0.1"], operator=("stun.invalid", 3478), full=True)
        with patch.object(web_guest.FullIce, "gather", local):
            self.task = asyncio.create_task(self.link.run(direct.library()))
            self.code = (await self.event("code")).split(".", 3)[3]
        phone = self.phone()
        answer = phone.code.answer().replace("a=ice-lite\r\n", "")
        with patch.object(phone.code, "answer", return_value=answer):
            await phone.connect()
        sdp = phone.pc.localDescription.sdp
        port = re.search(r"a=candidate:\S+ 1 udp \d+ 127.0.0.1 (\d+)", sdp).group(1)
        user = re.search("a=ice-ufrag:(.*)\r", sdp).group(1)
        password = re.search("a=ice-pwd:(.*)\r", sdp).group(1)
        digest = phone.own.replace(":", "").lower()
        body = f"pw3.7f000001.{port}.{user}.{password}.{digest}"
        tag = hmac.digest(phone.code.secret.encode(), body.encode(), "sha256").hex()
        with patch.object(web_guest, "public_endpoint", return_value=("127.0.0.1", int(port))):
            self.link.response.put_nowait(body + "." + tag)
            await self.event("checking")
        self.assertEqual(await self.event("compare"), comparison(phone.own))
        self.link.outbox.put(("approve", True))
        await self.event("connected")
        self.assertEqual(await phone.text(), "ready")
        phone.channel.send(phone.frame(b"full ICE"))
        self.assertEqual(await self.event("chat"), "full ICE")

    async def test_translated_udp_port(self):
        # A local, endpoint-independent mapping. Only the advertised port reaches the phone.
        self.on = False
        await self.task
        self.on = True

        class Mapping(asyncio.DatagramProtocol):
            def datagram_received(inner, data, source):
                if source == inner.inside:
                    transport.sendto(data, inner.outside)
                else:
                    inner.outside = source
                    transport.sendto(data, inner.inside)

        transport, proxy = await asyncio.get_running_loop().create_datagram_endpoint(
            Mapping, local_addr=("127.0.0.1", 0))
        self.addCleanup(transport.close)

        async def mapped(listener, operator, active):
            proxy.inside = listener.transports[0].get_extra_info("sockname")
            return transport.get_extra_info("sockname")

        self.link = GuestLink(core, lambda *e: self.events.put_nowait(e), lambda: self.on,
                              Store(self.node), ["127.0.0.1"], operator=("stun.invalid", 3478))
        with patch.object(Listener, "mapped", mapped):
            self.task = asyncio.create_task(self.link.run(direct.library()))
            self.code = await self.event("code")
        self.assertNotEqual(Code(self.code).port, proxy.inside[1])
        phone = await self.live()
        phone.channel.send(phone.frame(b"mapped"))
        self.assertEqual(await self.event("chat"), "mapped")

    async def test_two_addresses_share_a_port(self):
        listener = Listener()
        hosts = ["127.0.0.1", "127.0.0.2"] if sys.platform == "linux" else ["127.0.0.1"]
        port = await listener.open(hosts)
        self.assertEqual({t.get_extra_info("sockname") for t in listener.transports},
                         {(h, port) for h in hosts})
        await listener.close()
        with self.assertRaises(ConnectionError):
            await listener._recv()
        with self.assertRaises(ConnectionError):
            await listener._send(b"x")


class Addresses(unittest.TestCase):
    def test_default_route_first_and_loopback_only_in_tests(self):
        with patch("web_guest.addresses", return_value=["10.0.0.5", "127.0.0.1", "192.168.1.7"]):
            with patch("web_guest.socket.socket") as s, patch.dict(os.environ):
                os.environ.pop("PW_LOOP", None)
                s.return_value.__enter__.return_value.getsockname.return_value = ("192.168.1.7", 1)
                self.assertEqual(local_addresses(), ["192.168.1.7", "10.0.0.5"])
                s.return_value.__enter__.return_value.connect.side_effect = OSError
                with contextlib.suppress(OSError):
                    self.assertEqual(local_addresses(), ["10.0.0.5", "192.168.1.7"])


class PublicMapping(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        if direct.unavailable():
            self.skipTest("install requirements-ice-small.txt")
        self.listener = Listener()
        self.port = await self.listener.open(["127.0.0.1"])
        self.addAsyncCleanup(self.listener.close)
        self.server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(self.server.close)
        self.server.bind(("127.0.0.1", 0))
        self.server.setblocking(False)
        self.address = self.server.getsockname()

    async def exchange(self, host, port):
        from aioice import stun

        loop = asyncio.get_running_loop()
        task = asyncio.create_task(self.listener.mapped(self.address, lambda: True))
        data, source = await asyncio.wait_for(loop.sock_recvfrom(self.server, 1024), 2)
        self.assertEqual(source, ("127.0.0.1", self.port))
        request = stun.parse_message(data)
        self.assertFalse(request.attributes)
        reply = stun.Message(stun.Method.BINDING, stun.Class.RESPONSE)
        reply.attributes["XOR-MAPPED-ADDRESS"] = ("8.8.8.8", 5555)
        await loop.sock_sendto(self.server, bytes(reply), source)
        reply.transaction_id = request.transaction_id
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
            other.sendto(bytes(reply), source)
        reply.attributes["XOR-MAPPED-ADDRESS"] = (host, port)
        await loop.sock_sendto(self.server, bytes(reply), source)
        return await task

    async def test_source_and_transaction(self):
        self.assertEqual(await self.exchange("1.1.1.1", 45678), ("1.1.1.1", 45678))
        self.assertIsNone(self.listener.binding)
        self.assertFalse(self.listener.proved)

    async def test_bad_mapping(self):
        for host, port in (("127.0.0.1", 5555), ("10.0.0.1", 5555), ("224.0.0.1", 5555),
                           ("1.1.1.1", 443), ("::1", 5555)):
            with self.assertRaises(ValueError):
                await self.exchange(host, port)

    async def test_stop_and_timeout(self):
        with self.assertRaises(OSError):
            await self.listener.mapped(self.address, lambda: False)
        with self.assertRaises(BlockingIOError):
            self.server.recv(1024)
        with patch("aioice.stun.RETRY_RTO", .01), self.assertRaises(OSError):
            await self.listener.mapped(self.address, lambda: True)
        self.assertIsNone(self.listener.binding)

class ReturnCode(unittest.TestCase):
    def test_require_proof_and_public_destination(self):
        secret = "S" * 22

        def signed(host="08080808", port="3478"):
            body = f"pw3.{host}.{port}.abcd." + "P" * 22 + "." + "a" * 64
            return body + "." + hmac.digest(secret.encode(), body.encode(), "sha256").hex()

        valid = signed()
        for end in range(len(valid)):
            with self.assertRaises(ValueError):
                web_guest.phone_answer(valid[:end], secret)
        for bad in (None, b"", [], {}, "🛑", "x" * 701):
            with self.assertRaises(ValueError):
                web_guest.phone_answer(bad, secret)
        self.assertEqual(web_guest.phone_answer(valid, secret)[0], ("8.8.8.8", 3478))
        for bad in (signed("7f000001"), signed("0a000002"), signed("e0000001"),
                    signed(port="443"), signed(port="65536"), valid[:-1], valid + "a" * 700,
                    valid.replace("abcd", "efgh"), signed("localhost")):
            with self.assertRaises(ValueError):
                web_guest.phone_answer(bad, secret)
        with self.assertRaises(ValueError):
            web_guest.phone_answer(valid, "X" * 22)


class PhonePins(unittest.TestCase):
    def setUp(self):
        import sqlite3
        import threading
        from types import SimpleNamespace
        self.node = SimpleNamespace(lock=threading.RLock(), db=sqlite3.connect(":memory:"))
        self.addCleanup(self.node.db.close)
        self.origin = "https://phone.example/"
        self.store = web_guest.Phones(self.node, self.origin)
        self.pin = "AB" * 32

    def test_scope_and_expiry(self):
        with self.assertRaises(ValueError):
            web_guest.Phones(self.node, "http://phone.example/")
        with patch("web_guest.time.time", return_value=100):
            self.store.remember(self.pin, "Mój telefon")
            self.assertEqual(web_guest.Phones(self.node, self.origin).entries(),
                             [(self.pin, "Mój telefon")])
            self.assertFalse(web_guest.Phones(self.node, "https://other.example/").entries())
        for now in (99, 100 + self.store.LIFETIME):
            with patch("web_guest.time.time", return_value=now):
                self.assertFalse(self.store.entries())

    def test_pin_only_and_removal(self):
        link = GuestLink(core, None, None, None, [], phones=self.store, expected_pin=self.pin)
        self.store.remember(self.pin, "Phone")
        self.assertFalse(link.matches())
        link.phone_pin = self.pin[:-1] + "C"
        self.assertFalse(link.matches())
        link.phone_pin = self.pin
        self.assertTrue(link.matches())
        self.store.forget(self.pin)
        self.assertFalse(link.matches())

    def test_review_rejects_malformed_and_legacy_grants(self):
        self.store.remember(self.pin, "Phone", 1)
        self.node.db.execute("update phone_pins set grants=8")
        with self.assertRaises(ValueError):
            web_guest.Phones.review(self.node)
        self.node.db.execute("alter table phone_pins drop column grants")
        self.assertEqual(web_guest.Phones.review(self.node)[0][-1], 0)

    def test_migration_grants_nothing(self):
        self.node.db.execute("alter table phone_pins drop column grants")
        self.node.db.execute("insert into phone_pins values(?,?,?,?)",
                             (self.origin, self.pin, "Old", int(time.time())))
        store = web_guest.Phones(self.node, self.origin)
        self.assertEqual(store.grants(self.pin), 0)
        for value in (0, 8, -1, True):
            with self.assertRaises(ValueError):
                store.change(self.pin, value)
        store.change(self.pin, web_guest.DOWNLOAD)
        self.assertEqual(store.grants(self.pin), web_guest.DOWNLOAD)
        store.forget(self.pin)
        self.assertEqual(store.grants(self.pin), 0)

    def test_bound_and_alias(self):
        import sqlite3
        for bad in ("", "a" * 33, "a\u202eb", "<img>"):
            with self.assertRaises(ValueError):
                self.store.remember(self.pin, bad)
        for i in range(self.store.LIMIT):
            self.store.remember(f"{i:064X}", str(i))
        with self.assertRaises(ValueError):
            self.store.remember(self.pin, "extra")
        self.assertEqual(len(self.store.entries()), self.store.LIMIT)
        self.node.db.execute("pragma query_only=ON")
        with self.assertRaises(sqlite3.OperationalError):
            self.store.forget("0" * 64)
        self.assertEqual(len(self.store.entries()), self.store.LIMIT)

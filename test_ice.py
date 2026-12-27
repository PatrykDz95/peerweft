"""Optional WebRTC experiment. Only locally generated descriptions are accepted."""
import asyncio
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("aiortc"), "install requirements-ice.txt")
class LocalICE(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import direct

        direct.library()
        from aiortc import RTCConfiguration, RTCPeerConnection

        self.peers = []
        self.endpoints = []
        self.enterContext(patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]))
        loop = asyncio.get_running_loop()
        create = loop.create_datagram_endpoint

        async def local_only(factory, **options):
            self.assertEqual(options["local_addr"][0], "127.0.0.1")
            transport, protocol = await create(factory, **options)
            send = transport.sendto

            def send_local(data, addr=None):
                self.assertEqual(addr[0], "127.0.0.1")
                return send(data, addr)

            self.enterContext(patch.object(transport, "sendto", send_local))
            self.endpoints.append(transport)
            return transport, protocol

        self.enterContext(patch.object(loop, "create_datagram_endpoint", local_only))
        for _ in range(2):
            pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
            self.peers.append(pc)
            self.addAsyncCleanup(pc.close)

    async def negotiate(self, sender, receiver):
        for pc, remote, make in ((sender, receiver, sender.createOffer),
                                 (receiver, sender, receiver.createAnswer)):
            await pc.setLocalDescription(await make())
            self.assertEqual(pc.iceGatheringState, "complete")
            description = pc.localDescription
            lines = description.sdp.splitlines()
            self.assertEqual(sum(line.startswith("m=") for line in lines), 1)
            self.assertTrue(any(line.startswith("m=application ") for line in lines))
            candidates = [line.split() for line in lines if line.startswith("a=candidate:")]
            self.assertTrue(candidates)
            for candidate in candidates:
                self.assertEqual(candidate[4], "127.0.0.1")
                self.assertEqual(candidate[7], "host")
            await remote.setRemoteDescription(description)

    async def close_pair(self):
        await asyncio.gather(*(pc.close() for pc in self.peers))
        self.assertTrue(all(pc.connectionState == "closed" for pc in self.peers))
        self.assertTrue(all(t.is_closing() for t in self.endpoints))

    async def test_bidirectional(self):
        a, b = self.peers
        incoming = asyncio.Queue()
        b.on("datachannel", incoming.put_nowait)
        async with asyncio.timeout(10):
            for i in range(2):
                channel = a.createDataChannel(str(i), ordered=True)
                opened = asyncio.Event()
                channel.on("open", opened.set)
                if i == 0:
                    await self.negotiate(a, b)
                await opened.wait()
                other = await incoming.get()
                self.assertEqual(other.label, str(i))
                self.assertTrue(other.ordered)
                self.assertIsNone(other.maxRetransmits)
                self.assertIsNone(other.maxPacketLifeTime)
                left, right = asyncio.Queue(), asyncio.Queue()
                channel.on("message", left.put_nowait)
                other.on("message", right.put_nowait)
                channel.send(b"hello" + bytes([i]))
                other.send(b"reply" + bytes([i]))
                self.assertEqual(await right.get(), b"hello" + bytes([i]))
                self.assertEqual(await left.get(), b"reply" + bytes([i]))
                closed = asyncio.Event()
                other.on("close", closed.set)
                channel.close()
                await closed.wait()
            self.assertEqual(len(self.endpoints), 2)
            await self.close_pair()

    async def wait_for_answer(self, ready):
        a, _ = self.peers
        opened = asyncio.Event()
        a.createDataChannel("pending").on("open", opened.set)
        try:
            await a.setLocalDescription(await a.createOffer())
            ready.set()
            await opened.wait()
        finally:
            await self.close_pair()

    async def test_missing_answer(self):
        ready = asyncio.Event()
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(self.wait_for_answer(ready), .5)
        self.assertTrue(ready.is_set())
        self.assertTrue(self.endpoints)

    async def test_cancel_pending_offer(self):
        ready = asyncio.Event()
        task = asyncio.create_task(self.wait_for_answer(ready))
        await asyncio.wait_for(ready.wait(), 5)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(self.endpoints)

    async def test_signed_exchange(self):
        """Real descriptions pass the invitation checks and open a channel."""
        from invitation import Refused
        from node import Node

        self.enterContext(patch.dict(os.environ, PW_LOOP="1"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        a, b = nodes = [Node(root / x, x, host="127.0.0.1", discover=False) for x in "ab"]
        for n, other in ((a, b), (b, a)):
            self.addCleanup(n.close)
            n.peers[other.uid] = dict(name=other.name, ip="127.0.0.1", port=other.port,
                                      pem=other.pem, auto=False)
        left, right = [Negotiation(pc) for pc in self.peers]
        opened, incoming = asyncio.Event(), asyncio.Queue()
        channel = self.peers[0].createDataChannel("trial")
        channel.on("open", opened.set)
        self.peers[1].on("datachannel", incoming.put_nowait)
        async with asyncio.timeout(15):
            offer = await asyncio.to_thread(a.invitations.offer, b.uid, left)
            answer = await asyncio.to_thread(b.invitations.answer, a.uid, offer, right)
            with self.assertRaises(Refused):
                await asyncio.to_thread(a.invitations.accept, b.uid, offer)
            self.assertIsNone(self.peers[0].remoteDescription)
            await asyncio.to_thread(a.invitations.accept, b.uid, answer)
            await opened.wait()
            other = await incoming.get()
            received = asyncio.Queue()
            other.on("message", received.put_nowait)
            channel.send(b"signed")
            self.assertEqual(await received.get(), b"signed")
            self.assertEqual([n.invitations.phase(o.uid) for n, o in ((a, b), (b, a))],
                             ["checking"] * 2)
            for n in nodes:
                n.paused = True
            while any(pc.connectionState != "closed" for pc in self.peers):
                await asyncio.sleep(.01)
            await self.close_pair()


class Negotiation:
    """Test-only bridge from worker threads to the event loop."""
    def __init__(self, pc):
        self.pc = pc
        self.loop = asyncio.get_running_loop()

    def run(self, work):
        return asyncio.run_coroutine_threadsafe(work, self.loop).result(10)

    async def publish(self, make):
        await self.pc.setLocalDescription(await make())
        return self.pc.localDescription.sdp

    async def apply(self, kind, sdp):
        from aiortc import RTCSessionDescription
        await self.pc.setRemoteDescription(RTCSessionDescription(sdp, kind))

    def create_offer(self):
        return self.run(self.publish(self.pc.createOffer))

    def create_answer(self, offer):
        self.run(self.apply("offer", offer))
        return self.run(self.publish(self.pc.createAnswer))

    def apply_answer(self, answer):
        self.run(self.apply("answer", answer))

    def close(self):
        asyncio.run_coroutine_threadsafe(self.pc.close(), self.loop)

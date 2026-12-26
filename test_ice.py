"""Optional WebRTC experiment. Only locally generated descriptions are accepted."""
import asyncio
import importlib.util
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("aiortc"), "install requirements-ice.txt")
class LocalICE(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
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

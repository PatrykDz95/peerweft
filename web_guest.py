"""One-use guest signaling only. Never insert a browser into Node.peers."""
import asyncio
import ctypes
import queue
import base64
import hashlib
import hmac
import json
import re
import secrets
import time


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


HEADER = encode(b'{"alg":"HS256","typ":"peerweft-guest-v1"}')


def pack(key, fields):
    body = json.dumps(fields, separators=(",", ":"), ensure_ascii=True).encode()
    message = HEADER + "." + encode(body)
    return message + "." + encode(hmac.digest(key, message.encode(), "sha256"))


def description(sdp, offer):
    if (not isinstance(sdp, str) or not 1 <= len(sdp) <= 16384
            or not re.fullmatch(r"(?:[a-z]=[ -~]*\r\n)+", sdp)):
        raise ValueError("Invalid description")
    lines = sdp.splitlines()
    media = [line for line in lines if line.startswith("m=")]
    fingerprints = [line for line in lines if line.startswith("a=fingerprint:sha-256 ")]
    if (len(media) != 1 or not re.fullmatch(
            r"m=application [0-9]{1,5} UDP/DTLS/SCTP webrtc-datachannel", media[0])
            or len(fingerprints) != 1 or not re.fullmatch(
                r"a=fingerprint:sha-256 (?:[0-9a-fA-F]{2}:){31}[0-9a-fA-F]{2}", fingerprints[0])
            or (offer and any(line.lower().startswith(("a=candidate", "a=end-of-candidates"))
                              for line in lines))):
        raise ValueError("Invalid guest session")
    return sdp


def comparison(token):
    raw = hashlib.sha256(token.encode("ascii")).hexdigest()[:16].upper()
    return " ".join(raw[i:i+4] for i in range(0, 16, 4))


class Guest:
    """One owner on the signaling loop. No network activity before approval."""
    def __init__(self):
        self._key = secrets.token_bytes(32)
        self.expires = int(time.time()) + 120
        self.deadline = time.monotonic() + 120
        self._offer = None

    def close(self):
        self._key = self._offer = None

    def _active(self):
        if not self._key or time.time() >= self.expires or time.monotonic() >= self.deadline:
            self.close()
            raise ValueError("Invitation closed")

    def fragment(self):
        self._active()
        return f"{self.expires}.{encode(self._key)}"

    def approve(self, token, *, confirmed):
        self._active()
        if not callable(confirmed):
            self.close()
            raise ValueError("Declined")
        if (self._offer or not isinstance(token, str) or len(token) > 32768
                or not re.fullmatch(r"[\w-]+\.[\w-]+\.[\w-]+", token, re.ASCII)):
            raise ValueError("Invalid invitation")
        header, payload, signature = token.split(".")
        mac = hmac.digest(self._key, f"{header}.{payload}".encode(), "sha256")
        if header != HEADER or not hmac.compare_digest(signature, encode(mac)):
            raise ValueError("Invalid signature")
        try:
            fields = json.loads(base64.urlsafe_b64decode(payload + "==="))
            if (not isinstance(fields, list) or len(fields) != 4
                    or fields[:3] != ["offer", self.expires, ""] or type(fields[1]) is not int
                    or pack(self._key, fields) != token):
                raise ValueError
            sdp = description(fields[3], True)
        except (ValueError, RecursionError):
            raise ValueError("Invalid offer") from None
        # A modal prompt can outlive the invitation or be dismissed by pause.
        accepted = confirmed(comparison(token))
        self._active()
        if accepted is not True:
            self.close()
            raise ValueError("Declined")
        self._offer = encode(hashlib.sha256(token.encode()).digest())
        return sdp

    def answer(self, sdp):
        self._active()
        if not self._offer:
            raise ValueError("Missing approval")
        try:
            result = pack(self._key, ["answer", self.expires, self._offer, description(sdp, False)])
            if len(result) > 32768:
                raise ValueError("Answer too large")
            return result
        finally:
            self.close()


class BrowserLink:
    """Single guest data channel. No access to Node or desktop RPC dispatch."""
    def __init__(self, guest, engine, emit):
        self.guest, self.engine, self.emit = guest, engine, emit
        self.channel = None
        self.live = False
        self.until = None
        self.outbox = queue.Queue(maxsize=16)

    def packet(self, text):
        kind = 4 if isinstance(text, bytes) else 3
        data = text if kind == 4 else text.encode("utf-8")
        header = ctypes.create_string_buffer(8)
        if not self.engine.pw_frame(kind, len(data), header, 8):
            raise ValueError
        return header.raw + data

    async def run(self, rtc, offer, active):
        from guest_files import Files

        files = Files(lambda raw: self.channel.send(self.packet(raw)), self.emit, active)
        pc = rtc.RTCPeerConnection(rtc.RTCConfiguration(iceServers=[]))
        closed = asyncio.Event()
        recent = []
        window, count = time.monotonic(), 0

        @pc.on("connectionstatechange")
        def changed():
            if pc.connectionState in ("failed", "closed"):
                closed.set()

        @pc.on("datachannel")
        def incoming(ch):
            if (self.channel or ch.label != "peerweft-guest-v1" or not ch.ordered
                    or ch.maxRetransmits is not None or ch.maxPacketLifeTime is not None):
                closed.set()
                return
            self.channel = ch
            ch.on("close", closed.set)

            @ch.on("message")
            def message(data):
                nonlocal window, count
                now = time.monotonic()
                if now - window >= 1:
                    window, count = now, 0
                count += 1
                recent[:] = [t for t in recent if t > now - 1]
                if (closed.is_set() or not active() or count > 2048
                        or (self.until is not None and now >= self.until)
                        or not isinstance(data, bytes) or not 9 <= len(data) <= 16393 or data[3] not in (3, 4)
                        or self.engine.pw_size(data[:8], 8) != len(data)-8):
                    closed.set()
                    return
                if data[3] == 4:
                    try:
                        if not self.live:
                            raise ValueError
                        files.receive(data[8:])
                    except (ValueError, RecursionError, OSError):
                        closed.set()
                    return
                if len(recent) >= 20:
                    closed.set()
                    return
                recent.append(now)
                try:
                    text = data[8:].decode()
                except UnicodeError:
                    closed.set()
                    return
                if self.live:
                    self.emit("chat", text)
                elif text == "ping" and now < self.guest.deadline and time.time() < self.guest.expires:
                    ch.send(self.packet("pong"))
                    self.until = now + 900
                    self.live = True
                    self.emit("connected", "")
                else:
                    closed.set()

        try:
            async with asyncio.timeout(12):
                await pc.setRemoteDescription(rtc.RTCSessionDescription(offer, "offer"))
                await pc.setLocalDescription(await pc.createAnswer())
                if not active():
                    return
                self.emit("answer", self.guest.answer(pc.localDescription.sdp))
            while active() and not closed.is_set():
                if not self.live:
                    if time.monotonic() >= self.guest.deadline or time.time() >= self.guest.expires:
                        break
                elif time.monotonic() >= self.until:
                    break
                elif self.channel.bufferedAmount < 65536:
                    try:
                        item = self.outbox.get_nowait()
                        if isinstance(item, str):
                            self.channel.send(self.packet(item))
                        elif item[0] == "offer":
                            files.offer(*item[1:])
                        elif item[0] == "accept":
                            files.accept(item[1])
                        elif item[0] == "saved":
                            files.saved()
                    except queue.Empty:
                        pass
                await asyncio.sleep(.04)
        finally:
            self.guest.close()
            await pc.close()

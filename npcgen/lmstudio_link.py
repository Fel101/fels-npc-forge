"""Load a model in LM Studio with a setting its web interface refuses: the expert part of a mixture-of-experts model in ordinary memory.

LM Studio's own SDK and its `lms` program talk to it over a WebSocket on the same port, and that way takes every load setting (names
read from lms on 2026-12-24; POST /api/v1/models/load answers "Unrecognized key" to them). Only the loading goes this way, and
writer.py loads the usual way when it fails, so a change in LM Studio costs speed and nothing else."""
import base64
import json
import os
import secrets
import socket
import struct
import urllib.parse

TEXT, CLOSE, PING, PONG = 1, 8, 9, 10
LONGEST = 16 << 20           # bytes in one message: a loaded model's description is a few KB


class LinkError(Exception):
    """The model was not loaded this way."""


class _Socket:
    """As much of a WebSocket client (RFC 6455) as this needs: JSON messages, and an answer to a ping."""
    def __init__(self, url, path, timeout):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "http" or not parts.hostname:
            raise LinkError(f"no link to {url}")
        port = parts.port or 80
        self.socket = socket.create_connection((parts.hostname, port), 5)
        try:
            self.socket.settimeout(timeout)
            self.file = self.socket.makefile("rb")
            key = base64.b64encode(os.urandom(16)).decode()
            self.socket.sendall((f"GET {path} HTTP/1.1\r\nHost: {parts.hostname}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                                 f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
            if b" 101 " not in self.file.readline(1000):
                raise LinkError("LM Studio does not offer the link")
            while self.file.readline(10000).strip():
                pass
        except BaseException:
            self.close()
            raise

    def close(self):
        self.socket.close()

    def _frame(self, kind, data):
        size = len(data)
        head = (bytes([128 | size]) if size < 126 else bytes([254]) + struct.pack(">H", size) if size < 65536
                else bytes([255]) + struct.pack(">Q", size))
        mask = os.urandom(4)
        self.socket.sendall(bytes([128 | kind]) + head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def send(self, message):
        self._frame(TEXT, json.dumps(message).encode())

    def _read(self, size):
        data = self.file.read(size)
        if len(data) < size:
            raise LinkError("LM Studio closed the link")
        return data

    def receive(self):
        """The next JSON message."""
        whole = b""
        while True:
            first, second = self._read(2)
            size = second & 127
            if size > 125:
                size = struct.unpack(">H", self._read(2))[0] if size == 126 else struct.unpack(">Q", self._read(8))[0]
            if len(whole) + size > LONGEST:
                raise LinkError("LM Studio sent too much")
            data, kind = self._read(size), first & 15
            if kind == PING:
                self._frame(PONG, data)
            elif kind == CLOSE:
                raise LinkError("LM Studio closed the link")
            elif kind != PONG:
                whole += data
                if first & 128:
                    return json.loads(whole)


def load(url, model, context_length, timeout):
    """Load `model` with its layers on the graphics card and its experts in ordinary memory; the loaded copy's id. LinkError when
    that did not work, for whatever reason."""
    fields = {"llm.load.contextLength": context_length, "llm.load.llama.autoFit": False,
              "llm.load.llama.acceleration.offloadRatio": "max", "llm.load.numCpuExpertLayersRatio": "max"}
    link = None
    try:
        link = _Socket(url, "/llm", timeout)
        link.send({"authVersion": 1, "clientIdentifier": "npc-forge-" + secrets.token_hex(4), "clientPasskey": secrets.token_hex(16)})
        if not link.receive().get("success"):
            raise LinkError("LM Studio refused the link")
        link.send({"type": "channelCreate", "endpoint": "loadModel", "channelId": 1, "creationParameter": {
            "modelKey": model, "identifier": model,
            "loadConfigStack": {"layers": [{"layerName": "apiOverride", "config": {
                "fields": [{"key": key, "value": value} for key, value in fields.items()]}}]}}})
        while True:
            answer = link.receive()
            message = answer.get("message") or {}
            if answer.get("type") == "channelSend" and message.get("type") == "success":
                return message["info"]["identifier"]
            if answer.get("type") in ("channelError", "channelClose"):
                raise LinkError(f"LM Studio did not load it: {json.dumps(answer)[:300]}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise LinkError(f"{type(error).__name__}: {error}") from None
    finally:
        if link is not None:
            link.close()

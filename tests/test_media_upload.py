"""
Uploads to fake servers, which keep the parts they receive: no network and no account needed.
"""
import asyncio
import hashlib
import io
import logging
import os
from collections import defaultdict
from types import SimpleNamespace

import FastTelethon
import pytest
from telethon import TelegramClient
from telethon.errors.common import InvalidBufferError

from core import media_upload
from core.media_upload import CONNECTIONS, upload_file
from core.read_ahead import PART_SIZE, ReadAheadFile

MB = 1024 * 1024
REGULAR, MEDIA = "regular", "media"
HTTP_429 = (-429).to_bytes(4, "little", signed=True)   # What Telegram sends when it does not accept more parts

def server(address, dc_id=4, media_only=False, cdn=False, tcpo_only=False, ipv6=False):
    return SimpleNamespace(id=dc_id, ip_address=address, port=443, media_only=media_only, cdn=cdn, tcpo_only=tcpo_only, ipv6=ipv6)

class FakeSender:
    """
    A connection to a server. opened has the servers of all of them, open the ones not closed yet.
    """
    opened, open, down = [], set(), set()

    def __init__(self, *args, **kwargs):
        self.address = None
        self.pending = set()

    async def connect(self, address):
        if address in self.down:
            raise ConnectionError("The server does not answer")
        self.address = address
        self.opened.append(address)
        self.open.add(self)

    async def disconnect(self):
        # Like Telethon, it cancels what was waiting for an answer
        self.open.discard(self)
        for future in self.pending:
            future.cancel()

class FakeClient(TelegramClient):
    """
    The real client, without connecting. failures: number of the part -> what to do the next times it is sent.
    """
    def __init__(self, *servers):
        self.session = SimpleNamespace(dc_id=4, auth_key=object())
        self._log = defaultdict(lambda: logging.getLogger("fake"))
        self._proxy = None
        self._use_ipv6 = False
        self._connection = lambda address, *args, **kwargs: address
        self._config = SimpleNamespace(dc_options=[server(REGULAR), *servers])
        self.parts = {}
        self.failures = {}

    @property
    def loop(self):
        return asyncio.get_running_loop()

    async def _get_dc(self, dc_id):
        return self._config.dc_options[0]

    async def __call__(self, request):
        return await self._call(None, request)

    async def _call(self, sender, request):
        if sender and sender not in FakeSender.open:
            raise ConnectionError("Cannot send requests while disconnected")
        await asyncio.sleep(0)
        if self.failures.get(request.file_part):
            failure = self.failures[request.file_part].pop(0)
            if isinstance(failure, Exception):
                raise failure
            if failure == "no answer":
                await asyncio.sleep(60)
            if failure == "wait":   # Until the connection is closed
                future = self.loop.create_future()
                sender.pending.add(future)
                await future
            return False
        assert request.file_part not in self.parts
        self.parts[request.file_part] = request.bytes
        return True

@pytest.fixture(autouse=True)
def fake_servers(monkeypatch):
    monkeypatch.setattr(media_upload, "MTProtoSender", FakeSender)
    monkeypatch.setattr(FastTelethon, "MTProtoSender", FakeSender)
    monkeypatch.setattr(media_upload, "RECONNECT_DELAY", 0)
    monkeypatch.setattr(media_upload, "PART_TIMEOUT", 0.2)
    for values in (FakeSender.opened, FakeSender.open, FakeSender.down):
        values.clear()
    yield
    assert not FakeSender.open, "Connections left open"

def upload(client, content):
    """
    Uploads the content, checks that the server has it complete and returns the uploaded file.
    """
    progress = []
    async def run():
        with ReadAheadFile(io.BytesIO(content), len(content)) as f:
            return await upload_file(client, f, "name.zip.001", lambda current, total: progress.append((current, total)))
    uploaded = asyncio.run(run())
    assert uploaded.name == "name.zip.001"
    assert sorted(client.parts) == list(range(uploaded.parts))
    assert b"".join(client.parts[number] for number in range(uploaded.parts)) == content
    assert progress == sorted(progress) and progress[-1] == (len(content), len(content))
    return uploaded

@pytest.mark.parametrize("size", [10 * MB + 1, 20 * MB, 25 * MB + 7])
def test_big_file_goes_to_the_media_server(size):
    upload(FakeClient(server(MEDIA, media_only=True)), os.urandom(size))
    assert FakeSender.opened == [MEDIA] * CONNECTIONS

@pytest.mark.parametrize("servers", [
    [],
    [server(MEDIA, media_only=True, dc_id=2)],
    [server(MEDIA, media_only=True, cdn=True)],
    [server(MEDIA, media_only=True, tcpo_only=True)],
    [server(MEDIA, media_only=True, ipv6=True)],
])
def test_without_a_valid_media_server_the_regular_one_is_used(servers):
    upload(FakeClient(*servers), os.urandom(12 * MB + 7))
    assert set(FakeSender.opened) == {REGULAR}

def test_media_server_down_uses_the_regular_one(capsys):
    FakeSender.down.add(MEDIA)
    upload(FakeClient(server(MEDIA, media_only=True)), os.urandom(12 * MB))
    assert set(FakeSender.opened) == {REGULAR}
    assert "The media server does not answer" in capsys.readouterr().out

@pytest.mark.parametrize("size", [1, PART_SIZE + 1, 10 * MB])
def test_small_file_is_uploaded_by_telethon(size):
    content = os.urandom(size)
    uploaded = upload(FakeClient(server(MEDIA, media_only=True)), content)
    assert uploaded.md5_checksum == hashlib.md5(content).hexdigest()
    assert FakeSender.opened == []

@pytest.mark.parametrize("failure", [InvalidBufferError(HTTP_429), ConnectionError("Closed"), "no answer", "not saved"])
def test_only_the_failed_part_is_sent_again(failure, capsys):
    client = FakeClient(server(MEDIA, media_only=True))
    client.failures = {0: [failure], 13: [failure, failure]}

    upload(client, os.urandom(15 * MB))

    assert client.failures == {0: [], 13: []}
    assert "A connection failed, opening it again" in capsys.readouterr().out

def test_part_cancelled_by_telethon_is_sent_again():
    # The first parts of each connection fail, so it is closed while its second part is still waiting
    client = FakeClient(server(MEDIA, media_only=True))
    client.failures = {number: [ConnectionError("Closed")] if number < CONNECTIONS else ["wait"] for number in range(2 * CONNECTIONS)}
    upload(client, os.urandom(25 * MB))
    assert not any(client.failures.values())

def test_disconnect_that_fails_does_not_stop_the_upload(monkeypatch):
    async def disconnect(self):
        FakeSender.open.discard(self)
        raise asyncio.CancelledError
    monkeypatch.setattr(FakeSender, "disconnect", disconnect)
    client = FakeClient(server(MEDIA, media_only=True))
    client.failures = {0: [ConnectionError("Closed")]}
    upload(client, os.urandom(15 * MB))

def test_part_that_always_fails_is_an_error():
    client = FakeClient(server(MEDIA, media_only=True))
    client.failures = {3: [InvalidBufferError(HTTP_429)] * 100}

    with pytest.raises(RuntimeError, match="Could not upload a part of the file: InvalidBufferError .*429"):
        upload(client, os.urandom(15 * MB))

"""
Uploads big files through the media-only servers of Telegram, the ones its official apps use for files.
Each connection sends several parts at a time, so it does not stop to wait for the answer of each one. The regular
servers do not accept that (error 429), so without a media-only server FastTelethon is used.
"""
import asyncio

import FastTelethonhelper   # Adds FastTelethon to the import path
from FastTelethon import ParallelTransferrer
from telethon import helpers
from telethon.network import MTProtoSender
from telethon.tl.functions.upload import SaveBigFilePartRequest
from telethon.tl.types import InputFileBig

from core.read_ahead import PART_SIZE
from core.utils import wait_for_telegram

CONNECTIONS = 20
PARTS_PER_CONNECTION = 2
SMALL_FILE_SIZE = 10 * 1024 * 1024  # Files up to this size need another request, Telethon uploads them
PART_ATTEMPTS = 8
PART_TIMEOUT = 120                  # Seconds
CONNECT_TIMEOUT = 60                # Seconds, also to disconnect
RECONNECT_DELAY = 5                 # Seconds, multiplied by the number of the attempt
CONNECTION_ERRORS = (OSError, BufferError, asyncio.TimeoutError)   # BufferError: Telegram closed it, e.g. with a 429

class _Connection:
    def __init__(self, client, dc):
        self.client = client
        self.dc = dc
        self.sender = None
        self._lock = asyncio.Lock()

    async def connect(self):
        client, dc = self.client, self.dc
        sender = MTProtoSender(client.session.auth_key, loggers=client._log, retries=2)
        try:
            await wait_for_telegram(sender.connect(client._connection(
                dc.ip_address, dc.port, dc.id, loggers=client._log, proxy=client._proxy)), CONNECT_TIMEOUT)
        except BaseException:
            await self._close(sender)
            raise
        self.sender = sender   # Only once it is connected, as the other parts of this connection use it right away

    async def disconnect(self):
        if self.sender:
            await self._close(self.sender)

    async def _close(self, sender):
        try:
            await wait_for_telegram(sender.disconnect(), CONNECT_TIMEOUT)
        except CONNECTION_ERRORS:
            pass   # It was already broken

    async def _reconnect(self, failed_sender, delay):
        async with self._lock:
            if self.sender is failed_sender:   # If not, another part of this connection already did it
                print(f"[MediaUpload] A connection failed, opening it again in {delay}s")
                await self.disconnect()
                await asyncio.sleep(delay)
                await self.connect()

    async def send(self, request):
        """
        Sends a part. If the connection fails it is opened again and only this part is repeated, not the whole file.
        """
        for attempt in range(1, PART_ATTEMPTS + 1):
            sender = self.sender
            try:
                if await wait_for_telegram(self.client._call(sender, request), PART_TIMEOUT):
                    return
                error = RuntimeError("Telegram did not save a part of the file")
            except CONNECTION_ERRORS as e:
                error = e
            if attempt < PART_ATTEMPTS:
                try:
                    await self._reconnect(sender, RECONNECT_DELAY * attempt)
                except CONNECTION_ERRORS:
                    pass   # The next attempt fails and tries to connect again
        raise RuntimeError(f"Could not upload a part of the file: {type(error).__name__} {error}") from error

async def _find_media_dc(client):
    dc_id = client.session.dc_id
    await client._get_dc(dc_id)   # Loads the list of servers
    # tcpo_only servers need an obfuscated connection, which Telethon does not use by default
    return next((dc for dc in client._config.dc_options
                 if dc.id == dc_id and dc.media_only and not dc.cdn and not dc.tcpo_only
                 and bool(dc.ipv6) == client._use_ipv6), None)

async def _upload_parts(connections, file, progress_callback):
    file_id = helpers.generate_random_long()
    part_count = (file.size + PART_SIZE - 1) // PART_SIZE
    part_numbers = iter(range(part_count))
    uploaded = 0

    async def send_parts(connection):
        # Takes the next part as soon as it is free, so a slow connection does not stop the others
        nonlocal uploaded
        for number in part_numbers:
            data = await file.read()
            await connection.send(SaveBigFilePartRequest(file_id, number, part_count, data))
            uploaded += len(data)
            progress_callback(uploaded, file.size)

    tasks = [asyncio.create_task(send_parts(connection)) for connection in connections for _ in range(PARTS_PER_CONNECTION)]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    return file_id, part_count

async def _upload_file_regular(client, file, name, progress_callback):
    file_id = helpers.generate_random_long()
    uploader = ParallelTransferrer(client)
    _, part_count, _ = await uploader.init_upload(file_id, file.size, PART_SIZE // 1024)
    uploaded = 0
    try:
        while data := await file.read():
            await uploader.upload(data)
            uploaded += len(data)
            progress_callback(uploaded, file.size)
    finally:
        await uploader.finish_upload()
    return InputFileBig(file_id, part_count, name)

async def upload_file(client, file, name, progress_callback):
    """
    Returns the uploaded file, to send it in a message. file: a ReadAheadFile.
    """
    if file.size <= SMALL_FILE_SIZE:
        content = b""
        while data := await file.read():
            content += data
        return await client.upload_file(content, file_name=name, progress_callback=progress_callback)
    dc = await _find_media_dc(client)
    if dc is None:
        return await _upload_file_regular(client, file, name, progress_callback)
    connections = [_Connection(client, dc) for _ in range(CONNECTIONS)]
    try:
        results = await asyncio.gather(*[connection.connect() for connection in connections], return_exceptions=True)
        connected = [connection for connection, error in zip(connections, results) if error is None]
        if connected:
            file_id, part_count = await _upload_parts(connected, file, progress_callback)
            return InputFileBig(file_id, part_count, name)
    finally:
        await asyncio.gather(*[connection.disconnect() for connection in connections], return_exceptions=True)
    print("[MediaUpload] The media server does not answer, using the regular one")
    return await _upload_file_regular(client, file, name, progress_callback)

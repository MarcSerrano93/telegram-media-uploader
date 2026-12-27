"""
Reads the next parts of a file in another thread while the current one is encrypted and sent.
"""
import asyncio
from collections import deque
from concurrent.futures import ThreadPoolExecutor

PART_SIZE = 512 * 1024   # The biggest one Telegram allows
PARTS_AHEAD = 16         # Up to 8 MB in memory

class ReadAheadFile:
    """
    size: the size of the file. read returns the next PART_SIZE bytes, or what is left of the file. While it waits for
    the disk, the connections keep working. Several tasks can call it, each one gets the next part.
    """
    def __init__(self, file, size):
        self.size = size
        self._file = file
        self._parts = deque()
        self._executor = ThreadPoolExecutor(max_workers=1)   # Only one thread, so the parts are read in order

    async def read(self):
        while len(self._parts) < PARTS_AHEAD:
            self._parts.append(self._executor.submit(self._file.read, PART_SIZE))
        return await asyncio.wrap_future(self._parts.popleft())

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._executor.shutdown(cancel_futures=True)
        self._file.close()

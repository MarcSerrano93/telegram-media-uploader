"""
Reads the next parts of a file in another thread while the current one is encrypted and sent.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from telethon.utils import get_appropriated_part_size

PARTS_AHEAD = 16   # Up to 8 MB in memory, with parts of 512 KB

class ReadAheadFile:
    """
    Has what FastTelethon uses of a file: name, read and tell. read returns a whole Telegram part (or what is left
    of the file), whatever size is asked: FastTelethon asks for 1 KB at a time and joins them, which wastes CPU.
    """
    def __init__(self, file, file_size):
        self.name = file.name
        self._file = file
        self._part_size = get_appropriated_part_size(file_size) * 1024
        self._position = 0
        self._parts = deque()
        self._executor = ThreadPoolExecutor(max_workers=1)   # Only one thread, so the parts are read in order

    def read(self, _size=-1):
        while len(self._parts) < PARTS_AHEAD:
            self._parts.append(self._executor.submit(self._file.read, self._part_size))
        data = self._parts.popleft().result()
        self._position += len(data)
        return data

    def tell(self):
        return self._position

    def fileno(self):
        return self._file.fileno()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._executor.shutdown(cancel_futures=True)

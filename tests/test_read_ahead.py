import asyncio
import io
import os

import pytest

from core.read_ahead import PART_SIZE, ReadAheadFile

@pytest.mark.parametrize("size", [0, 1, PART_SIZE, PART_SIZE + 1, 20 * PART_SIZE + 7])
def test_reads_the_whole_file_in_order(size):
    content = os.urandom(size)
    file = io.BytesIO(content)
    async def read_all():
        with ReadAheadFile(file, size) as f:
            parts = []
            while data := await f.read():
                parts.append(data)
            return parts

    parts = asyncio.run(read_all())

    assert b"".join(parts) == content
    assert all(len(part) == PART_SIZE for part in parts[:-1])
    assert file.closed

def test_several_tasks_get_the_parts_in_the_order_they_ask():
    content = os.urandom(40 * PART_SIZE)
    async def read_all():
        with ReadAheadFile(io.BytesIO(content), len(content)) as f:
            return await asyncio.gather(*[f.read() for _ in range(40)])
    assert b"".join(asyncio.run(read_all())) == content

def test_read_errors_are_raised():
    class BrokenFile(io.BytesIO):
        def read(self, size):
            raise OSError("Disk error")
    async def read():
        with ReadAheadFile(BrokenFile(), 10) as f:
            await f.read()
    with pytest.raises(OSError, match="Disk error"):
        asyncio.run(read())

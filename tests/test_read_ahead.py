import io
import os

import pytest

from core.read_ahead import PART_SIZE, ReadAheadFile

@pytest.mark.parametrize("size", [0, 1, PART_SIZE, PART_SIZE + 1, 20 * PART_SIZE + 7])
def test_reads_the_whole_file_in_order(size):
    content = os.urandom(size)
    file = io.BytesIO(content)

    with ReadAheadFile(file, size) as f:
        parts = list(iter(f.read, b""))

    assert b"".join(parts) == content
    assert all(len(part) == PART_SIZE for part in parts[:-1])
    assert file.closed

def test_read_errors_are_raised():
    class BrokenFile(io.BytesIO):
        def read(self, size):
            raise OSError("Disk error")
    with ReadAheadFile(BrokenFile(), 10) as f, pytest.raises(OSError, match="Disk error"):
        f.read()

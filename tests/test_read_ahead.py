import os

import pytest

from core.read_ahead import ReadAheadFile

PART = 128 * 1024   # The size Telethon uses for small files

@pytest.mark.parametrize("size", [0, 1, PART, PART + 1, 40 * PART + 7])
def test_reads_the_whole_file_in_order(tmp_path, size):
    content = os.urandom(size)
    path = tmp_path / "file"
    path.write_bytes(content)

    with open(path, "rb") as file, ReadAheadFile(file, size) as f:
        parts = list(iter(lambda: f.read(1024), b""))
        assert f.tell() == size

    assert b"".join(parts) == content
    assert all(len(part) == PART for part in parts[:-1])

def test_read_errors_are_raised(tmp_path):
    class BrokenFile:
        name = "broken"
        def read(self, size):
            raise OSError("Disk error")
    with ReadAheadFile(BrokenFile(), 10) as f, pytest.raises(OSError, match="Disk error"):
        f.read()

import os
import subprocess
import zipfile

import pytest

from core import zip_split
from core.constants import PROJECT_ROOT
from core.utils import PermanentError
from core.zip_split import SplitZip

REAL_SEVEN_ZIP = os.path.join(PROJECT_ROOT, "7z.exe")
ARCHIVE_NAME = "Película (2024).zip"

@pytest.fixture
def source(tmp_path):
    path = tmp_path / "Movie (2024) {tmdb-1}.mkv"
    path.write_bytes(os.urandom(250_000))
    return path

def read_part(split_zip, name, read_size=7_000):
    part = split_zip.open_part(name)
    try:
        return b"".join(iter(lambda: part.read(read_size), b""))
    finally:
        part.close()

def read_all(split_zip, read_size=7_000):
    return b"".join(read_part(split_zip, name, read_size) for name in split_zip.part_sizes)

class Stream:
    """
    A file that cannot seek, like the parts of a zip written one after the other.
    """
    def __init__(self):
        self.data = b""

    def write(self, data):
        self.data += data
        return len(data)

    def flush(self):
        pass

def zip_with_zipfile(source):
    stream = Stream()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.write(source, source.name)
    return stream.data

def test_parts_have_the_size_and_names_asked(source):
    split_zip = SplitZip(str(source), ARCHIVE_NAME, 100_000)

    assert list(split_zip.part_sizes) == [f"{ARCHIVE_NAME}.001", f"{ARCHIVE_NAME}.002", f"{ARCHIVE_NAME}.003"]
    assert list(split_zip.part_sizes.values())[:2] == [100_000, 100_000]
    assert 0 < split_zip.part_sizes[f"{ARCHIVE_NAME}.003"] <= 100_000
    assert {name: len(read_part(split_zip, name)) for name in split_zip.part_sizes} == split_zip.part_sizes

def test_joined_parts_are_a_zip_with_the_original_file(tmp_path, source):
    (tmp_path / "joined.zip").write_bytes(read_all(SplitZip(str(source), ARCHIVE_NAME, 100_000)))

    with zipfile.ZipFile(tmp_path / "joined.zip") as archive:
        [info] = archive.infolist()
        assert info.filename == source.name
        assert info.compress_type == zipfile.ZIP_STORED
        assert archive.read(info) == source.read_bytes()

@pytest.mark.parametrize("read_size", [1, 10, 100, 100_000])
@pytest.mark.parametrize("last_part_bytes", [1, 50, 150, 200, 300])
def test_same_bytes_as_zipfile_wherever_it_is_cut(source, read_size, last_part_bytes):
    # The last part starts at different places: the content, the CRC, the list of files...
    source.write_bytes(os.urandom(1_000))
    expected = zip_with_zipfile(source)

    split_zip = SplitZip(str(source), ARCHIVE_NAME, len(expected) - last_part_bytes)

    assert read_all(split_zip, read_size) == expected

@pytest.mark.parametrize("part_size", [1, 7, 60])
def test_same_bytes_as_zipfile_with_tiny_parts(source, part_size):
    source.write_bytes(os.urandom(100))
    assert read_all(SplitZip(str(source), ARCHIVE_NAME, part_size)) == zip_with_zipfile(source)

def test_same_bytes_as_zipfile_for_a_file_over_4_gb(source, monkeypatch):
    # With a lower limit, zipfile uses the format for big files with a small one
    monkeypatch.setattr(zipfile, "ZIP64_LIMIT", 1_000)
    assert read_all(SplitZip(str(source), ARCHIVE_NAME, 100_000)) == zip_with_zipfile(source)

def test_part_read_again_after_a_failure(source):
    split_zip = SplitZip(str(source), ARCHIVE_NAME, 100_000)
    first, second, third = split_zip.part_sizes
    expected = zip_with_zipfile(source)

    for name in (first, second):
        part = split_zip.open_part(name)
        part.read(30_000)
        part.close()
        read_part(split_zip, name)
    part = split_zip.open_part(third)
    part.read(30_000)
    part.close()

    assert read_part(split_zip, third) == expected[200_000:]
    assert read_all(split_zip) == expected

def test_last_part_alone_reads_the_rest_for_the_crc(source, monkeypatch):
    # When the previous parts were sent in another run
    monkeypatch.setattr(zip_split, "READ_SIZE", 30_000)
    split_zip = SplitZip(str(source), ARCHIVE_NAME, 100_000)
    assert read_part(split_zip, f"{ARCHIVE_NAME}.003") == zip_with_zipfile(source)[200_000:]

def test_file_changed_after_it_was_read(source):
    split_zip = SplitZip(str(source), ARCHIVE_NAME, 100_000)
    source.write_bytes(b"other")

    with pytest.raises(PermanentError, match="The file changed"):
        split_zip.open_part(f"{ARCHIVE_NAME}.001")

def test_file_cut_while_it_is_read(source):
    split_zip = SplitZip(str(source), ARCHIVE_NAME, 100_000)
    part = split_zip.open_part(f"{ARCHIVE_NAME}.001")
    os.truncate(source, 50_000)

    with pytest.raises(RuntimeError, match="Could not read the whole file"):
        part.read(100_000)
    part.close()

def test_small_file_gives_one_part(source):
    assert list(SplitZip(str(source), "Small.zip", 10 * 1024 * 1024).part_sizes) == ["Small.zip.001"]

@pytest.mark.skipif(not os.path.isfile(REAL_SEVEN_ZIP), reason="7z.exe not in the project root")
def test_7zip_opens_the_parts(tmp_path, source):
    # The parts must open with 7-Zip, as the people in the group do
    split_zip = SplitZip(str(source), ARCHIVE_NAME, 100_000)
    for name in split_zip.part_sizes:
        (tmp_path / name).write_bytes(read_part(split_zip, name))

    result = subprocess.run([REAL_SEVEN_ZIP, "t", tmp_path / f"{ARCHIVE_NAME}.001"], capture_output=True, text=True)

    assert result.returncode == 0
    assert "Everything is Ok" in result.stdout

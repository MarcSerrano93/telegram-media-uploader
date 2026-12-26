"""
A zip without compression, split into parts of a fixed size: "name.zip.001", "name.zip.002"...
It is what "7z a -tzip -mx0 -v<size>m" does: one normal zip cut into pieces, opened with 7-Zip or WinRAR.
The parts are never written to disk: they are created from the original file while they are read.
"""
import os
import zipfile
import zlib

from core.utils import PermanentError

READ_SIZE = 1024 * 1024

class _ZipRecorder:
    """
    Write-only file object for zipfile, which keeps what it writes. It cannot seek, so zipfile writes the CRC after
    the content instead of going back to the start: the first parts can be sent before knowing it.
    """
    def __init__(self):
        self.data = bytearray()
        self.skipped = 0

    def write(self, data):
        self.data += data
        return len(data)

    def tell(self):
        return len(self.data) + self.skipped

    def flush(self):
        pass

class SplitZip:
    """
    The zip of source_path, in parts of at most part_size bytes: a header, the content of the file as it is, and
    a tail with its CRC. part_sizes has the name and size of each part, in order.
    """
    def __init__(self, source_path, archive_name, part_size):
        self.source_path = source_path
        self._info = zipfile.ZipInfo.from_file(source_path, os.path.basename(source_path))
        self._source_size = self._info.file_size
        self._source_mtime = os.stat(source_path).st_mtime_ns
        self._crc = 0
        self._crc_position = 0      # How much of the file is already in the CRC
        self._header, tail = self._make_header_and_tail()
        self._tail_start = len(self._header) + self._source_size
        self._part_size = part_size
        total_size = self._tail_start + len(tail)
        self.part_sizes = {f"{archive_name}.{number:03d}": min(part_size, total_size - start)
                           for number, start in enumerate(range(0, total_size, part_size), 1)}

    def _make_header_and_tail(self):
        """
        zipfile creates them, with the content skipped: it is told the size and the CRC instead of writing it.
        """
        recorder = _ZipRecorder()
        self._info.file_size = self._source_size    # Decides if the header has the format for big files
        with zipfile.ZipFile(recorder, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
            with archive.open(self._info, "w") as content:
                header_size = len(recorder.data)
                recorder.skipped = content._file_size = self._source_size
                content._crc = self._crc
        if (self._info.file_size, self._info.CRC) != (self._source_size, self._crc):
            raise PermanentError("This version of Python creates zip files in another way, zip_split.py must be updated")
        return bytes(recorder.data[:header_size]), bytes(recorder.data[header_size:])

    def _check_source_not_changed(self):
        stat = os.stat(self.source_path)
        if (stat.st_size, stat.st_mtime_ns) != (self._source_size, self._source_mtime):
            raise PermanentError(f"The file changed after it was read, run it again: {self.source_path}")

    def _read_source(self, source, position, size):
        source.seek(position)
        data = source.read(size)
        if len(data) < size:
            raise RuntimeError(f"Could not read the whole file: {self.source_path}")
        # The first time each byte is read it is added to the CRC. If a part is retried, it is already there
        if position <= self._crc_position < position + size:
            self._crc = zlib.crc32(memoryview(data)[self._crc_position - position:], self._crc)
            self._crc_position = position + size
        return data

    def read(self, source, position, size):
        """
        Returns size bytes of the zip from position. source: the original file, open.
        """
        data = self._header[position:position + size]
        source_position = position + len(data) - len(self._header)
        source_size = min(size - len(data), self._source_size - source_position)
        if source_size > 0:
            data += self._read_source(source, source_position, source_size)
        if len(data) < size:
            if self._crc_position != self._source_size:
                raise RuntimeError("The end of the zip was read before the whole file")
            tail_position = position + len(data) - self._tail_start
            data += self._make_header_and_tail()[1][tail_position:tail_position + size - len(data)]
        return data

    def open_part(self, name):
        """
        Returns the part as a file object. The one with the end of the zip needs the CRC of the whole file: if the
        previous parts were sent in another run, they are read again here (it takes as long as reading the file).
        """
        self._check_source_not_changed()
        start = list(self.part_sizes).index(name) * self._part_size
        size = self.part_sizes[name]
        source = open(self.source_path, "rb")
        try:
            if start + size > self._tail_start:
                needed = min(max(start - len(self._header), 0), self._source_size)
                while self._crc_position < needed:
                    self._read_source(source, self._crc_position, min(READ_SIZE, needed - self._crc_position))
        except BaseException:
            source.close()
            raise
        return _ZipPart(self, source, start, size)

class _ZipPart:
    def __init__(self, split_zip, source, start, size):
        self._split_zip = split_zip
        self._source = source
        self._position = start
        self._end = start + size

    def read(self, size):
        data = self._split_zip.read(self._source, self._position, min(size, self._end - self._position))
        self._position += len(data)
        return data

    def close(self):
        self._source.close()

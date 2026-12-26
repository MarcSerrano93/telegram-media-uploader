import os
from queue import Queue

import pytest

from conftest import error_reasons
from core import utils
from core.constants import FileStatus
from movies import file_splitter
from movies.file_splitter import FileSplitter

MB = 1024 * 1024

@pytest.fixture
def destination(tmp_path):
    path = tmp_path / "destination"
    path.mkdir()
    return path

def run_splitter(movies, destination, limit_mb=1):
    """
    Runs the FileSplitter thread with the movies and returns the ones it passed to the next stage.
    """
    input_queue, output_queue = Queue(), Queue()
    for movie in movies:
        input_queue.put(movie)
    input_queue.put(None)
    splitter = FileSplitter(input_queue, output_queue, str(destination), limit_mb)
    splitter.start()
    splitter.join(timeout=60)
    assert not splitter.is_alive()
    return list(iter(output_queue.get, None))

def failing_split(errors):
    """
    Returns a SplitZip that raises the given errors one per call, then works for real.
    """
    real_split = file_splitter.SplitZip
    def split(*args):
        if errors:
            raise errors.pop(0)
        return real_split(*args)
    return split

def test_small_file_stays_in_the_source(make_movie, destination):
    movie = make_movie("Small (2024) {tmdb-1}.mkv", size=1000)

    assert run_splitter([movie], destination) == [movie]

    assert os.path.isfile(movie.file_full_path)
    assert os.listdir(destination) == []
    assert movie.destination_path == str(destination / "Small (2024) {tmdb-1}")
    assert movie.split_zip is None
    assert movie.status == FileStatus.SPLIT

def test_file_of_exactly_the_limit_is_not_split(make_movie, destination):
    movie = make_movie("Movie (2024) {tmdb-1}.mkv", size=MB)

    run_splitter([movie], destination)

    assert movie.split_zip is None
    assert os.listdir(destination) == []

def test_big_file_is_split_without_writing_to_disk(make_movie, destination, capsys):
    movie = make_movie("Big (2024) {tmdb-1}.mkv", size=2 * MB + MB // 2, title="Big: Movie?")

    assert run_splitter([movie], destination, limit_mb=1) == [movie]

    # Characters not allowed in file names are replaced
    assert list(movie.split_zip.part_sizes) == ["Big. Movie. (2024).zip.001", "Big. Movie. (2024).zip.002", "Big. Movie. (2024).zip.003"]
    assert all(size <= MB for size in movie.split_zip.part_sizes.values())
    assert os.listdir(destination) == []
    assert os.path.exists(movie.file_full_path)
    assert movie.destination_path == str(destination / "Big (2024) {tmdb-1}")
    assert movie.status == FileStatus.SPLIT
    assert "\"Big (2024) {tmdb-1}.mkv\" (2.5 MB) will be uploaded in 3 zip parts" in capsys.readouterr().out

def test_long_title_is_cut_so_the_part_names_fit_in_telegram(make_movie, destination):
    movie = make_movie("Long (2024) {tmdb-1}.mkv", size=MB + 1, title="Una película con un título larguísimo que no cabe en Telegram")

    run_splitter([movie], destination)

    parts = list(movie.split_zip.part_sizes)
    assert parts == ["Una película con un título larguísimo que no (2024).zip.001",
                     "Una película con un título larguísimo que no (2024).zip.002"]
    assert all(len(part.encode()) <= utils.TELEGRAM_FILE_NAME_MAX_BYTES for part in parts)

def test_parts_left_by_a_previous_version_are_deleted(make_movie, destination):
    movie = make_movie("Big (2024) {tmdb-1}.mkv", size=MB + 1)
    folder = destination / "Big (2024) {tmdb-1}"
    for name in ("zip_files", "zip_files.partial", "mkv_parts"):
        (folder / name).mkdir(parents=True)
        (folder / name / "part").write_bytes(b"part")

    assert run_splitter([movie], destination) == [movie]

    assert os.listdir(folder) == ["mkv_parts"]
    assert os.path.exists(movie.file_full_path)

def test_failed_split_is_retried(make_movie, destination, monkeypatch):
    movie = make_movie("Big (2024) {tmdb-1}.mkv", size=MB + 1)
    monkeypatch.setattr(file_splitter, "SplitZip", failing_split([OSError("Disk busy")]))

    assert run_splitter([movie], destination) == [movie]
    assert len(movie.split_zip.part_sizes) == 2

def test_split_failing_3_times_is_reported(make_movie, destination, monkeypatch):
    movie = make_movie("Big (2024) {tmdb-1}.mkv", size=MB + 1)
    monkeypatch.setattr(file_splitter, "SplitZip", failing_split([OSError("Disk busy")] * 3))

    assert run_splitter([movie], destination) == []
    assert error_reasons() == [("SPLIT", movie.file_name, "Disk busy (failed after 3 attempts)")]
    assert movie.status == FileStatus.ERROR

def test_missing_source_file_is_reported(make_movie, destination):
    movie = make_movie()
    os.remove(movie.file_full_path)

    assert run_splitter([movie], destination) == []
    assert error_reasons()[0][2].startswith("Source file not found")

def test_one_failure_does_not_stop_the_others(make_movie, destination):
    missing = make_movie("Missing (2024) {tmdb-1}.mkv")
    os.remove(missing.file_full_path)
    good = make_movie("Good (2024) {tmdb-2}.mkv")

    assert run_splitter([missing, good], destination) == [good]

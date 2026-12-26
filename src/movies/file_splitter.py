"""
Stage 2 of the movies pipeline: prepares the zip parts of each movie bigger than the Telegram upload limit.
They are not written to disk, the upload stage creates them while it sends them.
"""
import os
import shutil
from queue import Queue

from core.constants import FileStatus, LogColor, Step
from core.pipeline_stage import PipelineStage
from core.utils import PermanentError, with_retries, format_size
from core.zip_split import SplitZip
from movies.movie import Movie

OLD_ZIP_FILES_FOLDER = "zip_files"

class FileSplitter(PipelineStage):
    step = Step.SPLIT
    log_name = "FileSplitter"
    log_color = LogColor.PINK

    def __init__(self, input_queue: Queue, output_queue: Queue, destination_folder: str, telegram_size_limit_mb: int):
        super().__init__(input_queue, output_queue)
        self.destination_folder = destination_folder
        self.telegram_size_limit_mb = telegram_size_limit_mb

    def _delete_old_parts(self, destination_path):
        """
        Previous versions wrote the zip parts to disk. If an interrupted run left them, they are no longer needed.
        """
        for folder in (OLD_ZIP_FILES_FOLDER, OLD_ZIP_FILES_FOLDER + ".partial"):
            path = os.path.join(destination_path, folder)
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
                self.log(f"Old zip parts deleted: {path}")

    def process(self, movie: Movie):
        """
        Big files get their zip parts, which are created while they are uploaded (see SplitZip). Small ones are sent
        whole. Either way, the original stays in the source folder until the upload finishes, so a failed upload can
        be run again (see MovieTelegramApiClient._move_original_to_destination).
        """
        if not os.path.isfile(movie.file_full_path):
            raise PermanentError(f"Source file not found: {movie.file_full_path}")

        # Named after the source file ("Movie (2024) {tmdb-112233}"): readable, and the same on every run
        movie.destination_path = os.path.join(self.destination_folder, os.path.splitext(movie.file_name)[0])
        self._delete_old_parts(movie.destination_path)
        file_size = os.path.getsize(movie.file_full_path)
        part_size = self.telegram_size_limit_mb * 1024 * 1024
        if file_size > part_size:
            archive_name = f"{movie.get_file_title('.zip.001')}.zip"
            movie.split_zip = with_retries(self.step, movie.file_name, lambda: SplitZip(movie.file_full_path, archive_name, part_size))
            self.log(f"\"{movie.file_name}\" ({format_size(file_size)}) will be uploaded in {len(movie.split_zip.part_sizes)} zip parts")
        movie.status = FileStatus.SPLIT

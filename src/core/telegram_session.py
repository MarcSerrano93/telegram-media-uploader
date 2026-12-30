"""
The Telegram session file (uploader.session), which does not stop the uploads when it cannot be written.
"""
import sqlite3

from telethon.sessions import SQLiteSession

from core.constants import LogColor

class UploaderSession(SQLiteSession):
    """
    After every answer from Telegram, Telethon writes in this file the chats and users it has seen. The uploads do not
    need them, but if the disk does not accept new files (SQLite creates a temporary one on each write) the request
    fails, even though Telegram answered it. Here those writes are skipped. Saving a new login still fails if it cannot
    be written, as it is needed in the next run.
    """
    _write_failed = False

    def _try_to_write(self, write, *args):
        try:
            write(*args)
            return True
        except sqlite3.OperationalError as e:
            if not self._write_failed:   # Only once, it is called many times per minute
                print(f"{LogColor.YELLOW}[TelegramSession] Could not write {self.filename} ({e}), is the disk full? The uploads continue{LogColor.END}")
            self._write_failed = True
            return False

    def _update_session_table(self):
        # Telethon saves the login on every reconnection, even if it is the same one
        login = (self._dc_id, self._server_address, self._port, self._auth_key.key if self._auth_key else b"", self._takeout_id)
        if self._execute("select dc_id, server_address, port, auth_key, takeout_id from sessions") != login:
            super()._update_session_table()

    def process_entities(self, tlo):
        self._try_to_write(super().process_entities, tlo)

    def set_update_state(self, entity_id, state):
        # Always writes, unlike the others, so if it works the file can be written again
        if self._try_to_write(super().set_update_state, entity_id, state):
            self._write_failed = False

    def save(self):
        self._try_to_write(super().save)

    def close(self):
        self._try_to_write(super().close)

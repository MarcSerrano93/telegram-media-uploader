import sqlite3
from datetime import datetime

import pytest
from telethon.crypto import AuthKey
from telethon.tl.types import Channel, ChatPhotoEmpty
from telethon.tl.types.contacts import ResolvedPeer
from telethon.tl.types.updates import State

from core.telegram_session import UploaderSession

def seen_channel(channel_id):
    return ResolvedPeer(None, [], [Channel(channel_id, "Group", ChatPhotoEmpty(), datetime.now(), access_hash=5)])

@pytest.fixture
def session(tmp_path):
    session = UploaderSession(str(tmp_path / "uploader"))
    session.set_dc(4, "127.0.0.1", 443)
    session.auth_key = AuthKey(b"1" * 256)
    session.save()
    yield session
    session.close()

def test_works_as_the_session_of_telethon(session, tmp_path):
    session.process_entities(seen_channel(7))
    session.close()
    saved = UploaderSession(str(tmp_path / "uploader"))
    assert saved.auth_key.key == b"1" * 256
    assert saved.get_entity_rows_by_id(7, exact=False)[1] == 5
    saved.close()

def test_writes_that_fail_are_skipped_and_reported_once(session, capsys):
    session._conn.execute("PRAGMA query_only = ON")
    for _ in range(3):
        session.process_entities(seen_channel(7))
        session.set_update_state(0, State(1, 1, datetime.now(), 1, 0))
        session.save()
    assert capsys.readouterr().out.count("The uploads continue") == 1

    session._conn.execute("PRAGMA query_only = OFF")
    session.process_entities(seen_channel(7))
    assert session.get_entity_rows_by_id(7, exact=False)[1] == 5

def test_same_login_is_not_written_again(session):
    session._conn.execute("PRAGMA query_only = ON")
    session.auth_key = AuthKey(b"1" * 256)   # Telethon does it when it connects again

def test_login_that_cannot_be_saved_is_an_error(session):
    session._conn.execute("PRAGMA query_only = ON")
    with pytest.raises(sqlite3.OperationalError):
        session.auth_key = AuthKey(b"2" * 256)
    session._conn.execute("PRAGMA query_only = OFF")

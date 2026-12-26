"""
TMDB requests with a fake requests.get: no network and no API key needed.
"""
import traceback
from types import SimpleNamespace

import pytest
import requests

from conftest import fake_response
from core import tmdb
from core.tmdb import parse_tmdb_id
from core.utils import PermanentError

@pytest.fixture
def fake_tmdb(monkeypatch):
    """
    Records the (url, params) of each request in .calls. Set .response to choose what TMDB answers.
    """
    fake = SimpleNamespace(calls=[], response=fake_response(200, {"name": "Show"}))
    def get(url, params, timeout):
        fake.calls.append((url, params))
        return fake.response
    monkeypatch.setattr(tmdb.requests, "get", get)
    monkeypatch.setenv("API_KEY", "key")
    return fake

@pytest.mark.parametrize("text, expected", [
    ("Movie (2024) {tmdb-112233}.mkv", "112233"),
    ("Movie {tmdb-7} extra.mkv", "7"),
    ("Movie (2024).mkv", None),
    ("Movie {tmdb-abc}.mkv", None),
    ("Movie {tmdb 1}.mkv", None),
])
def test_parse_tmdb_id(text, expected):
    assert parse_tmdb_id(text) == expected

def test_image_url():
    assert tmdb.image_url(tmdb.POSTER_BASE_URL, "/a.jpg") == "https://image.tmdb.org/t/p/w500/a.jpg"
    assert tmdb.image_url(tmdb.POSTER_BASE_URL, None) == ""

def test_get_info(fake_tmdb):
    assert tmdb.get_info("tv/1396", tmdb.LANGUAGE_EN, "not found") == {"name": "Show"}
    assert fake_tmdb.calls == [("https://api.themoviedb.org/3/tv/1396", {"api_key": "key", "language": "en-US"})]

@pytest.mark.parametrize("status_code, message", [(404, "not found"), (401, "Invalid TMDB API key")])
def test_wrong_id_or_key_is_permanent(fake_tmdb, status_code, message):
    fake_tmdb.response = fake_response(status_code)
    with pytest.raises(PermanentError, match=message):
        tmdb.get_info("tv/1", tmdb.LANGUAGE_EN, "not found")

def test_server_error_can_be_retried(fake_tmdb):
    fake_tmdb.response = fake_response(500)
    with pytest.raises(requests.RequestException, match="500 Server Error"):
        tmdb.get_info("tv/1", tmdb.LANGUAGE_EN, "not found")

SECRET = "0123456789abcdef"

def assert_key_is_hidden(error):
    text = "".join(traceback.format_exception(error))
    assert "api_key=***&language=en-US" in text
    assert SECRET not in text

def test_connection_errors_do_not_show_the_api_key(monkeypatch):
    # A real request, to a port of this computer where nothing answers
    monkeypatch.setenv("API_KEY", SECRET)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(tmdb, "API_URL", "http://127.0.0.1:1")
    with pytest.raises(requests.RequestException, match="Max retries exceeded") as error:
        tmdb.get_info("tv/1", tmdb.LANGUAGE_EN, "not found")
    assert_key_is_hidden(error.value)

def test_server_errors_do_not_show_the_api_key(fake_tmdb, monkeypatch):
    monkeypatch.setenv("API_KEY", SECRET)
    fake_tmdb.response = fake_response(500)
    fake_tmdb.response.url = f"https://api.themoviedb.org/3/tv/1?api_key={SECRET}&language=en-US"
    with pytest.raises(requests.RequestException) as error:
        tmdb.get_info("tv/1", tmdb.LANGUAGE_EN, "not found")
    assert_key_is_hidden(error.value)

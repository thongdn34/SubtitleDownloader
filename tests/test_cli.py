"""CLI regressions with no real credentials or network requests."""

import json
from unittest.mock import MagicMock

import pytest
import requests

import subtitle_downloader as cli
from opensubtitles import Problem


def test_cli_uses_runtime_credentials_and_saves_the_original_subtitle(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "username": "viewer", "movie_folder": str(tmp_path),
        "api_key": "old-key", "password": "old-password",
    }))
    monkeypatch.setattr(cli, "CONFIG_FILE", config)
    monkeypatch.setenv("SUBFRAME_OPENSUBTITLES_API_KEY", "runtime-key")
    monkeypatch.delenv("SUBFRAME_OPENSUBTITLES_PASSWORD", raising=False)
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: "runtime-password")
    film = tmp_path / "Movie.mp4"
    film.write_bytes(bytes(2 * 65536))
    subtitle = {"attributes": {"language": "vi", "files": [{"file_id": 2}]}}
    responses = [
        {"token": "test-token"}, {"data": [subtitle]},
        {"link": "https://www.opensubtitles.com/signed"},
    ]
    api = MagicMock(side_effect=[MagicMock(status_code=200, json=MagicMock(return_value=body)) for body in responses])
    monkeypatch.setattr(requests, "request", api)
    blob = MagicMock()
    raw = b"1\r\n00:00:01,000 --> 00:00:02,000\r\nHello\r\n"
    blob.return_value.__enter__.return_value = MagicMock(
        status_code=200, is_redirect=False, iter_content=lambda size: [raw]
    )
    monkeypatch.setattr(requests, "get", blob)

    cli.main()

    login, search, download = api.call_args_list
    assert login.kwargs["json"] == {"username": "viewer", "password": "runtime-password"}
    assert login.kwargs["headers"]["Api-Key"] == "runtime-key"
    assert search.kwargs["params"]["moviebytesize"] == film.stat().st_size
    assert download.kwargs["headers"]["Authorization"] == "Bearer test-token"
    assert all(call.kwargs["allow_redirects"] is False for call in api.call_args_list)
    assert set(blob.call_args.kwargs["headers"]) == {"User-Agent"}
    assert film.with_suffix(".vi.srt").read_bytes() == raw


def test_cli_rejects_a_signed_file_redirect_outside_opensubtitles(tmp_path, monkeypatch):
    api = MagicMock(return_value=MagicMock(
        status_code=200, json=lambda: {"link": "https://www.opensubtitles.com/signed"}
    ))
    monkeypatch.setattr(requests, "request", api)
    blob = MagicMock()
    blob.return_value.__enter__.return_value = MagicMock(
        is_redirect=True, headers={"Location": "https://example.org/file.srt"}
    )
    monkeypatch.setattr(requests, "get", blob)

    with pytest.raises(Problem, match="Invalid subtitle download link"):
        cli.download_subtitle(
            {"key": "test-key", "token": "test-token"},
            {"attributes": {"files": [{"file_id": 2}]}},
            tmp_path / "Movie.mp4",
        )

    assert blob.call_count == 1
    assert not list(tmp_path.iterdir())

"""Exercise the Stremio adapter against a local range-capable video server."""

from threading import Thread
from unittest.mock import MagicMock

import pytest
import requests
from flask import Flask, redirect, send_file
from werkzeug.serving import make_server

import app
import provider
import stremio
from subtitle_downloader import calculate_hash

HEADERS = {"Origin": "http://localhost", "X-Subframe": "1"}
INFO_HASH = "abcd" * 10
LINK = f"http://127.0.0.1:11470/{INFO_HASH}/0"


def post(client, endpoint, **data):
    return client.post("/api/" + endpoint, headers=HEADERS, json=data)


@pytest.fixture()
def service(tmp_path, monkeypatch):
    video = tmp_path / "Sample BR 1080.mkv"
    video.write_bytes(bytes(range(256)) * 700)
    server_app = Flask(__name__)

    @server_app.get(f"/{INFO_HASH}/0")
    def media():
        return send_file(video, mimetype="video/x-matroska", conditional=True)

    @server_app.get(f"/{INFO_HASH}/0/stats.json")
    def stats():
        return {"streamName": video.name}

    @server_app.get(f"/{INFO_HASH}/1")
    def redirected():
        return redirect(f"/{INFO_HASH}/0")

    @server_app.get(f"/{INFO_HASH}/2")
    def missing_metadata():
        return media()

    server = make_server("127.0.0.1", 0, server_app)
    worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    worker.start()
    monkeypatch.setattr(stremio, "ORIGIN", f"http://127.0.0.1:{server.server_port}")
    try:
        yield app.app.test_client(), video
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


def test_stream_metadata_hash_and_ranges(service, monkeypatch):
    client, video = service
    result = post(client, "stream", url=LINK + "?")
    assert result.status_code == 200
    assert result.json["name"] == video.name
    assert result.json["title"] == "Sample"
    assert INFO_HASH not in result.text
    identifier = result.json["id"]
    path = "/media/" + identifier
    with client.head(path) as head:
        assert head.content_length == video.stat().st_size
        assert not head.data
    with client.get(path, headers={"Range": "bytes=521-648"}) as chunk:
        assert chunk.status_code == 206
        assert chunk.headers["Content-Range"] == f"bytes 521-648/{video.stat().st_size}"
        assert chunk.data == video.read_bytes()[521:649]
    assert client.get(path, headers={"Range": "bytes=999999-"}).status_code == 416
    assert client.get(path, headers={"Range": "bytes=1-3,6-9"}).status_code == 416
    search = MagicMock(return_value={"files": []})
    monkeypatch.setattr(provider, "search", search)
    assert post(client, "search", movie=identifier, language="vi").status_code == 200
    assert search.call_args.args[2] == calculate_hash(video)
    assert INFO_HASH not in str(search.call_args)
    post(client, "search", movie=identifier, language="vi", title="Another Film")
    assert search.call_args.args[1:] == ("Another Film.mkv", None)


def test_metadata_optional_and_redirects_blocked(service):
    client, _ = service
    assert post(client, "stream", url=LINK[:-1] + "1").status_code == 502
    data = post(client, "stream", url=LINK[:-1] + "2?test=1").json
    assert data["title"] == ""
    assert post(client, "search", movie=data["id"], language="vi").status_code == 400
    assert (
        post(client, "search", movie=data["id"], language="vi", title=LINK).status_code
        == 400
    )
    assert stremio.suggested_title("Show.S02E08.720p.mkv") == "Show S02E08"


def test_stream_offline_and_localhost(monkeypatch):
    http = MagicMock(side_effect=requests.ConnectionError())
    monkeypatch.setattr(requests.Session, "request", http)
    res = post(
        app.app.test_client(),
        "stream",
        url=LINK.replace("127.0.0.1", "localhost") + "?a=b",
    )
    assert res.status_code == 502 and "Stremio" in res.json["error"]
    assert http.call_args.args == ("HEAD", LINK + "?a=b")
    assert not http.call_args.kwargs["allow_redirects"]
    assert "Api-Key" not in http.call_args.kwargs["headers"]


@pytest.mark.parametrize(
    "link",
    [
        LINK.replace("127.0.0.1", "example.org"),
        LINK.replace("11470", "8765"),
        LINK.replace("127.0.0.1", "user@127.0.0.1"),
        LINK.replace(INFO_HASH, "bad"),
        LINK + "/../../settings",
        LINK + "#fragment",
        LINK + "?foo=1\r\nHost: localhost",
    ],
)
def test_invalid_stream_links_make_no_requests(monkeypatch, link):
    http = MagicMock()
    monkeypatch.setattr(requests.Session, "request", http)
    assert post(app.app.test_client(), "stream", url=link).status_code == 400
    http.assert_not_called()


def test_offline_stream_survives_restart_and_supports_seeking(
    service, tmp_path, monkeypatch
):
    client, original = service
    folder = tmp_path / "offline"
    monkeypatch.setitem(app.app.config, "OFFLINE_DIR", folder)
    source = post(client, "stream", url=LINK).json
    assert source["size"] == original.stat().st_size
    result = post(client, "offline/save", movie=source["id"])
    key = result.json["key"]
    assert (folder / key).read_bytes() == original.read_bytes()
    monkeypatch.setattr(app, "movies", app.OrderedDict())
    http = MagicMock(side_effect=AssertionError("Unexpected network request"))
    monkeypatch.setattr(requests.Session, "request", http)
    reopened = post(client, "offline/open", key=key).json["id"]
    with client.get("/media/" + reopened, headers={"Range": "bytes=7-25"}) as res:
        assert res.status_code == 206
        assert res.data == original.read_bytes()[7:26]
    search = MagicMock(return_value={"files": []})
    monkeypatch.setattr(provider, "search", search)
    post(client, "search", movie=reopened, title="Original", language="en")
    assert search.call_args.args[1:] == ("Original.mkv", calculate_hash(original))
    assert post(client, "offline/remove", key=key).json["removed"]
    assert post(client, "offline/open", key=key).status_code == 404
    assert original.is_file()
    http.assert_not_called()


@pytest.mark.parametrize("difference", [-1, 1])
def test_incomplete_download_never_becomes_an_offline_video(
    service, tmp_path, monkeypatch, difference
):
    client, _ = service
    folder = tmp_path / "offline"
    monkeypatch.setitem(app.app.config, "OFFLINE_DIR", folder)
    identifier = post(client, "stream", url=LINK).json["id"]
    app.movie(identifier)[0].size += difference
    assert post(client, "offline/save", movie=identifier).status_code == 400
    assert not list(folder.iterdir())


def test_offline_operations_do_not_accept_paths(service, tmp_path, monkeypatch):
    client, original = service
    monkeypatch.setitem(app.app.config, "OFFLINE_DIR", tmp_path / "offline")
    for endpoint in ["offline/open", "offline/remove"]:
        for key in [str(original), "../" + original.name, "a" * 48 + ".txt", None]:
            assert post(client, endpoint, key=key).status_code == 400
    identifier = post(client, "open", path=str(original)).json["id"]
    assert post(client, "offline/save", movie=identifier).status_code == 400
    assert original.is_file()

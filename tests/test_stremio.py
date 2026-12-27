"""Exercise the Stremio adapter against a local range-capable video server."""

from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep
from unittest.mock import MagicMock

import pytest
import requests
from flask import Flask, redirect, request, send_file
from waitress import create_server
from werkzeug.serving import make_server

import app
import offline
import provider
import stremio
from subtitle_downloader import calculate_hash

HEADERS = {"Origin": "http://localhost", "X-Subframe": "1"}
INFO_HASH = "abcd" * 10
LINK = f"http://127.0.0.1:11470/{INFO_HASH}/0"


def post(client, endpoint, **data):
    return client.post("/api/" + endpoint, headers=HEADERS, json=data)


def wait_for_save(client, key, states):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        snapshot = post(client, "offline/status", key=key).json
        if snapshot["state"] in states:
            return snapshot
        sleep(0.02)
    pytest.fail(f"Save did not enter {states}: {snapshot}")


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
    monkeypatch.setattr(app, "offline_saves", offline.OfflineSaves())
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
    assert result.status_code == 202
    saved = wait_for_save(client, result.json["job"], {"saved", "failed"})
    key = saved["key"]
    assert (folder / key).read_bytes() == original.read_bytes()
    monkeypatch.setattr(app, "movies", app.OrderedDict())
    monkeypatch.setattr(app, "offline_saves", offline.OfflineSaves())
    assert post(client, "offline/status", key=key).json["state"] == "saved"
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
    queued = post(client, "offline/save", movie=identifier)
    assert queued.status_code == 202
    failed = wait_for_save(client, queued.json["job"], {"failed"})
    assert failed["error"]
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


def test_interrupted_save_is_distinct_from_a_missing_copy_and_can_retry(service, tmp_path, monkeypatch):
    client, original = service
    folder = tmp_path / "offline"
    folder.mkdir()
    marker = "a" * 48 + ".mkv"
    partial = folder / (marker + ".part")
    partial.write_bytes(b"incomplete")
    monkeypatch.setitem(app.app.config, "OFFLINE_DIR", folder)

    status = post(client, "offline/status", key=marker)
    assert status.status_code == 404 and status.json["code"] == "offline_interrupted"
    missing = post(client, "offline/open", key=marker)
    assert missing.status_code == 404 and missing.json["code"] == "offline_copy_missing"
    assert client.get("/api/offline/usage").json["partial"] == len(b"incomplete")

    source = post(client, "stream", url=LINK).json["id"]
    result = post(client, "offline/save", movie=source)
    saved = wait_for_save(client, result.json["job"], {"saved", "failed"})
    assert (folder / saved["key"]).read_bytes() == original.read_bytes()
    assert partial.read_bytes() == b"incomplete"


def test_queue_reserves_space_and_cancels_without_leaving_partial_files(tmp_path, monkeypatch):
    manager = offline.OfflineSaves()
    monkeypatch.setattr(app, "offline_saves", manager)
    monkeypatch.setitem(app.app.config, "OFFLINE_DIR", tmp_path)
    client = app.app.test_client()
    sleeping, resume = Event(), Event()

    def chunks(_):
        yield b"12"
        sleeping.set()
        assert resume.wait(6)
        yield b"34"

    response = MagicMock(status_code=200, headers={"Content-Type": "video/mp4"})
    response.__enter__.return_value = response
    response.iter_content.side_effect = chunks
    get = MagicMock(return_value=response)
    monkeypatch.setattr(offline, "local_request", get)
    first = app.register_movie(stremio.Stream(LINK, "one.mp4", 4, "One"))
    second = app.register_movie(stremio.Stream(LINK + "?second", "two.mp4", 4, "Two"))
    monkeypatch.setitem(app.app.config, "OFFLINE_QUOTA", 6)
    initial = post(client, "offline/save", movie=first).json
    try:
        assert sleeping.wait(5)
        job = initial["job"]
        assert post(client, "offline/status", key=job).json["received"] == 2
        assert post(client, "offline/save", movie=first).json["job"] == job
        assert post(client, "offline/save", movie=second).status_code == 409
        monkeypatch.setitem(app.app.config, "OFFLINE_QUOTA", 24)
        more = [second] + [
            app.register_movie(stremio.Stream(f"{LINK}?{n}", "next.mp4", 4, "Next"))
            for n in range(3)
        ]
        queued = [post(client, "offline/save", movie=key) for key in more]
        assert [result.status_code for result in queued] == [202, 202, 202, 429]
        for result in queued[:-1]:
            assert result.json["state"] == "queued"
            cancelled = post(client, "offline/cancel", key=result.json["job"])
            assert cancelled.json["state"] == "cancelled"
        assert post(client, "offline/cancel", key=job).json["state"] == "cancelling"
    finally:
        resume.set()
    assert wait_for_save(client, job, {"cancelled"})["received"] == 2
    assert not list(tmp_path.iterdir())
    get.assert_called_once()


def test_waitress_plays_and_seeks_during_a_background_save(tmp_path, monkeypatch):
    source = Flask("range-source")
    sample = Path(app.app.static_folder) / "samples" / "1851190.mp4"
    payload = sample.read_bytes()
    saving, finish = Event(), Event()

    @source.get(f"/{INFO_HASH}/0")
    def upstream():
        if request.headers.get("Range") or request.method == "HEAD":
            return send_file(sample, mimetype="video/mp4", conditional=True)

        def slow():
            yield payload[:256 * 1024]
            saving.set()
            if finish.wait(15):
                yield payload[256 * 1024:]

        return source.response_class(slow(), mimetype="video/mp4", headers={"Content-Length": len(payload)})

    upstream_server = make_server("127.0.0.1", 0, source, threaded=True)
    upstream_thread = Thread(target=upstream_server.serve_forever, daemon=True)
    upstream_thread.start()
    server = create_server(app.app, port=0, asyncore_loop_timeout=0.1, **app.WAITRESS_OPTIONS)
    thread = Thread(target=server.run, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.effective_port}"
    stream_url = f"http://127.0.0.1:{upstream_server.server_port}/{INFO_HASH}/0"
    movie = app.register_movie(stremio.Stream(stream_url, sample.name, len(payload), "Sample"))
    monkeypatch.setattr(app, "offline_saves", offline.OfflineSaves())
    monkeypatch.setitem(app.app.config, "OFFLINE_DIR", tmp_path)
    headers = {"Origin": origin, "X-Subframe": "1"}
    try:
        queued = requests.post(origin + "/api/offline/save", headers=headers, json={"movie": movie}, timeout=3)
        assert queued.status_code == 202
        assert saving.wait(4)
        media = requests.get(origin + "/media/" + movie, headers={"Range": "bytes=1000-1199"}, timeout=3)
        assert media.status_code == 206
        assert media.content == payload[1000:1200]
        probe = requests.get(origin + "/duration/" + movie, timeout=8)
        assert probe.status_code == 200 and probe.json()["duration"] > 0
        with requests.get(origin + "/compatible/" + movie, params={"start": 14}, stream=True, timeout=8) as video:
            assert video.status_code == 200
            assert next(video.iter_content(16))[4:8] == b"ftyp"
        with closing(HTTPConnection("127.0.0.1", int(server.effective_port), timeout=3)) as connection:
            too_large = str(app.WAITRESS_OPTIONS["max_request_body_size"] + 1)
            connection.request("POST", "/api/local", headers={**headers, "Content-Length": too_large})
            with connection.getresponse() as rejection:
                assert rejection.status == 413
        assert requests.get(origin + "/home", timeout=3).ok
        finish.set()
        assert wait_for_save(app.app.test_client(), queued.json()["job"], {"saved", "failed"})["state"] == "saved"
    finally:
        finish.set()
        server.task_dispatcher.shutdown()
        server.close()
        thread.join(3)
        upstream_server.shutdown()
        upstream_server.server_close()

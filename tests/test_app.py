"""Local integration checks. All OpenSubtitles calls use fixtures."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

import app
import opensubtitles
import provider
from scripts.subtitle_benchmark import CASES, replay_desktop
from subtitle_downloader import calculate_hash

HEADERS = {"Origin": "http://localhost", "X-Subframe": "1"}
SRT = "1\n00:00:01,250 --> 00:00:04,500\nXin chào!\n".encode()
SEARCH_CASES = json.loads(Path(__file__).with_name("fixtures").joinpath("subtitle-search.json").read_text(encoding="utf-8"))


@pytest.fixture()
def client(monkeypatch, tmp_path):
    config = tmp_path / "config.json"
    config.write_text(
        '{"language":"fr","api_key":"private-key","password":"private-password"}'
    )
    monkeypatch.setattr(app, "CONFIG_FILE", config)
    monkeypatch.setattr(app.app, "testing", True)
    return app.app.test_client()


@pytest.fixture()
def film(tmp_path):
    path = tmp_path / "Night.Sky.2025.1080p.mkv"
    path.write_bytes(bytes(range(256)) * 600)
    return path


def post(client, endpoint, **kwargs):
    return client.post("/api/" + endpoint, headers=HEADERS, json=kwargs)


def response(body, status=200):
    return MagicMock(status_code=status, json=lambda: body)


@pytest.mark.parametrize("example", SEARCH_CASES, ids=lambda example: example["case"])
def test_shared_subtitle_search(client, monkeypatch, example):
    upstream = MagicMock(return_value=response({"data": [], "total_pages": 3}))
    monkeypatch.setattr(requests, "request", upstream)
    result = post(client, "search", key="test-key", **example["input"])
    assert result.status_code == example.get("status", 200)
    assert [call.kwargs["params"] for call in upstream.call_args_list] == example["requests"]


def test_search_reuses_only_public_metadata_and_records_provider_metrics(client, monkeypatch, capsys):
    monkeypatch.setenv("SUBFRAME_PROVIDER_METRICS", "1")
    item = {"attributes": {"files": [{"file_id": 775}], "feature_details": {"title": "Cache test"}}}

    def upstream(_method, _url, **kwargs):
        cached = response({"data": [item] if "query" in kwargs["params"] else [], "total_pages": 1})
        cached.headers = {"Cache-Control": "public, max-age=60"}
        return cached

    requests_made = MagicMock(side_effect=upstream)
    monkeypatch.setattr(requests, "request", requests_made)
    args = {"key": "release-cache-fixture", "name": "Cache.Test.mkv", "hash": "a" * 16, "language": "en"}
    initial = post(client, "search", **args)
    repeated = post(client, "search", **args)
    changed = post(client, "search", **{**args, "key": "another-release-cache-fixture"})
    assert initial.json == repeated.json == changed.json and initial.json["files"][0]["id"] == 775
    assert requests_made.call_count == 4
    logs = capsys.readouterr().err
    assert "release-cache-fixture" not in logs and "Cache test" not in logs
    entries = [json.loads(line) for line in logs.splitlines()]
    assert [entry["providerRequests"] for entry in entries] == [2, 0, 2]
    assert [entry["cacheHits"] for entry in entries] == [0, 2, 0]
    assert all(entry["outcome"] == "match" and entry["providerQuotaErrors"] == 0 for entry in entries)


@pytest.mark.parametrize("example", CASES, ids=lambda example: example["case"])
def test_subtitle_matching_benchmark(client, example):
    result = replay_desktop(client, example)
    assert result["status"] == 200
    assert result["requests"] == example["requests"]
    assert result["order"] == example["order"]
    assert result["needsTitle"] == example.get("needsTitle", False)
    for file_id, reasons in example.get("reasons", {}).items():
        assert result["reasons"][file_id] == reasons


def test_landing_and_library_routes(client):
    for path in ("/", "/how-it-works", "/how-it-works.html"):
        response = client.get(path)
        assert response.status_code == 200
        assert "Load Local Video" in response.text
        assert 'href="/home"' in response.text
        assert 'href="/player"' in response.text
        assert '<script type="module" src="/static/intro.js"></script>' in response.text
        assert 'href="/static/intro.css"' in response.text
        assert "script-src 'self'" in response.headers["Content-Security-Policy"]

    for path in ("/home", "/player"):
        response = client.get(path)
        assert response.status_code == 200
        assert 'id="homePage"' in response.text
        assert "script-src 'self'" in response.headers["Content-Security-Policy"]


def test_config_is_private_and_optional(client):
    page = client.get("/home").text
    assert 'value="fr" selected' in page
    assert "private-" not in page
    assert client.get("/config.json").status_code == 404
    app.CONFIG_FILE.unlink()
    assert 'value="vi" selected' in client.get("/home").text


def test_local_restrictions(client, film):
    assert client.get("/", headers={"Host": "example.com"}).status_code == 403
    assert client.post("/api/open", json={"path": str(film)}).status_code == 403
    assert (
        client.post(
            "/api/open",
            headers={**HEADERS, "Origin": "https://example.org"},
            json={"path": str(film)},
        ).status_code
        == 403
    )
    assert post(client, "open", path=str(app.CONFIG_FILE)).status_code == 400
    assert post(client, "open", path="relative.mp4").status_code == 400
    assert client.get("/media/missing").status_code == 404


def test_stream_ranges(client, film):
    data = post(client, "open", path=f'"{film}"').json
    assert data["name"] == film.name
    assert str(film.parent) not in str(data)
    with client.get("/media/" + data["id"], headers={"Range": "bytes=8-31"}) as res:
        assert res.status_code == 206
        assert res.data == bytes(range(8, 32))
        assert res.headers["Content-Range"] == f"bytes 8-31/{film.stat().st_size}"


def test_hash_fallback_rank_all_files_and_paging(client, film, monkeypatch):
    movie = post(client, "open", path=str(film)).json["id"]
    items = [
        {"attributes": {"download_count": 3000, "files": [{"file_id": 1}]}},
        {"attributes": {"trusted": True, "files": [{"file_id": 2}, {"file_id": 3}]}},
        {"attributes": {"moviehash_match": True, "files": [{"file_id": 4}]}},
        {"attributes": {"files": [{"file_id": 2}]}},
    ]
    http = MagicMock(
        side_effect=[
            response({"data": []}),
            response({"data": items, "total_pages": 2}),
            response({"data": [], "total_pages": 2}),
        ]
    )
    monkeypatch.setattr(requests, "request", http)
    args = {"key": "test-key", "movie": movie, "language": "vi"}
    result = post(client, "search", **args).json
    assert result["method"] == "title" and result["more"]
    assert [f["id"] for f in result["files"]] == [4, 2, 3, 1]
    assert not post(client, "search", **args, page=2, method="title").json["more"]
    first, second, last = [call.kwargs for call in http.call_args_list]
    assert first["headers"]["Api-Key"] == "test-key"
    assert "Authorization" not in first["headers"]
    assert first["params"]["moviehash"] == calculate_hash(film)
    assert second["params"] == {"query": "night sky", "languages": "vi"}
    assert last["params"]["query"] == "night sky" and last["params"]["page"] == 2
    assert str(film.parent) not in str(http.call_args_list)


def test_interstellar_search_uses_canonical_urls(client, monkeypatch):
    item = {"attributes": {"language": "vi", "files": [{"file_id": 17}]}}
    http = MagicMock(side_effect=[response({"data": []}), response({"data": [item]})])
    monkeypatch.setattr(requests, "request", http)
    result = post(
        client,
        "search",
        name="Interstellar.2014.IMAX.2160p.10bit.HDR.BluRay.6CH.x265.HEVC-PSA.mkv",
        key="test",
        language="vi",
        hash="b1f2d27ccbd4fb86",
        page=1,
    )
    assert result.status_code == 200
    assert result.json["method"] == "title"
    assert result.json["files"][0]["id"] == 17
    assert [call.kwargs["params"] for call in http.call_args_list] == [
        {"languages": "vi", "moviehash": "b1f2d27ccbd4fb86"},
        {"languages": "vi", "query": "interstellar"},
    ]


def test_follow_search_redirect_without_reappending_params(client, monkeypatch):
    redirect = response({}, 301)
    redirect.headers = {"Location": "/api/v1/subtitles?languages=vi&query=interstellar"}
    http = MagicMock(side_effect=[redirect, response({"data": []})])
    monkeypatch.setattr(requests, "request", http)
    result = post(client, "search", key="test", name="Interstellar.mkv", language="vi")
    assert result.status_code == 200
    assert http.call_count == 2
    assert (
        http.call_args.args[1]
        == opensubtitles.API_BASE + "/subtitles?languages=vi&query=interstellar"
    )
    assert http.call_args.kwargs["params"] is None
    assert http.call_args.kwargs["headers"]["Api-Key"] == "test"


@pytest.mark.parametrize(
    "location",
    [
        "//example.org/api/v1/subtitles",
        "http://api.opensubtitles.com/api/v1/subtitles",
        "/api/v1/download",
    ],
)
def test_search_rejects_redirect_outside_endpoint(client, monkeypatch, location):
    redirect = response({}, 301)
    redirect.headers = {"Location": location}
    http = MagicMock(return_value=redirect)
    monkeypatch.setattr(requests, "request", http)
    result = post(client, "search", key="test", name="Movie.mkv", language="vi")
    assert result.status_code == 502
    assert http.call_count == 1
    assert http.call_args.kwargs["allow_redirects"] is False


def test_search_redirect_loop_is_bounded(client, monkeypatch):
    redirect = response({}, 301)
    redirect.headers = {"Location": "?query=test"}
    http = MagicMock(return_value=redirect)
    monkeypatch.setattr(requests, "request", http)
    result = post(client, "search", key="test", name="Movie.mkv", language="vi")
    assert result.status_code == 502
    assert http.call_count <= 4


def test_episode_and_browser_hash(client, monkeypatch):
    assert provider.title_params("Night_Sky_S02E03.720p.mp4") == {
        "query": "Night Sky",
        "season_number": 2,
        "episode_number": 3,
    }
    http = MagicMock(
        return_value=response({"data": [{"attributes": {"files": [{"file_id": 33}]}}]})
    )
    monkeypatch.setattr(requests, "request", http)
    result = post(
        client, "search", key="test", name="film.mp4", language="en", hash="a" * 16
    )
    assert result.json["method"] == "hash"
    assert http.call_count == 1


def test_unknown_hash_uses_title_with_nullable_metadata(client, monkeypatch):
    item = {"attributes": {"download_count": None, "files": [{"file_id": "17"}]}}
    http = MagicMock(side_effect=[response({}, 404), response({"data": [item]})])
    monkeypatch.setattr(requests, "request", http)
    result = post(
        client, "search", key="test", name="Movie.mp4", language="en", hash="b" * 16
    )
    assert result.json["method"] == "title"
    assert result.json["files"][0]["id"] == 17


def test_login_and_download(client, monkeypatch):
    http = MagicMock(
        side_effect=[
            response({"token": "account-token"}),
            response({"link": "https://www.opensubtitles.com/download/example"}),
        ]
    )
    monkeypatch.setattr(requests, "request", http)
    blob = MagicMock()
    blob.return_value.__enter__.return_value = MagicMock(
        status_code=200, is_redirect=False, iter_content=lambda size: [SRT]
    )
    monkeypatch.setattr(requests, "get", blob)
    token = post(
        client, "login", key="test", username="sample", password="example"
    ).json["token"]
    data = post(client, "download", key="test", token=token, id=33).json
    assert http.call_args.kwargs["headers"]["Authorization"] == "Bearer account-token"
    assert http.call_args.kwargs["json"] == {"file_id": 33, "sub_format": "srt"}
    assert set(blob.call_args.kwargs["headers"]) == {"User-Agent"}
    assert data["cues"] == [[1.25, 4.5, "Xin chào!"]]
    assert data["srt"].encode().rstrip() == SRT.rstrip()


def test_block_unrelated_download_link(client, monkeypatch):
    monkeypatch.setattr(
        requests,
        "request",
        lambda *a, **k: response({"link": "https://example.org/file"}),
    )
    assert post(client, "download", key="test", id=13).status_code == 502


def test_local_subtitles(client):
    assert (
        client.post("/api/local", headers=HEADERS, data=SRT).json["cues"][0][2]
        == "Xin chào!"
    )
    vtt = b"WEBVTT\n\n00:03.000 --> 00:06.000\nThis is a test.\n"
    assert client.post("/api/local", headers=HEADERS, data=vtt).json["cues"] == [
        [3, 6, "This is a test."]
    ]
    assert (
        client.post("/api/local", headers=HEADERS, data=b"invalid").status_code == 400
    )


@pytest.mark.parametrize(
    "status,expected,code", [
        (401, 401, "invalid_key"), (403, 401, "invalid_key"),
        (406, 429, "provider_quota"), (429, 429, "provider_quota"), (500, 502, "provider_unavailable"),
    ]
)
def test_service_errors(client, monkeypatch, status, expected, code):
    upstream = response({}, status)
    upstream.headers = {"Retry-After": "90"}
    monkeypatch.setattr(requests, "request", lambda *a, **k: upstream)
    result = post(client, "search", name="film.mp4", key="secret", language="en")
    assert result.status_code == expected
    assert result.json["code"] == code
    assert result.headers.get("Retry-After") == ("90" if expected == 429 else None)
    assert "secret" not in result.text


def test_stale_account_and_provider_timeout_have_distinct_recovery(client, monkeypatch):
    base = {"name": "film.mp4", "key": "test-key", "language": "en"}
    http = MagicMock(side_effect=[response({}, 401), requests.Timeout()])
    monkeypatch.setattr(requests, "request", http)
    rejected = post(client, "search", token="fixture-token", **base)
    assert rejected.status_code == 401
    assert rejected.json["code"] == "auth_required"
    timeout = post(client, "search", **base)
    assert timeout.status_code == 504
    assert timeout.json["code"] == "provider_timeout"

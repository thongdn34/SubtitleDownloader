"""Optional UI regression tests with Chrome and no external network access."""

import json
import os
import re
import subprocess
from pathlib import Path
from threading import Thread

import pytest
from flask import Flask, send_file
from werkzeug.serving import make_server

import app
import stremio
from imageio_ffmpeg import get_ffmpeg_exe

playwright = pytest.importorskip("playwright.sync_api")
SAMPLE = Path(app.app.static_folder) / "samples" / "1851190.mp4"
DRIFT_CAPTIONS = {
    "name": "drift.srt", "mimeType": "text/plain",
    "buffer": (b"1\n00:00:01,000 --> 00:00:02,000\nEarly line\n\n"
               b"2\n00:00:05,000 --> 00:00:06,000\nMiddle line\n\n"
               b"3\n00:00:11,000 --> 00:00:12,000\nLate line\n"),
}


@pytest.fixture
def page(tmp_path, monkeypatch):
    monkeypatch.setitem(app.app.config, "OFFLINE_DIR", tmp_path / "offline")
    monkeypatch.setattr(app, "CONFIG_FILE", tmp_path / "unused.json")
    server = make_server("127.0.0.1", 0, app.app, threaded=True)
    host = f"http://127.0.0.1:{server.server_port}"
    Thread(target=server.serve_forever, daemon=True).start()
    errors = []
    try:
        with playwright.sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(channel="chrome")
            except playwright.Error as error:
                if "not found" in str(error) and not os.environ.get("SUBFRAME_REQUIRE_CHROME"):
                    pytest.skip("Chrome required for MP4 playback")
                raise
            tab = browser.new_page(reduced_motion="reduce")
            tab.on("pageerror", lambda error: errors.append(str(error)))
            tab.route(
                "**/*",
                lambda route: (
                    route.continue_()
                    if route.request.url.startswith((host + "/", "blob:"))
                    else route.abort()
                ),
            )
            tab.goto(host)
            tab.get_by_role("link", name="Home", exact=True).click(timeout=5000)
            tab.wait_for_url(host + "/home")
            tab.wait_for_selector(".movie-card a")
            yield tab
            browser.close()
            assert not errors
    finally:
        server.shutdown()
        server.server_close()


def play_and_pause(page):
    page.click("#bigplay")
    video = page.locator("video")
    playwright.expect(video).to_have_js_property("paused", False)
    video.evaluate("(v) => { v.pause(); v.currentTime = 4; }")
    playwright.expect(page.locator("#time")).to_contain_text("0:04 / 0:16")


@pytest.mark.parametrize("compatible", [False, True])
def test_ten_second_seek_controls(page, compatible):
    page.get_by_role("link", name="Player", exact=True).click()
    back = page.get_by_role("button", name="Back 10 seconds")
    forward = page.get_by_role("button", name="Forward 10 seconds")
    playwright.expect(back).to_be_disabled()
    playwright.expect(forward).to_be_disabled()
    page.fill("#path", str(SAMPLE))
    page.press("#path", "Tab")
    playwright.expect(forward).to_be_enabled()

    if compatible:
        page.click("#mode")
        page.get_by_role("button", name="Use compatibility mode").click()
        playwright.expect(page.locator("#mode")).to_contain_text("Compatibility")

    page.set_viewport_size({"width": 320, "height": 850})
    assert page.locator("#full").evaluate(
        "(button) => button.getBoundingClientRect().right < "
        "button.closest('.controls').getBoundingClientRect().right"
    )
    seek = page.locator("#seek")
    duration = float(seek.get_attribute("max"))
    video = page.locator("video")
    page.wait_for_function("() => document.querySelector('video').readyState > 0")

    position = float(seek.input_value())
    forward.click()
    assert float(seek.input_value()) == pytest.approx(position + 10, abs=0.16)
    playwright.expect(video).to_have_js_property("paused", True)
    back.click()
    assert float(seek.input_value()) == pytest.approx(0, abs=0.16)
    back.click()
    assert float(seek.input_value()) == pytest.approx(0, abs=0.16)

    forward.click()
    forward.click()
    assert float(seek.input_value()) == pytest.approx(duration, abs=0.26)
    playwright.expect(video).to_have_js_property("paused", True)
    back.click()
    assert float(seek.input_value()) == pytest.approx(duration - 10, abs=0.26)

    page.get_by_role("button", name="Play", exact=True).click()
    playwright.expect(video).to_have_js_property("paused", False)
    back.click()
    playwright.expect(video).to_have_js_property("paused", False)


@pytest.mark.parametrize("valid_account", [False, True])
def test_stremio_popular_requires_account(page, valid_account):
    headers = {"Access-Control-Allow-Origin": "*"}
    catalog_requests = []
    checks = []

    def verify(route):
        checks.append(route.request.post_data_json)
        reply = (
            {"result": {"_id": "visitor", "anonymous": False}}
            if valid_account
            else {"error": {"code": 1, "message": "Session does not exist"}}
        )
        route.fulfill(json=reply, headers=headers)

    def catalog(route):
        kind = route.request.url.split("/")[-2]
        catalog_requests.append(kind)
        route.fulfill(
            json={"metas": [
                {"id": "tt1234567", "name": "Popular " + kind, "releaseInfo": "2026"},
                {"id": "tt1234567", "name": "Duplicate"},
                {"id": "https://example.com", "name": "Invalid title"},
            ]},
            headers=headers,
        )

    page.route(
        "https://link.stremio.com/api/v2/create?type=Create",
        lambda route: route.fulfill(json={"result": {"code": "TEST"}}, headers=headers),
    )
    page.route(
        "https://link.stremio.com/api/v2/read?type=Read&code=TEST",
        lambda route: route.fulfill(
            json={"result": {"authKey": "test-session"}}, headers=headers
        ),
    )
    page.route("https://api.strem.io/api/getUser", verify)
    page.route("https://v3-cinemeta.strem.io/catalog/*/top.json", catalog)

    connect = page.get_by_role("button", name="Sign in with Stremio")
    cards = page.locator(".stremio-card")
    playwright.expect(connect).to_be_visible()
    playwright.expect(cards).to_have_count(0)
    assert not catalog_requests
    connect.click()
    playwright.expect(page.get_by_role("link", name="Continue on Stremio")).to_have_attribute(
        "href", "https://link.stremio.com/TEST"
    )

    if not valid_account:
        playwright.expect(page.locator("#stremioStatus")).to_contain_text("confirm your account")
        playwright.expect(connect).to_be_visible()
        playwright.expect(cards).to_have_count(0)
        assert not catalog_requests
    else:
        playwright.expect(cards).to_have_count(2)
        for kind in ("movie", "series"):
            link = page.get_by_role("link", name=re.compile("Popular " + kind))
            playwright.expect(link).to_have_attribute(
                "href", f"https://web.stremio.com/#/detail/{kind}/tt1234567"
            )
        assert sorted(catalog_requests) == ["movie", "series"]
        page.get_by_role("button", name="Sign out").click()
        playwright.expect(cards).to_have_count(0)
        playwright.expect(connect).to_be_visible()
    assert checks == [{"type": "GetUser", "authKey": "test-session"}]


def reopen(page):
    page.click('nav a[href="/home"]')
    page.reload()
    card = page.locator(".movie-card").first
    playwright.expect(card.locator("img")).to_have_attribute(
        "src", re.compile("^data:image/")
    )
    card.locator("a").click()
    page.wait_for_url("**/player?id=*")
    playwright.expect(page.locator("#time")).to_contain_text("0:04 / 0:16")
    page.reload()
    playwright.expect(page.locator("#time")).to_contain_text("0:04 / 0:16")


@pytest.mark.parametrize("browse", [False, True])
def test_resume_local_caption_and_remove_history(page, browse):
    if browse:
        page.set_input_files("#movies", SAMPLE)
        playwright.expect(page.locator("#offlineStatus")).to_contain_text("Save a browser copy")
        assert page.evaluate("""async () => {
          const db = await new Promise(resolve => {
            const request = indexedDB.open('subframe');
            request.onsuccess = () => resolve(request.result);
          });
          return new Promise(resolve => {
            const id = new URLSearchParams(location.search).get('id');
            const request = db.transaction('files').objectStore('files').count(id);
            request.onsuccess = () => { db.close(); resolve(request.result); };
          });
        }""") == 0
        page.click("#saveOffline")
        playwright.expect(page.locator("#offlineStatus")).to_contain_text(
            "Browser storage"
        )
    else:
        page.click("#fromPath")
        page.fill("#sourceValue", str(SAMPLE))
        page.click("#openSource")
    play_and_pause(page)
    page.set_input_files(
        "#subtitle",
        {
            "name": "timing.srt",
            "mimeType": "text/plain",
            "buffer": b"1\n00:00:00,100 --> 00:00:06,000\nLocal subtitles\n",
        },
    )
    page.click("#later")
    page.click("#captions")
    reopen(page)
    assert page.inner_text("#trackName") == "timing.srt"
    assert page.inner_text("#trackSource") == "Local"
    assert page.inner_text("#delay") == "0.1s"
    assert page.get_attribute("#captions", "aria-pressed") == "false"
    page.click('nav a[href="/home"]')
    if browse:
        page.click("#offlineOnly")
        page.click(".movie-card .remove-copy")
        playwright.expect(page.locator("#noOffline")).to_be_visible()
        page.click("#offlineOnly")
        playwright.expect(page.locator(".movie-card a")).to_have_count(1)
    page.click(".movie-card .forget-movie")
    page.click("#confirmRemoval")
    playwright.expect(page.locator("#libraryTitle")).to_have_text("Sample movies")
    assert SAMPLE.exists()


def test_legacy_watch_history_is_paged_and_saved_files_still_open(page):
    origin = page.url.rsplit("/", 1)[0]
    page.goto(origin + "/")
    page.evaluate("""async () => {
      const clip = await (await fetch('/static/samples/1851190.mp4')).blob();
      await new Promise((resolve, reject) => {
        const request = indexedDB.deleteDatabase('subframe');
        request.onsuccess = resolve;
        request.onerror = reject;
        request.onblocked = reject;
      });
      await new Promise((resolve, reject) => {
        const request = indexedDB.open('subframe', 1);
        request.onupgradeneeded = () => {
          const movies = request.result.createObjectStore('movies');
          const files = request.result.createObjectStore('files');
          const captions = request.result.createObjectStore('captions');
          for (let n = 1; n <= 11; n++) {
            const id = String(n);
            movies.put({ id, updated: n, name: 'clip.mp4', title: 'Old movie ' + id,
              source: JSON.stringify(['clip.mp4', clip.size, n]), kind: 'file', cached: n === 1 }, id);
          }
          files.put(clip, '1');
          captions.put({ name: 'Old captions', data: { cues: [[0, 6, 'Still here']] } }, '1');
        };
        request.onsuccess = () => { request.result.close(); resolve(); };
        request.onerror = reject;
      });
    }""")
    page.goto(origin + "/home")
    playwright.expect(page.locator(".movie-card a")).to_have_count(8)
    playwright.expect(page.locator(".movie-card h3").first).to_have_text("Old movie 11")
    page.click("#expandHistory")
    playwright.expect(page.locator(".movie-card a")).to_have_count(3)
    page.click("#previousHistory")
    playwright.expect(page.locator(".movie-card a")).to_have_count(8)
    page.click("#offlineOnly")
    playwright.expect(page.locator(".movie-card h3")).to_have_count(1)
    playwright.expect(page.locator(".movie-card h3")).to_have_text("Old movie 1")
    page.click(".movie-card a")
    playwright.expect(page.locator("#trackName")).to_have_text("Old captions")
    playwright.expect(page.locator("#offlineStatus")).to_contain_text("Browser storage")


def test_subtitle_matching_preferences_and_overrides_survive_reload(page):
    sent = []

    def search_result(route):
        sent.append(route.request.post_data_json)
        page_number = sent[-1]["page"]
        route.fulfill(json={"files": [{"id": page_number, "name": f"Episode {page_number}", "hi": True}],
                            "method": "title", "more": page_number == 1})

    page.route("**/api/search", search_result)
    page.set_input_files("#movies", SAMPLE)
    page.click("#saveOffline")
    playwright.expect(page.locator("#offlineStatus")).to_contain_text("Browser storage")
    page.get_by_text("Search options", exact=True).click()
    page.select_option("#language", "en")
    page.select_option("#addLanguage", "fr")
    page.select_option("#hearingImpaired", "only")
    page.fill("#matchTitle", "Archive: The Series")
    page.fill("#matchSeason", "0")
    page.click("#search")
    playwright.expect(page.locator("#error")).to_contain_text("Enter a season from 0 to 99 and an episode from 1 to 999")
    assert not sent
    page.fill("#matchEpisode", "4")
    page.click("#search")
    page.fill("#secret", "test-key")
    page.click("#apply")
    playwright.expect(page.locator(".result")).to_have_count(1)
    assert sent[0]["languages"] == ["en", "fr"]
    assert sent[0]["hearingImpaired"] == "only"
    assert sent[0]["match"] == {"title": "Archive: The Series", "season": 0, "episode": 4}
    assert sent[0]["hash"] == ""
    page.click("#more")
    playwright.expect(page.locator(".result")).to_have_count(2)
    assert sent[1]["page"] == 2 and sent[1]["match"] == sent[0]["match"]

    page.reload()
    page.get_by_text("Search options", exact=True).click()
    playwright.expect(page.locator("#matchTitle")).to_have_value("Archive: The Series")
    playwright.expect(page.locator("#matchSeason")).to_have_value("0")
    playwright.expect(page.locator("#matchEpisode")).to_have_value("4")
    playwright.expect(page.locator("#language")).to_have_value("en")
    playwright.expect(page.locator("#hearingImpaired")).to_have_value("only")
    page.get_by_role("button", name="Remove French from additional languages").click()
    page.click("#resetMatch")
    page.click("#search")
    page.fill("#secret", "test-key")
    page.click("#apply")
    playwright.expect(page.locator(".result")).to_have_count(1)
    assert sent[2]["language"] == "en" and "languages" not in sent[2]
    assert "match" not in sent[2] and len(sent[2]["hash"]) == 16


def test_library_filters_a_thousand_items_and_reads_only_page_thumbnails(page):
    page.evaluate("""async () => {
      const db = await new Promise(resolve => {
        const request = indexedDB.open('subframe');
        request.onsuccess = () => resolve(request.result);
      });
      await new Promise(resolve => {
        const tx = db.transaction(['movies', 'files'], 'readwrite');
        const movies = tx.objectStore('movies');
        const files = tx.objectStore('files');
        for (let i = 0; i < 1000; i++) {
          const id = String(i).padStart(4, '0');
          movies.put({id, title: 'Épisode ' + i, updated: i, kind: i % 2 ? 'stream' : 'file',
                      source: id, hasThumbnail: true}, id);
          files.put('data:image/png;base64,AA==', ['thumbnail', id]);
        }
        tx.oncomplete = resolve;
      });
      db.close();
      window.thumbnailReads = [];
      const get = IDBObjectStore.prototype.get;
      IDBObjectStore.prototype.get = function(key) {
        if (this.name === 'files' && Array.isArray(key) && key[0] === 'thumbnail') window.thumbnailReads.push(key[1]);
        return get.call(this, key);
      };
    }""")
    page.select_option("#librarySort", "title")
    rows = page.locator(".movie-card h3")
    playwright.expect(rows).to_have_count(8)
    playwright.expect(rows.first).to_have_text("Épisode 0")
    playwright.expect(page.locator("#pagePosition")).to_have_text("Page 1 of 125")
    assert page.evaluate("window.thumbnailReads") == [f"{i:04}" for i in range(8)]
    page.click("#expandHistory")
    playwright.expect(rows.first).to_have_text("Épisode 8")
    assert page.evaluate("window.thumbnailReads").count("0015") == 1
    page.select_option("#librarySource", "stream")
    page.fill("#librarySearch", "episode 999")
    playwright.expect(rows).to_have_count(1)
    playwright.expect(rows.first).to_have_text("Épisode 999")


def test_export_adjusted_srt_from_a_local_caption(page):
    page.set_input_files("#movies", SAMPLE)
    playwright.expect(page.locator("#offlineStatus")).to_contain_text("Save a browser copy")
    page.set_input_files("#subtitle", {
        "name": "captions.srt",
        "mimeType": "text/plain",
        "buffer": (b"1\n00:00:00,025 --> 00:00:00,075\nToo early\n\n"
                   b"2\n00:00:00,050 --> 00:00:02,350\nKept\n"),
    })
    page.click("#earlier")
    with page.expect_download() as download:
        page.get_by_role("button", name="Export adjusted SRT").click()
    assert download.value.suggested_filename == "captions.adjusted.srt"
    assert download.value.path().read_text(encoding="utf-8") == "1\n00:00:00,000 --> 00:00:02,250\nKept\n"
    playwright.expect(page.locator("#delay")).to_have_text("-0.1s")


def video_time(page, time):
    page.locator("video").evaluate("""(video, time) => {
      if (video.currentTime === time && !video.seeking) return;
      return new Promise(resolve => {
        video.addEventListener("seeked", resolve, { once: true });
        video.currentTime = time;
      });
    }""", time)


def cue_times(page):
    return page.locator("video").evaluate(
        "(video) => Array.from(video.textTracks[0].cues, cue => [cue.startTime, cue.endTime])"
    )


def test_two_point_sync_aligns_and_exports_after_offline_copy_resume(page):
    page.set_input_files("#movies", SAMPLE)
    playwright.expect(page.locator("#saveOffline")).to_be_visible()
    page.click("#saveOffline")
    playwright.expect(page.locator("#offlineStatus")).to_contain_text("Browser storage")
    page.set_input_files("#subtitle", DRIFT_CAPTIONS)
    page.click("#later")
    page.locator("#driftSync summary").click()
    playwright.expect(page.locator("#subtitleTime1")).to_have_value("00:00:01.000")
    playwright.expect(page.locator("#subtitleTime2")).to_have_value("00:00:11.000")
    video_time(page, 2)
    page.click("#usePlayhead1")
    playwright.expect(page.locator("#videoTime1")).to_have_value("00:00:02.000")
    page.fill("#videoTime2", "1")
    page.get_by_role("button", name="Apply sync").click()
    playwright.expect(page.locator("#driftStatus")).to_contain_text("must both be later")
    assert cue_times(page)[0] == [1.1, 2.1]

    video_time(page, 14)
    page.click("#usePlayhead2")
    page.get_by_role("button", name="Apply sync").click()
    playwright.expect(page.locator("#driftActive")).to_be_visible()
    playwright.expect(page.locator("#delay")).to_have_text("0.0s")
    assert cue_times(page) == [[2, 3.2], [6.8, 8], [14, 15.2]]
    for time, expected in [(2.1, "Early line"), (14.1, "Late line")]:
        video_time(page, time)
        page.wait_for_function(
            "(text) => document.querySelector('video').textTracks[0].activeCues?.[0]?.text === text", arg=expected,
        )

    page.click("#later")
    page.locator('nav a[href="/home"]').click()
    page.locator(".movie-card a").first.click()
    playwright.expect(page.locator("#delay")).to_have_text("0.1s")
    page.reload()
    playwright.expect(page.locator("#offlineStatus")).to_contain_text("Browser storage")
    playwright.expect(page.locator("#delay")).to_have_text("0.1s")
    assert cue_times(page) == [[2.1, 3.3], [6.9, 8.1], [14.1, 15.3]]
    with page.expect_download() as download:
        page.get_by_role("button", name="Export adjusted SRT").click()
    assert download.value.suggested_filename == "drift.adjusted.srt"
    assert download.value.path().read_text(encoding="utf-8") == (
        "1\n00:00:02,100 --> 00:00:03,300\nEarly line\n\n"
        "2\n00:00:06,900 --> 00:00:08,100\nMiddle line\n\n"
        "3\n00:00:14,100 --> 00:00:15,300\nLate line\n"
    )
    page.locator("#driftSync summary").click()
    playwright.expect(page.locator("#videoTime2")).to_have_value("00:00:14.000")
    page.get_by_role("button", name="Clear sync").click()
    playwright.expect(page.locator("#driftActive")).to_be_hidden()
    assert cue_times(page) == [[1.1, 2.1], [5.1, 6.1], [11.1, 12.1]]


def test_browser_copy_eviction_and_quota_keep_watch_history(page):
    page.set_input_files("#movies", SAMPLE)
    playwright.expect(page.locator("#saveOffline")).to_be_visible()
    page.evaluate("""() => {
      const put = IDBObjectStore.prototype.put;
      IDBObjectStore.prototype.put = function(value, key) {
        if (this.name === 'files' && value instanceof Blob)
          throw new DOMException('Quota reached', 'QuotaExceededError');
        return put.call(this, value, key);
      };
      window.restorePut = () => { IDBObjectStore.prototype.put = put; };
    }""")
    page.click("#saveOffline")
    playwright.expect(page.locator("#offlineStatus")).to_contain_text("Browser storage is full")
    page.evaluate("window.restorePut()")
    page.click("#saveOffline")
    playwright.expect(page.locator("#offlineStatus")).to_contain_text("Browser storage")
    page.set_input_files("#subtitle", DRIFT_CAPTIONS)
    playwright.expect(page.locator("#trackName")).to_have_text("drift.srt")
    movie_url = page.url
    page.evaluate("""async () => {
      const id = new URLSearchParams(location.search).get('id');
      const db = await new Promise(resolve => {
        const open = indexedDB.open('subframe');
        open.onsuccess = () => resolve(open.result);
      });
      await new Promise(resolve => {
        const tx = db.transaction('files', 'readwrite');
        tx.objectStore('files').delete(id);
        tx.oncomplete = resolve;
      });
      db.close();
    }""")
    page.reload()
    playwright.expect(page.locator("#error")).to_contain_text("Your browser removed this offline copy")
    page.set_input_files("#movies", SAMPLE)
    playwright.expect(page.locator("#trackName")).to_have_text("drift.srt")
    playwright.expect(page.locator("#offlineStatus")).to_contain_text("Browser copy missing")
    assert page.url == movie_url
    page.click("#saveOffline")
    playwright.expect(page.locator("#offlineStatus")).to_contain_text("Browser storage")


def test_two_point_sync_uses_the_movie_clock_in_compatibility_mode(page):
    page.get_by_role("link", name="Player", exact=True).click()
    page.fill("#path", str(SAMPLE))
    page.press("#path", "Tab")
    playwright.expect(page.locator("#forwardTen")).to_be_enabled()
    page.set_input_files("#subtitle", DRIFT_CAPTIONS)
    playwright.expect(page.locator("#trackName")).to_have_text("drift.srt")
    page.click("#mode")
    page.get_by_role("button", name="Use compatibility mode").click()
    playwright.expect(page.locator("#mode")).to_contain_text("Compatibility")
    page.click("#forwardTen")
    playwright.expect(page.locator("video")).to_have_attribute("src", re.compile(r"/compatible/.*start=10"))
    page.locator("#driftSync summary").click()
    page.click("#usePlayhead2")
    assert page.locator("#videoTime2").input_value().startswith("00:00:10.")
    page.fill("#videoTime1", "2")
    page.fill("#videoTime2", "14")
    page.get_by_role("button", name="Apply sync").click()
    assert cue_times(page) == [[4, pytest.approx(5.2)]]
    with page.expect_download() as download:
        page.get_by_role("button", name="Export adjusted SRT").click()
    exported = download.value.path().read_text(encoding="utf-8")
    assert "00:00:02,000 --> 00:00:03,200\nEarly line" in exported
    assert "00:00:14,000 --> 00:00:15,200\nLate line" in exported


@pytest.mark.parametrize(("suffix", "codec"), [("mkv", "srt"), ("mp4", "mov_text")])
def test_embedded_text_tracks_can_be_selected_and_exported(page, tmp_path, suffix, codec):
    subtitles = tmp_path / "embedded.srt"
    subtitles.write_text("1\n00:00:00,250 --> 00:00:01,200\nEmbedded fixture\n", encoding="utf-8")
    movie = tmp_path / f"Embedded sample.{suffix}"
    subprocess.run([
        get_ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=black:s=128x72:r=12:d=2", "-i", str(subtitles),
        "-map", "0:v", "-map", "1:s", "-c:v", "libx264", "-c:s", codec,
        "-metadata:s:s:0", "language=eng", str(movie),
    ], check=True, timeout=20)
    page.get_by_role("link", name="Player", exact=True).click()
    page.fill("#path", str(movie))
    page.press("#path", "Tab")
    page.locator("#embeddedSubtitles summary").click()
    choice = page.locator("#embeddedTrack")
    playwright.expect(choice.locator("option")).to_have_count(2)
    choice.select_option("1")
    page.get_by_role("button", name="Use track").click()
    playwright.expect(page.locator("#trackSource")).to_have_text("Embedded")
    page.click("#later")
    with page.expect_download() as download:
        page.get_by_role("button", name="Export adjusted SRT").click()
    assert download.value.path().read_text(encoding="utf-8") == (
        "1\n00:00:00,350 --> 00:00:01,300\nEmbedded fixture\n"
    )


def test_playback_shortcuts_and_caption_appearance(page):
    page.get_by_role("link", name="Try a sample").click()
    video = page.locator("#video")
    playwright.expect(page.locator("#trackSource")).to_have_text("Sample")
    page.locator("#screen").focus()
    page.keyboard.press("Space")
    playwright.expect(video).to_have_js_property("paused", False)
    page.keyboard.press("k")
    playwright.expect(video).to_have_js_property("paused", True)
    page.keyboard.press("ArrowRight")
    playwright.expect(page.locator("#time")).to_have_text("0:06 / 0:06")
    page.keyboard.press("ArrowLeft")
    playwright.expect(page.locator("#time")).to_have_text("0:00 / 0:06")
    page.keyboard.press("m")
    playwright.expect(video).to_have_js_property("muted", True)
    page.keyboard.press("c")
    playwright.expect(page.locator("#captions")).to_have_attribute("aria-pressed", "false")
    page.locator("#captions").focus()
    page.keyboard.press("Space")
    playwright.expect(page.locator("#captions")).to_have_attribute("aria-pressed", "true")
    playwright.expect(video).to_have_js_property("paused", True)
    page.get_by_text("Search options", exact=True).click()
    page.locator("#matchTitle").press("c")
    playwright.expect(page.locator("#matchTitle")).to_have_value("c")
    playwright.expect(page.locator("#captions")).to_have_attribute("aria-pressed", "true")
    page.get_by_text("Caption appearance and shortcuts", exact=True).click()
    page.select_option("#captionSize", "large")
    page.select_option("#captionContrast", "high")
    page.set_viewport_size({"width": 320, "height": 850})
    assert page.evaluate("document.body.scrollWidth <= innerWidth")
    page.reload()
    playwright.expect(video).to_have_attribute("data-caption-size", "large")
    playwright.expect(video).to_have_attribute("data-caption-contrast", "high")


def test_profile_backup_restores_preferences_and_relinks_moved_video(page, tmp_path):
    page.set_input_files("#movies", SAMPLE)
    playwright.expect(page.locator("#saveOffline")).to_be_visible()
    play_and_pause(page)
    page.set_input_files("#subtitle", DRIFT_CAPTIONS)
    page.locator("#driftSync summary").click()
    page.fill("#videoTime1", "2")
    page.fill("#videoTime2", "14")
    page.get_by_role("button", name="Apply sync").click()
    page.click("#later")
    page.select_option("#language", "fr")
    page.get_by_text("Caption appearance and shortcuts", exact=True).click()
    page.select_option("#captionSize", "large")
    page.click('nav a[href="/home"]')
    page.click("#openBackup")
    page.click("#prepareBackup")
    playwright.expect(page.locator("#backupStatus")).to_contain_text("1 movie ready")
    with page.expect_download() as download:
        page.click("#downloadBackup")
    archive = download.value.path()
    text = archive.read_text(encoding="utf-8")
    backup = json.loads(text)
    assert backup["version"] == 1
    assert backup["preferences"]["subtitles"]["language"] == "fr"
    assert backup["preferences"]["appearance"]["size"] == "large"
    record, = backup["history"]
    assert record["track"]["delay"] == 1
    assert record["track"]["syncPoints"] == [[1000, 2000], [11000, 14000]]
    assert str(SAMPLE) not in text and "Early line" not in text
    assert not {"source", "path", "cached", "copyBytes", "caption", "thumb"}.intersection(record)
    moved = tmp_path / "Moved copy.mp4"
    moved.write_bytes(SAMPLE.read_bytes())
    origin = page.url.split("/home", 1)[0]
    fresh = page.context.browser.new_page(reduced_motion="reduce")
    try:
        fresh.route("**/*", lambda route: route.continue_() if route.request.url.startswith(
            (origin + "/", "blob:")
        ) else route.abort())
        fresh.goto(origin + "/home")
        fresh.click("#openBackup")
        fresh.set_input_files("#backupFile", archive)
        playwright.expect(fresh.locator("#backupStatus")).to_contain_text("ready to restore")
        fresh.click("#restoreBackup")
        playwright.expect(fresh.locator("#backupStatus")).to_contain_text("Restored 1 movie")
        fresh.locator("#libraryBackup .close").click()
        fresh.locator(".movie-card a").first.click()
        playwright.expect(fresh.locator("#playerStartHint")).to_contain_text("new path")
        fresh.set_input_files("#movies", moved)
        playwright.expect(fresh.locator("#time")).to_have_text("0:04 / 0:16")
        playwright.expect(fresh.locator("#language")).to_have_value("fr")
        playwright.expect(fresh.locator("video")).to_have_attribute("data-caption-size", "large")
        fresh.set_input_files("#subtitle", DRIFT_CAPTIONS)
        playwright.expect(fresh.locator("#driftActive")).to_be_visible()
        playwright.expect(fresh.locator("#delay")).to_have_text("0.1s")
        assert fresh.url.endswith("id=" + record["id"])
    finally:
        fresh.context.close()


def test_first_run_can_pick_a_subtitle_before_the_video(page):
    provider_calls = []
    page.on("request", lambda request: provider_calls.append(request.url)
            if request.url.rsplit("/", 1)[-1] in {"login", "search", "download"} else None)
    page.get_by_role("link", name="Player", exact=True).click()
    with page.expect_file_chooser() as subtitle:
        page.click("#chooseFirstSubtitle")
    subtitle.value.set_files({
        "name": "first-caption.srt", "mimeType": "text/plain",
        "buffer": b"1\n00:00:00,000 --> 00:00:08,000\nFirst caption\n",
    })
    playwright.expect(page.locator("#pendingCaptionStatus")).to_contain_text("Choose a video")
    with page.expect_file_chooser() as video:
        page.click("#browse")
    video.value.set_files(SAMPLE)
    playwright.expect(page.locator("#trackName")).to_have_text("first-caption.srt")
    playwright.expect(page.locator("#playerStart")).to_be_hidden()
    page.get_by_role("button", name="Play movie").click()
    page.wait_for_function("() => document.querySelector('video').textTracks[0].activeCues.length > 0")
    assert not provider_calls


def test_search_guides_key_setup_and_uses_manual_recovery(page):
    failures = [
        (401, "invalid_key", {}),
        (429, "rate_limited", {"Retry-After": "2"}),
        (429, "provider_quota", {}),
        (502, "provider_unavailable", {}),
    ]
    searches = []

    def hosted_search(route):
        searches.append(route.request.post_data_json["key"])
        if failures:
            status, code, headers = failures.pop(0)
            route.fulfill(status=status, headers=headers, json={"error": "Fixture error", "code": code})
        else:
            route.fulfill(json={"files": [{"id": 8, "name": "Fixture subtitle", "language": "en"}],
                                "method": "hash", "more": False})

    page.route("**/api/search", hosted_search)
    page.set_input_files("#movies", SAMPLE)
    playwright.expect(page.locator("#availability")).to_be_visible()
    page.click("#search")
    playwright.expect(page.locator("#keyPurpose")).to_contain_text("consumer API key")
    assert not searches
    page.fill("#secret", "fixture-wrong")
    page.get_by_role("button", name="Use key and search").click()
    playwright.expect(page.locator("#recoveryTitle")).to_have_text("OpenSubtitles rejected the API key")
    page.get_by_role("button", name="Update API key").click()
    page.fill("#secret", "fixture-corrected")
    page.get_by_role("button", name="Use key and search").click()

    playwright.expect(page.locator("#recoveryTitle")).to_have_text("Too many subtitle requests")
    retry = page.get_by_role("button", name="Retry search")
    playwright.expect(retry).to_be_disabled()
    playwright.expect(retry).to_be_enabled()
    assert searches == ["fixture-wrong", "fixture-corrected"]
    retry.click()
    playwright.expect(page.locator("#recoveryTitle")).to_have_text("OpenSubtitles quota reached")
    playwright.expect(page.get_by_role("button", name="Sign in to OpenSubtitles")).to_be_visible()
    retry.click()
    playwright.expect(page.locator("#recoveryTitle")).to_have_text("OpenSubtitles is unavailable")
    retry.click()
    playwright.expect(page.locator(".result")).to_contain_text("Fixture subtitle")
    assert searches == ["fixture-wrong"] + ["fixture-corrected"] * 4

    downloads = []

    def quota_on_preview(route):
        downloads.append(route.request.post_data_json["id"])
        route.fulfill(status=429, json={"error": "Fixture quota", "code": "provider_quota"})

    page.route("**/api/download", quota_on_preview)
    page.locator(".result").click()
    playwright.expect(page.get_by_role("button", name="Retry preview")).to_be_visible()
    playwright.expect(page.locator(".result")).to_be_visible()
    assert downloads == [8]
    with page.expect_file_chooser() as subtitle:
        page.click("#recoveryLocal")
    subtitle.value.set_files({"name": "fallback.srt", "mimeType": "text/plain",
                              "buffer": b"1\n00:00:00,000 --> 00:00:08,000\nLocal fallback\n"})
    playwright.expect(page.locator("#trackName")).to_have_text("fallback.srt")
    playwright.expect(page.locator("#subtitleRecovery")).to_be_hidden()
    assert downloads == [8]


def test_match_reasons_and_best_match_order_across_pages(page, tmp_path):
    ambiguous = tmp_path / "video_001.mp4"
    ambiguous.write_bytes(SAMPLE.read_bytes())
    inputs = []

    def search(route):
        data = route.request.post_data_json
        inputs.append(data)
        if "match" not in data:
            route.fulfill(json={"files": [], "method": "title", "more": False, "needsTitle": True})
        elif data["page"] == 1:
            route.fulfill(json={"files": [{
                "id": 15, "name": "Popular remake", "matchScore": 20, "downloads": 500,
                "matchReasons": ["title", "different_year"],
            }], "method": "title", "more": True})
        else:
            route.fulfill(json={"files": [{
                "id": 16, "name": "Original release", "matchScore": 90, "downloads": 5,
                "matchReasons": ["title", "year", "release"],
            }], "method": "title", "more": False})

    page.route("**/api/search", search)
    page.set_input_files("#movies", ambiguous)
    playwright.expect(page.locator("#availability")).to_be_visible()
    page.click("#search")
    page.fill("#secret", "benchmark-key")
    page.click("#apply")
    playwright.expect(page.locator("#empty h3")).to_have_text("Add a title to search")
    playwright.expect(page.locator("#matchTitle")).to_be_visible()
    page.fill("#matchTitle", "North Star")
    page.click("#search")
    rows = page.locator(".result")
    playwright.expect(rows.first).to_contain_text("Different release year")
    page.click("#more")
    playwright.expect(rows.first).to_contain_text("Original release")
    playwright.expect(rows.first).to_contain_text("Release year match")
    playwright.expect(rows.first).to_contain_text("Release filename match")
    page.select_option("#sort", "downloads")
    playwright.expect(rows.first).to_contain_text("Popular remake")
    assert [item["page"] for item in inputs] == [1, 1, 2]
    assert inputs[1]["match"] == inputs[2]["match"] == {"title": "North Star"}


def test_subtitle_source_and_result_icons(page):
    name = "Identical.release.name." + "long." * 20 + "srt"
    files = [
        {"id": 11, "name": name, "downloads": 5},
        {"id": 22, "name": name, "downloads": 20},
        {"id": 33, "name": "Other.srt", "downloads": 10},
    ]
    downloads = []

    def download(route):
        downloads.append(route.request.post_data_json["id"])
        route.fulfill(json={"cues": [[0, 3, "Test"]], "srt": "Test"})

    page.route("**/api/search", lambda route: route.fulfill(json={"files": files}))
    page.route("**/api/download", download)

    def search():
        page.click("#search")
        page.fill("#secret", "test-key")
        page.click("#apply")
        playwright.expect(page.locator(".result")).to_have_count(3)

    def icons():
        return page.locator(".result > svg use").evaluate_all(
            "nodes => nodes.map(node => node.getAttribute('href').split('#')[1])"
        )

    page.set_input_files("#movies", SAMPLE)
    page.wait_for_selector("#availability")
    page.click("#saveOffline")
    playwright.expect(page.locator("#offlineStatus")).to_contain_text("Browser storage")
    source = page.locator("#trackSource")
    playwright.expect(source).to_be_hidden()
    search()
    assert icons() == ["play", "play", "play"]
    page.locator(".result").nth(1).click()
    playwright.expect(source).to_have_text("OpenSubtitles")
    assert icons() == ["play", "circle-check", "play"]
    page.select_option("#sort", "downloads")
    assert icons() == ["circle-check", "play", "play"]
    page.reload()
    playwright.expect(source).to_have_text("OpenSubtitles")
    search()
    assert icons() == ["play", "circle-check", "play"]
    for width in [320, 390, 820, 1280]:
        page.set_viewport_size({"width": width, "height": 850})
        assert page.locator(".track").evaluate(
            "bar => bar.scrollWidth <= bar.clientWidth"
        )
    page.set_input_files(
        "#subtitle",
        {
            "name": name,
            "mimeType": "text/plain",
            "buffer": b"1\n00:00:00,100 --> 00:00:06,000\nFrom disk\n",
        },
    )
    playwright.expect(source).to_have_text("Local")
    assert icons() == ["play", "check", "play"]
    assert page.locator('.result[aria-pressed="true"]').count() == 0
    page.locator(".result").nth(1).click()
    playwright.expect(source).to_have_text("OpenSubtitles")
    assert downloads == [22]
    page.click("#remove")
    playwright.expect(source).to_be_hidden()
    assert icons() == ["play", "check", "play"]


def test_resume_without_stremio(page, monkeypatch):
    source = Flask("stream")

    @source.get("/<identifier>/0")
    def video(identifier):
        return send_file(SAMPLE, conditional=True)

    @source.get("/<identifier>/0/stats.json")
    def info(identifier):
        return {"streamName": "Sample.2026.mp4"}

    server = make_server("127.0.0.1", 0, source, threaded=True)
    monkeypatch.setattr(stremio, "ORIGIN", f"http://127.0.0.1:{server.server_port}")
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        page.click("#fromStream")
        page.fill("#sourceValue", "http://127.0.0.1:11470/" + "b" * 40 + "/0")
        page.click("#openSource")
        play_and_pause(page)
        page.once("dialog", lambda dialog: dialog.accept())
        page.click("#saveOffline")
        playwright.expect(page.locator("#offlineStatus")).to_contain_text(
            "Saved stream"
        )
    finally:
        server.shutdown()
        server.server_close()
    reopen(page)
    page.click("#bigplay")
    playwright.expect(page.locator("#time")).to_contain_text("0:05 / 0:16")


def test_mobile_intro_keeps_text_visible_between_steps(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.emulate_media(reduced_motion="no-preference")
    page.click(".brand")
    chapters = page.locator(".chapters a")
    top = page.locator("#load .copy").bounding_box()["y"]
    for position, step in [(0.25, 0), (0.5, 1), (1.5, 2), (1, 1), (0, 0)]:
        page.evaluate(
            """position => scrollTo({
                top: position * document.querySelector("#sync").offsetTop,
                behavior: "instant"
            })""",
            position,
        )
        playwright.expect(chapters.nth(step)).to_have_attribute("aria-current", "step")
        assert page.evaluate("scrollY") == pytest.approx(position * 844, abs=1)
        copy = page.locator(".copy").nth(step)
        playwright.expect(copy).to_have_css("opacity", "1")
        assert copy.bounding_box()["y"] == pytest.approx(top, abs=1)
    chapters.last.click()
    playwright.expect(page.locator("#watch .cta")).to_be_visible()
    page.set_viewport_size({"width": 1280, "height": 800})
    playwright.expect(page.locator("#load .copy")).to_have_css("position", "relative")


def test_mobile_form_text_avoids_focus_zoom(page):
    fields = page.locator("input:not([type=file], [type=range]), select")
    for width in [320, 390, 768]:
        page.set_viewport_size({"width": width, "height": 844})
        small_fields = fields.evaluate_all(
            """fields => fields
                .filter(field => parseFloat(getComputedStyle(field).fontSize) < 16)
                .map(field => field.id)"""
        )
        assert not small_fields
    page.set_viewport_size({"width": 320, "height": 640})
    page.click("#key")
    playwright.expect(page.locator("#secret")).to_be_focused()
    page.click("#credentials .close")
    page.click("#menu")
    page.click('nav a[href="/player"]')
    page.click("#path")
    playwright.expect(page.locator("#path")).to_be_focused()
    assert page.evaluate("document.body.scrollWidth <= innerWidth")


def test_home_controls_and_theme(page):
    for width in [320, 390, 570, 768, 1024, 1366]:
        page.set_viewport_size({"width": width, "height": 850})
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
    assert page.locator("#chat svg").evaluate("svg => svg.getBBox().width > 0")
    page.click("#theme")
    page.click("[data-mode=system]")
    for mode in ["light", "dark"]:
        page.emulate_media(color_scheme=mode)
        playwright.expect(page.locator("html")).to_have_attribute("data-theme", mode)
    page.click(".movie-card a")
    playwright.expect(page.locator("#movieTitle")).to_have_text("Beneath the Stars")
    page.go_back()
    assert page.locator("nav a").all_text_contents() == ["Home", "Player", "Features"]
    page.click('nav a[href="/home#features"]')
    page.click('#features button:text-is("Offline")')
    assert (
        page.locator("#features .cards:visible h3").first.inner_text()
        == "Keep movies local"
    )
    assert page.locator("#stories + #open-source").is_visible()
    page.click("#moreQuotes")
    assert page.locator(".quote:visible").count() == 7
    page.locator(".quote button").first.click()
    assert page.locator(".quote [lang=vi]:visible").count() == 1
    page.click("#chat")
    page.fill("#question", "How do I sync subtitles?")
    page.press("#question", "Enter")
    assert "earlier" in page.inner_text("#messages")
    page.click(".brand")
    playwright.expect(page.locator("#load-title")).to_be_visible()
    page.locator("header").get_by_text("Open Player").click()
    playwright.expect(page.locator("#playerPage")).to_be_visible()

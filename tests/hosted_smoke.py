"""Test a local build served by Wrangler at SUBFRAME_HOSTED_TEST_URL."""

import os
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright


@pytest.fixture
def hosted():
    origin = os.environ["SUBFRAME_HOSTED_TEST_URL"]
    with sync_playwright() as playwright:
        yield origin, playwright


def test_built_landing_uses_same_origin_scripts(hosted):
    origin, playwright = hosted
    with playwright.chromium.launch(channel="chrome") as browser:
        page = browser.new_page(reduced_motion="reduce")
        external = []

        def restrict_to_local(route):
            if route.request.url.startswith(origin + "/"):
                route.continue_()
            else:
                external.append(route.request.url)
                route.abort()

        page.route("**/*", restrict_to_local)
        with page.expect_response(lambda response: "/static/vendor/three-" in response.url) as vendor:
            response = page.goto(origin + "/")
        assert "script-src 'self'" in response.headers["content-security-policy"]
        assert vendor.value.ok
        expect(page.locator("main.story-ready")).to_be_visible()
        page.get_by_role("link", name="Open Player", exact=True).first.click()
        page.wait_for_url(origin + "/player")
        expect(page.locator("#key")).to_be_visible()
        expect(page.get_by_role("link", name="Try a sample")).to_be_visible()
        assert not external


def test_built_pages_api_uses_separate_rate_limits(hosted):
    origin, playwright = hosted
    api = playwright.request.new_context(
        base_url=origin, extra_http_headers={"Origin": origin, "X-Subframe": "1"}
    )
    # Invalid provider keys exercise the native binding without a provider request.
    for _ in range(6):
        assert api.post("/api/login", data={}).status == 401
    limited = api.post("/api/login", data={})
    assert limited.status == 429
    assert limited.json()["code"] == "rate_limited"
    assert limited.headers["retry-after"] == "60"
    assert api.post("/api/search", data={}).status == 401
    assert api.post("/api/download", data={}).status == 401


def test_first_visit_plays_a_captioned_sample_before_key_setup(hosted):
    origin, playwright = hosted
    with playwright.chromium.launch(channel="chrome") as browser:
        page = browser.new_page(viewport={"width": 320, "height": 850})
        provider_calls = []
        page.on("request", lambda request: provider_calls.append(request.url)
                if request.url.rsplit("/", 1)[-1] in {"login", "search", "download"} else None)
        page.goto(origin + "/")
        page.get_by_role("link", name="Try a sample").click()
        expect(page.locator("#movieTitle")).to_have_text("Beneath the Stars")
        expect(page.locator("#trackSource")).to_have_text("Sample")
        page.get_by_role("button", name="Play movie").click()
        page.wait_for_function("() => document.querySelector('video').textTracks[0].activeCues.length > 0")
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        page.click("#search")
        expect(page.locator("#keyPurpose")).to_contain_text("consumer API key")
        with page.expect_file_chooser() as subtitle:
            page.get_by_role("button", name="Use a local subtitle").click()
        subtitle.value.set_files({"name": "personal.srt", "mimeType": "text/plain",
                                  "buffer": b"1\n00:00:00,000 --> 00:00:06,000\nPersonal caption\n"})
        expect(page.locator("#trackName")).to_have_text("personal.srt")
        assert not provider_calls


def test_sample_video_is_cached_on_play_and_reopens_offline(hosted):
    origin, playwright = hosted
    with playwright.chromium.launch(channel="chrome") as browser:
        context = browser.new_context()
        page = context.new_page()
        videos = []
        page.on("request", lambda request: videos.append(request.url) if request.url.endswith(".mp4") else None)
        page.goto(origin + "/home")
        page.wait_for_function("() => navigator.serviceWorker.controller !== null")
        assert not videos
        assert page.evaluate("""async () => {
          const cache = await caches.open((await caches.keys()).find(name => name.startsWith('subframe-shell-')));
          return (await cache.keys()).every(request => !request.url.endsWith('.mp4'));
        }""")
        page.get_by_role("link", name="Beneath the Stars").click()
        expect(page.locator("#movieTitle")).to_have_text("Beneath the Stars")
        assert len(videos) == 1
        context.set_offline(True)
        page.reload()
        expect(page.locator("#offlineStatus")).to_contain_text("Available offline")
        page.click("#bigplay")
        page.wait_for_function("() => document.querySelector('video').currentTime > 0")


def test_built_player_explains_result_matches(hosted):
    origin, playwright = hosted
    with playwright.chromium.launch(channel="chrome") as browser:
        page = browser.new_page(viewport={"width": 320, "height": 850})
        page.route("**/api/search", lambda route: route.fulfill(json={
            "files": [
                {"id": 1, "name": "Original release", "matchScore": 90, "matchReasons": ["title", "year"]},
                {"id": 2, "name": "Remake", "matchScore": 20, "matchReasons": ["title", "different_year"]},
            ],
            "method": "title",
            "more": False,
        }))
        page.goto(origin + "/player")
        page.get_by_role("link", name="Try a sample").click()
        expect(page.locator("#movieTitle")).to_have_text("Beneath the Stars")
        page.click("#search")
        page.fill("#secret", "benchmark-key")
        page.click("#apply")
        expect(page.locator("#subtitle-result-1")).to_contain_text("Release year match")
        expect(page.locator("#subtitle-result-2")).to_contain_text("Different release year")
        assert page.evaluate("document.body.scrollWidth <= innerWidth")


def test_hosted_preferences_and_adjusted_webvtt_export(hosted):
    origin, playwright = hosted
    movie = Path(__file__).resolve().parents[1] / "static" / "samples" / "1851190.mp4"
    with playwright.chromium.launch(channel="chrome") as browser:
        page = browser.new_page(viewport={"width": 320, "height": 850})
        page.goto(origin + "/player")
        page.set_input_files("#movies", movie)
        expect(page.locator("#availability")).to_be_visible()
        page.get_by_text("Search options", exact=True).click()
        page.select_option("#language", "en")
        page.select_option("#addLanguage", "fr")
        page.select_option("#hearingImpaired", "exclude")
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        page.set_input_files("#subtitle", {
            "name": "captions.vtt", "mimeType": "text/vtt",
            "buffer": b"WEBVTT\n\n00:01.250 --> 00:02.350\nA hosted caption\n",
        })
        page.click("#later")
        with page.expect_download() as download:
            page.get_by_role("button", name="Export adjusted SRT").click()
        assert download.value.suggested_filename == "captions.adjusted.srt"
        assert "00:00:01,350 --> 00:00:02,450" in download.value.path().read_text(encoding="utf-8")
        page.reload()
        page.get_by_text("Search options", exact=True).click()
        expect(page.locator("#hearingImpaired")).to_have_value("exclude")
        expect(page.get_by_role("button", name="Remove French from additional languages")).to_be_visible()


def test_offline_hosted_player_retains_two_point_sync_and_exports_it(hosted):
    origin, playwright = hosted
    movie = Path(__file__).resolve().parents[1] / "static" / "samples" / "1851190.mp4"
    with playwright.chromium.launch(channel="chrome") as browser:
        context = browser.new_context(viewport={"width": 320, "height": 850})
        page = context.new_page()
        page.goto(origin + "/player")
        page.wait_for_function("() => navigator.serviceWorker.controller !== null")
        page.set_input_files("#movies", movie)
        page.click("#saveOffline")
        expect(page.locator("#offlineStatus")).to_contain_text("Browser storage")
        page.set_input_files("#subtitle", {
            "name": "drift.vtt", "mimeType": "text/vtt",
            "buffer": (b"WEBVTT\n\n00:01.250 --> 00:02.250\nEarly caption\n\n"
                       b"00:09.250 --> 00:10.250\nLate caption\n"),
        })
        page.locator("#driftSync summary").click()
        page.fill("#videoTime1", "2")
        page.fill("#videoTime2", "12")
        page.get_by_role("button", name="Apply sync").click()
        expect(page.locator("#driftStatus")).to_have_text("Two-point sync applied.")
        assert page.evaluate("document.body.scrollWidth <= innerWidth")

        page.get_by_role("button", name="Toggle navigation").click()
        page.locator('nav a[href="/home"]').click()
        page.locator(".movie-card a").first.click()
        expect(page.locator("#driftActive")).to_be_visible()
        context.set_offline(True)
        page.reload()
        expect(page.locator("#trackName")).to_have_text("drift.vtt")
        expect(page.locator("#driftActive")).to_be_visible()
        with page.expect_download() as download:
            page.get_by_role("button", name="Export adjusted SRT").click()
        assert download.value.suggested_filename == "drift.adjusted.srt"
        assert download.value.path().read_text(encoding="utf-8") == (
            "1\n00:00:02,000 --> 00:00:03,250\nEarly caption\n\n"
            "2\n00:00:12,000 --> 00:00:13,250\nLate caption\n"
        )
